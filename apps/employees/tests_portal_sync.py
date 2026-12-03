"""Employee master → portal User sync (2026-12-03).

Editing email_primary (or the name) on Employee master must reach the
linked `User`, so login-by-email and Admin › Users show the new address.
An address another login already holds is refused up front, since
`User.email` is unique.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.employees.services import provision_portal_user
from apps.master.models import Campus, Institute
from apps.relieving.tests_notifications import make_employee

User = get_user_model()


class PortalSyncTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        institute = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        cls.emp = make_employee("ASHA", institute=institute, campus=campus)
        cls.user, _ = provision_portal_user(employee=cls.emp)
        cls.other = make_employee("RAVI", institute=institute, campus=campus)
        provision_portal_user(employee=cls.other)
        cls.admin = User.objects.create_superuser(
            username="admin", email="a@e.com", password="x",
        )

    def _patch(self, body):
        c = APIClient()
        c.force_authenticate(user=self.admin)
        return c.patch(f"/api/employees/{self.emp.id}/", body, format="json")

    def test_email_and_name_change_reach_the_user(self):
        r = self._patch({"email_primary": "asha.new@jdinstitute.edu.in",
                         "family_name": "Rao"})
        self.assertEqual(r.status_code, 200, r.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "asha.new@jdinstitute.edu.in")
        self.assertEqual(self.user.full_name, "Asha Rao")

    def test_email_held_by_another_login_is_refused(self):
        r = self._patch({"email_primary": "RAVI@jdinstitute.edu.in"})
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("email_primary", r.json())
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "asha@jdinstitute.edu.in")

    def test_own_address_in_another_case_is_fine(self):
        r = self._patch({"email_primary": "Asha@jdinstitute.edu.in"})
        self.assertEqual(r.status_code, 200, r.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "Asha@jdinstitute.edu.in")

    def test_employee_without_account_is_untouched(self):
        c = APIClient()
        c.force_authenticate(user=self.admin)
        self.other.user_account = None
        self.other.save(update_fields=["user_account"])
        r = c.patch(f"/api/employees/{self.other.id}/",
                    {"email_primary": "ravi2@jdinstitute.edu.in"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
