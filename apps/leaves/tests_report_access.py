"""An ordinary employee (Faculty role) can use their own leaves but not
the campus-wide leave report."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.leaves.models import LeaveApplication, LeaveType
from apps.master.models import Campus, Institute
from apps.relieving.tests_notifications import make_employee
from apps.roles.seed import (
    FACULTY_PERMISSION_KEYS, seed_faculty_role, seed_permissions,
)

User = get_user_model()

REPORT = "/api/leaves/reports/summary/?start_date=2026-06-01&end_date=2027-05-31"


class FacultyLeaveReportAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed_permissions()
        faculty = seed_faculty_role()
        institute = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        cls.user = User.objects.create_user(
            username="asha", email="asha@e.com", password="x",
        )
        cls.user.roles.add(faculty)
        cls.user.campuses.add(campus)
        make_employee("ASHA", institute=institute, campus=campus,
                      user_account=cls.user)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_baseline_does_not_include_the_report(self):
        self.assertNotIn("leaves.report.view", FACULTY_PERMISSION_KEYS)

    def test_faculty_cannot_open_the_report(self):
        self.assertEqual(self.client.get(REPORT).status_code, 403)

    def test_faculty_still_has_self_service_leaves(self):
        for url in ("/api/leaves/applications/dashboard/",
                    "/api/leaves/applications/balances/"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, (url, r.content))


class LeaveReportSearchTests(TestCase):
    """`?search=` narrows the report (and its CSV) to one person."""

    @classmethod
    def setUpTestData(cls):
        institute = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        cls.admin = User.objects.create_superuser("hr", "hr@e.com", "x")
        kind = LeaveType.objects.create(code="CL", name="Casual")
        for code, family in (("ASHA", "Rao"), ("RAVI", "Rao")):
            LeaveApplication.objects.create(
                employee=make_employee(code, institute=institute, campus=campus,
                                       family_name=family),
                leave_type=kind, from_date="2026-07-01", to_date="2026-07-01",
                from_session=2, count=1, reason="x", manager_email="m@e.com",
            )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _codes(self, search):
        r = self.client.get(REPORT, {"search": search, "page": 1,
                                     "start_date": "2026-06-01",
                                     "end_date": "2027-05-31"})
        self.assertEqual(r.status_code, 200, r.content)
        return sorted(x["emp_code"] for x in r.data["results"])

    def test_search_by_name_or_code(self):
        self.assertEqual(self._codes("rao"), ["ASHA", "RAVI"])
        self.assertEqual(self._codes("asha rao"), ["ASHA"])
        self.assertEqual(self._codes("RAVI"), ["RAVI"])
        self.assertEqual(self._codes("nobody"), [])

    def test_csv_follows_the_search(self):
        r = self.client.get(REPORT, {"search": "asha", "output": "csv",
                                     "start_date": "2026-06-01",
                                     "end_date": "2027-05-31"})
        text = r.content.decode("utf-8")
        self.assertIn("ASHA", text)
        self.assertNotIn("RAVI", text)
