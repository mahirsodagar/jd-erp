"""Was everything brought over, and what was not? Accounts for every row of
the old database and writes readable lists of the rows left behind.

Rows are explained by a trial run of the import itself (`Context.rejects`,
`.left_out`, `.merged`), so the lists cannot drift away from its rules."""

import csv
import json
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.db import connections
from django.db.models import Count

from apps.academics.models import Attendance
from apps.common.file_validation import detect_mime
from apps.common.legacy_archive import MODULES, cell
from apps.legacy.models import LegacyMap

from .importer import base, files
from .importer.base import email, line, num, phone, rows, text

INDEX = "index.json"
SECRET = re.compile(r"pass|login_session|token|mailbody", re.I)

#: Old tables imported row by row -> their key. Key = what LegacyMap holds.
IMPORTED = {
    "academic_years": "acyear_shname", "campus_master": "campus_id",
    "program_master": "program_id", "course_master": "course_id", "emp_master": "pk_id",
    "users": "user_id", "batch_master": "batch_id", "subject_master": "subject_id",
    "fee_master": "fee_id", "student_master": "pk_id", "extradata": "pkid", "pg_extardata": "pkid",
    "student_remarks": "pkid", "student_enrollmentdata": "enrollment_id",
    "student_installment": "installment_id", "student_concession": "pk_id",
    "feecollection": "pkid", "feecollection_penalty": "pkid", "appln_feecollection": "pkid",
    "timetable_slots": "slot_id", "classroom_master": "classroom_id",
    "holiday_calender_master": "pkid", "timetable_pub": "pk_id", "attendance_master": "pkid",
    "marksentry": "pkid", "assignment_master": "assignment_id",
    "assignment_studentmarks": "pk_id", "courseware_master": "ctopic_id",
    "courseware_attachment": "pk_id", "courseware_mapping": "pk_id", "test_master": "test_id",
    "test_questions": "qns_id", "test_mapping": "pk_id", "student_test_response": "pk_id",
    "leads": "pkid", "lead_followup": "pkid", "lead_activity": "pkid",
    "instur_program_sem_sub": "pk_id", "leave_types": "leave_type_id",
    "emp_leaves_apply": "pkid", "student_leaves": "pk_id", "emp_relieving": "pkid",
    "task_master": "pkid", "faculty_daily_report": "pkid", "admin_daily_report": "pkid",
    "awards_portfolio": "pkid"}

#: Small lists the import read to build other records.
USED = {t: "its names are used in the imported records" for t in (
    "state_master", "city_master", "dept_master", "designation_master", "header_master",
    "lead_source", "lead_feedback_master")} | {
    "assignment_mapping": "gives the batch and due date of each assignment"}

#: The same thing exists here already, or it only served the old pages.
REPLACED = {t: "a fixed list that exists in the new ERP" for t in (
    "institute_master", "degree_master", "sem_master", "sem_mapping", "lead_status",
    "student_category", "faculty_daily_report_master", "attendance_type",
    "attendance_classtype", "timetable_day", "request_master")} | {
    t: "menus and page rights of the old pages" for t in (
        "menu_master", "page_master", "role_master")} | {
    "urls": "short links made by the old ERP",
    "ps_header": "names of payroll columns; the old payroll holds no data",
    "qrcode_logs": "technical log",
    "whatsapp_message_templates": "message templates are set up in the new ERP"}

#: Old tables without a place here. All their rows go into a list.
NO_PLACE = {
    "instur_batch": "the new ERP has no list of teachers per batch; the timetable shows it",
    "instur_campus": "campus access is set per user in the new ERP",
    "user_campus": "campus access is set per user in the new ERP",
    "student_sem_map": "extra semester of an enrolment; the new ERP has one semester each",
    "concession_docs": "a concession has no file in the new ERP",
    "copy_leads": "a copy of the leads; only people missing from `leads` are listed",
    "timetable_slotmapping": "time slots are not tied to a batch in the new ERP",
    "timeslot_mapping": "an early timetable, replaced in the old ERP",
    "ug_extardata": "an early form for education details, replaced in the old ERP",
    "dip_extardata": "an early form for education details, replaced in the old ERP",
}


class Names:
    """Old ids -> readable text. Loaded once per list that needs it; the
    joins are done here because the old columns mix numbers and text."""

    QUERIES = {
        "student": "SELECT pk_id, student_name FROM student_master",
        "form": "SELECT pk_id, application_form_id FROM student_master",
        "user": "SELECT user_id, Name FROM users",
        "employee": "SELECT pk_id, emp_fristname, emp_familyname, emp_id FROM emp_master",
        "subject": "SELECT subject_id, subject_name, subject_code FROM subject_master",
        "batch": "SELECT batch_id, batch_name FROM batch_master",
        "program": "SELECT program_id, program_name FROM program_master",
        "campus": "SELECT campus_id, campus_name FROM campus_master",
        "slot": "SELECT slot_id, slot_title FROM timetable_slots",
        "room": "SELECT classroom_id, classroom_name FROM classroom_master",
        "header": "SELECT header_id, header_name FROM header_master",
        "assignment": "SELECT assignment_id, assignment_name FROM assignment_master",
        "topic": "SELECT ctopic_id, ctopic_name FROM courseware_master",
        "test": "SELECT test_id, test_name FROM test_master",
        "question": "SELECT qns_id, qns_desc FROM test_questions",
        "leave_type": "SELECT leave_type_id, leave_type_name FROM leave_types",
        "feedback": "SELECT feedback_id, feedback_name FROM lead_feedback_master",
        "lead": "SELECT pkid, name, phone FROM leads",
        # one step further: class -> date, enrolment -> student ...
        "enrolled": "SELECT enrollment_id, student_id FROM student_enrollmentdata",
        "class": "SELECT pk_id, attendance_date, batch_id, sub_id, instur_id, slot_id "
                 "FROM timetable_pub",
        "concession": "SELECT pk_id, enroll_id, concession_amount FROM student_concession",
    }
    CODES = {
        "year": lambda v: f"20{num(v)}-{num(v) + 1}" if num(v) else "",
        "mode": {0: "Cash", 1: "Cheque", 2: "Online", 3: "Debit card", 4: "Credit card"},
        "receipt": {1: "Active", 2: "Cancelled"},
        "decision": {1: "Pending", 2: "Approved", 3: "Rejected"},
        "enrolment": {1: "Active", 2: "Promoted", 5: "Alumni"},
        "left": {0: "Active", 1: "Inactive", 3: "Dropout"},
        "mark": {"P": "Present", "A": "Absent", "L": "Late", "H": "Holiday"},
        "due": {0: "Down payment", 1: "1st installment", 2: "2nd installment",
                3: "3rd installment", 4: "4th installment", 5: "5th installment"},
        "work": {0: "Resubmit", 1: "Submitted", 2: "Graded"},
        "kind": {1: "Academic", 2: "Non-academic", 3: "Seminar"},
        "yes": {0: "No", 1: "Yes"},
    }

    def __init__(self):
        self.cache = {}

    def load(self, kind):
        if kind not in self.cache:
            self.cache[kind] = {}
            for r in rows(self.QUERIES[kind]):
                key, *rest = r.values()
                self.cache[kind][num(key)] = rest
        return self.cache[kind]

    def get(self, kind, value):
        if kind in self.CODES:
            code = self.CODES[kind]
            if callable(code):
                return code(value)
            found = code.get(text(value).upper() if kind == "mark" else num(value))
            return found if found and text(value) else text(value)
        if kind.startswith("enrolled."):
            hit = self.load("enrolled").get(num(value))
            return self.get(kind.split(".")[1], hit[0]) if hit else \
                f"(enrolment {value} was deleted)" if kind.endswith("student") else ""
        if kind.startswith("concession."):
            hit = self.load("concession").get(num(value))
            return self.get("enrolled.student", hit[0]) if hit else ""
        if kind.startswith("class."):
            hit = self.load("class").get(num(value))
            place = ("date", "batch", "subject", "user", "slot").index(kind[6:])
            if not hit:
                return f"(class {value} was deleted)" if place == 0 else ""
            return hit[0] if place == 0 else self.get(kind[6:], hit[place])
        if not num(value):
            return ""
        hit = self.load(kind).get(num(value))
        if hit is None:
            return "" if kind == "form" else f"(deleted, old no. {value})"
        first, *rest = [line(v) for v in hit]
        if kind == "employee":
            return f"{first} {rest[0]}".strip() + f" ({rest[1]})"
        return first + (f" ({rest[0]})" if rest and rest[0] else "")


STUDENT = ("Student=student:student_id", "Application no=form:student_id")
BY = ("Entered by=user:created_by", "Entered on=created_on")
MONEY = ("Receipt no=receipt_no", "Receipt date=receipt_date", "Amount=receipt_amount")
RECEIPT = ("Basic fee=basic_fee", "SGST=SGST", "CGST=CGST", "IGST=IGST", "Mode=mode:Payment_mode",
           "Reference=instrument_ref_no", "Bank=Bank_name", "Receipt status=receipt:receipt_status",
           "Old PDF=pdf", "Entered by=user:entry_user_id", "Entered on=entry_date")

#: table -> (name of the list, "Heading=column" or "Heading=kind:column").
#: A table that is not listed here is written with its own column names.
LISTS = {
    "student_master": ("Students", (
        "Student=student_name", "Application no=application_form_id", "Year=year:acad_year",
        "Campus=campus:campus_id", "Program=program:program_id", "Mobile=s_mobile", "E-mail=s_mail",
        "Father=father_name", "Father mobile=f_mobile", "Status=left:active_status", *BY)),
    "extradata": ("Student documents", (
        *STUDENT, "Document=header:header_id", "Reg. no / year=regno_yearpassing",
        "School or college=school_college", "Board=university_board",
        "Certificate no=certificate_no", "Result=percent_obtained", "Old file=path")),
    "student_remarks": ("Student remarks", (*STUDENT, "Remark=remarks", *BY)),
    "student_enrollmentdata": ("Enrolments", (
        *STUDENT, "Year=year:acad_year", "Campus=campus:campus_id", "Program=program:program_id",
        "Batch=batch:batch_id", "Semester=sem_id", "Status=enrolment:enrollment_status",
        "Entered by=user:entry_userid", "Entered on=entry_date")),
    "student_installment": ("Installments", (
        "Student=enrolled.student:enrollment_id", "Old enrolment no=enrollment_id",
        "Installment=due:installment_type", "Due date=installment_date",
        "Amount=installment_amount", *BY)),
    "student_concession": ("Concessions", (
        "Student=enrolled.student:enroll_id", "Old enrolment no=enroll_id",
        "Amount=concession_amount", "Reason given=concession_remarks",
        "Entered by=user:entry_user", "Entered on=entry_date")),
    "feecollection": ("Fee receipts", (
        *MONEY, "Student=enrolled.student:enroll_id", "Old enrolment no=enroll_id",
        "Campus=campus:campus_id", *RECEIPT[:-1], "Entered on=entry_date", "Remarks=remarks")),
    "feecollection_penalty": ("Penalty receipts", (
        *MONEY, "Student=enrolled.student:enroll_id", "Campus=campus:campus_id", *RECEIPT)),
    "appln_feecollection": ("Application fee receipts", (*MONEY, *STUDENT, *RECEIPT)),
    "subject_master": ("Subjects", (
        "Subject=subject_name", "Code=subject_code", "Program=program:program_id",
        "Semester=sem_id", *BY)),
    "batch_master": ("Batches", (
        "Batch=batch_name", "Program=program:program_id", "Campus=campus:campus_id",
        "Year=year:acad_year", *BY)),
    "fee_master": ("Fee plans", (
        "Fee plan=fee_template_name", "Year=year:acad_year", "Campus=campus:campus_id",
        "Program=program:program_id", "Course fee=course_fee", *BY)),
    "program_master": ("Programs never used", (
        "Program=program_name", "Code=program_code", "Duration=duration")),
    "course_master": ("Program years never used", (
        "Program year=course_name", "Program=program:program_id", "Semesters=sem_id")),
    "timetable_pub": ("Timetable classes", (
        "Date=attendance_date", "Time slot=slot:slot_id", "Batch=batch:batch_id",
        "Subject=subject:sub_id", "Teacher=user:instur_id", "Classroom=room:classroom_id",
        "Attendance taken=yes:att_status", "Remarks=remarks", "Entered by=user:entry_uid",
        "Entered on=entry_date")),
    "attendance_master": ("Attendance", (
        "Date=class.date:tt_pub_slotid", "Time slot=class.slot:tt_pub_slotid", *STUDENT,
        "Mark=mark:attendance", "Batch=class.batch:tt_pub_slotid",
        "Subject=class.subject:tt_pub_slotid", "Teacher=class.user:tt_pub_slotid",
        "Marked by=user:created_by", "Marked on=created_on")),
    "marksentry": ("Marks", (
        "Student=student:studentid", "Application no=form:studentid", "Batch=batch:batchid",
        "Semester=semid", "Subject=subject:subjectid", "IA=iamarks", "IA max=iamax", "EA=eamarks",
        "EA max=eamax", "Published=yes:publish", *BY)),
    "assignment_master": ("Assignments", (
        "Assignment=assignment_name", "Type=assmentype", "Subject=subject:subject_id",
        "Batch=batch:batch_id", "Year=year:acad_year", "Max marks=max_marks",
        "Old file=attachment", *BY)),
    "assignment_studentmarks": ("Assignment submissions", (
        *STUDENT, "Assignment=assignment:assignment_id", "Status=work:status", "Marks=marks",
        "Remarks=remarks", "Old file=attachment", "Date=created_on")),
    "courseware_master": ("Courseware topics", (
        "Topic=ctopic_name", "Subject=subject:subject_id", "Batch=batch:batch_id",
        "Year=year:acad_year", *BY)),
    "courseware_attachment": ("Courseware files", (
        "Topic=topic:ctopic_id", "File=attachment_name", "Old file=attachment", *BY)),
    "courseware_mapping": ("Courseware given to students", (
        "Topic=topic:ctopic_id", *STUDENT, "Given by=user:created_by", "Given on=created_on")),
    "test_master": ("Online tests", (
        "Test=test_name", "Subject=subject:subject_id", "Program=program:program_id", *BY)),
    "test_questions": ("Online test questions", (
        "Test=test:test_id", "Question=qns_desc", "Option 1=option1", "Option 2=option2",
        "Option 3=option3", "Option 4=option4", "Answer=answer_key", "Marks=pos_mark")),
    "test_mapping": ("Online test attempts", ("Test=test:test_id", *STUDENT, *BY)),
    "student_test_response": ("Online test answers", (
        *STUDENT, "Question=question:qns_id", "Answer=response", "Marks=marks", "Date=created_on")),
    "lead_followup": ("Lead follow-ups", (
        "Lead=lead:lead_id", "Follow-up date=followup_date", "Remarks=followup_remarks",
        "Feedback=feedback:lead_feedback", "Next date=next_followup_date", *BY)),
    "lead_activity": ("Lead activity", ("Lead=lead:lead_id", "Activity=activity_remarks", *BY)),
    "instur_program_sem_sub": ("Teachers and their subjects", (
        "Teacher=user:instur_id", "Subject=subject:sub_id", "Program=program:program_id",
        "Semester=sem_id", "Entered by=user:entry_uid", "Entered on=entry_date")),
    "emp_leaves_apply": ("Staff leaves", (
        "Employee=employee:emp_id", "Leave type=leave_type:leave_type", "From=leave_fdate",
        "To=leave_tdate", "Days=leave_count", "Status=decision:leave_status",
        "Reason given=emp_leave_remarks", "Manager=manager_mail", "Applied on=applied_on")),
    "student_leaves": ("Student leaves", (
        *STUDENT, "From=leave_date", "To=leave_edate", "Status=decision:status",
        "Reason given=student_remarks", "Batch mentor=batch_mentor", "Applied on=created_on")),
    "emp_relieving": ("Relieving applications", (
        "Employee=employee:emp_pkid", "Last working date=last_working_date", "Remarks=remarks",
        "Applied on=created_on")),
    "task_master": ("Tasks", (
        "Task=task_name", "Details=task_remarks", "Assigned to=user:task_assign",
        "End date=task_enddate", *BY)),
    "faculty_daily_report": ("Faculty daily reports", (
        "Teacher=user:faculty_id", "Date=rep_date", "Kind=kind:fdid", "Report=rep_description",
        "Hours=rep_hour", "Entered on=created_on")),
    "admin_daily_report": ("Admin daily reports", (
        "Staff=user:user_id", "Date=rep_date", "First half=slot1", "Second half=slot2",
        "Entered on=created_on")),
    "awards_portfolio": ("Closing reports (awards)", (
        "Student=student:studentid", "Application no=form:studentid", "Batch=batch:batchid",
        "Awards=awards", "Portfolio=portfolio", "Remarks=remarks", *BY)),
    "instur_batch": ("Teachers per batch", (
        "Teacher=user:instur_id", "Batch=batch:batch_id", "Subject=subject:sub_id",
        "Entered by=user:entry_uid", "Entered on=entry_date")),
    "instur_campus": ("Teachers per campus", ("Teacher=user:instur_id", "Campus=campus:campus_id",
                                              "Entered on=entry_date")),
    "user_campus": ("Campus access of users", ("User=user:user_id", "Campus=campus:campus_id",
                                               *BY)),
    "student_sem_map": ("Extra semesters of enrolments", (
        "Student=enrolled.student:enrollment_id", "Application no=enrolled.form:enrollment_id",
        "Semester=sem_id", *BY)),
    "concession_docs": ("Concession documents", (
        "Student=concession.student:concession_id", "Old file=doc_path", *BY)),
    "copy_leads": ("Copied leads", ("Name=name", "E-mail=email", "Phone=phone", "City=city",
                                    "State=state")),
}


def stray_leads():
    """Rows of copy_leads whose phone and e-mail are not among the leads."""
    old = rows("SELECT email, phone, alt_phone FROM leads")
    known = {phone(r[k])[-10:] for r in old for k in ("phone", "alt_phone")} \
        | {email(r["email"]) for r in old}
    known.discard("")
    return [r for r in rows("SELECT * FROM copy_leads")
            if not {phone(r["phone"])[-10:], email(r["email"])} & known]


# --- every old row ------------------------------------------------------
def old_tables():
    """Tables of the old database, without its views."""
    db = connections[base.ALIAS]
    with db.cursor() as cur:
        return sorted(t.name for t in db.introspection.get_table_list(cur) if t.type == "t")


def count(table):
    return rows(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


class Check:
    """Where each old row went, after a trial run in `ctx`. `before`:
    table -> ids that were imported before that trial."""

    def __init__(self, ctx, before):
        self.ctx, self.lines, self.missing, self.bad = ctx, [], {}, Counter()
        why, merged = {}, ctx.merged
        for table, key, reason in ctx.left_out:
            why[table, key] = sentence(reason)
        for _, table, key, reason, _ in ctx.rejects:
            why[table, key] = sentence(reason)
        for table, pk in IMPORTED.items():
            if table == "attendance_master":
                self._attendance(why)
                continue
            mine, late = before.get(table, set()), ctx.map(table)
            done = part = 0
            lost = {}
            total = 0
            for r in rows(f"SELECT {pk} AS k FROM {table}"):
                k, total = num(r["k"]), total + 1
                home = merged.get(table, {}).get(k, k)
                if k in mine:
                    done += 1
                elif home != k and home in mine:
                    part += 1
                elif (reason := why.get((table, k)) or why.get((table, home))):
                    lost[k] = reason
                elif k in late or home in late:
                    lost[k] = "New or changed in the old ERP: the next import brings it"
                    self.bad["rows waiting for the next import"] += 1
                else:
                    lost[k] = "No reason known"
                    self.bad["rows without an explanation"] += 1
            self._add(table, total, done, part, lost)

    def _attendance(self, why):
        table = "attendance_master"
        lost = {k: reason for (t, k), reason in why.items() if t == table}
        ours = set(self.ctx.map("timetable_pub").values())
        here = sum(r["n"] for r in Attendance.objects.order_by().values("schedule_slot_id")
                   .annotate(n=Count("id")) if r["schedule_slot_id"] in ours)
        total, new = count(table), self.ctx.stats["attendance: created"]     # by this trial
        if new:
            self.bad["attendance rows waiting for the next import"] += new
        if extra := here - (total - len(lost)):
            self.bad["attendance rows more or fewer here than in the old ERP"] += abs(extra)
        here -= new
        self._add(table, total, here, 0, lost)

    def _add(self, table, total, done, part, lost):
        self.lines.append((table, total, done, part, Counter(lost.values())))
        if lost:
            self.missing[table] = lost

    def other_tables(self):
        """(table, rows, what happened to it) of the tables not imported
        row by row."""
        archive = {}
        for m in MODULES:
            archive.setdefault(m.table.split()[0], m.label)
        out = []
        for table in old_tables():
            if table in IMPORTED:
                continue
            n = count(table)
            if not n:
                note = "empty in the old ERP"
            elif table in archive:
                note = f"Legacy Archive: {archive[table]}"
            elif table in USED:
                note = f"used: {USED[table]}"
            elif table in REPLACED:
                note = f"not needed: {REPLACED[table]}"
            elif table in NO_PLACE:
                note = f"listed: {NO_PLACE[table]}"
            else:
                note = "NOT COVERED: nobody decided about this table"
                self.bad["old tables nobody decided about"] += 1
            out.append((table, n, note))
        return out


def sentence(reason):
    return reason[:1].upper() + reason[1:]


# --- files --------------------------------------------------------------
def check_files(root):
    """[(table, legacy id, file name, reason)] of files that are not here,
    and how many are."""
    ctx, lost, good = base.Context(files_root=root), [], 0
    for folder, table, model, field, jobs, allowed, optional in files.plan(ctx):
        place = Path(root) / folder
        have = {p.name.casefold(): p for p in place.iterdir()
                if p.is_file() and not p.is_symlink()} if place.is_dir() else {}
        manager = getattr(model, "all_objects", model._default_manager)
        here = {o.pk: getattr(o, field) for o in manager.only("pk", field)}
        marks = ctx.marks(table, "file")
        for old, pk, wanted in jobs:
            name = re.split(r"[\\/]", wanted)[-1]
            source, ours = have.get(name.casefold()), here.get(pk)
            reason = ""
            if ours:
                try:
                    size = ours.size
                except OSError:
                    reason = "PROBLEM: imported, but the file is missing on the new server"
                else:
                    info = source and source.stat()
                    if info and info.st_size != size:
                        # seen by the import, which keeps a file that was here first
                        reason = ("The new ERP has its own file, which was kept"
                                  if marks.get(old) == f"{info.st_size}-{int(info.st_mtime)}" else
                                  "PROBLEM: the file here has another size than the old one")
            elif source is None:
                if optional:
                    continue                        # nobody has to have a photo
                reason = ("No file was chosen when the old page was saved" if name.endswith(".")
                          else "The old server does not have this file")
            elif not source.stat().st_size:
                reason = "The old file is empty (0 bytes)"
            else:
                with open(source, "rb") as fh:
                    kind = detect_mime(fh)
                ok = kind in allowed if allowed is not None else \
                    kind not in files.REFUSED and source.suffix.lower() not in files.REFUSED_ENDINGS
                reason = "PROBLEM: not copied yet" if ok else f"File type not allowed ({kind})"
            if reason:
                lost.append((table, old, name, reason))
            else:
                good += 1
    return lost, good


# --- the lists ----------------------------------------------------------
class Writer:
    """CSV files plus index.json, which Admin > Legacy Archive reads."""

    def __init__(self, folder):
        self.folder, self.index, self.names = Path(folder), [], Names()
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o750)

    def write(self, key, label, description, headers, body):
        path, n = self.folder / f"{key}.csv", 0
        part = path.with_suffix(".part")
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "w", newline="",
                  encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(headers)
            for n, r in enumerate(body, 1):
                w.writerow([cell(v) for v in r])
        os.replace(part, path)
        self.index.append({"key": key, "label": label, "description": description, "rows": n})

    def finish(self):
        part = self.folder / (INDEX + ".part")
        part.write_text(json.dumps({"made": datetime.now().isoformat(timespec="minutes"),
                                    "lists": self.index}))
        os.replace(part, self.folder / INDEX)
        keep = {f"{i['key']}.csv" for i in self.index}
        for p in self.folder.glob("*.csv"):
            if p.name not in keep:
                p.unlink()

    def table(self, table, lost=None):
        """`lost`: legacy id -> reason. Without it, the whole table."""
        label, spec = LISTS.get(table, (f"Old table {table}", None))
        pk = IMPORTED.get(table)
        if lost is None:
            whole = stray_leads() if table == "copy_leads" else rows(f"SELECT * FROM {table}")
            found = [("Not among the leads of the old ERP" if table == "copy_leads"
                      else sentence(NO_PLACE[table]), r) for r in whole]
        else:
            found, ids = [], sorted(lost, key=lambda k: (lost[k], k))
            for n in range(0, len(ids), 500):
                part = ids[n:n + 500]
                # the key is text in academic_years
                got = {num(r[pk]): r for r in rows(
                    f"SELECT * FROM {table} WHERE {pk} IN ({','.join(['%s'] * len(part))})", part)}
                found += [(lost[k], got[k]) for k in part if k in got]
        if not found:
            return
        if spec is None:
            spec = [f"{c}={c}" for c in found[0][1] if not SECRET.search(c)]
        split = [(h, *(["", *v.split(":")][-2:])) for h, v in (s.split("=") for s in spec)]
        reasons = Counter(why for why, _ in found)
        self.write(
            table.replace("_", "-").lower(), label,
            "; ".join(f"{why}: {n:,}" for why, n in reasons.most_common(4))
            + (" …" if len(reasons) > 4 else ""),
            ["Why it was not brought over", *(h for h, _, _ in split), "Old record no"],
            ([why, *(self.names.get(kind, r[col]) if kind else text(r[col])
                     if isinstance(r[col], str) else r[col] for _, kind, col in split),
              r[pk] if pk else next(iter(r.values())) if table != "copy_leads" else ""]
             for why, r in found))

    def files(self, lost):
        place = {"student_master": "Student photo", "emp_master": "Staff photo",
                 "extradata": "Student document", "assignment_master": "Assignment",
                 "assignment_studentmarks": "Assignment submission",
                 "courseware_attachment": "Courseware"}
        owner = {"student_master": ("student", {}), "emp_master": ("employee", {})}
        for table, column, kind in (
                ("extradata", "student_id", "student"),
                ("assignment_studentmarks", "student_id", "student"),
                ("assignment_master", "assignment_id", "assignment"),
                ("courseware_attachment", "ctopic_id", "topic")):
            owner[table] = kind, {num(r["k"]): r["v"] for r in rows(
                f"SELECT {IMPORTED[table]} AS k, {column} AS v FROM {table}")}

        def whose(table, old):
            kind, of = owner[table]
            return self.names.get(kind, of.get(old, old))
        if lost:
            self.write("files", "Files", "The record itself is in the new ERP, its file is not.",
                       ["Why it was not brought over", "Kind", "Belongs to", "Old file",
                        "Old record no"],
                       ([why, place[t], whose(t, old), name, old]
                        for t, old, name, why in sorted(lost, key=lambda x: (x[3], x[0], x[1]))))


def write_all(check, others, lost_files):
    w = Writer(settings.LEGACY_LEFT_OUT_DIR)
    overview = []
    for table, total, done, part, reasons in check.lines:
        name = LISTS.get(table, (table,))[0]
        overview.append((name, table, total, done, part, sum(reasons.values()), "; ".join(
            f"{why}: {n}" for why, n in reasons.most_common())))
    overview += [(LISTS.get(t, (t,))[0], t, n, 0, 0, n, note) for t, n, note in others]
    w.write("overview", "Overview of the whole old database",
            "Every old table: how many rows were brought over, how many not, and why.",
            ["Module", "Old table", "Old rows", "Brought over", "Joined with another row",
             "Not brought over", "Why"], overview)
    for table, lost in check.missing.items():
        w.table(table, lost)
    for table, n, _ in others:
        if n and table in NO_PLACE:
            w.table(table)
    w.files(lost_files)
    w.finish()
    return w.index


def before_trial():
    out = {}
    for table, k in LegacyMap.objects.order_by().values_list("table", "legacy_id").iterator(50_000):
        out.setdefault(table, set()).add(k)
    return out
