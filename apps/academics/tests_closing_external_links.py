"""Closing Report "External link" section (2026-12-06): batch-level
Visits / Workshops / Display text-or-link fields, upserted on blur and
returned with the report above the awards table."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.models import ClosingExternalLink
from apps.master.models import AcademicYear, Batch, Campus, Institute, Program
from apps.roles.models import Permission, Role

User = get_user_model()


class ClosingExternalLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        institute = Institute.objects.create(name="JDIFT", code="JDIFT")
        cls.campus = Campus.objects.create(name="Main", code="MAIN")
        program = Program.objects.create(name="B.Des", code="BDES", institute=institute)
        year = AcademicYear.objects.create(
            code="26-27", start_date=date(2026, 6, 1), end_date=date(2027, 5, 31))
        cls.batch = Batch.objects.create(
            name="BD-1", program=program, campus=cls.campus, academic_year=year)

        def perm(key):
            p, _ = Permission.objects.get_or_create(
                key=key, defaults={"module": "academics", "label": key})
            return p

        viewer = Role.objects.create(name="Viewer")
        viewer.permissions.add(perm("academics.closing_report.view"))
        editor = Role.objects.create(name="Editor")
        editor.permissions.add(perm("academics.closing_report.view"),
                               perm("academics.closing_report.edit"))

        cls.viewer = User.objects.create_user(username="v", password="x", email="v@e.com")
        cls.viewer.roles.add(viewer)
        cls.viewer.campuses.add(cls.campus)
        cls.editor = User.objects.create_user(username="e", password="x", email="e@e.com")
        cls.editor.roles.add(editor)
        cls.editor.campuses.add(cls.campus)

    def setUp(self):
        self.client = APIClient()
        self.report_url = reverse("closing-report", args=[self.batch.pk])
        self.url = reverse("closing-report-external-links", args=[self.batch.pk])

    def test_report_carries_empty_section_by_default(self):
        self.client.force_authenticate(self.viewer)
        res = self.client.get(self.report_url)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["external_links"],
                         {"visits": "", "workshops": "", "display": ""})

    def test_editor_upserts_fields_independently(self):
        self.client.force_authenticate(self.editor)
        res = self.client.patch(
            self.url, {"visits": " https://example.com/visits "}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["visits"], "https://example.com/visits")
        self.assertEqual(res.data["workshops"], "")
        res = self.client.patch(
            self.url, {"workshops": "Textile workshop, Oct 2026"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["visits"], "https://example.com/visits")
        self.assertEqual(res.data["workshops"], "Textile workshop, Oct 2026")
        self.assertEqual(ClosingExternalLink.objects.count(), 1)
        link = ClosingExternalLink.objects.get()
        self.assertEqual(link.created_by, self.editor)
        # The report shows what was saved.
        report = self.client.get(self.report_url).data
        self.assertEqual(report["external_links"]["workshops"],
                         "Textile workshop, Oct 2026")

    def test_viewer_cannot_edit_and_empty_body_is_refused(self):
        self.client.force_authenticate(self.viewer)
        self.assertEqual(
            self.client.patch(self.url, {"display": "x"}, format="json").status_code, 403)
        self.client.force_authenticate(self.editor)
        self.assertEqual(self.client.patch(self.url, {}, format="json").status_code, 400)
        self.assertEqual(
            self.client.patch(self.url, {"other": "x"}, format="json").status_code, 400)
        self.assertEqual(
            self.client.patch(self.url, {"display": 5}, format="json").status_code, 400)

    def test_out_of_campus_batch_is_hidden(self):
        other = Campus.objects.create(name="Goa", code="GOA")
        self.batch.campus = other
        self.batch.save(update_fields=["campus"])
        self.client.force_authenticate(self.editor)
        self.assertEqual(
            self.client.patch(self.url, {"display": "x"}, format="json").status_code, 404)
