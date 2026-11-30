"""Follow-up Report: own key, All-Leads scoping, closed leads hidden."""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.leads.models import Lead, LeadFollowup
from apps.master.models import Campus, Institute, LeadSource, Program
from apps.roles.models import Permission, Role

User = get_user_model()


def _user(name, *keys):
    u = User.objects.create_user(username=name, email=f"{name}@jd.test", password="x")
    if keys:
        role = Role.objects.create(name=f"T-{name}")
        for k in keys:
            p, _ = Permission.objects.get_or_create(
                key=k, defaults={"module": "leads", "label": k})
            role.permissions.add(p)
        u.roles.add(role)
    return u


class FollowupReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        cls.campus = Campus.objects.create(name="Bengaluru", code="BLR")
        cls.program = Program.objects.create(name="B.Des", code="BDES", institute=inst)
        cls.source = LeadSource.objects.create(name="Website", slug="website")

        cls.c1 = _user("c1", "leads.followup.report")
        cls.c2 = _user("c2", "leads.followup.report")
        cls.manager = _user("mgr", "leads.followup.report", "leads.lead.view_all")
        cls.nobody = _user("nobody")

        today = date.today()
        cls.l1 = cls._lead("Asha", "9900000001", cls.c1)
        cls.l2 = cls._lead("Bina", "9900000002", cls.c2)
        cls.closed = cls._lead("Chitra", "9900000003", cls.c1, status=Lead.Status.ENROLLED)
        LeadFollowup.objects.create(lead=cls.l1, followup_type="phone_call",
                                    outcome_category="WARM", notes="call back",
                                    next_followup_date=today, created_by=cls.c1)
        LeadFollowup.objects.create(lead=cls.l2, followup_type="phone_call",
                                    outcome_category="HOT", notes="visit",
                                    next_followup_date=today + timedelta(days=1),
                                    created_by=cls.c2)
        LeadFollowup.objects.create(lead=cls.closed, followup_type="phone_call",
                                    outcome_category="ENROLLED", notes="paid",
                                    next_followup_date=today, created_by=cls.c1)

    @classmethod
    def _lead(cls, name, phone, owner, status=Lead.Status.NEW_LEAD):
        return Lead.objects.create(
            name=name, email=f"{name.lower()}@e.com", phone=phone,
            phone_normalized=phone, campus=cls.campus, program=cls.program,
            source=cls.source, assign_to=owner, status=status,
        )

    def _get(self, user, **params):
        c = APIClient()
        c.force_authenticate(user)
        return c.get(reverse("report-followups"), params)

    def test_needs_the_report_key(self):
        self.assertEqual(self._get(self.nobody).status_code, 403)

    def test_counsellor_sees_own_leads_manager_sees_all(self):
        mine = self._get(self.c1).data
        self.assertEqual([r["lead_name"] for r in mine], ["Asha"])
        everything = self._get(self.manager).data
        self.assertEqual(sorted(r["lead_name"] for r in everything), ["Asha", "Bina"])

    def test_closed_leads_hidden_unless_asked(self):
        names = [r["lead_name"] for r in self._get(self.manager, include_closed="1").data]
        self.assertIn("Chitra", names)

    def test_filters(self):
        today = date.today().isoformat()
        r = self._get(self.manager, next_date=today).data
        self.assertEqual([x["lead_name"] for x in r], ["Asha"])
        r = self._get(self.manager, q="9900000002").data
        self.assertEqual([x["lead_name"] for x in r], ["Bina"])
        r = self._get(self.manager, q=str(self.l1.id)).data
        self.assertEqual([x["lead_name"] for x in r], ["Asha"])
        r = self._get(self.manager, outcome="hot").data
        self.assertEqual([x["lead_name"] for x in r], ["Bina"])
        r = self._get(self.manager, counsellor=self.c2.id).data
        self.assertEqual([x["lead_name"] for x in r], ["Bina"])

    def test_csv_and_due_today(self):
        c = APIClient()
        c.force_authenticate(self.manager)
        r = c.get(reverse("report-followups"), {"output": "csv"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Followup_Report.csv", r["Content-Disposition"])
        r = c.get(reverse("report-followups-due-today"))
        self.assertEqual(r.data, {"count": 1})  # Asha today; Chitra is closed
        c.force_authenticate(self.c2)
        self.assertEqual(c.get(reverse("report-followups-due-today")).data, {"count": 0})
