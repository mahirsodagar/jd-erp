"""Student leave shows under the bell: applied → batch mentor,
approved / rejected → the student. The applied e-mail still goes out."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.admissions.models import Student
from apps.master.models import AcademicYear, Campus, Institute, Program
from apps.notifications.models import InAppNotification
from apps.student_leaves import services


class StudentLeaveBellTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.mentor = User.objects.create_user(
            username="mentor", email="mentor@example.com", password="x")
        cls.login = User.objects.create_user(
            username="asha", email="asha@example.com", password="x")
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        cls.student = Student.objects.create(
            application_form_id="AF-1", student_name="Asha",
            student_email="asha@example.com", gender="F", dob="2000-01-01",
            nationality="INDIAN", category="GENERAL", institute=inst,
            campus=campus,
            program=Program.objects.create(
                name="B.Des", code="BDES", institute=inst),
            academic_year=AcademicYear.objects.create(
                code="26-27", start_date=date(2026, 6, 1),
                end_date=date(2027, 5, 31)),
            user_account=cls.login,
        )

    def setUp(self):
        p = patch("apps.student_leaves.notifications.queue_notification")
        self.mail = p.start()
        self.addCleanup(p.stop)

    def _apply(self, mentor="Mentor@example.com"):
        with self.captureOnCommitCallbacks(execute=True):
            return services.apply_leave(
                student=self.student, leave_date=date(2026, 12, 21),
                leave_edate=date(2026, 12, 22), student_remarks="fever",
                batch_mentor_email=mentor)

    def _decide(self, app, decision, remarks=""):
        with self.captureOnCommitCallbacks(execute=True):
            services.decide_leave(application=app, decision=decision,
                                  remarks=remarks, decided_by=self.mentor)

    def test_apply_rings_and_mails_the_batch_mentor(self):
        self._apply()
        n = InAppNotification.objects.get()
        self.assertEqual((n.recipient, n.kind, n.link),
                         (self.mentor, "LEAVE", "/student-leaves"))
        self.assertIn("Asha", n.title)
        self.assertIn("21-12-2026 to 22-12-2026 (2 days)", n.body)
        self.assertEqual(self.mail.call_args.kwargs["recipient"],
                         "Mentor@example.com")

    def test_mentor_without_login_still_gets_the_mail(self):
        self._apply(mentor="outside@example.com")
        self.assertFalse(InAppNotification.objects.exists())
        self.mail.assert_called_once()

    def test_decisions_ring_the_student(self):
        for decision, title in (("APPROVED", "Leave approved"),
                                ("REJECTED", "Leave rejected")):
            with self.subTest(decision):
                app = self._apply()
                InAppNotification.objects.all().delete()
                self._decide(app, decision, "noted")
                n = InAppNotification.objects.get()
                self.assertEqual((n.recipient, n.title, n.link),
                                 (self.login, title, "/portal/leaves"))
                self.assertIn("noted", n.body)
                app.delete()
