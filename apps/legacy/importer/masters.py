"""Academic years, campuses, programs, program years."""

import csv
import re
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError

from apps.master.models import AcademicYear, Campus, Course, Program, University, Institute

from .base import Unique, ci, line, num, rows, text

#: old campus_id -> accepted codes here. One Cochin only (client, 2026-12-15).
CAMPUSES = {1: ("BLR",), 2: ("GOA",), 3: ("HYD",), 4: ("COK", "KOC(ADM)"),
            5: ("VJY",), 6: ("MUB",), 7: ("TIR",)}
COCHIN = 4
#: Every per-campus setting (receipt inbox, leave inbox …) uses this code.
COCHIN_CODE = "COK"
EXTRA_COCHIN = "KOC"          # "Kochi - New Campus", hidden for now
RECENT = 25                   # a batch year from which a program counts as running
MATCH_FILE = Path("deploy/legacy_program_match.csv")


def run(ctx):
    years(ctx)
    campuses(ctx)
    programs(ctx)
    program_years(ctx)


def years(ctx):
    known = ctx.map("academic_years")
    pairs = []
    for r in rows("SELECT acyear_shname, academic_year FROM academic_years"):
        yy = num(r["acyear_shname"])     # the old tables refer to "25", not the pk
        if yy in known:
            continue
        if not yy:
            ctx.leave_out("academic_years", yy, "no year number")
            continue
        code = f"{yy}-{yy + 1}"
        obj = AcademicYear.objects.filter(code=code).first()
        if obj:
            ctx.link("academic_years", [(yy, obj)])
            continue
        pairs.append((yy, AcademicYear(
            code=code, full_name=f"20{yy}-20{yy + 1}",
            start_date=date(2000 + yy, 6, 1), end_date=date(2001 + yy, 5, 31))))
    if pairs and not AcademicYear.objects.filter(is_current=True).exists():
        today = date.today()
        for _, o in pairs:
            o.is_current = o.start_date <= today <= o.end_date
    ctx.create("academic_years", pairs)


def campuses(ctx):
    for old, codes in CAMPUSES.items():
        obj = Campus.objects.filter(code__in=codes).first()
        if obj is None:
            raise CommandError(
                f"Campus {codes[0]} is missing. Load the masters and staff from the "
                "old Django server first (command sheet, section 6b).")
        if old == COCHIN and obj.code != COCHIN_CODE:
            obj.code, obj.name = COCHIN_CODE, "Cochin"
            obj.save(update_fields=["code", "name", "updated_at"])
        ctx.link("campus_master", [(old, obj)])
    for r in rows("SELECT campus_id FROM campus_master"):
        if r["campus_id"] not in CAMPUSES:
            ctx.leave_out("campus_master", r["campus_id"], "not one of the 7 campuses")
    extra = Campus.objects.filter(code=EXTRA_COCHIN, is_active=True).first()
    if extra:
        cochin = Campus.objects.get(code=COCHIN_CODE)
        for user in extra.users.all():
            user.campuses.add(cochin)
        for program in extra.programs.all():
            program.campuses.add(cochin)
        from apps.employees.models import Employee
        Employee.all_objects.filter(campus=extra).update(campus=cochin)
        extra.is_active = False
        extra.save(update_fields=["is_active", "updated_at"])


def months(duration):
    m = re.match(r"\s*(\d+)\s*([a-z]+)", text(duration).lower())
    if not m:
        return None
    n, unit = int(m[1]), m[2]
    if unit.startswith("year"):
        return n * 12
    if unit.startswith("month"):
        return n
    days = n * 7 if unit.startswith("week") else n
    return max(1, round(days / 30))


DEGREE_TYPES = (("postgraduatediploma", "PG Diploma"), ("pgdiploma", "PG Diploma"),
                ("advancediploma", "Advanced Diploma"), ("advanceddiploma", "Advanced Diploma"),
                ("advancediploma", "Advanced Diploma"), ("certificate", "Certificate"),
                ("diploma", "Diploma"), ("bsc", "B.Sc"), ("msc", "M.Sc"), ("mba", "MBA"),
                ("bba", "BBA"), ("bva", "BVA"), ("bdes", "B.Des"), ("mdes", "M.Des"),
                ("ma", "MA"), ("advance", "Advanced Diploma"))


def degree_type(name):
    key = re.sub(r"[^a-z]", "", name.lower())
    # `is_diploma()` picks the terms printed on receipts from this text
    return next((label for prefix, label in DEGREE_TYPES if key.startswith(prefix)),
                "Certificate")


def university(name):
    low = name.lower()
    if "singhan" in low:
        return University.objects.get_or_create(
            code="SINGHANIA", defaults={"name": "Singhania University"})[0]
    code = ("BESTIU" if "bestiu" in low else
            "GOA" if "goa" in low else
            "MSBCU" if re.search(r"\bbcu\b|bengaluru city|\bsep\b", low) else None)
    return University.objects.filter(code=code).first() if code else None


def programs(ctx):
    path = Path(settings.BASE_DIR) / MATCH_FILE
    with open(path, newline="") as fh:
        plan = {int(r["legacy_id"]): r for r in csv.DictReader(fh)}
    known = ctx.map("program_master")
    campus = ctx.map("campus_master")
    old = {r["program_id"]: r for r in rows("SELECT * FROM program_master")}
    used = {num(r["p"]) for t, c in (
        ("student_enrollmentdata", "program_id"), ("student_master", "program_id"),
        ("batch_master", "program_id"), ("subject_master", "program_id"),
        ("fee_master", "program_id"))
        for r in rows(f"SELECT DISTINCT {c} AS p FROM {t}")} - {0}
    running = {}
    for r in rows("SELECT b.program_id AS p, b.campus_id AS c, b.acad_year AS y "
                  "FROM batch_master b"):
        if num(r["y"]) >= RECENT:
            running.setdefault(num(r["p"]), set()).add(num(r["c"]))
    institutes = {"1": "JDIFT", "2": "JDSD"}
    inst = dict(Institute.objects.values_list("code", "id"))
    codes = Unique(Program.objects.values_list("code", flat=True))
    names = Unique(Program.objects.values_list("name", flat=True))
    for pid in sorted(used | set(old)):
        if pid in known:
            continue
        r, p = old.get(pid), plan.get(pid, {})
        if p.get("new_code"):
            obj = Program.objects.filter(code=p["new_code"]).first()
            if obj is None:
                raise CommandError(f"Program {p['new_code']} is missing "
                                   "(command sheet, section 6b).")
            # batches running now must find their program at their campus
            obj.campuses.add(*[campus[c] for c in running.get(pid, ()) if c in campus])
            ctx.link("program_master", [(pid, obj)])
            continue
        if pid not in used:
            ctx.leave_out("program_master", pid, "never used by a batch, student or subject")
            continue
        name = line(r["program_name"]) if r else f"Deleted program {pid} (old ERP)"
        dur = months(r["duration"]) if r else None
        kind = degree_type(name)
        obj = Program.objects.create(
            name=names.take(name, pid, 160),
            code=codes.take(re.sub(r"\s+", "", text(r["program_code"]).upper())
                            if r else f"OLD{pid}", pid, 30),
            institute_id=inst.get(institutes.get(text(r["inst_id"]) if r else "", "JDIFT")),
            degree_type=kind, duration_months=dur,
            category=(Program.Category.SHORT if dur and dur < 12 else Program.Category.REGULAR),
            university=university(name) if r else None,
            is_active=p.get("proposed_action") == "CREATE active",
            description="Created from the old ERP.")
        if r is None:
            ctx.warn("program_master", pid, "Program was deleted in the old ERP", name)
        obj.campuses.set([campus[c] for c in map(num, text(r["campus_id"] if r else "").split(","))
                          if c in campus])
        ctx.link("program_master", [(pid, obj)])
        ctx.stats["program: created"] += 1


def program_years(ctx):
    """Old course_master = our Course ("Program year")."""
    known, prog = ctx.map("course_master"), ctx.map("program_master")
    have = {}
    for c in Course.objects.prefetch_related("semesters").order_by("id"):
        have.setdefault(c.program_id, []).append((c, {s.number for s in c.semesters.all()}))
    codes = Unique(Course.objects.values_list("code", flat=True))
    names = {(c.program_id, ci(c.name)) for cs in have.values() for c, _ in cs}
    created_here = set()
    for r in rows("SELECT * FROM course_master ORDER BY course_id"):
        cid, program = r["course_id"], prog.get(num(r["program_id"]))
        if cid in known:
            continue
        if not program:
            ctx.leave_out("course_master", cid, "its program was never used or is deleted")
            continue
        sems = {n for n in map(num, text(r["sem_id"]).split(",")) if 0 < n <= 12}
        name = line(r["course_name"], 150)
        match = next((c for c, s in have.get(program, ())
                      if c.pk not in created_here and s and s == sems), None)
        if match:
            ctx.link("course_master", [(cid, match)])
            continue
        if (program, ci(name)) in names:
            name = f"{name} ({cid})"
        names.add((program, ci(name)))
        obj = Course.objects.create(name=name, code=codes.take(f"PY{cid}", cid, 30),
                                    program_id=program, duration_months=12 if len(sems) == 2 else None)
        obj.semesters.set([ctx.semester(program, n) for n in sems])
        created_here.add(obj.pk)
        ctx.link("course_master", [(cid, obj)])
        ctx.stats["program year: created"] += 1
