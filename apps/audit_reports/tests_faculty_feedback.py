"""Faculty Feedback: HODs give it, the audit team reads it, the faculty
member never sees it."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.tests_electives import make_faculty
from apps.audit_reports.models import FacultyFeedback
from apps.master.models import Campus, Institute
from apps.roles.models import Permission, Role

User = get_user_model()


def _user_with(name, *keys):
    u = User.objects.create_user(username=name, email=f"{name}@jd.test", password="x")
    role = Role.objects.create(name=f"T-{name}")
    for k in keys:
        p, _ = Permission.objects.get_or_create(key=k, defaults={"module": "audit", "label": k})
        role.permissions.add(p)
    u.roles.add(role)
    return u


class FacultyFeedbackTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        inst = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        cls.hod_emp = make_faculty(code="H1", name="Head", campus=campus, institute=inst)
        cls.fac_emp = make_faculty(code="F1", name="Teacher", campus=campus, institute=inst)
        cls.fac_emp.is_teaching = True
        cls.fac_emp.save(update_fields=["is_teaching"])
        # make_faculty leaves is_teaching at its default (False) — a clerk.
        cls.clerk_emp = make_faculty(code="C1", name="Clerk", campus=campus, institute=inst)

        cls.hod = _user_with("hod", "audit.faculty_feedback.submit")
        cls.hod_emp.user_account = cls.hod
        cls.hod_emp.save(update_fields=["user_account"])
        cls.faculty = _user_with("fac")  # baseline: no feedback keys at all
        cls.fac_emp.user_account = cls.faculty
        cls.fac_emp.save(update_fields=["user_account"])
        cls.auditor = _user_with("aud", "audit.faculty_feedback.view_all",
                                 "audit.faculty_feedback.review")

    def _c(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _payload(self, **over):
        d = {"faculty": self.fac_emp.id, "year": 2026, "quarter": 2,
             "achievements": "Good labs"}
        d.update(over)
        return d

    def test_hod_gives_feedback_recorded_under_them(self):
        r = self._c(self.hod).post(reverse("faculty-feedback-list-create"),
                                   self._payload(), format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["given_by"], self.hod_emp.id)
        self.assertEqual(r.data["given_by_name"], self.hod_emp.full_name)

    def test_once_per_faculty_per_quarter_per_hod(self):
        c = self._c(self.hod)
        self.assertEqual(c.post(reverse("faculty-feedback-list-create"),
                                self._payload(), format="json").status_code, 201)
        r = c.post(reverse("faculty-feedback-list-create"), self._payload(), format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("already", r.data["detail"])
        self.assertEqual(c.post(reverse("faculty-feedback-list-create"),
                                self._payload(quarter=3), format="json").status_code, 201)

    def test_not_on_self_and_not_on_non_teaching_staff(self):
        c = self._c(self.hod)
        r = c.post(reverse("faculty-feedback-list-create"),
                   self._payload(faculty=self.hod_emp.id), format="json")
        self.assertEqual(r.status_code, 400)
        r = c.post(reverse("faculty-feedback-list-create"),
                   self._payload(faculty=self.clerk_emp.id), format="json")
        self.assertEqual(r.status_code, 400)

    def test_faculty_member_cannot_see_feedback_about_them(self):
        FacultyFeedback.objects.create(faculty=self.fac_emp, given_by=self.hod_emp,
                                       year=2026, quarter=2, achievements="x")
        c = self._c(self.faculty)
        self.assertEqual(c.get(reverse("faculty-feedback-list-create")).status_code, 403)
        self.assertEqual(c.post(reverse("faculty-feedback-list-create"),
                                self._payload(), format="json").status_code, 403)

    def test_hod_sees_own_entries_auditor_sees_all(self):
        other = make_faculty(code="H2", name="Other Head",
                             campus=self.hod_emp.campus, institute=self.hod_emp.institute)
        FacultyFeedback.objects.create(faculty=self.fac_emp, given_by=self.hod_emp,
                                       year=2026, quarter=1, achievements="mine")
        FacultyFeedback.objects.create(faculty=self.fac_emp, given_by=other,
                                       year=2026, quarter=1, achievements="theirs")
        mine = self._c(self.hod).get(reverse("faculty-feedback-list-create")).data
        self.assertEqual([a["achievements"] for a in mine], ["mine"])
        everything = self._c(self.auditor).get(reverse("faculty-feedback-list-create")).data
        self.assertEqual(len(everything), 2)

    def test_auditor_reviews_then_hod_cannot_edit(self):
        row = FacultyFeedback.objects.create(faculty=self.fac_emp, given_by=self.hod_emp,
                                             year=2026, quarter=1, achievements="mine")
        hod = self._c(self.hod)
        r = hod.patch(reverse("faculty-feedback-detail", args=[row.id]),
                      {"plans": "more"}, format="json")
        self.assertEqual(r.status_code, 200)
        r = self._c(self.auditor).post(reverse("faculty-feedback-review", args=[row.id]),
                                       {"auditor_remarks": "Noted"}, format="json")
        self.assertEqual(r.status_code, 200)
        r = hod.patch(reverse("faculty-feedback-detail", args=[row.id]),
                      {"plans": "again"}, format="json")
        self.assertEqual(r.status_code, 403)
