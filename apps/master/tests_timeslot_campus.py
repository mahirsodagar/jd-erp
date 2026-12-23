"""Time slots per campus (2026-12-23): add form needs a campus, label
unique per campus, `?campus=` lists that campus's slots plus the old
campus-less ones, and publishing rejects another campus's slot."""
from datetime import time

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.master.models import Campus, TimeSlot


class TimeSlotCampusTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Campus.objects.create(name="Alpha", code="ALP")
        cls.b = Campus.objects.create(name="Beta", code="BET")
        cls.old = TimeSlot.objects.create(label="Old", start_time=time(8), end_time=time(9))
        cls.sa = TimeSlot.objects.create(label="L1", campus=cls.a,
                                         start_time=time(9), end_time=time(10))
        cls.sb = TimeSlot.objects.create(label="L1", campus=cls.b,
                                         start_time=time(10), end_time=time(11))
        cls.admin = get_user_model().objects.create_superuser(
            username="root", email="root@example.com", password="x")

    def setUp(self):
        self.c = APIClient()
        self.c.force_authenticate(self.admin)

    def test_list_by_campus(self):
        r = self.c.get(f"/api/master/time-slots/?campus={self.a.id}")
        self.assertEqual({t["id"] for t in r.json()}, {self.old.id, self.sa.id})

    def test_create_needs_campus(self):
        r = self.c.post("/api/master/time-slots/", {
            "label": "New", "start_time": "11:00", "end_time": "12:00"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("campus", r.json())

    def test_label_unique_per_campus(self):
        body = {"label": "l1", "campus": self.a.id,
                "start_time": "11:00", "end_time": "12:00"}
        r = self.c.post("/api/master/time-slots/", body, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("label", r.json())
        body["label"] = "L2"
        r = self.c.post("/api/master/time-slots/", body, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["campus_name"], "Alpha")

    def test_old_slot_editable_without_campus(self):
        r = self.c.patch(f"/api/master/time-slots/{self.old.id}/",
                         {"is_active": False}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
