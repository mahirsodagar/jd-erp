"""Alumni list filters by the student's campus and the final batch."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.academics.models import AlumniRecord
from apps.admissions.models import Student
from apps.admissions.tests_undertaking_pdf import _fixture
from apps.master.models import Batch, Campus


class AlumniFilterTests(TestCase):
    def setUp(self):
        e = _fixture()
        self.s1 = e.student
        self.b1 = e.batch
        self.campus1 = self.s1.campus
        self.program = e.batch.program

        self.campus2 = Campus.objects.create(name="Goa", code="GOA")
        self.b2 = Batch.objects.create(
            name="Goa 2024", short_name="GOA24", program=self.program,
            campus=self.campus2, academic_year=self.b1.academic_year,
        )
        self.s2 = Student.objects.get(pk=self.s1.pk)
        self.s2.pk = None
        self.s2.application_form_id = "APP-2"
        self.s2.student_email = "two@example.com"
        self.s2.campus = self.campus2
        self.s2.save()

        AlumniRecord.objects.create(student=self.s1, graduation_year=2024,
                                    final_program=self.program, final_batch=self.b1)
        AlumniRecord.objects.create(student=self.s2, graduation_year=2024,
                                    final_program=self.program, final_batch=self.b2)

        admin = get_user_model().objects.create_superuser(
            username="root", email="root@jd.test", password="x",
        )
        self.c = APIClient()
        self.c.force_authenticate(admin)

    def _ids(self, **params):
        r = self.c.get("/api/academics/alumni/", params)
        self.assertEqual(r.status_code, 200, r.data)
        return sorted(a["student"] for a in r.data)

    def test_filters(self):
        self.assertEqual(self._ids(), sorted([self.s1.pk, self.s2.pk]))
        self.assertEqual(self._ids(campus=self.campus2.pk), [self.s2.pk])
        self.assertEqual(self._ids(batch=self.b1.pk), [self.s1.pk])
        self.assertEqual(self._ids(campus=self.campus1.pk, batch=self.b2.pk), [])

    def test_paging(self):
        r = self.c.get("/api/academics/alumni/", {"page": 2, "page_size": 1})
        self.assertEqual((r.data["count"], len(r.data["results"])), (2, 1))
