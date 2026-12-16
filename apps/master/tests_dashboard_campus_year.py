"""The dashboard campus cards for a chosen academic year."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.master.models import AcademicYear, Campus

URL = "/api/master/dashboard/campuses/"


class CampusCardsYearTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.old = AcademicYear.objects.create(
            code="T1", full_name="Old", start_date=date(2001, 6, 1),
            end_date=date(2002, 5, 31))
        AcademicYear.objects.filter(is_current=True).update(is_current=False)
        cls.current = AcademicYear.objects.create(
            code="T2", full_name="Now", start_date=date(2002, 6, 1),
            end_date=date(2003, 5, 31), is_current=True)
        cls.campus = Campus.objects.create(name="Test", code="TST")
        cls.user = get_user_model().objects.create_superuser(
            username="dash-admin", email="d@example.com", password="x")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_defaults_to_the_current_year_and_lists_all(self):
        data = self.client.get(URL).json()
        self.assertEqual(data["academic_year_id"], self.current.pk)
        ids = [y["id"] for y in data["academic_years"]]
        self.assertLess(ids.index(self.current.pk), ids.index(self.old.pk))

    def test_both_endpoints_count_the_chosen_year(self):
        for url in (URL, f"{URL}{self.campus.pk}/batches/"):
            with patch("apps.master.dashboard_views.Enrollment.objects") as m:
                m.filter.return_value.values.return_value.annotate \
                    .return_value.__iter__.return_value = iter([])
                m.filter.return_value.values.return_value.annotate \
                    .return_value.order_by.return_value = []
                data = self.client.get(url, {"academic_year": self.old.pk}).json()
            self.assertEqual(data["academic_year_id"], self.old.pk)
            self.assertEqual(
                m.filter.call_args.kwargs["academic_year"], self.old)

    def test_unknown_year_is_refused(self):
        for bad in ("abc", "999999"):
            resp = self.client.get(URL, {"academic_year": bad})
            self.assertEqual(resp.status_code, 400)
