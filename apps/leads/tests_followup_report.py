"""Follow-up Report: own key, All-Leads scoping, closed leads hidden."""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.tests_electives import make_faculty
from apps.leads.models import Counsellor, Lead, LeadFollowup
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

        cls.c1 = cls._counsellor("c1", inst)
        cls.c2 = cls._counsellor("c2", inst)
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
    def _counsellor(cls, name, institute):
        """A user with the report key who is on the Counsellors list."""
        user = _user(name, "leads.followup.report")
        emp = make_faculty(code=name.upper(), name=name, campus=cls.campus,
                           institute=institute)
        emp.user_account = user
        emp.save(update_fields=["user_account"])
        Counsellor.objects.create(employee=emp)
        return user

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
        # The banner is for the counsellor who owns the lead: the manager
        # holds view_all but no leads, so sees nothing to do today.
        r = c.get(reverse("report-followups-due-today"))
        self.assertEqual(r.data, {"count": 0})
        c.force_authenticate(self.c1)
        self.assertEqual(c.get(reverse("report-followups-due-today")).data,
                         {"count": 1})  # Asha today; Chitra is closed
        c.force_authenticate(self.c2)
        self.assertEqual(c.get(reverse("report-followups-due-today")).data, {"count": 0})

    def test_later_followup_supersedes_todays(self):
        """Asha was due today, but a newer follow-up pushed her to next
        week: she drops out of today's list and the banner count."""
        today = date.today()
        LeadFollowup.objects.create(lead=self.l1, followup_type="phone_call",
                                    outcome_category="WARM", notes="busy, next week",
                                    next_followup_date=today + timedelta(days=7),
                                    created_by=self.c1)
        r = self._get(self.manager, next_date=today.isoformat()).data
        self.assertEqual([x["lead_name"] for x in r], [])
        r = self._get(self.manager,
                      next_date=(today + timedelta(days=7)).isoformat()).data
        self.assertEqual([x["lead_name"] for x in r], ["Asha"])
        # Without a date the report is the call list, not the history:
        # one row per lead, its current next date.
        r = self._get(self.c1).data
        self.assertEqual([(x["lead_name"], x["next_followup_date"]) for x in r],
                         [("Asha", today + timedelta(days=7))])
        c = APIClient()
        c.force_authenticate(self.c1)
        self.assertEqual(c.get(reverse("report-followups-due-today")).data, {"count": 0})

    def test_undated_outcome_followup_does_not_hide_the_dated_one(self):
        """A status change logs an outcome-only follow-up (no next date);
        the lead stays due on the date its real follow-up set."""
        today = date.today()
        LeadFollowup.objects.create(lead=self.l1, followup_type="other",
                                    outcome_category="WARM", notes="status → contacted",
                                    created_by=self.c1)
        r = self._get(self.c1, next_date=today.isoformat()).data
        self.assertEqual([x["lead_name"] for x in r], ["Asha"])
        c = APIClient()
        c.force_authenticate(self.c1)
        self.assertEqual(c.get(reverse("report-followups-due-today")).data, {"count": 1})

    def test_past_due_dates_hidden_without_a_date_filter(self):
        """Only today-or-later shows by default; a past date still answers
        to an explicit `next_date`."""
        yesterday = date.today() - timedelta(days=1)
        l3 = self._lead("Deepa", "9900000004", self.c1)
        LeadFollowup.objects.create(lead=l3, followup_type="phone_call",
                                    outcome_category="WARM", notes="missed",
                                    next_followup_date=yesterday, created_by=self.c1)
        self.assertEqual([x["lead_name"] for x in self._get(self.c1).data], ["Asha"])
        r = self._get(self.c1, next_date=yesterday.isoformat()).data
        self.assertEqual([x["lead_name"] for x in r], ["Deepa"])

    def test_banner_is_for_counsellors_only(self):
        """An admin / manager holding the key gets 0 even with a lead
        due today parked on them — only a listed counsellor sees it."""
        today = date.today()
        held = self._lead("Esha", "9900000005", self.manager)
        LeadFollowup.objects.create(lead=held, followup_type="phone_call",
                                    outcome_category="WARM", notes="call",
                                    next_followup_date=today, created_by=self.manager)
        c = APIClient()
        c.force_authenticate(self.manager)
        self.assertEqual(c.get(reverse("report-followups-due-today")).data, {"count": 0})
        # ...but the lead still shows on the report itself.
        r = self._get(self.manager, next_date=today.isoformat()).data
        self.assertIn("Esha", [x["lead_name"] for x in r])
