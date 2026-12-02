"""Attendance Report ordering: Activity, Instructor Module Log and
Remarks are all newest first (client 2026-11-30, reconfirmed
2026-12-02). `?order=asc` on the instructor log flips it."""

from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.services import create_slot
from apps.academics.tests_electives import make_faculty
from apps.master.models import (
    AcademicYear, Batch, Campus, Institute, Program, Subject, TimeSlot,
)


class AttendanceReportOrderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        institute = Institute.objects.create(name="JDIFT", code="JDIFT")
        campus = Campus.objects.create(name="Main", code="MAIN")
        program = Program.objects.create(name="B.Des", code="BDES", institute=institute)
        year = AcademicYear.objects.create(
            code="26-27", start_date=date(2026, 6, 1), end_date=date(2027, 5, 31),
        )
        cls.batch = Batch.objects.create(
            name="BD-1", program=program, campus=campus, academic_year=year,
        )
        early = TimeSlot.objects.create(
            label="09:00", start_time=time(9, 0), end_time=time(10, 0),
        )
        late = TimeSlot.objects.create(
            label="11:00", start_time=time(11, 0), end_time=time(12, 0),
        )
        subject = Subject.objects.create(name="Core", code="CORE")
        cls.faculty = make_faculty(
            code="E1", name="Ann", campus=campus, institute=institute,
        )
        # Created out of order on purpose so insertion order ≠ chronology.
        for d, ts in ((date(2026, 7, 2), early), (date(2026, 7, 1), late),
                      (date(2026, 7, 1), early), (date(2026, 7, 3), early)):
            create_slot(
                batch=cls.batch, subject=subject, instructor=cls.faculty,
                classroom=None, time_slot=ts, date=d,
            )
        cls.admin = get_user_model().objects.create_superuser(
            username="admin", password="x", email="a@example.com",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    @staticmethod
    def _keys(rows):
        return [(r["date"], r["time_slot"]) for r in rows]

    CHRONO = [
        ("2026-07-01", "09:00"), ("2026-07-01", "11:00"),
        ("2026-07-02", "09:00"), ("2026-07-03", "09:00"),
    ]

    def test_instructor_log_is_newest_first(self):
        res = self.client.get(
            reverse("attendance-report-instructor", args=[self.faculty.pk]),
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self._keys(res.json()), list(reversed(self.CHRONO)))

    def test_instructor_log_can_be_flipped(self):
        res = self.client.get(
            reverse("attendance-report-instructor", args=[self.faculty.pk]),
            {"order": "asc"},
        )
        self.assertEqual(self._keys(res.json()), self.CHRONO)

    def test_remarks_is_newest_first(self):
        res = self.client.get(
            reverse("attendance-report-remarks"), {"batch": self.batch.pk},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self._keys(res.json()), list(reversed(self.CHRONO)))

    def test_activity_stays_newest_first(self):
        res = self.client.get(reverse("attendance-report-activity"))
        self.assertEqual(self._keys(res.json()), list(reversed(self.CHRONO)))
