"""Attendance Report ordering: Activity, Instructor Module Log and
Remarks are all newest first (client 2026-11-30, reconfirmed
2026-12-02). `?order=asc` on the instructor log flips it."""

import csv
import io
from datetime import date, time

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.models import Attendance, ScheduleSlot
from apps.academics.services import create_slot
from apps.academics.tests_electives import make_faculty
from apps.admissions.models import Student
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


class AttendanceReportPagingTests(AttendanceReportOrderTests):
    """`?page=` pages on the server; `?output=csv` returns every row."""

    def setUp(self):
        super().setUp()
        self.slots = list(ScheduleSlot.objects.order_by(
            "-date", "-time_slot__start_time", "-id"))
        # Newest slot: 3 marked, 2 present-like. The others: untouched.
        for i, st in enumerate(("PRESENT", "LATE", "ABSENT")):
            student = Student.objects.create(
                application_form_id=f"A{i}", student_name=f"S{i}",
                gender="M", dob="2000-01-01", nationality="INDIAN",
                category="GENERAL",
                institute=self.batch.program.institute,
                campus=self.batch.campus, program=self.batch.program,
                academic_year=self.batch.academic_year,
            )
            Attendance.objects.create(
                schedule_slot=self.slots[0], student=student, status=st)
        self.urls = {
            "activity": (reverse("attendance-report-activity"), {}),
            "instructor": (reverse("attendance-report-instructor",
                                   args=[self.faculty.pk]), {}),
            "remarks": (reverse("attendance-report-remarks"),
                        {"batch": self.batch.pk}),
        }

    def test_pages_cover_every_row_once_in_order(self):
        for name, (url, params) in self.urls.items():
            with self.subTest(name):
                seen = []
                for page in (1, 2):
                    d = self.client.get(
                        url, {**params, "page": page, "page_size": 3}).json()
                    self.assertEqual(d["count"], 4)
                    seen += self._keys(d["results"])
                self.assertEqual(seen, list(reversed(self.CHRONO)))

    def test_page_past_the_end_is_the_last_page(self):
        d = self.client.get(self.urls["activity"][0],
                            {"page": 9, "page_size": 3}).json()
        self.assertEqual(self._keys(d["results"]), [self.CHRONO[0]])

    def test_counts(self):
        first, second = self.client.get(
            self.urls["activity"][0], {"page": 1}).json()["results"][:2]
        self.assertEqual((first["marked"], first["present"],
                          first["percentage"], first["updated"]),
                         (3, 2, 66.67, True))
        self.assertEqual((second["marked"], second["percentage"],
                          second["updated"], second["updated_on"]),
                         (0, 0, False, None))

    def test_a_page_never_joins_attendance_to_the_slot_list(self):
        for name, (url, params) in self.urls.items():
            with self.subTest(name), CaptureQueriesContext(connection) as ctx:
                self.client.get(url, {**params, "page": 1, "page_size": 2})
            sql = [q["sql"] for q in ctx if "academics_attendance" in q["sql"]]
            self.assertEqual(len(sql), 1)
            self.assertNotIn("JOIN", sql[0])

    def test_csv_has_every_row(self):
        for name, (url, params) in self.urls.items():
            with self.subTest(name):
                res = self.client.get(url, {**params, "output": "csv"})
                self.assertIn("attachment", res["Content-Disposition"])
                text = b"".join(res.streaming_content).decode("utf-8-sig")
                rows = list(csv.DictReader(io.StringIO(text)))
                self.assertEqual([(r["Date"], r["Slot"]) for r in rows],
                                 list(reversed(self.CHRONO)))
                self.assertEqual([r["Status"] for r in rows],
                                 ["Updated"] + ["Not Updated"] * 3)
                if name != "remarks":
                    self.assertEqual(rows[0]["Percentage"], "66.67%")
                    self.assertRegex(rows[0]["Updated On"],
                                     r"^\d\d-\d\d-\d\d, \d{1,2}:\d\d [AP]M$")
                    self.assertEqual(rows[1]["Updated On"], "")

    def test_csv_needs_the_report_permission(self):
        user = get_user_model().objects.create_user(
            username="u", password="x", email="u@example.com")
        self.client.force_authenticate(user)
        for url, params in self.urls.values():
            for extra in ({"output": "csv"}, {"page": 1}):
                self.assertEqual(
                    self.client.get(url, {**params, **extra}).status_code, 403)
