"""Student change history: who is recorded, what is shown, to whom."""

from datetime import date, timedelta
from importlib import import_module

from auditlog.models import LogEntry
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.admissions.models import Enrollment, Student
from apps.fees.models import FeeReceipt, Installment
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Semester,
)
from apps.roles.models import Permission, Role

User = get_user_model()


class StudentHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        institute = Institute.objects.create(name="JDIFT", code="JDIFT")
        cls.campus = Campus.objects.create(name="Main", code="MAIN")
        cls.program = Program.objects.create(
            name="B.Des", code="BDES", institute=institute)
        cls.year = AcademicYear.objects.create(
            code="26-27", start_date=date(2026, 6, 1),
            end_date=date(2027, 5, 31))
        cls.sem = Semester.objects.create(name="Sem 1", number=1)
        cls.batch = Batch.objects.create(
            name="BD-1", program=cls.program, campus=cls.campus,
            academic_year=cls.year)

        def student(form_id):
            return Student.objects.create(
                application_form_id=form_id, student_name="Stu", dob="2000-01-01",
                institute=institute, campus=cls.campus, program=cls.program,
                academic_year=cls.year, student_mobile="+919900112233",
                student_email="s@example.com")
        cls.student = student("AF-1")
        cls.other = student("AF-2")
        cls.admin = User.objects.create_superuser(
            username="admin", password="x", email="a@example.com",
            full_name="Asha Admin")

    def _client(self, user):
        # A real token: force_authenticate would skip the class under test.
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")
        return c

    def _staff(self, *keys):
        user = User.objects.create_user(
            username="staff", password="x", email="st@example.com")
        role = Role.objects.create(name="Staff role")
        for k in ("admissions.student.view", *keys):
            role.permissions.add(Permission.objects.get_or_create(
                key=k, defaults={"module": "admissions", "label": k})[0])
        user.roles.add(role)
        user.campuses.add(self.campus)
        return user

    def _history(self, user=None, **params):
        r = self._client(user or self.admin).get(
            reverse("student-history", args=[self.student.pk]), params)
        self.assertEqual(r.status_code, 200, r.content)
        return r.data

    def _enroll(self, student=None):
        return Enrollment.objects.create(
            student=student or self.student, program=self.program,
            semester=self.sem, campus=self.campus, batch=self.batch,
            academic_year=self.year, status=Enrollment.Status.ACTIVE)

    def test_edit_names_the_logged_in_user(self):
        url = reverse("student-detail", args=[self.student.pk])
        r = self._client(self.admin).patch(
            url, {"father_name": "Ravi", "gender": "M"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["updated_by_name"], "Asha Admin")
        self.assertEqual(
            LogEntry.objects.get_for_object(self.student).first().actor,
            self.admin)

        row = self._history()["results"][0]
        self.assertEqual(row["title"], "Student record changed")
        self.assertEqual(row["actor_name"], "Asha Admin")
        self.assertEqual(
            {c["field"]: (c["old"], c["new"]) for c in row["changes"]},
            {"father_name": ("", "Ravi"), "gender": ("", "Male")})

    def test_actor_does_not_leak_into_the_next_request(self):
        self._client(self.admin).get(
            reverse("student-detail", args=[self.student.pk]))
        self.student.father_name = "X"
        self.student.save()
        self.assertIsNone(
            LogEntry.objects.get_for_object(self.student).first().actor)

    def test_covers_enrollment_and_fees_even_deleted_ones(self):
        enr = self._enroll()
        inst = Installment.objects.create(
            enrollment=enr, sequence=1, due_date=date(2026, 7, 1), amount=100)
        FeeReceipt.objects.create(
            receipt_no="R-1", enrollment=enr, basic_fee=100, amount=100,
            payment_mode="CASH", received_date=date(2026, 7, 1),
            received_by=self.admin)
        inst.delete()
        enr.status = Enrollment.Status.DROPPED
        enr.save()
        # Another student's rows never show up.
        self._enroll(self.other)

        rows = self._history(page_size=50)["results"]
        self.assertEqual(
            sorted(r["title"] for r in rows),
            ["Enrollment added", "Enrollment changed", "Fee receipt added",
             "Installment added", "Installment deleted",
             "Student record added"])
        by = {r["title"]: r for r in rows}
        change = by["Enrollment changed"]["changes"][0]
        self.assertEqual((change["old"], change["new"]), ("Active", "Dropped"))
        # Logged without an actor: falls back to the row's own column.
        self.assertEqual(by["Fee receipt added"]["actor_name"], "Asha Admin")

        fees = self._history(category="fees")
        self.assertEqual(fees["count"], 3)

    def test_sections_and_values_follow_permissions(self):
        self._enroll()
        self.student.father_name = "Ravi"
        self.student.save()
        data = self._history(self._staff())
        self.assertEqual([c["key"] for c in data["categories"]], ["details"])
        self.assertEqual({r["category"] for r in data["results"]}, {"details"})
        change = data["results"][0]["changes"][0]
        self.assertTrue(change["hidden"])
        self.assertNotIn("Ravi", str(data))

    def test_portal_password_is_never_logged(self):
        before = LogEntry.objects.count()
        self.student.portal_password = "Secret#123"
        self.student.save()
        self.assertEqual(LogEntry.objects.count(), before)
        self.student.student_name = "Renamed"
        self.student.portal_password = "Secret#456"
        self.student.save()
        entry = LogEntry.objects.get_for_object(self.student).first()
        self.assertIn("student_name", entry.changes)
        self.assertNotIn("portal_password", entry.changes)
        # The readable copy staff rely on is untouched.
        self.student.refresh_from_db()
        self.assertEqual(self.student.portal_password, "Secret#456")

    def test_old_logged_passwords_are_removed_by_the_migration(self):
        rows = [
            (self.student, "portal_password"), (self.admin, "visible_password"),
        ]
        entries = []
        for obj, field in rows:
            entry = LogEntry.objects.get_for_object(obj).first()
            entry.action = LogEntry.Action.UPDATE
            entry.changes = {field: ["Old#1", "New#2"], "email": ["a", "b"]}
            entry.save()
            entries.append((entry, field))
        migration = import_module(
            "apps.admissions.migrations.0020_scrub_logged_passwords")
        for _ in range(2):  # safe to run again
            migration.scrub(apps, connection.schema_editor())
        for entry, field in entries:
            entry.refresh_from_db()
            self.assertEqual(entry.changes, {
                field: ["[removed]", "[removed]"], "email": ["a", "b"]})
        data = self._history()
        self.assertNotIn("New#2", str(data))
        hidden = {c["field"]: c["hidden"]
                  for c in data["results"][0]["changes"]}
        self.assertTrue(hidden["portal_password"])

    def test_other_campus_staff_refused(self):
        user = self._staff()
        user.campuses.clear()
        r = self._client(user).get(
            reverse("student-history", args=[self.student.pk]))
        self.assertEqual(r.status_code, 403)

    def test_bookkeeping_only_update_is_left_out(self):
        self.student.updated_by = self.admin
        self.student.save()
        self.assertEqual(self._history()["count"], 1)

    def test_rows_older_than_the_record_belong_to_a_reused_id(self):
        LogEntry.objects.get_for_object(self.student).update(
            timestamp=self.student.created_on - timedelta(days=1))
        self.assertEqual(self._history()["count"], 0)
