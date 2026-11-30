"""Lead User Report + Feedback Report (legacy reports.php tabs)."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.leads.models import Lead, LeadFollowup
from apps.master.models import Campus, Institute, LeadSource, Program

User = get_user_model()


class UserFeedbackReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Bengaluru", code="BLR")
        program = Program.objects.create(name="B.Des", code="BDES", institute=inst)
        cls.web = LeadSource.objects.create(name="Website", slug="website")
        cls.walk = LeadSource.objects.create(name="Walk-in", slug="walkin")
        cls.admin = User.objects.create_superuser(username="root", email="r@jd.test", password="x")
        cls.c1 = User.objects.create_user(username="c1", email="c1@jd.test", password="x")
        cls.c2 = User.objects.create_user(username="c2", email="c2@jd.test", password="x")

        def lead(name, source):
            return Lead.objects.create(
                name=name, email=f"{name}@e.com", phone="99", phone_normalized="99",
                campus=campus, program=program, source=source, assign_to=cls.c1)
        l1, l2 = lead("A", cls.web), lead("B", cls.walk)
        LeadFollowup.objects.create(lead=l1, followup_type="phone_call", created_by=cls.c1,
                                    outcome_category="COLD", outcome_disposition="feels Fees is high",
                                    notes="x", next_followup_date=date.today())
        LeadFollowup.objects.create(lead=l1, followup_type="phone_call", created_by=cls.c2,
                                    outcome_category="HOT", outcome_disposition="Campus visit done")
        LeadFollowup.objects.create(lead=l2, followup_type="email", created_by=cls.c1,
                                    outcome_category="COLD", outcome_disposition="Distance is far")

    def _c(self):
        c = APIClient()
        c.force_authenticate(self.admin)
        return c

    def test_user_report_rows_and_filters(self):
        c = self._c()
        r = c.get(reverse("report-user"), {"period": "7d"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data["rows"]), 3)
        r = c.get(reverse("report-user"), {"period": "7d", "counsellor": self.c2.id})
        self.assertEqual([x["created_by_name"] for x in r.data["rows"]], ["c2"])
        r = c.get(reverse("report-user"), {"period": "7d", "outcome": "cold", "source": self.walk.id})
        self.assertEqual([x["lead_name"] for x in r.data["rows"]], ["B"])
        r = c.get(reverse("report-user"), {"period": "7d", "output": "csv"})
        self.assertIn("Lead_User_Report.csv", r["Content-Disposition"])

    def test_feedback_report_groups_by_outcome(self):
        c = self._c()
        r = c.get(reverse("report-feedback"), {"period": "7d"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["total"], 3)
        self.assertEqual(r.data["rows"][0]["category"], "COLD")
        self.assertEqual(r.data["rows"][0]["count"], 2)
        self.assertEqual(len(r.data["rows"][0]["dispositions"]), 2)
        r = c.get(reverse("report-feedback"), {"period": "7d", "source": self.web.id})
        self.assertEqual(r.data["total"], 2)

    def test_keys_required(self):
        u = User.objects.create_user(username="plain", email="p@jd.test", password="x")
        c = APIClient()
        c.force_authenticate(u)
        self.assertEqual(c.get(reverse("report-user")).status_code, 403)
        self.assertEqual(c.get(reverse("report-feedback")).status_code, 403)
