"""Installment-due reminders: the cron command fires SMS *and* e-mail to
the student and the parent, skips paid rows, and copes with missing
contact details."""

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.admissions.models import Enrollment, Student
from apps.fees.models import FeeReceipt, Installment
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Semester,
)
from apps.notifications.models import NotificationDispatchLog

STUDENT_EMAIL = "fees.installment_due_student.email"
PARENT_EMAIL = "fees.installment_due_parent.email"


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    FEE_RECEIPT_CAMPUS_INBOXES={"BLR": "receipts-blr@example.com"},
)
class InstallmentDueReminderTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.inst = Institute.objects.create(name="JD School of Design", code="JDSD")
        cls.campus = Campus.objects.create(name="Bengaluru", code="BLR")
        cls.year = AcademicYear.objects.create(
            code="2026-27", start_date=date(2026, 6, 1), end_date=date(2027, 5, 31),
        )
        cls.sem = Semester.objects.create(number=1, name="Sem 1")
        cls.program = Program.objects.create(
            name="B.Des Fashion", code="BDF", institute=cls.inst,
        )
        cls.batch = Batch.objects.create(
            name="BDF-26", campus=cls.campus, program=cls.program,
            academic_year=cls.year,
        )

    def _enroll(self, **student_kw):
        defaults = dict(
            student_name="Asha Rao", gender="F", dob=date(2006, 1, 1),
            nationality="INDIAN", institute=self.inst, campus=self.campus,
            program=self.program, academic_year=self.year,
            student_mobile="9000000000", father_mobile="9000000001",
            student_email="asha@example.com",
            father_email="father@example.com", mother_email="mother@example.com",
            registration_number="JDB26F0001",
        )
        defaults.update(student_kw)
        student = Student.objects.create(**defaults)
        return Enrollment.objects.create(
            student=student, program=self.program, semester=self.sem,
            campus=self.campus, batch=self.batch, academic_year=self.year,
            status=Enrollment.Status.ACTIVE,
        )

    def _installment(self, enrollment, *, days=7, seq=2, amount="25000"):
        return Installment.objects.create(
            enrollment=enrollment, sequence=seq,
            due_date=timezone.localdate() + timedelta(days=days),
            amount=Decimal(amount),
        )

    def _run(self, *args):
        out = StringIO()
        call_command("notify_installments_due", *args, stdout=out)
        return out.getvalue()

    def _email_logs(self, key):
        return list(NotificationDispatchLog.objects.filter(template_key=key))

    def test_fires_student_and_parent_email_with_the_sms(self):
        inst = self._installment(self._enroll())
        self._run("--days", "7")

        student = self._email_logs(STUDENT_EMAIL)
        parent = self._email_logs(PARENT_EMAIL)
        self.assertEqual(len(student), 1)
        self.assertEqual(len(parent), 1)
        self.assertEqual(student[0].recipient, "asha@example.com")
        self.assertEqual(parent[0].recipient, "father@example.com")
        self.assertEqual(student[0].status, NotificationDispatchLog.Status.SENT)
        self.assertEqual(parent[0].status, NotificationDispatchLog.Status.SENT)

        # Variables are filled from the installment.
        due = inst.due_date.strftime("%d %b %Y")
        self.assertIn("2nd Installment", student[0].subject)
        self.assertIn("25000", student[0].subject)
        self.assertIn(due, student[0].body)
        self.assertIn("Dear Asha Rao", student[0].body)
        self.assertIn("B.Des Fashion", student[0].body)
        self.assertIn("Dear Parent", parent[0].body)
        self.assertIn("Asha Rao", parent[0].body)
        self.assertIn("JDB26F0001", parent[0].body)

        # The SMS legs were attempted too (logged even without a template row).
        self.assertTrue(NotificationDispatchLog.objects.filter(
            template_key="fees.installment_due_student.sms").exists())
        self.assertTrue(NotificationDispatchLog.objects.filter(
            template_key="fees.installment_due_parent.sms").exists())

        # Replies land with the campus receipts inbox.
        sent = [m for m in mail.outbox if m.to == ["asha@example.com"]]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].reply_to, ["receipts-blr@example.com"])

    def test_parent_email_falls_back_to_mother(self):
        self._installment(self._enroll(father_email=""))
        self._run("--days", "7")
        parent = self._email_logs(PARENT_EMAIL)
        self.assertEqual(len(parent), 1)
        self.assertEqual(parent[0].recipient, "mother@example.com")

    def test_no_parent_email_skips_only_that_leg(self):
        self._installment(self._enroll(father_email="", mother_email=""))
        self._run("--days", "7")
        self.assertEqual(len(self._email_logs(STUDENT_EMAIL)), 1)
        self.assertEqual(len(self._email_logs(PARENT_EMAIL)), 0)

    def test_paid_installment_sends_nothing(self):
        enrollment = self._enroll()
        inst = self._installment(enrollment)
        FeeReceipt.objects.create(
            receipt_no="R-1", enrollment=enrollment, installment=inst,
            basic_fee=Decimal("25000"), amount=Decimal("25000"),
            payment_mode=FeeReceipt.PaymentMode.CASH,
            received_date=timezone.localdate(),
        )
        out = self._run("--days", "7")
        self.assertIn("paid_skip=1", out)
        # Only the receipt's own payment-confirmation SMS exists; no reminder.
        self.assertFalse(NotificationDispatchLog.objects.filter(
            template_key__startswith="fees.installment_due_").exists())

    def test_only_installments_in_the_window_match(self):
        self._installment(self._enroll(), days=3)
        self._run("--days", "7")
        self.assertEqual(NotificationDispatchLog.objects.count(), 0)
        self._run("--days", "3")
        self.assertEqual(len(self._email_logs(STUDENT_EMAIL)), 1)

    @override_settings(FEE_DUE_REMINDER_DAYS=[7, 3, 1, 0])
    def test_default_run_covers_every_configured_window(self):
        enrollment = self._enroll()
        for seq, days in enumerate((7, 3, 1, 0, 5), start=1):
            self._installment(enrollment, seq=seq, days=days)
        out = self._run()  # no --days → settings windows
        logs = self._email_logs(STUDENT_EMAIL)
        # 7, 3, 1 and 0 fire; the 5-day row is outside every window.
        self.assertEqual(len(logs), 4)
        self.assertIn("TOTAL windows=[7, 3, 1, 0]", out)
        self.assertIn("fired=4", out)
        due_dates = {timezone.localdate() + timedelta(days=d) for d in (7, 3, 1, 0)}
        self.assertEqual(
            {inst.due_date for inst in Installment.objects.filter(
                id__in=[l.object_id for l in logs])},
            due_dates,
        )
        # SMS legs fired for the same four rows.
        self.assertEqual(NotificationDispatchLog.objects.filter(
            template_key="fees.installment_due_student.sms").count(), 4)

    def test_days_accepts_comma_list_and_repeats(self):
        enrollment = self._enroll()
        self._installment(enrollment, seq=1, days=3)
        self._installment(enrollment, seq=2, days=1)
        self._installment(enrollment, seq=3, days=7)
        self._run("--days", "3,1")
        self.assertEqual(len(self._email_logs(STUDENT_EMAIL)), 2)
        NotificationDispatchLog.objects.all().delete()
        self._run("--days", "7", "--days", "1")
        self.assertEqual(len(self._email_logs(STUDENT_EMAIL)), 2)

    def test_bad_days_value_is_rejected(self):
        from django.core.management import CommandError
        with self.assertRaises(CommandError):
            self._run("--days", "soon")
        with self.assertRaises(CommandError):
            self._run("--days", "-1")

    def test_dry_run_sends_nothing(self):
        self._installment(self._enroll())
        out = self._run("--days", "7", "--dry-run")
        self.assertIn("would-fire", out)
        self.assertIn("asha@example.com", out)
        self.assertEqual(NotificationDispatchLog.objects.count(), 0)
