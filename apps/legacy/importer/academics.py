"""Batches, subjects and fee plans."""

from apps.master.models import Batch, FeeTemplate, Subject

from .base import Unique, ci, line, moment, money, num, rows, text
from .masters import RECENT


def run(ctx):
    batches(ctx)
    subjects(ctx)
    fee_plans(ctx)


def batches(ctx):
    known = ctx.map("batch_master")
    year, campus, prog = (ctx.map(t) for t in ("academic_years", "campus_master", "program_master"))
    alive = {num(r["b"]) for r in rows(
        "SELECT DISTINCT batch_id AS b FROM student_enrollmentdata WHERE enrollment_status = 1")}
    used = {(p, c, y, ci(n)) for p, c, y, n in Batch.objects.values_list(
        "program_id", "campus_id", "academic_year_id", "name")}
    pairs = []
    for r in rows("SELECT * FROM batch_master ORDER BY batch_id"):
        bid = r["batch_id"]
        if bid in known:
            continue
        p, c, y = prog.get(num(r["program_id"])), campus.get(num(r["campus_id"])), \
            year.get(num(r["acad_year"]))
        name = line(r["batch_name"], 110)
        if not (p and c and y and name):
            ctx.reject("batch_master", bid, "No program, campus, year or name", name)
            continue
        # two old programs can land in one new program
        if (p, c, y, ci(name)) in used:
            name = f"{name} ({bid})"
        used.add((p, c, y, ci(name)))
        o = Batch(name=name, short_name=line(r["batch_shname"], 30), program_id=p, campus_id=c,
                  academic_year_id=y, mentor_id=ctx.employee_of_user.get(num(r["batch_mentor"])),
                  is_active=bid in alive or num(r["acad_year"]) > RECENT)
        o._stamp = moment(r["created_on"])
        pairs.append((bid, o))
    ctx.create("batch_master", pairs, stamps="created_at")


def subjects(ctx):
    known, prog = ctx.map("subject_master"), ctx.map("program_master")
    codes = Unique(Subject.objects.values_list("code", flat=True))
    pairs = []
    for r in rows("SELECT * FROM subject_master ORDER BY subject_id"):
        sid = r["subject_id"]
        if sid in known:
            continue
        p, sem = prog.get(num(r["program_id"])), num(r["sem_id"])
        name = line(r["subject_name"], 160)
        if not name:
            ctx.reject("subject_master", sid, "Subject without a name")
            continue
        pairs.append((sid, Subject(
            name=name, code=codes.take(line(r["subject_code"]) or f"SUB{sid}", sid, 30),
            program_id=p, semester_id=ctx.semester(p, sem) if p and 0 < sem <= 12 else None,
            credits=max(0, num(r["credits"])) or None, is_elective=num(r["iselective"]) == 1)))
    ctx.create("subject_master", pairs)


def fee_plans(ctx):
    """Kept for reference and INACTIVE: new admissions need plans with the
    registration fee, and old students follow their own installments
    (Enrollment.fee_from_schedule)."""
    known = ctx.map("fee_master")
    year, campus, prog, course = (ctx.map(t) for t in (
        "academic_years", "campus_master", "program_master", "course_master"))
    pairs = []
    for r in rows("SELECT * FROM fee_master ORDER BY fee_id"):
        fid = r["fee_id"]
        if fid in known:
            continue
        y, c, p = year.get(num(r["acad_year"])), campus.get(num(r["campus_id"])), \
            prog.get(num(r["program_id"]))
        if not (y and c and p):
            ctx.reject("fee_master", fid, "No year, campus or program",
                       text(r["fee_template_name"]))
            continue
        o = FeeTemplate(
            name=line(r["fee_template_name"], 200), academic_year_id=y, campus_id=c, program_id=p,
            course_id=course.get(num(r["course_id"])), application_fee=money(r["application_fee"]),
            course_fee=money(r["course_fee"]), registration_fee=0,
            total_fee=money(r["course_fee"]), is_active=False, notes="From the old ERP.")
        o._stamp = moment(r["created_on"])
        pairs.append((fid, o))
    ctx.create("fee_master", pairs, stamps="created_at")
