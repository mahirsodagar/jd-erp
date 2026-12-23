"""Alumni > Old Alumni: search the old PHP ERP's `old_data_dump` (marks and
attendance of former students, uploaded there from spreadsheets).

Port of legacy JD_ERP alumni/olddata.php + fetch.php: find a student by
name, then list every row stored under their StudentIdCardNo. The table
is archive-only (LEGACY_IMPORT_MAPPING.md Q4), so it is read straight
from the `legacy` database with fixed, parameterised SELECTs.
"""

from django.db import connections
from rest_framework import status as http
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasPerm

from . import legacy_archive

PERM = "academics.alumni.old_records"
MIN_TERM = 2
MAX_MATCHES = 50

#: (column in old_data_dump, key in the API). Profile columns repeat on
#: every row of a student; the API takes them from the first row.
PROFILE = (
    ("StudentIdCardNo", "id_card_no"), ("StudentName", "name"),
    ("StudentEmailId", "email"), ("StudentMobileNumber", "mobile"),
    ("DOB", "dob"), ("Gender", "gender"), ("GuardiansDetails", "guardian"),
    ("AdmissionDate", "admission_date"), ("Institute", "institute"),
    ("Program", "program"), ("Batch", "batch"), ("IntakeYear", "intake_year"),
    ("IsAlumni", "is_alumni"),
)
RECORD = (
    ("pkid", "id"), ("Year", "year"), ("AcademicYear", "academic_year"),
    ("Semester", "semester"), ("Subjectcode", "subject_code"),
    ("SubjectName", "subject"), ("Exam", "exam"), ("TotalMarks", "total_marks"),
    ("MarksObtained", "marks_obtained"), ("SubjectPercent", "subject_percent"),
    ("SubjectGrade", "grade"), ("TotalAttendanceSessions", "total_sessions"),
    ("SessionsPresent", "present"), ("SessionsAbsent", "absent"),
    ("PresenteeismPercentage", "present_percent"),
    ("AbsenteeismPercentage", "absent_percent"),
    # Program/Batch per row too: a student may sit in more than one.
    ("Program", "program"), ("Batch", "batch"),
)


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _like(term: str) -> str:
    # "!" as the escape character: a backslash means different things to
    # MySQL and to standard SQL string literals.
    escaped = term.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped.lower()}%"


def search(term: str) -> list[dict]:
    """Students whose name, ID card no, mobile or email contains `term`,
    one entry per ID card no (legacy fetch.php grouped the same way)."""
    like = _like(term)
    with connections[legacy_archive.ALIAS].cursor() as cur:
        cur.execute(
            "SELECT StudentIdCardNo, MAX(StudentName), MAX(Program), MAX(Batch), "
            "MAX(Institute), COUNT(*) FROM old_data_dump "
            "WHERE StudentIdCardNo IS NOT NULL AND StudentIdCardNo <> '' AND ("
            " LOWER(StudentName) LIKE %s ESCAPE '!'"
            " OR LOWER(StudentIdCardNo) LIKE %s ESCAPE '!'"
            " OR LOWER(StudentMobileNumber) LIKE %s ESCAPE '!'"
            " OR LOWER(StudentEmailId) LIKE %s ESCAPE '!') "
            "GROUP BY StudentIdCardNo ORDER BY MAX(StudentName), StudentIdCardNo "
            f"LIMIT {MAX_MATCHES + 1}",
            [like, like, like, like],
        )
        rows = cur.fetchall()
    return [
        {"id_card_no": _text(r[0]), "name": _text(r[1]), "program": _text(r[2]),
         "batch": _text(r[3]), "institute": _text(r[4]), "rows": r[5]}
        for r in rows
    ]


def records(card: str) -> tuple[dict, list[dict]] | None:
    cols = ", ".join(c for c, _ in PROFILE + RECORD)
    with connections[legacy_archive.ALIAS].cursor() as cur:
        cur.execute(
            f"SELECT {cols} FROM old_data_dump WHERE StudentIdCardNo = %s ORDER BY pkid",
            [card],
        )
        rows = cur.fetchall()
    if not rows:
        return None
    n = len(PROFILE)
    first = rows[0]
    profile = {key: _text(first[i]) for i, (_, key) in enumerate(PROFILE)}
    out = []
    for r in rows:
        rec = {key: _text(r[n + i]) for i, (_, key) in enumerate(RECORD)}
        rec["id"] = r[n]
        out.append(rec)
    return profile, out


class _Base(APIView):
    permission_classes = [HasPerm]
    required_perm = PERM

    def unavailable(self):
        return Response({"detail": "The old ERP's records cannot be read right now."},
                        status=http.HTTP_503_SERVICE_UNAVAILABLE)


class OldAlumniSearchView(_Base):
    """GET ?q=<name, ID card no, mobile or email> → matching students."""

    def get(self, request):
        if not legacy_archive.is_configured():
            return Response({"configured": False, "results": [], "truncated": False})
        term = (request.query_params.get("q") or "").strip()[:100]
        if len(term) < MIN_TERM:
            return Response({"configured": True, "results": [], "truncated": False})
        try:
            found = search(term)
        except Exception:  # noqa: BLE001 - legacy DB down / table missing
            return self.unavailable()
        return Response({"configured": True, "results": found[:MAX_MATCHES],
                         "truncated": len(found) > MAX_MATCHES})


class OldAlumniRecordView(_Base):
    """GET ?card=<StudentIdCardNo> → profile + every stored row."""

    def get(self, request):
        card = (request.query_params.get("card") or "").strip()[:100]
        if not card or not legacy_archive.is_configured():
            return Response({"detail": "Not found."}, status=http.HTTP_404_NOT_FOUND)
        try:
            found = records(card)
        except Exception:  # noqa: BLE001
            return self.unavailable()
        if found is None:
            return Response({"detail": "Not found."}, status=http.HTTP_404_NOT_FOUND)
        profile, rows = found
        return Response({"profile": profile, "records": rows})
