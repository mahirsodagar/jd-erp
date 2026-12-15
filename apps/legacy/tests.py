"""Import of the old PHP ERP: a small copy of the old tables is built in
the test database and imported. `rows()` is pointed at that database."""

import tempfile
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.admissions.models import Enrollment, Student, StudentDocument
from apps.employees.models import Department, Designation, Employee
from apps.fees.models import Concession, FeeReceipt, Installment
from apps.fees.services.balance import enrollment_balance
from apps.fees.services.receipt_no import generate_receipt_no
from apps.master.models import (
    AcademicYear, Batch, Campus, City, FeeTemplate, Institute, Program, State, Subject,
)

from .importer import base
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

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        p = patch.object(base, "ALIAS", "default")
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
