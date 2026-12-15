"""Photos and student documents: copied from the legacy uploads folder
into media/. Runs after the database import is saved and may be repeated;
records that already
have their file are skipped unless the old file was replaced since."""

import re
from pathlib import Path

from django.core.files import File

from apps.admissions.models import Student, StudentDocument
from apps.common.file_validation import (
    OFFICE_MIMES, PHOTO_OR_PDF_MIMES, PILLOW_IMAGE_MIMES, detect_mime,
)
from apps.employees.models import Employee

from .base import rows, text
from .students import DOC_TABLES

DOC_TYPES = PHOTO_OR_PDF_MIMES | OFFICE_MIMES


def run(ctx):
    if ctx.dry_run or not ctx.files_root:
        ctx.log("  skipped (trial run, or no --files folder)")
        return
    root = Path(ctx.files_root)
    for table, model, field, folder in (
            ("student_master", Student, "photo", "student_images"),
            ("emp_master", Employee, "photo", "employee_images")):
        jobs = [(k, v, f"{k}.jpg") for k, v in ctx.map(table).items()]
        copy(ctx, table, model, field, root / folder, jobs, PILLOW_IMAGE_MIMES, optional=True)
    for table in DOC_TABLES[:1]:                    # only this table has files
        path = {r["pkid"]: text(r["path"]) for r in rows(f"SELECT pkid, path FROM {table}")}
        jobs = [(k, v, path.get(k)) for k, v in ctx.map(table).items() if path.get(k)]
        copy(ctx, table, StudentDocument, "file", root / "student_docs", jobs, DOC_TYPES)


def copy(ctx, table, model, field, folder, jobs, allowed, optional=False):
    manager = getattr(model, "all_objects", model._default_manager)
    have = {p.name.casefold(): p for p in folder.iterdir() if p.is_file() and not p.is_symlink()} \
        if folder.is_dir() else {}
    if not have:
        ctx.warn(table, "", "Folder missing or empty", str(folder))
        return
    done = set(manager.exclude(**{field: ""}).exclude(**{f"{field}__isnull": True})
               .values_list("pk", flat=True))
    marks, seen = ctx.marks(table, "file"), {}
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
            if kind not in allowed:
                ctx.warn(table, old, "File not copied: type not allowed", f"{name} ({kind})")
                continue
            holder = model(pk=pk)
            getattr(holder, field).save(name, File(fh), save=False)
        # update(): no signals, no audit entry
        manager.filter(pk=pk).update(**{field: getattr(holder, field).name})
        ctx.stats[f"{table} files: copied"] += 1
        seen[old] = mark
        if len(seen) >= 200:
            ctx.set_marks(table, "file", seen)
            seen = {}
    ctx.set_marks(table, "file", seen)
