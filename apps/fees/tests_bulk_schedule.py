"""Saving the fee plan through POST /api/fees/installments/bulk/.

Three ways this used to lose the whole schedule (2026-12-14):
- a user without `fees.receipt.view_all` got a 500 — the campus check
  walked an `enrollment` FK on the Enrollment table itself;
- a student whose registration row already existed (fee paid with the
  application form, so enrolling laid it down) had every row refused;
- with two active templates for one year/campus/program, picking the second
  was refused because the API only ever looked at the first.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.admissions.models import Enrollment
from apps.fees.models import Installment
from apps.fees.services.balance import enrollment_balance
from apps.fees.services.registration import ensure_registration_installment
from apps.fees import tests_registration
from apps.master.models import Campus
from apps.roles.models import Permission, Role

URL = "/api/fees/installments/bulk/"
KEYS = ("fees.receipt.view", "fees.installment.view", "fees.installment.add",
        "fees.installment.edit", "fees.installment.delete")


class BulkScheduleTests(TestCase):
    _template = tests_registration.RegistrationFeeTests._template
    _enroll = tests_registration.RegistrationFeeTests._enroll

    @classmethod
    def setUpTestData(cls):
        tests_registration.RegistrationFeeTests.setUpTestData.__func__(cls)
        cls.other_campus = Campus.objects.create(name="Other", code="OTH")
        role = Role.objects.create(name="Counsellor X")
        for key in KEYS:
            perm, _ = Permission.objects.get_or_create(
                key=key, defaults={"module": "fees", "label": key})
            role.permissions.add(perm)
        cls.user = User.objects.create_user(username="c1", email="c1@example.com", password="x")
        role.users.add(cls.user)
        cls.user.campuses.add(cls.campus)
        cls.admin = User.objects.create_superuser(username="su", email="su@example.com", password="x")

    def setUp(self):
        self._template(self.y1)
        self.enrollment = self._enroll(self.y1, self.batch1, self.sem1)

    def _post(self, user, items):
        c = APIClient(raise_request_exception=False)
        c.force_authenticate(user)
        return c.post(URL, {"enrollment": self.enrollment.id, "items": items},
                      format="json")

    def _plan(self):
        """What the enrolment form sends."""
        return [
            {"sequence": 1, "due_date": "2026-06-01", "amount": "10000",
             "description": "Registration fee", "kind": "REGISTRATION"},
            {"sequence": 2, "due_date": "2026-06-01", "amount": "90000",
             "description": "Down payment"},
            {"sequence": 3, "due_date": "2026-09-01", "amount": "100000"},
        ]

    def _rows(self):
        return list(Installment.objects.filter(enrollment=self.enrollment)
                    .order_by("sequence").values_list("sequence", "kind", "amount"))

    EXPECTED = [(1, "REGISTRATION", Decimal("10000")),
                (2, "COURSE", Decimal("90000")),
                (3, "COURSE", Decimal("100000"))]

    def test_campus_user_can_save_the_plan(self):
        r = self._post(self.user, self._plan())
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self._rows(), self.EXPECTED)

    def test_campus_user_can_add_one_installment(self):
        c = APIClient(raise_request_exception=False)
        c.force_authenticate(self.user)
        r = c.post("/api/fees/installments/", {
            "enrollment": self.enrollment.id, "sequence": 1,
            "due_date": "2026-06-01", "amount": "500"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)

    def test_other_campus_is_still_refused(self):
        self.user.campuses.set([self.other_campus])
        r = self._post(self.user, self._plan())
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self._rows(), [])

    def test_plan_saves_when_registration_row_already_exists(self):
        ensure_registration_installment(self.enrollment)
        r = self._post(self.admin, self._plan())
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self._rows(), self.EXPECTED)

    def test_a_taken_sequence_moves_to_the_next_free_one(self):
        ensure_registration_installment(self.enrollment)
        r = self._post(self.admin, [
            {"sequence": 1, "due_date": "2026-07-01", "amount": "190000"}])
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self._rows(), [
            (1, "REGISTRATION", Decimal("10000")),
            (2, "COURSE", Decimal("190000"))])

    def test_submitting_twice_does_not_duplicate_the_schedule(self):
        self.assertEqual(self._post(self.admin, self._plan()).status_code, 201)
        self.assertEqual(self._post(self.admin, self._plan()).status_code, 400)
        self.assertEqual(self._rows(), self.EXPECTED)

    def _create_with_template(self, template):
        self.enrollment.delete()
        # What can_enroll() asks for is not under test here.
        patcher = patch("apps.admissions.views.can_enroll", return_value=(True, ""))
        patcher.start()
        self.addCleanup(patcher.stop)
        c = APIClient()
        c.force_authenticate(self.admin)
        return c.post("/api/admissions/enrollments/", {
            "student": self.student.id, "program": self.program.id,
            "semester": self.sem1.id, "campus": self.campus.id,
            "batch": self.batch1.id, "academic_year": self.y1.id,
            "status": 2, "fee_template": template.id}, format="json")

    def test_the_template_picked_at_enrolment_is_the_one_used(self):
        second = self._template(self.y1, total="250000", registration="30000")
        r = self._create_with_template(second)
        self.assertEqual(r.status_code, 201, r.content)
        self.enrollment = Enrollment.objects.get(pk=r.json()["id"])
        plan = self._plan()
        plan[0]["amount"] = "30000"
        r = self._post(self.admin, plan)
        self.assertEqual(r.status_code, 201, r.content)
        b = enrollment_balance(self.enrollment)
        self.assertEqual(Decimal(b["total_fee"]), Decimal("250000"))

    def test_a_template_of_another_year_is_refused(self):
        r = self._create_with_template(self._template(self.y2))
        self.assertEqual(r.status_code, 400)
        self.assertIn("fee_template", r.json())
