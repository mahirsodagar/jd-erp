"""Alumni page. The old ERP only set enrollment_status = 5; here the page
lists AlumniRecord, so each imported Alumni student gets one."""

from decimal import Decimal

from apps.academics.marks_service import build_transcript
from apps.academics.models import AlumniRecord
from apps.admissions.models import Enrollment

#: Our own name in LegacyMap; the key is the old student id.
TABLE = "alumni"
#: Filled once. Afterwards the alumni team (or the student) looks after them.
PROFILE = ("last_known_email", "last_known_phone", "current_status", "workplace",
           "job_title", "linkedin_url")


def run(ctx):
    """Same content as `cert_service.graduate_enrollment`. Runs after the
    marks, which the final percentage comes from."""
    known, old_id = ctx.map(TABLE), {pk: k for k, pk in ctx.map("student_master").items()}
    last = {}
    for e in Enrollment.objects.filter(status=Enrollment.Status.ALUMNI) \
            .select_related("student", "academic_year").order_by("created_on", "pk"):
        if e.student_id in old_id:
            last[e.student_id] = e                        # the newest one wins
    # moved to Alumni in the new ERP: that record stays as it is
    ours = set(known.values())
    made_here = {s for pk, s in AlumniRecord.objects.values_list("pk", "student_id")
                 if pk not in ours}
    pairs = []
    for s, e in last.items():
        if s in made_here:
            continue
        score = Decimal(str(build_transcript(student=e.student)["overall"]["percentage"]))
        if score > 100:
            ctx.warn(TABLE, old_id[s], "Marks above the maximum; final % left empty",
                     f"{e.student.student_name} {score}")
            score = None
        pairs.append((old_id[s], AlumniRecord(
            student_id=s, graduation_year=e.academic_year.end_date.year,
            final_program_id=e.program_id, final_batch_id=e.batch_id,
            final_percentage=score or None, last_known_email=e.student.student_email,
            last_known_phone=e.student.student_mobile)))
    ctx.save(TABLE, pairs, skip=PROFILE)
