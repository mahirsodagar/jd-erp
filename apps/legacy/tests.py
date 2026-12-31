"""Import of the old PHP ERP: a small copy of the old tables is built in
the test database and imported. `rows()` is pointed at that database."""

import csv
import os
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core import mail
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings

from apps.academics.models import (
    AlumniRecord, Assignment, AssignmentSubmission, Attendance, ClosingAward, MarksEntry, ScheduleSlot,
    TestAttempt, TestQuestion,
)
from apps.accounts.models import User
from apps.admissions.models import Enrollment, Student, StudentDocument
from apps.audit_reports.models import AdminDailyReport, FacultyDailyReport
from apps.courseware.models import CoursewareAttachment, CoursewareMapping, CoursewareTopic
from apps.employees.models import Department, Designation, Employee, Holiday
from apps.fees.models import Concession, FeeReceipt, Installment
from apps.fees.services.balance import enrollment_balance
from apps.fees.services.receipt_no import generate_receipt_no
from apps.leads.models import Lead, LeadFollowup, LeadStatusHistory, LeadUtm
from apps.leaves.models import LeaveApplication, LeaveType
from apps.master.models import (
    AcademicYear, Batch, Campus, City, CurriculumMapping, FeeTemplate, Institute, LeadSource,
    Program, State, Subject, TimeSlot,
)
from apps.relieving.models import RelievingApplication
from apps.student_leaves.models import StudentLeaveApplication
from apps.tasks.models import Task

from . import left_out
from .importer import base, leads, records
from .models import LegacyMap
from .tests_schema import TABLES



def put(table, **values):
    with connection.cursor() as c:
        c.execute(f"INSERT INTO {table} ({', '.join(values)}) "
                  f"VALUES ({', '.join(['%s'] * len(values))})", list(values.values()))


class ImportCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        with connection.cursor() as c:
            for name, cols in TABLES.items():
                c.execute(f"CREATE TABLE {name} (" + ", ".join(
                    f"{x[:-2]} integer" if x.endswith(":i") else f"{x} text"
                    for x in cols.split()) + ")")
        cls.masters()
        cls.legacy()

    @classmethod
    def masters(cls):
        state = State.objects.create(name="Karnataka", code="KA")
        city = City.objects.create(name="Bengaluru", state=state)
        cls.inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        Institute.objects.create(name="JDSD", code="JDSD")
        for code in ("BLR", "GOA", "HYD", "KOC(ADM)", "KOC", "VJY", "MUB", "TIR"):
            setattr(cls, f"campus_{code[:3].lower()}{'_old' if '(' in code else ''}",
                    Campus.objects.create(code=code, name=code))
        cls.program = Program.objects.create(
            name="B.sc in Fashion and Apparel Design", code="B_SC_IN_FASHION_AND_APPA_280",
            institute=cls.inst, degree_type="B.Sc")
        cls.staff_login = User.objects.create_user(
            username="asha", email="asha@x.in", password="pw", full_name="Asha Rao")
        cls.asha = Employee.objects.create(
            emp_code="JD007", first_name="Asha", family_name="Rao", dob=date(1990, 1, 1),
            nationality="INDIAN", gender="F", employment_type=1,
            date_of_appointment=date(2020, 1, 1), date_of_joining=date(2020, 1, 1),
            designation=Designation.objects.create(name="Faculty"),
            department=Department.objects.create(name="Design"),
            campus=cls.campus_koc, institute=cls.inst, current_address="x",
            permanent_address="x", current_state=state, current_city=city,
            permanent_state=state, permanent_city=city, mobile_primary="+919900000001",
            email_primary="asha@x.in", user_account=cls.staff_login)

    @classmethod
    def legacy(cls):
        for yy in (24, 25, 26):
            put("academic_years", pkid=yy - 18, acyear_shname=str(yy))
        put("state_master", state_id=1, state_name="Karnataka")
        put("city_master", city_id=3, city_name="BENGALURU", state_id=1)
        put("city_master", city_id=4, city_name="Hosakote", state_id=1)
        # 65 = matched to an existing program, 20 = created, 60 = deleted long ago
        put("program_master", program_id=65, program_name="BSc. in Fashion and Apparel Design",
            duration="3 Years", program_code="BSC", inst_id="1", campus_id="1")
        put("program_master", program_id=20, duration="3 Years", program_code="BSC", inst_id="2",
            program_name="Advance diploma in Fashion Design & Garment Management", campus_id="3,4")
        put("course_master", course_id=1, course_name="1st Year", program_id=65, sem_id="1,2")
        for b, p, c, y in ((1, 65, 1, 25), (2, 20, 4, 24), (3, 60, 1, 24), (4, 65, 1, 24)):
            put("batch_master", batch_id=b, batch_name="Batch A", program_id=p, campus_id=c,
                acad_year=y, batch_mentor=10, created_on="2024-06-01 00:00:00")
        for s in (1, 2):
            put("subject_master", subject_id=s, subject_name=f"Draping {s}", subject_code="FD1",
                program_id=65, sem_id=1, iselective=1)
        put("fee_master", fee_id=5, fee_template_name="Plan", acad_year=25, program_id=65,
            course_id=1, campus_id=1, application_fee=1500, course_fee=200000, Total_fee=201500)
        put("dept_master", dept_id=1, dept_name="DESIGN")
        put("designation_master", designation_id=1, Designation_name="Faculty")
        put("emp_master", pk_id=100, emp_id="JD007", emp_fristname="Asha", emp_familyname="Rao",
            emp_email1="ASHA@x.in", status=0)
        # same code as Asha, other person
        put("emp_master", pk_id=101, emp_id="JD007", emp_fristname="Vikram", emp_email1="",
            emp_mobile1="9900000002", emp_dob="0000-00-00", campus=1, status=1)
        put("users", user_id=10, emp_pkid=100, user_name="asha", Name="Asha Rao", role_id="5",
            email="asha@x.in")
        put("users", user_id=11, emp_pkid=101, user_name="vikram", Name="Vikram", role_id="5",
            password="oldpw", email="asha@x.in2")
        put("header_master", header_id=8, header_name="Transfer Certificate")

        def student(pk, name, **kw):
            put("student_master", **{**dict(
                pk_id=pk, student_name=name, program_id=65, campus_id=1, acad_year="25",
                gender="F", dob="2005-05-05", category=1, s_mobile="9811111111",
                application_form_id=f"APP{pk}", active_status=0, institue_id=1,
                address1_stateid="1", address1_cityid="4", s_password=f"pw{pk}",
                p_password=f"par{pk}", created_on="2025-06-01 09:00:00",
                inst_mail=f"s{pk}@jdift.in"), **kw})

        student(1, "Nina", f_mail="dad@x.in", blood_group="O positive ")
        student(2, "Omar", active_status=3, gender="", dob="0000-00-00", application_form_id="APP1")
        student(3, "Pia", inst_mail="s1@jdift.in", program_id=20, campus_id=4)   # shares the mail
        student(4, "Quinn", program_id=0, campus_id=0)                            # never enrolled
        student(5, "Ravi", program_id=0, campus_id=0)          # program comes from the enrolment
        student(6, "Sara", active_status=1, f_mail="dad@x.in")
        student(7, "Tara", f_mail="dad@x.in", application_form_id="", created_on="")

        student(8, "Uma", acad_year="", created_on="2025-05-31 09:00:00")        # 24-25

        def enrol(pk, s, status, *, program=65, batch=1, campus=1, year=25, sem=1, **kw):
            put("student_enrollmentdata", enrollment_id=pk, student_id=s, acad_year=year,
                program_id=program, course_id=1, sem_id=sem, campus_id=campus, batch_id=batch,
                addfee=0, entry_userid=10, enrollment_status=status,
                **{"entry_date": "2025-07-01 10:00:00", **kw})

        enrol(1, 1, 2, batch=4, year=24, entry_date="2025-07-02 10:00:00")
        enrol(2, 1, 1, sem=3, fee_id=5, elective_subjects="2")       # older date than no. 1
        enrol(3, 2, 1)
        enrol(4, 3, 5, program=20, batch=2, campus=4, year=24)
        enrol(5, 5, 5, program=60, batch=3, year=24)
        enrol(6, 6, 2)
        enrol(7, 7, 1, program=0)                                    # known from the batch
        enrol(8, 99, 1)                                              # no such student
        enrol(9, 7, 0)                                               # unknown status
        put("logs", pkid=1, type=3, remarks="Moved abroad", op_pkid="2", created_by=10,
            created_on="2025-09-01 12:00:00")
        put("logs", pkid=2, type=3, remarks="timetable slot Deleted", op_pkid="2",
            created_on="2025-10-01 12:00:00")
        put("extradata", pkid=1, student_id=1, header_id=1, percent_obtained="88.5%", path="1_1.pdf")
        put("extradata", pkid=2, student_id=1, header_id=8, percent_obtained="8 CGPA", path="x.php")
        put("extradata", pkid=3, student_id=99, header_id=1)
        # due dates out of order, type 1 twice; they sum to less than the plan
        for i, e, kind, due, amount in ((1, 2, "1", "2025-12-01 00:00:00", "70000"),
                                        (2, 2, "0", "2025-07-01", "50000"),
                                        (3, 2, "1", "2026-03-01", "60000"),
                                        (4, 77, "1", "2026-03-01", "9")):
            put("student_installment", installment_id=i, enrollment_id=e, installment_type=kind,
                installment_date=due, installment_amount=amount, created_by=10)
        put("student_concession", pk_id=1, enroll_id=2, concession_amount=20000, c_status=0,
            entry_user=10, entry_date="2025-07-01 10:00:00")

        def receipt(table="feecollection", **kw):
            kw = {"basic_fee": 42374, "CGST": 3813, "SGST": 3813, "IGST": 0,
                  "receipt_amount": 50000, "receipt_status": 1, "Payment_mode": 4,
                  "entry_user_id": 11, "entry_date": "2025-07-01 11:00:00",
                  "receipt_date": "2025-07-01 00:00:00", **kw}
            put(table, **kw)

        receipt(pkid=1, enroll_id="2", installment_id=2, receipt_no="JDHYD0296-2026")
        receipt(pkid=2, enroll_id="2", installment_id=1, receipt_no="JDBNG0010-2025",
                receipt_status=2, remarks="Wrong amount", Payment_mode=1)
        receipt(pkid=3, enroll_id="1", installment_id=1, receipt_no="JDBNG0011-2025")
        receipt(pkid=4, enroll_id="404", receipt_no="JDBNG0012-2025")
        for pk, s in ((1, 1), (2, 4)):
            receipt("appln_feecollection", pkid=pk, student_id=s, receipt_no=f"JD000{pk}-2025",
                    receipt_amount=1500, basic_fee=1500, CGST=0, SGST=0)

        for i, title, a, b in ((1, "9:30 AM-11:30 AM", "09:30:00", "11:30:00"),
                               (2, "9:30 AM-11:30 AM", "09:30:00", "11:30:00"),
                               (3, "2:15 PM-4:15 PM", "15:00:00", "16:00:00")):
            put("timetable_slots", slot_id=i, acad_year=25, slot_title=title, fromTime=a, toTime=b,
                is_active=1)
        put("classroom_master", classroom_id=1, classroom_name="Draping Lab", campus_id=1)
        for i in (1, 2):
            put("holiday_calender_master", pkid=i, holiday_date="2025-08-15", campus_id=1,
                holiday_name="Independence Day")

        def held(pk, **kw):
            put("timetable_pub", **{**dict(
                pk_id=pk, batch_id=1, slot_id=1, sub_id=1, instur_id=10, classroom_id=1,
                attendance_date="2025-07-10", att_status=1, freeze_status=0, entry_uid=10,
                entry_date="2025-07-01 09:00:00"), **kw})

        held(1)
        held(2, batch_id=4, slot_id=2)                        # same teacher, same time
        held(3, slot_id=3, remarks="Rain")                    # holiday
        held(4, sub_id=77)                                    # subject was deleted
        held(6, instur_id=12, attendance_date="2025-07-12")   # login left, staff record deleted
        held(7, instur_id=404)                                # nobody
        put("users", user_id=12, emp_pkid=555, user_name="wendy", Name="Wendy", role_id="5",
            email="wendy@x.in")
        held(5, attendance_date="2025-07-11", att_status=0, freeze_status=1)
        for i, s, t, a in ((1, 1, 1, "P"), (2, 7, 1, "A"), (3, 1, 2, "L"), (4, 1, 3, "H"),
                           (5, 1, 4, "P"), (6, 99, 1, "P"), (7, 7, 1, "P"), (8, 1, 88, "P")):
            put("attendance_master", pkid=i, student_id=str(s), tt_pub_slotid=str(t), attendance=a,
                created_on="2025-07-10 11:00:00", created_by="10")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for p in (patch.object(base, "ALIAS", "default"),
                  patch("apps.legacy.importer.files.SPARE", 0)):
            p.start()
            self.addCleanup(p.stop)

    def run_import(self, step="all", command="legacy_import", **kw):
        out = StringIO()
        args = [step] if command == "legacy_import" else []
        if args:
            kw.setdefault("files", str(self.tmp / "none"))
        call_command(command, *args, report_dir=str(self.tmp / "r"), stdout=out, **kw)
        return out.getvalue()

    def report(self):
        return sorted((self.tmp / "r").glob("import_*.csv"))[-1].read_text("utf-8-sig")


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ImportTests(ImportCase):
    def new(self, model, table, old):
        return getattr(model, "all_objects", model.objects).get(
            pk=LegacyMap.objects.get(table=table, legacy_id=old).new_id)

    def student(self, old):
        return self.new(Student, "student_master", old)

    def enrolment(self, old):
        return self.new(Enrollment, "student_enrollmentdata", old)

    def test_trial_run_saves_nothing(self):
        out = self.run_import(dry_run=True)
        self.assertIn("nothing was saved", out)
        self.assertEqual([m.objects.count() for m in (LegacyMap, Student, FeeReceipt, Batch)],
                         [0, 0, 0, 0])
        self.assertTrue(Campus.objects.filter(code="KOC(ADM)").exists())

    def test_works_when_bulk_create_returns_no_ids(self):
        """MySQL never returns them."""
        with patch.object(type(connection.features), "can_return_rows_from_bulk_insert", False):
            self.run_import()
        self.assertEqual(self.student(1).student_name, "Nina")

    def test_second_run_adds_nothing(self):
        self.run_import()
        models = (LegacyMap, Student, Enrollment, Installment, FeeReceipt, Concession, User,
                  Program, Batch, Subject, FeeTemplate, City, AcademicYear, StudentDocument)
        before = [m.objects.count() for m in models]
        self.run_import()
        self.assertEqual(before, [m.objects.count() for m in models])

    def test_masters(self):
        self.run_import()
        cochin = Campus.objects.get(code="COK")
        self.assertEqual((cochin.pk, cochin.name), (self.campus_koc_old.pk, "Cochin"))
        self.assertFalse(Campus.objects.get(code="KOC").is_active)
        self.asha.refresh_from_db()
        self.assertEqual(self.asha.campus, cochin)
        self.assertEqual(self.new(Program, "program_master", 65), self.program)
        self.assertIn(self.campus_blr, self.program.campuses.all())
        made = self.new(Program, "program_master", 20)
        self.assertEqual((made.degree_type, made.duration_months, made.institute.code, made.is_active),
                         ("Advanced Diploma", 36, "JDSD", True))
        self.assertFalse(self.new(Program, "program_master", 60).is_active)
        codes = set(Subject.objects.values_list("code", flat=True))
        self.assertEqual(codes, {"FD1", "FD1-2"})
        self.assertTrue(self.new(Batch, "batch_master", 1).is_active)
        self.assertFalse(self.new(Batch, "batch_master", 2).is_active)
        self.assertEqual(self.new(Batch, "batch_master", 1).mentor, self.asha)
        self.assertFalse(FeeTemplate.objects.filter(is_active=True).exists())

    def test_staff(self):
        self.run_import()
        self.assertEqual(self.new(Employee, "emp_master", 100), self.asha)
        self.assertEqual(self.new(User, "users", 10), self.staff_login)
        other = self.new(Employee, "emp_master", 101)
        self.assertEqual((other.emp_code, other.status, other.is_teaching),
                         ("JD007-101", Employee.Status.INACTIVE, True))
        login = self.new(User, "users", 11)
        self.assertEqual((login.full_name, login.is_active, login.has_usable_password(),
                          login.visible_password), ("Vikram", False, False, ""))
        self.staff_login.refresh_from_db()
        self.assertTrue(self.staff_login.check_password("pw"))

    def test_students_and_enrolments(self):
        self.run_import()
        nina, omar, pia = (self.student(n) for n in (1, 2, 3))
        self.assertEqual((nina.blood_group, nina.category, nina.student_mobile,
                          nina.current_city.name, nina.institute_email),
                         ("O+", "SC", "+919811111111", "Hosakote", "s1@jdift.in"))
        self.assertEqual((omar.application_form_id, omar.gender, omar.dob),
                         ("APP1-2", "O", date(2000, 1, 1)))
        self.assertEqual(pia.institute_email, "")
        self.assertEqual((nina.created_on, self.student(7).created_on), (pia.created_on,) * 2)
        self.assertEqual(self.student(5).program.name, "Deleted program 60 (old ERP)")
        self.assertEqual(self.student(7).application_form_id, "LEGACY-7")
        self.assertEqual(self.student(8).academic_year.code, "24-25")
        self.assertEqual(self.enrolment(7).program, self.program)
        self.assertIn("extradata,3,Student was deleted in the old ERP", self.report())
        # the higher old id is the current enrolment, whatever its date says
        self.assertEqual(nina.enrollments.order_by("-created_on").first(), self.enrolment(2))
        elective = self.new(Subject, "subject_master", 2)
        self.assertEqual(self.enrolment(2).elective_subjects, str(elective.pk))
        self.assertEqual(self.enrolment(2).semester.number, 3)
        text = self.report()
        for part in ("student_master,4,Missing \"\"program".replace('""', ""),
                     "student_enrollmentdata,8,Missing or unknown student",
                     "student_enrollmentdata,9,Missing or unknown status"):
            self.assertIn(part, text.replace('"', ""))

    def test_dropout_and_inactive(self):
        self.run_import()
        omar = self.student(2)
        self.assertEqual(self.enrolment(3).status, Enrollment.Status.DROPPED)
        self.assertIsNone(omar.user_account)
        change = omar.status_changes.get()
        self.assertEqual(change.remarks, "Dropout in the old ERP. Moved abroad")
        self.assertEqual(change.created_on.year, 2025)
        self.assertEqual(change.enrollments,
                         [{"enrollment": self.enrolment(3).pk, "from": 2, "to": 4}])
        self.assertEqual(self.enrolment(6).status, Enrollment.Status.DROPPED)   # was promoted
        self.assertEqual(self.enrolment(4).status, Enrollment.Status.ALUMNI)

    def test_alumni_page(self):
        self.run_import()
        pia, e = self.student(3), self.enrolment(4)
        a = pia.alumni
        self.assertEqual((a.graduation_year, a.final_program, a.final_batch, a.final_percentage,
                          a.last_known_email), (e.academic_year.end_date.year, e.program, e.batch,
                                                None, pia.student_email))
        self.assertEqual(set(AlumniRecord.objects.values_list("student", flat=True)),
                         {pia.pk, self.student(5).pk})
        # imported before this step existed, and one graduated by hand here
        LegacyMap.objects.filter(table="alumni").delete()
        AlumniRecord.objects.exclude(pk=a.pk).delete()
        AlumniRecord.objects.filter(pk=a.pk).update(graduation_year=2001)
        with self.assertRaises(SystemExit):
            self.run_import(command="legacy_reconcile")
        self.run_import("alumni")
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))
        a.refresh_from_db()
        self.assertEqual((a.graduation_year, AlumniRecord.objects.count()), (2001, 2))

    def test_alumni_marks_and_profile(self):
        self.run_import()
        ravi = self.student(5)
        AlumniRecord.objects.filter(student=ravi).update(
            workplace="Studio", last_known_email="new@x.in")
        put("marksentry", pkid=50, studentid=5, batchid=3, semid=1, subjectid=1, iamax=40,
            iamarks=30, eamax=60, eamarks=45, publish=1, created_by=10,
            created_on="2025-09-01 10:00:00")
        Student.objects.filter(pk=ravi.pk).update(student_email="other@x.in")
        self.run_import()
        a = AlumniRecord.objects.get(student=ravi)
        self.assertEqual((a.final_percentage, a.workplace, a.last_known_email),
                         (Decimal("75.00"), "Studio", "new@x.in"))

    def test_logins(self):
        self.run_import()
        nina = self.student(1)
        self.assertEqual(nina.user_account.username, "s1@jdift.in")
        self.assertTrue(nina.user_account.check_password("pw1"))
        self.assertEqual((nina.portal_password, nina.user_account.visible_password), ("pw1", "pw1"))
        self.assertEqual(list(nina.user_account.campuses.all()), [self.campus_blr])
        self.assertEqual(nina.parent_user_account.username, "dad@x.in")
        self.assertTrue(nina.parent_user_account.check_password("par1"))
        # a sibling cannot share the parent login; alumni and leavers get none
        self.assertIsNone(self.student(7).parent_user_account)
        self.assertIsNotNone(self.student(7).user_account)
        for old in (2, 3, 5, 6):
            self.assertIsNone(self.student(old).user_account)

    def test_fees(self):
        # an active plan for the same year, campus and program must not apply
        self.run_import()
        FeeTemplate.objects.update(is_active=True)
        e = self.enrolment(2)
        self.assertEqual(
            [(i.sequence, i.amount, i.description) for i in e.installments.all()],
            [(1, 50000, "Down payment"), (2, 70000, "1st installment"),
             (3, 60000, "1st installment")])
        b = enrollment_balance(e)
        self.assertEqual([Decimal(b[k]) for k in ("total_fee", "paid_total", "balance")],
                         [180000, 50000, 130000])
        paid = FeeReceipt.objects.get(receipt_no="JDHYD0296-2026")
        self.assertEqual((paid.installment.sequence, paid.payment_mode, paid.notes,
                          paid.received_by.full_name, paid.created_on.year),
                         (1, "ONLINE", "Credit card", "Vikram", 2025))
        void = FeeReceipt.objects.get(receipt_no="JDBNG0010-2025")
        self.assertEqual((void.status, void.cancellation_reason), ("CANCELLED", "Wrong amount"))
        self.assertIsNone(FeeReceipt.objects.get(receipt_no="JDBNG0011-2025").installment)
        self.assertEqual(Concession.objects.get().status, "PENDING")
        self.assertEqual(generate_receipt_no(campus_code="HYD", year=2026), "JDHYD0297-2026")

    def test_application_receipt(self):
        self.run_import()
        r = FeeReceipt.objects.get(receipt_no="JD0001-2025")
        self.assertEqual((r.enrollment, r.other_fee.name, r.other_fee.amount),
                         (self.enrolment(1), "Application fee", 1500))
        self.assertFalse(FeeReceipt.objects.filter(receipt_no="JD0002-2025").exists())
        self.assertIn("JD0002-2025", self.report())

    def test_nothing_is_sent(self):
        with patch("requests.sessions.Session.request") as http, \
                self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.run_import()
        self.assertEqual((mail.outbox, callbacks, http.called), ([], [], False))

    def test_reconcile(self):
        self.run_import()
        out = self.run_import(command="legacy_reconcile")
        self.assertIn("everything imported agrees", out)
        self.assertIn("Installments differ", out.replace("Installments = plan less concession",
                                                          "Installments differ"))
        FeeReceipt.objects.filter(receipt_no="JDHYD0296-2026").update(amount=1)
        with self.assertRaises(SystemExit):
            self.run_import(command="legacy_reconcile")

    def test_reconcile_names_the_installments(self):
        self.run_import()
        edited, gone = (Installment.objects.get(pk=LegacyMap.objects.get(
            table="student_installment", legacy_id=k).new_id) for k in (1, 2))
        was = edited.amount
        edited.amount += 500
        edited.save()
        self.old("DELETE FROM student_installment WHERE installment_id=2")
        out = StringIO()
        with self.assertRaises(SystemExit):
            call_command("legacy_reconcile", report_dir=str(self.tmp / "r"), stdout=out)
        out = out.getvalue()
        self.assertIn(f"old id 1: old {was:,.0f}, new {edited.amount:,.0f}, edited here", out)
        self.assertIn(f"old id 2: deleted in the old ERP, still here: {gone.amount:,.0f}", out)
        self.assertEqual(out.count("    application "), 2)
        self.assertNotIn(edited.enrollment.student.student_name, out)

    def test_files(self):
        for folder, name, data in (("student_images", "1.jpg", b"\xff\xd8\xff\xe0 photo"),
                                   ("student_docs", "1_1.PDF", b"%PDF-1.4 x"),
                                   ("student_docs", "x.php", b"<?php evil")):
            (self.tmp / "up" / folder).mkdir(parents=True, exist_ok=True)
            (self.tmp / "up" / folder / name).write_bytes(data)
        with override_settings(MEDIA_ROOT=str(self.tmp / "media")):
            for _ in range(2):
                self.run_import(files=str(self.tmp / "up"))
            self.assertEqual(self.student(1).photo.read(), b"\xff\xd8\xff\xe0 photo")
            doc = self.new(StudentDocument, "extradata", 1)
            self.assertEqual((doc.file.read(), doc.percent_obtained), (b"%PDF-1.4 x", Decimal("88.5")))
            other = self.new(StudentDocument, "extradata", 2)
            self.assertEqual((bool(other.file), other.header, other.school_college,
                              other.regno_yearpassing),
                             (False, "OTHER", "Transfer Certificate", "(result: 8 CGPA)"))
            self.assertEqual(len([p for p in (self.tmp / "media").rglob("*") if p.is_file()]), 2)
        self.assertIn("type not allowed", self.report())

    # -- the second import, a week later
    def old(self, sql):
        with connection.cursor() as c:
            c.execute(sql)

    def test_repeat_changes_nothing(self):
        self.run_import()
        out = self.run_import()
        self.assertIn("Changed since the last import: 0", out)
        self.assertNotIn("first fingerprint", out)
        self.assertNotIn("No gender", self.report())         # said the first time

    def test_changes_of_the_week(self):
        self.run_import()
        nina, omar = self.student(1), self.student(2)
        # work done here during the test week
        Student.objects.filter(pk=nina.pk).update(mother_name="Set here", student_mobile="+911")
        Student.objects.filter(pk=omar.pk).update(institute_email="omar@jdift.in")
        self.old("UPDATE student_master SET s_mobile='9822222222', s_password='fresh' WHERE pk_id=1")
        self.old("UPDATE student_master SET father_name='Dad' WHERE pk_id=2")
        self.old("UPDATE feecollection SET receipt_status=2, remarks='Bounced' WHERE pkid=1")
        self.old("UPDATE student_concession SET c_status=1 WHERE pk_id=1")
        # due before the others: every number in the schedule moves
        put("student_installment", installment_id=9, enrollment_id=2, installment_type="1",
            installment_date="2025-06-15", installment_amount="1000", created_by=10)
        self.old("UPDATE student_enrollmentdata SET enrollment_status=2 WHERE enrollment_id=2")
        put("student_enrollmentdata", enrollment_id=20, student_id=1, acad_year=26, program_id=65,
            course_id=1, sem_id=4, campus_id=1, batch_id=1, addfee=0, entry_userid=10,
            enrollment_status=1, entry_date="2020-01-01 10:00:00")
        self.old("UPDATE appln_feecollection SET receipt_amount=1600, basic_fee=1600 WHERE pkid=1")
        trial = self.run_import(dry_run=True)
        self.assertEqual(self.student(1).student_mobile, "+911")
        out = self.run_import()
        for text in (trial, out):
            self.assertIn("Changed since the last import: 9", text)
        nina, omar = self.student(1), self.student(2)
        self.assertEqual((nina.student_mobile, nina.mother_name), ("+919822222222", "Set here"))
        self.assertEqual((omar.father_name, omar.institute_email), ("Dad", "omar@jdift.in"))
        self.assertTrue(nina.user_account.check_password("fresh"))
        self.assertEqual((nina.portal_password, nina.user_account.visible_password), ("fresh",) * 2)
        void = FeeReceipt.objects.get(receipt_no="JDHYD0296-2026")
        self.assertEqual((void.status, void.cancellation_reason), ("CANCELLED", "Bounced"))
        self.assertEqual(Concession.objects.get().status, "APPROVED")
        self.assertEqual([(i.sequence, i.amount) for i in
                          self.enrolment(2).installments.order_by("sequence")],
                         [(1, 1000), (2, 50000), (3, 70000), (4, 60000)])
        self.assertEqual(self.enrolment(2).status, Enrollment.Status.PROMOTED)
        self.assertEqual(nina.enrollments.order_by("-created_on").first(), self.enrolment(20))
        app = FeeReceipt.objects.get(receipt_no="JD0001-2025")
        self.assertEqual((app.amount, app.other_fee.amount), (1600, 1600))
        self.assertIn("UPDATED,student_master,1,Changed in the old ERP,student_mobile", self.report())
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))
        self.assertIn("Changed since the last import: 0", self.run_import())

    def test_student_leaves_and_comes_back(self):
        self.run_import()
        self.old("UPDATE student_master SET active_status=3 WHERE pk_id=1")
        self.run_import()
        nina = self.student(1)
        self.assertEqual(self.enrolment(2).status, Enrollment.Status.DROPPED)
        self.assertFalse(nina.user_account.is_active)
        self.assertEqual(nina.status_changes.count(), 1)
        self.run_import()
        self.assertEqual(nina.status_changes.count(), 1)
        self.old("UPDATE student_master SET active_status=0 WHERE pk_id=1")
        self.run_import()
        self.assertEqual(self.enrolment(2).status, Enrollment.Status.ACTIVE)
        self.assertTrue(self.student(1).user_account.is_active)

    def test_login_name_follows_the_institute_email(self):
        self.run_import()
        self.old("UPDATE student_master SET inst_mail='nina@jdift.in' WHERE pk_id=1")
        self.run_import()
        u = self.student(1).user_account
        self.assertEqual((u.username, u.email), ("nina@jdift.in",) * 2)
        self.assertTrue(u.check_password("pw1"))

    def test_deleted_in_the_old_erp(self):
        put("subject_master", subject_id=3, subject_name="Spare", program_id=65)
        self.run_import()
        for sql in ("extradata WHERE pkid=2", "subject_master WHERE subject_id IN (1, 3)",
                    "batch_master WHERE batch_id=2", "student_installment WHERE installment_id=2"):
            self.old(f"DELETE FROM {sql}")
        put("student_installment", installment_id=9, enrollment_id=2, installment_type="1",
            installment_date="2025-06-15", installment_amount="1000", created_by=10)
        self.run_import()                                    # only listed
        self.assertEqual(self.enrolment(2).installments.count(), 4)
        self.assertEqual(Subject.objects.count(), 3)
        self.assertIn("extradata,2,Deleted in the old ERP; still here", self.report())
        with self.assertRaises(SystemExit):                  # its amount no longer agrees
            self.run_import(command="legacy_reconcile")
        self.run_import(remove_deleted=True)
        # no. 1 has classes, so it stays; no. 3 goes
        self.assertEqual((Subject.objects.count(), StudentDocument.objects.count()), (2, 1))
        self.assertEqual([i.sequence for i in self.enrolment(2).installments.order_by("sequence")],
                         [1, 2, 3])
        self.assertTrue(FeeReceipt.objects.filter(receipt_no="JDHYD0296-2026").exists())
        # a batch with an enrolment stays and is named
        self.assertTrue(Batch.objects.filter(pk=LegacyMap.objects.get(
            table="batch_master", legacy_id=2).new_id).exists())
        self.assertIn("other records depend on it", self.report())
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))

    def test_deleted_here_is_imported_again(self):
        self.run_import()
        FeeReceipt.objects.filter(receipt_no="JDHYD0296-2026").delete()
        self.run_import()
        self.assertTrue(FeeReceipt.objects.filter(receipt_no="JDHYD0296-2026").exists())

    def test_first_run_on_data_without_fingerprints(self):
        """The import of 2026-12-15 was made before they existed."""
        self.run_import()
        LegacyMap.objects.update(prints=None)
        Student.objects.filter(pk=self.student(1).pk).update(mother_name="Set here")
        out = self.run_import()
        self.assertIn("first fingerprint", out)
        self.assertIn("Changed since the last import: 0", out)
        self.assertEqual(self.student(1).mother_name, "Set here")
        self.assertEqual(self.report().count("Differs from the old ERP"), 1)
        self.old("UPDATE student_master SET s_mobile='9822222222' WHERE pk_id=1")
        self.run_import()
        self.assertEqual((self.student(1).mother_name, self.student(1).student_mobile),
                         ("Set here", "+919822222222"))

    def test_replaced_photo(self):
        folder = self.tmp / "up" / "student_images"
        folder.mkdir(parents=True)
        (folder / "1.jpg").write_bytes(b"\xff\xd8\xff\xe0 one")
        with override_settings(MEDIA_ROOT=str(self.tmp / "media")):
            self.run_import(files=str(self.tmp / "up"))
            LegacyMap.objects.update(prints=None)            # copied before marks existed
            for data in (b"one", b"a newer one"):
                (folder / "1.jpg").write_bytes(b"\xff\xd8\xff\xe0 " + data)
                self.run_import(files=str(self.tmp / "up"))
            self.assertEqual(self.student(1).photo.read(), b"\xff\xd8\xff\xe0 a newer one")


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class TimetableTests(ImportCase):
    def held(self, old):
        return ScheduleSlot.objects.get(
            pk=LegacyMap.objects.get(table="timetable_pub", legacy_id=old).new_id)

    def marks(self):
        back = dict(LegacyMap.objects.filter(table="timetable_pub")
                    .values_list("new_id", "legacy_id"))
        return sorted((back[a.schedule_slot_id], a.student.student_name, a.status)
                      for a in Attendance.objects.select_related("student"))

    FIRST = [(1, "Nina", "PRESENT"), (1, "Tara", "PRESENT"), (2, "Nina", "LATE")]

    def test_classes(self):
        self.run_import()
        a, b, off, later = (self.held(n) for n in (1, 2, 3, 5))
        self.assertEqual((a.instructor, a.date, a.time_slot), (b.instructor, b.date, b.time_slot))
        self.assertEqual((a.instructor, a.classroom.code, a.is_elective, a.status, a.imported),
                         (self.asha, "DRAPING-LAB", True, "SCHEDULED", True))
        self.assertEqual((a.time_slot.label, str(a.time_slot.start_time), a.created_at.year),
                         ("9:30 AM - 11:30 AM", "09:30:00", 2025))
        self.assertEqual((off.status, off.notes, off.time_slot.label),
                         ("CANCELLED", "Holiday. Rain", "3:00 PM - 4:00 PM"))
        self.assertEqual((a.attendance_unlocked, later.attendance_unlocked), (False, True))
        self.assertEqual(TimeSlot.objects.count(), 2)
        self.assertEqual(Holiday.objects.count(), 1)
        self.assertIn("timetable_pub,4,Deleted or missing subject", self.report())
        self.assertIn("1 attendance rows", self.report())

    def test_teacher_without_staff_record(self):
        self.run_import()
        e = self.held(6).instructor
        self.assertEqual((e.first_name, e.status, e.is_teaching, e.user_account.username),
                         ("Wendy", Employee.Status.INACTIVE, True, "wendy"))
        self.assertIn("timetable_pub,7,Deleted or missing teacher", self.report())
        n = Employee.all_objects.count()
        self.assertIn("Changed since the last import: 0", self.run_import())
        self.assertEqual(Employee.all_objects.count(), n)

    def test_clash_rules_still_hold_for_new_classes(self):
        self.run_import()
        a = self.held(1)
        kw = dict(batch=a.batch, subject=a.subject, instructor=a.instructor, date=date(2027, 1, 1),
                  time_slot=a.time_slot)
        ScheduleSlot.objects.create(**kw)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ScheduleSlot.objects.create(**kw)

    def test_attendance(self):
        out = self.run_import()
        self.assertEqual(self.marks(), self.FIRST)
        m = Attendance.objects.order_by("pk").first()
        self.assertEqual((m.marked_by, m.marked_at.isoformat(), m.created_at == m.marked_at),
                         (self.staff_login, "2025-07-10T05:30:00+00:00", True))
        for text in ("left out: Holiday", "left out: marked twice", "left out: student missing",
                     "left out: class missing"):
            self.assertIn(text, out)
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))
        # the automatic date fields work normally again
        n = Attendance.objects.create(schedule_slot=self.held(5), student=m.student, status="ABSENT")
        self.assertGreater(n.marked_at, m.marked_at)

    def test_changes_of_the_week(self):
        self.run_import()
        with connection.cursor() as c:
            c.execute("DELETE FROM attendance_master WHERE pkid=1")      # marked again
            c.execute("DELETE FROM attendance_master WHERE pkid=3")      # removed
            c.execute("UPDATE timetable_pub SET slot_id=3 WHERE pk_id=5")
        put("attendance_master", pkid=20, student_id="1", tt_pub_slotid="1", attendance="A",
            created_on="2025-07-12 11:00:00", created_by="10")
        put("attendance_master", pkid=21, student_id="1", tt_pub_slotid="5", attendance="P",
            created_on="2025-07-12 11:00:00", created_by="10")
        self.run_import(dry_run=True)
        self.assertEqual(self.marks(), self.FIRST)
        self.run_import()
        self.assertEqual(self.marks(), [(1, "Nina", "ABSENT"), (1, "Tara", "PRESENT"),
                                        (2, "Nina", "LATE"), (5, "Nina", "PRESENT")])
        self.assertEqual(self.held(5).time_slot.label, "3:00 PM - 4:00 PM")
        with self.assertRaises(SystemExit):
            self.run_import(command="legacy_reconcile")
        self.run_import(remove_deleted=True)
        self.assertEqual(len(self.marks()), 3)
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CourseworkTests(ImportCase):
    @classmethod
    def legacy(cls):
        super().legacy()
        on = {"created_by": 10, "created_on": "2025-08-01 10:00:00"}
        put("marksentry", pkid=1, studentid=1, batchid=1, semid=3, subjectid=1, iamax=40,
            iamarks=31, publish=1, **on)
        put("marksentry", pkid=2, studentid=7, batchid=1, semid=1, subjectid=1, iamax=40,
            iamarks=20, eamax=60, eamarks=50, publish=0, **on)
        put("marksentry", pkid=3, studentid=7, batchid=1, semid=1, subjectid=77, publish=0, **on)
        put("assignment_master", assignment_id=1, acad_year=25, assignment_name="Moodboard",
            assmentype="IA", attachment="11.pdf", subject_id=1, batch_id=1, max_marks=20, **on)
        # names no batch: students 1 and 7 were in batch 1 that year
        put("assignment_master", assignment_id=2, acad_year=25, assignment_name="Old one",
            attachment="12.html", subject_id=1, max_marks=20, **on)
        put("assignment_master", assignment_id=3, acad_year=25, assignment_name="Never given",
            subject_id=1, max_marks=20, **on)
        for i, a, s, end in ((1, 1, 1, "2025-08-10 18:00:00"), (2, 1, 7, "2025-08-12 18:00:00"),
                             (3, 2, 1, "2025-08-10 18:00:00"), (4, 2, 7, "2025-08-10 18:00:00")):
            put("assignment_mapping", pk_id=i, assignment_id=a, student_id=s, e_datetime=end, **on)
        for i, a, s, st, m, f in ((1, 1, 1, 2, 17, "21.pdf"), (2, 1, 7, 1, None, "22.psd"),
                                  (3, 2, 1, 0, None, "23.pdf"), (4, 99, 1, 1, None, "x.pdf")):
            put("assignment_studentmarks", pk_id=i, assignment_id=a, student_id=s, status=st,
                marks=m, attachment=f, remarks="Redo" if st == 0 else "", created_by=10,
                created_on="2025-08-20 10:00:00")
        put("courseware_master", ctopic_id=1, ctopic_name="Week 1", acad_year=25, batch_id=1,
            subject_id=1, **on)
        for i in (1, 2):                                      # given twice
            put("courseware_mapping", pk_id=i, ctopic_id=1, student_id=1, **on)
        put("courseware_attachment", pk_id=1, ctopic_id=1, attachment="31.pdf",
            attachment_name="slides", **on)
        put("test_master", test_id=1, test_name="Quiz", test_marks="5", test_time=30, acad_year=25,
            program_id=65, subject_id=1, **on)
        put("test_questions", qns_id=1, test_id=1, qns_desc="Pick", option1="a", option2="b",
            option3="c", option4="d", answer_key="2", pos_mark="2", qns_type="1", **on)
        put("test_questions", qns_id=2, test_id=1, qns_desc="Explain", answer_key="free",
            pos_mark="3", qns_type="2", **on)
        for i, s in ((1, 1), (2, 7)):
            put("test_mapping", pk_id=i, test_id=1, student_id=s, status=2 - i,
                s_datetime="2025-08-05 10:00:00", e_datetime="2025-08-06 10:00:00", **on)
        for i, q, a, m in ((1, 1, "2", ""), (2, 2, "because", "1.5")):
            put("student_test_response", pk_id=i, student_id=1, qns_id=q, response=a, marks=m,
                created_on="2025-08-05 11:00:00")

    def of(self, model, table, old):
        return model.objects.get(pk=LegacyMap.objects.get(table=table, legacy_id=old).new_id)

    def test_marks(self):
        self.run_import()
        a, b = (self.of(MarksEntry, "marksentry", n) for n in (1, 2))
        self.assertEqual((a.ia_marks, a.ea_marks, a.ea_max, a.published, a.semester.number,
                          a.published_at.year), (31, None, 40, True, 3, 2025))
        self.assertEqual((b.ea_marks, b.ea_max, b.published, b.published_at), (50, 60, False, None))
        self.assertIn("marksentry,3,Deleted or missing subject", self.report())

    def test_assignments(self):
        self.run_import()
        a, b = (self.of(Assignment, "assignment_master", n) for n in (1, 2))
        self.assertEqual((a.title, a.batch.name, a.campus, a.max_marks, a.is_published,
                          a.due_date.isoformat()),
                         ("Moodboard", "Batch A", self.campus_blr, 20, True,
                          "2025-08-12T12:30:00+00:00"))
        self.assertEqual(b.batch, a.batch)
        self.assertIn("assignment_master,3,", self.report())
        done, sent, redo = (self.of(AssignmentSubmission, "assignment_studentmarks", n)
                            for n in (1, 2, 3))
        self.assertEqual((done.status, done.grade, done.graded_by), ("GRADED", 17, self.staff_login))
        self.assertEqual((sent.status, sent.grade, sent.graded_at), ("SUBMITTED", None, None))
        self.assertEqual((redo.status, redo.feedback), ("RESUBMIT", "Redo"))

    def test_courseware_and_tests(self):
        out = self.run_import()
        t = self.of(CoursewareTopic, "courseware_master", 1)
        self.assertEqual((t.is_published, t.mappings.count(), t.attachments.get().name),
                         (True, 1, "slides"))
        self.assertIn("given to the same student twice", out)
        q = self.of(TestQuestion, "test_questions", 1)
        self.assertEqual((q.options, q.answer_key), (["a", "b", "c", "d"], "1"))
        done, idle = (self.of(TestAttempt, "test_mapping", n) for n in (1, 2))
        self.assertEqual((done.status, done.total_score, done.test.total_marks),
                         ("GRADED", Decimal("3.5"), 5))
        self.assertEqual((idle.status, idle.total_score), ("NOT_STARTED", None))
        self.assertEqual([(r.answer, r.marks_awarded) for r in done.responses.order_by("id")],
                         [("1", 2), ("because", Decimal("1.5"))])

    def test_repeat_and_changes(self):
        self.run_import()
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))
        out = self.run_import()
        self.assertIn("Changed since the last import: 0", out)
        self.assertNotRegex(out, r"(submission|assignment|topic|mapping|marks entry): created")
        with connection.cursor() as c:
            c.execute("UPDATE assignment_studentmarks SET status=2, marks=12 WHERE pk_id=2")
            c.execute("UPDATE marksentry SET eamax=60, eamarks=44 WHERE pkid=1")
            c.execute("DELETE FROM courseware_mapping WHERE pk_id=1")     # the repeat remains
        self.run_import()
        self.assertEqual(self.of(AssignmentSubmission, "assignment_studentmarks", 2).grade, 12)
        self.assertEqual(self.of(MarksEntry, "marksentry", 1).ea_marks, 44)
        self.run_import(remove_deleted=True)
        self.assertEqual(CoursewareMapping.objects.count(), 1)
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))

    def test_files(self):
        up = self.tmp / "up"
        for name, data in (("assessments/11.pdf", b"%PDF-1.4 brief"),
                           ("assessments/12.html", b"hello"), ("courseware/31.pdf", b""),
                           ("student_assessments/21.pdf", b"%PDF-1.4 work"),
                           ("student_assessments/22.psd", b"8BPS layers"),
                           ("student_assessments/23.pdf", b"<?php evil")):
            (up / name).parent.mkdir(parents=True, exist_ok=True)
            (up / name).write_bytes(data)
        os.utime(up / "student_assessments/21.pdf", (1754900000, 1754900000))
        with override_settings(MEDIA_ROOT=str(self.tmp / "media")):
            self.run_import(files=str(up))
            a = self.of(Assignment, "assignment_master", 1)
            self.assertEqual(a.attachment.read(), b"%PDF-1.4 brief")
            done, psd, php = (self.of(AssignmentSubmission, "assignment_studentmarks", n)
                              for n in (1, 2, 3))
            self.assertEqual((done.file.read(), int(done.submitted_at.timestamp())),
                             (b"%PDF-1.4 work", 1754900000))
            self.assertTrue(psd.file.name.endswith(".psd"))
            self.assertFalse(php.file or self.of(Assignment, "assignment_master", 2).attachment)
            self.assertFalse(CoursewareAttachment.objects.get().file)
        with patch("apps.legacy.importer.files.SPARE", 10 ** 18), \
                override_settings(MEDIA_ROOT=str(self.tmp / "media2")), \
                self.assertRaisesMessage(CommandError, "Not enough disk space"):
            self.run_import(files=str(up))


class LeadTests(ImportCase):
    @classmethod
    def legacy(cls):
        super().legacy()
        LeadSource.objects.create(name="Chatbot", slug="chatbot")
        Program.objects.create(name="Diploma in Interior Design", code="DID")
        for i, name in ((2, "Shiksha"), (7, "Chat Bot")):
            put("lead_source", source_id=i, source=name)
        for i, name in ((1, " Decide and call"), (15, " Other centre"), (17, " Spam")):
            put("lead_feedback_master", feedback_id=i, feedback_name=name)

        def lead(pk, **kw):
            put("leads", **{**dict(
                pkid=pk, name=f"Lead {pk}", email=f"l{pk}@x.in", phone=f"98000000{pk:02}",
                campus="BANGALORE", course="Bsc in Fashion and Apparel Design - 3 Years",
                source="2", lead_status_id="1", created_on="2025-01-01 10:00:00"), **kw})

        lead(1, lead_assign=10, created_by="10", remarks="Call at 5", utm_source="google")
        lead(2, phone="+91 9800000001", campus="Bangalore,Cochin", course="Unknown Course",
             source="https://ww", lead_status_id="5")                 # same phone as no. 1
        lead(3, email="L1@x.in", campus="Kochi", course="Interior Designing Courses",
             source="7", lead_status_id="4", lead_assign=404)         # same e-mail as no. 1
        lead(4, email="none", phone="9800000004/9800000005", campus="", lead_status_id="")
        for i in range(10, 17):                                       # nobody's address
            lead(i, email="na@na.com")

        def follow(pk, lead_id, feedback, **kw):
            put("lead_followup", pkid=pk, lead_id=lead_id, lead_feedback=feedback,
                followup_remarks="ok", created_by=10, created_on="2025-02-01 10:00:00", **kw)

        follow(1, 1, 1, next_followup_date="2027-01-05")
        follow(2, 1, 15, next_followup_date="0000-00-00")
        follow(3, 1, 17)
        follow(4, 999, 1)
        for i, k, note in ((1, 1, "Lead Assigned to User(10)"), (2, 1, "Lead Follow-Up updated."),
                           (3, 3, "Lead Status Changed to Inactive"), (4, 3, ""), (5, 1, ""),
                           (6, 999, "x")):
            put("lead_activity", pkid=i, lead_id=k, activity_remarks=note, created_by=10,
                created_on=f"2025-01-0{i} 10:00:00")

    def lead(self, old):
        return Lead.objects.get(pk=LegacyMap.objects.get(table="leads", legacy_id=old).new_id)

    def test_leads(self):
        out = self.run_import()
        one, two, three, four, junk = (self.lead(n) for n in (1, 2, 3, 4, 16))
        self.assertEqual((one.assign_to, one.status, one.campus, one.program, one.source.name),
                         (self.staff_login, "active", self.campus_blr, self.program, "Shiksha"))
        self.assertEqual((one.phone, one.phone_normalized, one.utm.utm_source),
                         ("+919800000001", "9800000001", "google"))
        self.assertEqual(one.created_at.isoformat(), "2025-01-01T04:30:00+00:00")
        self.assertEqual(one.remarks, "Call at 5\nCourse interest: Bsc in Fashion and Apparel "
                                      "Design - 3 Years")
        self.assertEqual([(x.is_repeated, x.occurrence_number, x.duplicate_of) for x in
                          (one, two, three, junk)],
                         [(False, 1, None), (True, 2, one), (True, 3, one), (False, 1, None)])
        self.assertEqual((two.status, two.program.code, two.source.name),
                         ("interested", leads.UNKNOWN_PROGRAM, "Other"))
        self.assertIn("Campus chosen: Bangalore,Cochin", two.remarks)
        self.assertEqual((three.status, three.campus.code, three.program.code, three.source.slug,
                          three.assign_to), ("enrolled", "COK", "DID", "chatbot", None))
        self.assertEqual((four.email, four.phone, four.alternative_phone, four.status),
                         ("", "+919800000004", "+919800000005", "active"))
        self.assertIn("E-mail as entered: none", four.remarks)

        self.assertEqual(
            list(one.followups.order_by("id").values_list(
                "outcome_category", "outcome_disposition", "notes", "next_followup_date")),
            [("HOT", "Decide and call", "ok", date(2027, 1, 5)),
             ("", "", "Feedback: Other centre\nok", None), ("COLD", "Spam", "ok", None)])
        self.assertIn("REJECTED,lead_followup,4,Lead was deleted", self.report())
        self.assertEqual(list(one.status_history.values_list("old_status", "new_status", "note")),
                         [("", "active", "Lead Assigned to Asha Rao")])
        self.assertEqual(
            list(three.status_history.order_by("id").values_list("old_status", "new_status")),
            [("active", "inactive"), ("inactive", "enrolled")])
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn("lead: course not specified or not known", out)
        out = self.run_import(command="legacy_reconcile")
        self.assertIn("everything imported agrees", out)
        self.assertIn("Leads by status", out)
        self.assertNotIn("    lead ", out)
        Lead.objects.filter(pk=one.pk).update(status="interested")
        out = StringIO()
        with self.assertRaises(SystemExit):
            call_command("legacy_reconcile", report_dir=str(self.tmp / "r"), stdout=out)
        self.assertIn(f"    lead {one.pk}, old id 1: old active, new interested", out.getvalue())

    def test_second_import(self):
        self.run_import()
        counts = [m.objects.count() for m in (Lead, LeadUtm, LeadFollowup, LeadStatusHistory)]
        Lead.objects.filter(pk=self.lead(1).pk).update(program=Program.objects.get(code="DID"),
                                                       name="Corrected here")
        with connection.cursor() as c:
            c.execute("UPDATE leads SET lead_status_id='2' WHERE pkid=1")
            c.execute("DELETE FROM leads WHERE pkid IN (4, 16)")
            c.execute("UPDATE leads SET phone='9811111111' WHERE pkid=2")
        self.assertIn("Changed since the last import: 5\n", self.run_import(remove_deleted=True))
        one, two, three = (self.lead(n) for n in (1, 2, 3))
        self.assertEqual((one.status, one.name, one.program.code),
                         ("inactive", "Corrected here", "DID"))
        self.assertEqual((two.is_repeated, two.duplicate_of, three.occurrence_number,
                          three.duplicate_of), (False, None, 2, one))
        self.assertEqual([m.objects.count() for m in (Lead, LeadUtm, LeadFollowup,
                                                      LeadStatusHistory)],
                         [counts[0] - 2, *counts[1:]])
        self.assertIn("Changed since the last import: 0\n", self.run_import())

    def test_kind_of_course(self):
        for name, want in (
                ("BVA/Bdes in Graphic Design - 4 Years", ("bdes", "graphic")),
                ("B. Des in Fashion Design", ("bdes", "fashion")),
                ("BSc. in Interior Design and Decoration", ("bsc", "interior")),
                ("Post Graduate Diploma in Interior Design", ("pgd", "interior")),
                ("Advance diploma in Fashion Design", ("adv", "fashion")),
                ("MBA in Fashion Business and Event Management", ("mba", "business event")),
                ("MA in User experience and Interaction Design (UI/UX)", ("ma", "uiux")),
                ("Diploma in Jewellery Design (CAD) - 6 months", ("dip", "jewel cad")),
                ("Msc in Fashion and Textile Design", ("msc", "fashion")),
                ("BVA in Graphics and Communication Design", ("bdes", "graphic")),
                ("PG Diploma in Fashion Design and Business Management", ("pgd", "fashion")),
                ("Diploma in Fashion Business Management", ("dip", "business")),
                ("Visual Communication Course", ("", "visual")),
                ("Fashion-Designing-Courses", ("", "fashion")), ("Student-Inquiry", ("", ""))):
            self.assertEqual(leads.kind(name), want, name)

    def test_clock_of_the_old_server(self):
        with connection.cursor() as c:
            for i in range(100, 125):
                put("leads", pkid=i, created_by="10", created_on="2025-01-01 15:30:00")
                put("lead_activity", pkid=i, lead_id=i, created_on="2025-01-01 10:00:00",
                    activity_remarks="Lead Assigned to User(10)")
            c.execute("DELETE FROM lead_activity WHERE pkid < 100")
        self.run_import()
        self.assertEqual(self.lead(100).created_at.isoformat(), "2025-01-01T04:30:00+00:00")
        self.assertEqual(self.lead(2).created_at.isoformat(), "2025-01-01T04:30:00+00:00")


class RecordTests(ImportCase):
    @classmethod
    def legacy(cls):
        super().legacy()
        LeaveType.objects.create(code="001", name="casual leave", category="LEAVE")
        LeaveType.objects.create(code="002", name="On duty", category="ON_DUTY")
        soon, past = date.today() + timedelta(days=20), "2025-03-03"
        for i, name in ((1, "Casual Leave"), (3, "Visits"), (7, "Permission")):
            put("leave_types", leave_type_id=i, leave_type_name=name)

        def leave(pk, status, start, **kw):
            put("emp_leaves_apply", **{**dict(
                pkid=pk, emp_id="100", leave_fdate=start, leave_tdate=start,
                leave_fdate_session=1, leave_count="0.5", leave_type=1, leave_status=status,
                applied_on="2025-03-01 10:00:00", approved_on="2025-03-02 10:00:00",
                manager_mail="Boss@x.in", other_mail="a@x.in, b@x.in"), **kw})

        leave(1, 2, past)
        leave(2, 1, past)                                       # never decided
        leave(3, 1, str(soon), leave_tdate=str(soon + timedelta(days=1)), leave_count="2",
              leave_fdate_session=2)
        leave(4, 3, past, leave_type=7, leave_fdate_session=4, leave_count="")
        leave(5, 2, past, emp_id="999")
        leave(7, 2, past, leave_type=3, emp_leave_remarks="Mill in Salem")
        leave(6, 2, past, leave_tdate="2025-03-05", leave_count="NaN", leave_fdate_session=2)
        for pk, status, start in ((1, 2, past), (2, 1, past), (3, 1, str(soon))):
            put("student_leaves", pk_id=pk, student_id=1, leave_date=start, status=status,
                leave_edate="0000-00-00", student_remarks="Fever", batch_mentor="m@x.in",
                othermail_1="o@x.in", created_on="2025-03-01 10:00:00")
        put("emp_relieving", pkid=1, emp_pkid=101, remarks="Moving", last_working_date="2025-05-31",
            rltype=1, status=4, created_on="2025-05-01 10:00:00",
            **{f"manager_{n}": "asha@x.in" for n in (1, 2, 3, 4)},
            **{f"created_{n}": f"2025-05-0{n} 10:00:00" for n in (1, 2, 3, 4)})
        put("emp_relieving", pkid=2, emp_pkid=100, last_working_date="2026-05-31", rltype=1,
            status=1, manager_1="x@x.in", manager_2="asha@x.in", created_on="2026-05-01 10:00:00")
        for pk, name, done in ((1, "Call parents", 1), (2, "Call parents", 0), (3, "T" * 250, 0)):
            put("task_master", pkid=pk, task_name=name, task_assign=10, task_enddate="2025-06-01",
                status=done, created_by=11, created_on="2025-05-01 10:00:00")
        for pk, kind, about, spent in (
                (1, 1, "Classes", "2:30"), (2, 2, "Meeting", "1 hr"), (3, 3, "Seminar", "half day"),
                (4, 1, "Classes", "2.5"), (5, 1, "", "")):
            put("faculty_daily_report", pkid=pk, fdid=kind, rep_description=about, rep_hour=spent,
                faculty_id=10, rep_date="2025-07-10" if pk < 5 else "2025-07-11",
                created_on="2025-07-10 18:00:00")
        put("admin_daily_report", pkid=1, user_id=11, rep_date="2025-07-10", slot1="Calls",
            created_on="2025-07-10 18:00:00")
        put("awards_portfolio", pkid=1, studentid=1, batchid=1, awards="Best in show")
        for pk, teacher, subject in ((1, 10, 1), (2, 10, 1), (3, 404, 1)):
            put("instur_program_sem_sub", pk_id=pk, instur_id=teacher, program_id=65, sem_id=1,
                sub_id=subject)

    def of(self, model, table, old):
        return model.objects.get(pk=LegacyMap.objects.get(table=table, legacy_id=old).new_id)

    def test_records(self):
        out = self.run_import()
        one, soon, short = (self.of(LeaveApplication, "emp_leaves_apply", n) for n in (1, 3, 4))
        self.assertEqual((one.employee, one.leave_type.code, one.count, one.status,
                          one.manager_email, one.cc_emails),
                         (self.asha, "001", Decimal("0.5"), 2, "boss@x.in", "a@x.in, b@x.in"))
        self.assertEqual(one.applied_on.isoformat(), "2025-03-01T04:30:00+00:00")
        self.assertEqual((soon.status, soon.count, soon.decided_on), (1, 2, None))
        self.assertEqual((short.leave_type.code, short.count, short.from_session),
                         ("PERMISSION", Decimal("0.5"), 4))
        self.assertEqual(self.of(LeaveApplication, "emp_leaves_apply", 6).count, 3)
        visit = self.of(LeaveApplication, "emp_leaves_apply", 7)
        self.assertEqual((visit.leave_type.code, visit.reason), ("002", "Visits: Mill in Salem"))
        self.assertEqual(LeaveApplication.objects.count(), 5)
        self.assertEqual(
            list(StudentLeaveApplication.objects.order_by("id").values_list("status", flat=True)),
            ["APPROVED", "SUBMITTED"])

        gone, still = (self.of(RelievingApplication, "emp_relieving", n) for n in (1, 2))
        self.assertEqual((gone.status, gone.approvals.filter(status="APPROVED").count()),
                         ("COMPLETED", 4))
        self.assertEqual((still.status, list(still.approvals.values_list("status", "approver"))),
                         ("IN_REVIEW", [("APPROVED", None), ("PENDING", self.asha.pk),
                                        ("PENDING", None), ("PENDING", None)]))
        self.assertEqual(
            sorted(len(n) for n in Task.objects.values_list("name", flat=True)), [12, 14, 200])
        r = FacultyDailyReport.objects.get()
        self.assertEqual((r.faculty, r.academic_description, r.academic_hours,
                          r.non_academic_hours, r.others_hours),
                         (self.asha, "Classes", Decimal("2.5"), 1, 0))
        self.assertEqual(r.others_description, "Seminar\n(Hours as entered: half day)")
        self.assertEqual(AdminDailyReport.objects.get().slot1, "Calls")
        self.assertEqual(ClosingAward.objects.get().awards, "Best in show")
        self.assertEqual(CurriculumMapping.objects.get().instructor, self.asha)
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn("emp_leaves_apply left out: never decided, date has passed", out)
        self.assertIn("everything imported agrees", self.run_import(command="legacy_reconcile"))

    def test_second_import(self):
        self.run_import()
        self.assertIn("Changed since the last import: 0\n", self.run_import())
        AdminDailyReport.objects.create(user=self.staff_login, rep_date=date(2025, 7, 12))
        with connection.cursor() as c:
            c.execute("UPDATE emp_leaves_apply SET leave_status='2' WHERE pkid=3")
            c.execute("UPDATE faculty_daily_report SET rep_hour='3' WHERE pkid IN (1, 4)")
            c.execute("UPDATE emp_relieving SET status=2 WHERE pkid=2")
            put("admin_daily_report", pkid=2, user_id=10, rep_date="2025-07-12", slot1="Old")
            put("admin_daily_report", pkid=3, user_id=11, rep_date="2025-07-10", slot2="More")
        # leave, report, level 2 of the relieving, admin report
        self.assertIn("Changed since the last import: 4\n", self.run_import())
        self.assertEqual(self.of(LeaveApplication, "emp_leaves_apply", 3).status, 2)
        self.assertEqual(FacultyDailyReport.objects.get().academic_hours, 3)
        self.assertEqual(self.of(AdminDailyReport, "admin_daily_report", 1).slot2, "More")
        self.assertIn("A report for this day was written here", self.report())

    def test_hours(self):
        for raw, want in (("2", "2"), ("2.5 hrs", "2.5"), ("1:30", "1.5"), ("45 min", "0.8"),
                          ("2 hrs 30 mins", "2.5"), ("", "0"), ("NA", "0"), ("-", "0"),
                          (".5", "0.5"), (".5 hrs", "0.5"), ("1/2", "0.5"), ("930", None),
                          ("10am-5pm", None), ("Holiday", None)):
            self.assertEqual(records.hours(raw), want and Decimal(want), raw)


class LeftOutTests(RecordTests):
    """Every old row is accounted for, and the rest is readable."""
    test_records = test_second_import = test_hours = None

    @classmethod
    def legacy(cls):
        super().legacy()
        put("leads", pkid=1, name="Zed", phone="9811111111", lead_status_id="1", created_by="10",
            created_on="2025-01-01 10:00:00")
        for pk, lead, note in ((1, 1, "Lead Follow-Up updated"), (2, 9, "Lead Assigned")):
            put("lead_activity", pkid=pk, lead_id=lead, activity_remarks=note,
                created_on="2025-01-01 10:00:00")
        with connection.cursor() as c:
            c.execute("CREATE TABLE instur_batch (pk_id integer, instur_id integer, batch_id "
                      "integer, sub_id integer, entry_uid integer, entry_date text)")
            c.execute("CREATE TABLE mystery (id integer)")
            c.execute("INSERT INTO instur_batch VALUES (1, 10, 1, 77, 10, NULL)")

    def check(self, tables=(), **kw):
        up = self.tmp / "up"
        (up / "student_docs").mkdir(parents=True, exist_ok=True)
        with override_settings(LEGACY_LEFT_OUT_DIR=str(self.tmp / "lists")), \
                patch.object(left_out, "old_tables", lambda: sorted({*TABLES, *tables})):
            out = StringIO()
            call_command("legacy_left_out", files=str(up), stdout=out, **kw)
        return out.getvalue()

    def read(self, key):
        with open(self.tmp / "lists" / f"{key}.csv", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))

    def test_everything_is_explained(self):
        self.run_import()
        before = LegacyMap.objects.count(), FacultyDailyReport.objects.count()
        out = self.check(["instur_batch"])
        self.assertIn("RESULT: every old row is imported, or listed with the reason", out)
        self.assertIn("      none\nWhat another import would add or change now\n      nothing", out)
        for name in ("Nina", "Zed", "Asha", "JDBNG"):
            self.assertNotIn(name, out)                    # this output is pasted into a chat
        self.assertEqual(before, (LegacyMap.objects.count(), FacultyDailyReport.objects.count()))

        [receipt] = self.read("feecollection")
        self.assertEqual((receipt["Receipt no"], receipt["Student"], receipt["Mode"]),
                         ("JDBNG0012-2025", "(enrolment 404 was deleted)", "Credit card"))
        self.assertEqual(receipt["Why it was not brought over"],
                         "Enrolment missing or not imported")
        marks = {r["Old record no"]: r for r in self.read("attendance-master")}
        self.assertEqual((marks["4"]["Student"], marks["4"]["Mark"], marks["4"]["Teacher"]),
                         ("Nina", "Holiday", "Asha Rao"))
        self.assertEqual(marks["6"]["Student"], "(deleted, old no. 99)")
        self.assertEqual(marks["8"]["Date"], "(class 88 was deleted)")
        [leave] = [r for r in self.read("emp-leaves-apply") if r["Old record no"] == "2"]
        self.assertEqual((leave["Employee"], leave["Status"], leave["Leave type"]),
                         ("Asha Rao (JD007)", "Pending", "Casual Leave"))
        self.assertEqual(self.read("instur-batch")[0]["Subject"], "(deleted, old no. 77)")
        self.assertEqual(len(self.read("lead-activity")), 2)
        self.assertEqual({r["Old file"] for r in self.read("files")}, {"1_1.pdf", "x.php"})
        rows = {r["Old table"]: r for r in self.read("overview")}
        # rows 2-4 of the same day went into row 1, row 5 was empty
        r = rows["faculty_daily_report"]
        self.assertEqual([r[k] for k in ("Old rows", "Brought over", "Joined with another row",
                                         "Not brought over")], ["5", "1", "3", "1"])

    def test_problems_are_reported(self):
        self.run_import()
        LegacyMap.objects.filter(table="users", legacy_id=10).update(table="lost")
        Student.objects.filter(student_name="Nina").update(nationality="Edited")
        Attendance.objects.first().delete()
        put("student_remarks", pkid=5, student_id=1, remarks="New this week")
        out = self.check(["mystery"])
        self.assertNotIn("RESULT: every", out)
        self.assertRegex(out, r"student_master +1  nationality")
        self.assertIn("TO LOOK AT: 1 attendance rows waiting", out)
        self.assertIn("1  New or changed in the old ERP: the next import brings it", out)
        with connection.cursor() as c:
            c.execute("INSERT INTO mystery VALUES (1)")
        self.assertIn("TO LOOK AT: 1 old tables nobody decided about", self.check(["mystery"]))

    def test_row_without_a_reason(self):
        self.run_import()
        check = left_out.Check(base.Context(), left_out.before_trial())     # no trial: no reasons
        self.assertEqual(check.missing["feecollection"], {4: "No reason known"})
        self.assertTrue(check.bad["rows without an explanation"])

    def test_only_people_missing_from_the_leads(self):
        with connection.cursor() as c:
            c.execute("CREATE TABLE copy_leads (name text, email text, phone text, city text, "
                      "state text)")
        for name, tel in (("Zed", "+91 98111 11111"), ("New", "9822222222"), ("Junk", "")):
            put("copy_leads", name=name, phone=tel, email="")
        left_out.Writer(self.tmp / "lists").table("copy_leads")
        self.assertEqual([r["Name"] for r in self.read("copy-leads")], ["New", "Junk"])

    def test_own_photo_is_kept(self):
        folder = self.tmp / "up" / "employee_images"
        folder.mkdir(parents=True)
        (folder / "100.jpg").write_bytes(b"\xff\xd8\xff\xe0 old photo")
        with override_settings(MEDIA_ROOT=str(self.tmp / "media")):
            self.asha.photo.save("a.jpg", ContentFile(b"\xff\xd8\xff\xe0"))
            self.run_import(files=str(self.tmp / "up"))
            out = self.check()
        self.assertIn("1  The new ERP has its own file, which was kept", out)
        self.assertNotIn("PROBLEM", out)

    def test_passwords_are_never_written(self):
        with override_settings(LEGACY_LEFT_OUT_DIR=str(self.tmp / "lists")):
            left_out.Writer(self.tmp / "lists").table("users", {11: "x"})
        [user] = self.read("users")
        self.assertEqual(user["user_name"], "vikram")
        self.assertNotIn("oldpw", user.values())


class CleaningTests(TestCase):
    def test_values(self):
        for raw, want in (("O+ve", "O+"), ("o -ve ", "O-"), ("0+VE", "O+"), ("A1B+", "AB+"),
                          ("O-positive", "O+"), ("AB Negative ", "AB-"), ("B ve+", "B+"),
                          ("O+ positive ", "O+"), ("AB", ""), ("NA", ""), ("....", ""),
                          ("O Postive", "O+")):
            self.assertEqual(base.blood(raw), want, raw)
        for raw, want in (("9876543210", "+919876543210"), ("09876543210", "+919876543210"),
                          ("919876543210", "+919876543210"), ("12", ""), (None, "")):
            self.assertEqual(base.phone(raw), want, raw)
        for raw, want in (("NaN", 0), ("Infinity", 0), ("x", 0), (None, 0), ("2.5", Decimal("2.5"))):
            self.assertEqual(base.money(raw), want, raw)
        self.assertIsNone(base.day("0000-00-00"))
        self.assertEqual(base.moment("2025-07-01 10:00:00").isoformat(), "2025-07-01T10:00:00+05:30")
        self.assertEqual(base.day("2025-07-01 10:00:00"), date(2025, 7, 1))
        self.assertEqual(base.email(" A B@x.in "), "ab@x.in")
        self.assertEqual(base.email("none"), "")

    def test_long_text_is_cut_and_reported(self):
        ctx = base.Context()
        ctx.create("x", [(5, User(username="u" * 70, email="u@x.in", password="!"))])
        self.assertEqual(User.objects.get().username, "u" * 64)
        self.assertEqual(ctx.warnings[0][1:4], ("x", 5, "username cut to 64 characters"))

    def test_unique_is_as_strict_as_mysql(self):
        u = base.Unique(["José"])
        self.assertEqual(u.take("JOSE ", 7, 30), "JOSE-7")
        self.assertEqual(u.take("jose", 7, 30), "jose-7-2")
        self.assertEqual(u.take("", 8, 30), "8")
