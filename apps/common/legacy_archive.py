"""Admin > Legacy Archive: CSV downloads of the old PHP ERP's data that was
deliberately NOT imported (see deploy/LEGACY_IMPORT_MAPPING.md).

Reads the `legacy` database (`dkul_legacy`, LEGACY_DATABASE_URL in .env) with
raw SELECTs only; the app's MySQL user has no write access there. The SQL is
a fixed list: nothing from the request ever reaches it.

Every query must
  * expose its primary key as the FIRST column of `select`, and filter on
    `{after}`, so big tables are read in pages instead of all at once;
  * take names only from users (user_id, Name), emp_master (pk_id, emp_id,
    names) and student_master (pk_id, application_form_id, student_name).
    The clean-up after cutover trims those tables to these columns;
  * never select a password, or the body of an old email (it may hold one).
"""

import csv
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.db import connections
from django.http import FileResponse, StreamingHttpResponse
from django.utils import timezone
from rest_framework import status as http
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasPerm
from apps.common.filenames import content_disposition, download_name
from apps.common.media_urls import signed_media_url

ALIAS = "legacy"
PERM = "accounts.legacy_archive"
CHUNK = 5000


@dataclass(frozen=True)
class Module:
    key: str
    group: str
    label: str
    description: str
    pk: str          # qualified primary key, e.g. "l.pkid"
    select: str      # select list; first column = pk
    source: str      # table + joins
    table: str       # main table with alias, for the row count
    headers: tuple
    where: str = "1=1"
    # `where` compares with the cutover date (one %s)
    uses_cutover: bool = False


LEAVES, RESULTS, LEADS, TIMETABLE, LOGS, SYSTEM = (
    "Leaves", "Old results", "Leads", "Timetable", "Logs", "Old system setup",
)

MODULES = (
    Module(
        "staff-pending-leaves", LEAVES, "Staff leaves never decided",
        "Staff leave requests still pending in the old ERP with a date before cutover.",
        "l.pkid",
        "l.pkid, e.emp_id, e.emp_fristname, e.emp_familyname, t.leave_type_name, "
        "l.leave_fdate, l.leave_tdate, l.leave_count, l.emp_leave_remarks, "
        "l.manager_mail, l.applied_on",
        "emp_leaves_apply l LEFT JOIN emp_master e ON e.pk_id = l.emp_id "
        "LEFT JOIN leave_types t ON t.leave_type_id = l.leave_type",
        "emp_leaves_apply l",
        ("Legacy ID", "Employee code", "First name", "Family name", "Leave type",
         "From", "To", "Days", "Reason", "Manager email", "Applied on"),
        "l.leave_status = 1 AND (l.leave_fdate IS NULL OR l.leave_fdate < %s)", True,
    ),
    Module(
        "student-pending-leaves", LEAVES, "Student leaves never decided",
        "Student leave requests still pending in the old ERP with a date before cutover.",
        "l.pk_id",
        "l.pk_id, s.application_form_id, s.student_name, l.leave_date, l.leave_edate, "
        "l.student_remarks, l.batch_mentor, l.module_mentor, l.created_on",
        "student_leaves l LEFT JOIN student_master s ON s.pk_id = l.student_id",
        "student_leaves l",
        ("Legacy ID", "Application no", "Student", "From", "To", "Reason",
         "Batch mentor", "Module mentor", "Applied on"),
        "l.status = 1 AND (l.leave_date IS NULL OR l.leave_date < %s)", True,
    ),
    Module(
        "old-results", RESULTS, "Old results and attendance sheets",
        "Marks and attendance uploaded to the old ERP from spreadsheets.",
        "o.pkid",
        "o.pkid, o.StudentIdCardNo, o.StudentName, o.StudentEmailId, "
        "o.StudentMobileNumber, o.DOB, o.Gender, o.GuardiansDetails, o.AdmissionDate, "
        "o.Institute, o.Program, o.Batch, o.IntakeYear, o.Year, o.AcademicYear, "
        "o.Semester, o.Subjectcode, o.SubjectName, o.Exam, o.TotalMarks, "
        "o.MarksObtained, o.SubjectPercent, o.SubjectGrade, o.TotalAttendanceSessions, "
        "o.SessionsPresent, o.SessionsAbsent, o.PresenteeismPercentage, "
        "o.AbsenteeismPercentage, o.IsAlumni, o.filename, o.sheet",
        "old_data_dump o", "old_data_dump o",
        ("Legacy ID", "Student ID card no", "Student", "Email", "Mobile", "Date of birth",
         "Gender", "Guardian details", "Admission date", "Institute", "Program", "Batch",
         "Intake year", "Year", "Academic year", "Semester", "Subject code", "Subject",
         "Exam", "Total marks", "Marks obtained", "Subject %", "Grade",
         "Total sessions", "Present", "Absent", "Present %", "Absent %", "Alumni",
         "Source file", "Sheet"),
    ),
    Module(
        "old-leads", LEADS, "Earliest lead list",
        "The first lead table of the old ERP, replaced there by the one that is imported.",
        "l.lead_id",
        "l.lead_id, l.name, l.email, l.mobile, l.acad_year, c.campus_name, "
        "s.source, l.created_on",
        "lead_master l LEFT JOIN campus_master c ON c.campus_id = l.campus_id "
        "LEFT JOIN lead_source s ON s.source_id = l.lead_source_id",
        "lead_master l",
        ("Legacy ID", "Name", "Email", "Mobile", "Academic year", "Campus", "Source",
         "Created on"),
    ),
    Module(
        "weekly-timetable", TIMETABLE, "Weekly timetable plans",
        "The weekly templates. The actual dated classes are in the new ERP.",
        "t.pk_id",
        "t.pk_id, b.batch_name, d.wday, s.slot_title, j.subject_name, j.subject_code, "
        "u.Name, r.classroom_name, t.entry_date",
        "timetable_schedule t LEFT JOIN batch_master b ON b.batch_id = t.batch_id "
        "LEFT JOIN timetable_day d ON d.day_id = t.day_id "
        "LEFT JOIN timetable_slots s ON s.slot_id = t.slot_id "
        "LEFT JOIN subject_master j ON j.subject_id = t.sub_id "
        "LEFT JOIN users u ON u.user_id = t.instur_id "
        "LEFT JOIN classroom_master r ON r.classroom_id = t.classroom_id",
        "timetable_schedule t",
        ("Legacy ID", "Batch", "Day", "Time slot", "Subject", "Subject code", "Teacher",
         "Classroom", "Entered on"),
    ),
    Module(
        "activity-log", LOGS, "Staff activity log",
        "Who added, changed or deleted what in the old ERP.",
        "l.pkid",
        "l.pkid, l.created_on, u.Name, l.remarks, l.op_pkid, l.page",
        "logs l LEFT JOIN users u ON u.user_id = l.created_by", "logs l",
        ("Legacy ID", "Date", "Staff", "Action", "Legacy record ID", "Page"),
    ),
    Module(
        "student-change-log", LOGS, "Student change log",
        "Batch and program transfers and similar changes to students.",
        "l.pkid",
        "l.pkid, l.created_on, s.application_form_id, s.student_name, l.type_remark, "
        "l.remarks, l.old_id, l.new_id, u.Name",
        "student_logs l LEFT JOIN student_master s ON s.pk_id = l.studentid "
        "LEFT JOIN users u ON u.user_id = l.created_by", "student_logs l",
        ("Legacy ID", "Date", "Application no", "Student", "Type", "Remarks",
         "Old value ID", "New value ID", "Changed by"),
    ),
    Module(
        "login-log", LOGS, "Login log", "Logins to the old ERP and student portal.",
        "l.pkid", "l.pkid, l.created_on, l.user_id, l.logintype, l.ip_address",
        "user_logs l", "user_logs l",
        ("Legacy ID", "Date", "Legacy user ID", "Login type", "IP address"),
    ),
    Module(
        "email-log", LOGS, "Sent email log",
        "Emails sent by the old ERP: subject and recipients, without the text.",
        "l.pkid",
        "l.pkid, l.created_on, l.mailsubject, l.accepted_recipients, "
        "l.rejected_recipients, u.Name",
        "emai_via_sparkpost l LEFT JOIN users u ON u.user_id = l.created_by",
        "emai_via_sparkpost l",
        ("Legacy ID", "Date", "Subject", "Accepted recipients", "Rejected recipients",
         "Sent by"),
    ),
    Module(
        "whatsapp-log", LOGS, "WhatsApp log", "WhatsApp messages of the old ERP.",
        "w.pkid",
        "w.pkid, w.timestamp, w.sender_id, w.recipient_id, w.name, w.status, w.message",
        "whatsapp_messages w", "whatsapp_messages w",
        ("Legacy ID", "Date", "Sender", "Recipient", "Name", "Status", "Message"),
    ),
    Module(
        "role-permissions", SYSTEM, "Old roles and page access",
        "Which role could open which page in the old ERP.",
        "p.pkid",
        "p.pkid, r.role_name, m.menu_name, g.page_name, g.page_url, p.view_access, "
        "p.add_access, p.delete_access, p.download_access",
        "page_role_master p LEFT JOIN role_master r ON r.role_id = p.role_id "
        "LEFT JOIN page_master g ON g.page_id = p.page_id "
        "LEFT JOIN menu_master m ON m.menu_id = g.menu_id", "page_role_master p",
        ("Legacy ID", "Role", "Menu", "Page", "URL", "View", "Add", "Delete", "Download"),
    ),
    Module(
        "report-links", SYSTEM, "Old report links",
        "Links to outside reports that were listed in the old ERP.",
        "l.pkid", "l.pkid, l.report_name, l.report_link, l.report_link_status, l.created_on",
        "report_links l", "report_links l",
        ("Legacy ID", "Report", "Link", "Status", "Created on"),
    ),
)
BY_KEY = {m.key: m for m in MODULES}


def is_configured() -> bool:
    return ALIAS in settings.DATABASES


def cutover_date() -> date:
    """Leaves from this day on are imported, earlier pending ones archived.
    Until the cutover date is set, every day counts as a trial run."""
    return getattr(settings, "LEGACY_CUTOVER_DATE", None) or timezone.localdate()


def _params(module) -> list:
    return [cutover_date()] if module.uses_cutover else []


def count_rows(module) -> int:
    with connections[ALIAS].cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {module.table} WHERE {module.where}",
                    _params(module))
        return cur.fetchone()[0]


def iter_rows(module):
    last = -1
    while True:
        with connections[ALIAS].cursor() as cur:
            cur.execute(
                f"SELECT {module.select} FROM {module.source} "
                f"WHERE {module.where} AND {module.pk} > %s "
                f"ORDER BY {module.pk} LIMIT {CHUNK}",
                [*_params(module), last],
            )
            rows = cur.fetchall()
        yield from rows
        if len(rows) < CHUNK:
            return
        last = rows[-1][0]


_NUMBER = re.compile(r"[+-][\d\s().,-]+$")


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d-%m-%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d-%m-%Y")
    text = str(value).strip()
    # Old leads and remarks are free text typed by the public: stop Excel
    # from running a cell as a formula. Phone numbers (+91 …) stay as is.
    if text[:1] in ("=", "@") or (text[:1] in ("+", "-") and not _NUMBER.match(text)):
        return "'" + text
    return text


class _Echo:
    def write(self, value):
        return value


def stream_csv(module):
    w = csv.writer(_Echo())
    yield "﻿" + w.writerow(module.headers)
    for row in iter_rows(module):
        yield w.writerow([cell(v) for v in row])


#: Rows the import itself could not or should not bring over. Their lists
#: are files written by `manage.py legacy_left_out`.
LEFT_OUT, LEFT_KEY = "Not brought over by the import", "left-"


def left_out_lists() -> dict:
    """key -> {label, description, rows}. Empty until the command has run."""
    try:
        data = json.loads((Path(settings.LEGACY_LEFT_OUT_DIR) / "index.json").read_text())
        return {LEFT_KEY + i["key"]: i for i in data["lists"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


class LegacyArchiveListView(APIView):
    """GET: the archived modules with their row counts. A module whose
    table cannot be read gets `rows: null` instead of failing the page."""
    permission_classes = [HasPerm]
    required_perm = PERM

    def get(self, request):
        if not is_configured():
            return Response({"configured": False, "modules": []})
        out = [{"key": key, "group": LEFT_OUT, "label": i["label"],
                "description": i["description"], "rows": i["rows"]}
               for key, i in left_out_lists().items()]
        for m in MODULES:
            try:
                rows = count_rows(m)
            except Exception:  # noqa: BLE001 - legacy DB down / table missing
                rows = None
            out.append({"key": m.key, "group": m.group, "label": m.label,
                        "description": m.description, "rows": rows})
        return Response({"configured": True, "modules": out})


class LegacyArchiveDownloadView(APIView):
    """GET: one module as CSV, streamed."""
    permission_classes = [HasPerm]
    required_perm = PERM

    def get(self, request, key):
        module = BY_KEY.get(key)
        if key.startswith(LEFT_KEY) and is_configured():
            return self.left_out(key)
        if module is None or not is_configured():
            return Response({"detail": "Not found."}, status=http.HTTP_404_NOT_FOUND)
        try:
            count_rows(module)      # fail with an error, not a half-written file
        except Exception:  # noqa: BLE001
            return Response(
                {"detail": "The archive cannot be read right now."},
                status=http.HTTP_503_SERVICE_UNAVAILABLE,
            )
        resp = StreamingHttpResponse(
            stream_csv(module), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = content_disposition(
            ["Legacy", module.label], ".csv")
        return resp

    def left_out(self, key):
        # only names from the index: the request never becomes a path
        item = left_out_lists().get(key)
        try:
            if item is None:
                raise FileNotFoundError
            fh = open(Path(settings.LEGACY_LEFT_OUT_DIR) / f"{item['key']}.csv", "rb")
        except OSError:
            return Response({"detail": "Not found."}, status=http.HTTP_404_NOT_FOUND)
        resp = FileResponse(fh, content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = content_disposition(
            ["Not brought over", item["label"]], ".csv")
        return resp


class LegacyCoursewareFilesView(APIView):
    """GET: courseware files of the old ERP that the student portal cannot
    show (Word, PowerPoint, Excel, CAD …), each with a download link
    (client, 2026-12-15). These files ARE imported; the list reads the new
    ERP, so it works without the legacy database. Links expire, see
    MEDIA_LINK_TTL_SECONDS."""
    permission_classes = [HasPerm]
    required_perm = PERM

    def get(self, request):
        from apps.courseware.models import CoursewareAttachment
        from apps.legacy.models import LegacyMap
        from apps.portal.courseware_files import attachment_kind

        imported = LegacyMap.objects.filter(table="courseware_attachment").values("new_id")
        out = []
        for a in (CoursewareAttachment.objects.filter(pk__in=imported).exclude(file="")
                  .select_related("topic__subject", "topic__batch__campus")
                  .order_by("-created_at", "-pk")):
            if attachment_kind(a.file.name)[0] != "other":
                continue
            ending = PurePosixPath(a.file.name).suffix.lower()
            try:
                size = a.file.size
            except OSError:            # row without its file on disk
                size = None
            out.append({
                "id": a.pk, "name": a.name, "type": ending.lstrip(".").upper() or "Unknown",
                "topic": a.topic.name, "subject": a.topic.subject.name,
                "batch": a.topic.batch.name, "campus": a.topic.batch.campus.name,
                "uploaded_on": a.created_at, "size": size,
                "url": signed_media_url(
                    request, a.file, download_name=download_name([a.name], ending),
                ) if size is not None else None,
            })
        return Response(out)
