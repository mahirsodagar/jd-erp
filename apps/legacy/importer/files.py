"""Photos and student documents: copied from the legacy uploads folder
into media/. Runs after the database import is saved and may be repeated;
records that already
have their file are skipped unless the old file was replaced since."""

import re
import shutil
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.management.base import CommandError

from apps.academics.models import Assignment, AssignmentSubmission

from apps.admissions.models import Student, StudentDocument
from apps.common.file_validation import (
    DANGEROUS_MIMES, OFFICE_MIMES, PHOTO_OR_PDF_MIMES, PILLOW_IMAGE_MIMES, detect_mime,
)
from apps.courseware.models import CoursewareAttachment
from apps.employees.models import Employee

from .base import rows, text
from .students import DOC_TABLES

DOC_TYPES = PHOTO_OR_PDF_MIMES | OFFICE_MIMES
#: The client wants every old file kept (2026-12-05), so for these folders
#: any type passes except what a browser or server could run.
KEEP_ALL = (("assignment_master", "assignment_id", Assignment, "attachment", "assessments"),
            ("assignment_studentmarks", "pk_id", AssignmentSubmission, "file",
             "student_assessments"),
            ("courseware_attachment", "pk_id", CoursewareAttachment, "file", "courseware"))
REFUSED = DANGEROUS_MIMES | {"application/x-empty", "inode/x-empty", "text/xml"}
REFUSED_ENDINGS = {".php", ".phtml", ".phar", ".html", ".htm", ".xhtml", ".shtml", ".svg", ".js",
                   ".mjs", ".xml", ".exe", ".msi", ".bat", ".cmd", ".com", ".sh", ".scr", ".jar",
                   ".apk", ".py", ".cgi", ".pl"}
SPARE = 10 * 1024 ** 3               # free disk that must remain


def run(ctx):
    if ctx.dry_run or not ctx.files_root:
        ctx.log("  skipped (trial run, or no --files folder)")
        return
    for folder, *job, optional in plan(ctx):
        copy(ctx, *job[:3], Path(ctx.files_root) / folder, *job[3:], optional=optional)


def plan(ctx):
    """(folder, table, model, field, [(legacy id, pk, file name)], allowed
    types, optional) of everything that has files."""
    for table, model, field, folder in (
            ("student_master", Student, "photo", "student_images"),
            ("emp_master", Employee, "photo", "employee_images")):
        jobs = [(k, v, f"{k}.jpg") for k, v in ctx.map(table).items()]
        yield folder, table, model, field, jobs, PILLOW_IMAGE_MIMES, True
    for table in DOC_TABLES[:1]:                    # only this table has files
        path = {r["pkid"]: text(r["path"]) for r in rows(f"SELECT pkid, path FROM {table}")}
        jobs = [(k, v, path.get(k)) for k, v in ctx.map(table).items() if path.get(k)]
        yield "student_docs", table, StudentDocument, "file", jobs, DOC_TYPES, False
    for table, key, model, field, folder in KEEP_ALL:
        path = {r["k"]: text(r["attachment"])
                for r in rows(f"SELECT {key} AS k, attachment FROM {table}")}
        jobs = [(k, v, path[k]) for k, v in ctx.map(table).items() if path.get(k)]
        yield folder, table, model, field, jobs, None, False


def copy(ctx, table, model, field, folder, jobs, allowed, *, optional=False):
    manager = getattr(model, "all_objects", model._default_manager)
    have = {p.name.casefold(): p for p in folder.iterdir() if p.is_file() and not p.is_symlink()} \
        if folder.is_dir() else {}
    if not have:
        ctx.warn(table, "", "Folder missing or empty", str(folder))
        return
    done = set(manager.exclude(**{field: ""}).exclude(**{f"{field}__isnull": True})
               .values_list("pk", flat=True))
    need = sum(have[n].stat().st_size for _, pk, w in jobs if pk not in done
               and (n := re.split(r"[\\/]", w)[-1].casefold()) in have)
    Path(settings.MEDIA_ROOT).mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(settings.MEDIA_ROOT).free
    if free - need < SPARE:
        raise CommandError(f"Not enough disk space for {folder.name}: {need / 1e9:.1f} GB needed, "
                           f"{free / 1e9:.1f} GB free. The data itself is saved; repeat the step "
                           "`files` when there is room.")
    if need > 1e9:
        ctx.log(f"  {folder.name}: {need / 1e9:.1f} GB to copy ...")
    marks, seen, size = ctx.marks(table, "file"), {}, 0
    for old, pk, wanted in sorted(jobs, key=lambda j: j[0]):
        name = re.split(r"[\\/]", wanted)[-1]
        source = have.get(name.casefold())
        if source is None:
            if pk in done:
                continue
            if not optional:
                ctx.warn(table, old, "File not found", name)
            continue
        # the old ERP overwrites a replaced photo or document in place
        info = source.stat()
        mark = f"{info.st_size}-{int(info.st_mtime)}"
        if pk in done and marks.get(old, mark) == mark:
            if old not in marks:
                seen[old] = mark
            continue
        with open(source, "rb") as fh:
            kind = detect_mime(fh)
            if kind not in allowed if allowed is not None else \
                    kind in REFUSED or not info.st_size or source.suffix.lower() in REFUSED_ENDINGS:
                ctx.warn(table, old, "File not copied: type not allowed", f"{name} ({kind})")
                continue
            holder = model(pk=pk)
            getattr(holder, field).save(name, File(fh), save=False)
        # update(): no signals, no audit entry
        manager.filter(pk=pk).update(**{field: getattr(holder, field).name})
        ctx.stats[f"{table} files: copied"] += 1
        seen[old], size = mark, size + info.st_size
        if len(seen) >= 200:
            if need > 1e9:
                ctx.log(f"    {size / 1e9:.1f} GB")
            ctx.set_marks(table, "file", seen)
            seen = {}
    ctx.set_marks(table, "file", seen)
