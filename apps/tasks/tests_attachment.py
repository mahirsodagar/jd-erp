"""A task can carry one attachment, uploaded with the create form."""

import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.tasks.models import Task

User = get_user_model()

PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TaskAttachmentTests(TestCase):

    def setUp(self):
        self.me = User.objects.create_user("me", "me@e.com", "x")
        self.other = User.objects.create_user("other", "other@e.com", "x")
        self.c = APIClient()
        self.c.force_authenticate(self.me)

    def _post(self, **extra):
        body = {"name": "Collect forms", "end_date": "2026-12-01",
                "assignee": self.other.id, **extra}
        return self.c.post("/api/tasks/", body, format="multipart")

    def test_pdf_attachment_is_stored_and_linked(self):
        r = self._post(attachment=SimpleUploadedFile("brief.pdf", PDF, "application/pdf"))
        self.assertEqual(r.status_code, 201, r.content)
        # Signed, expiring link (media is private since 2026-11-27), never
        # the raw /media/ path; the stored name is random but keeps the stem.
        self.assertTrue(r.data["attachment_url"].startswith("http://testserver/api/media/"))
        self.assertTrue(r.data["attachment_name"].endswith("brief.pdf"))
        stored = Task.objects.get().attachment.name
        self.assertTrue(stored.startswith("tasks/attachments/"))
        self.assertNotEqual(stored, "tasks/attachments/brief.pdf")
        # The link serves the file inline without any login.
        from rest_framework.test import APIClient
        anon = APIClient()
        got = anon.get(r.data["attachment_url"].replace("http://testserver", ""))
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got["Content-Type"], "application/pdf")

    def test_no_attachment_is_fine(self):
        r = self._post()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertIsNone(r.data["attachment_url"])
        self.assertEqual(r.data["attachment_name"], "")

    def test_executable_disguised_as_pdf_is_rejected(self):
        r = self._post(attachment=SimpleUploadedFile(
            "x.pdf", b"MZ\x90\x00" + b"\x00" * 64, "application/pdf"))
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("attachment", r.data)
        self.assertEqual(Task.objects.count(), 0)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TaskCompletionAttachmentTests(TestCase):
    """The assignee can attach a file when marking the task completed."""

    def setUp(self):
        self.creator = User.objects.create_user("boss", "b@e.com", "x")
        self.me = User.objects.create_user("fac", "f@e.com", "x")
        self.task = Task.objects.create(
            name="Upload notes", end_date="2099-12-01",
            assignee=self.me, created_by=self.creator,
        )
        self.c = APIClient()
        self.c.force_authenticate(self.me)

    def _complete(self, **extra):
        return self.c.post(f"/api/tasks/{self.task.id}/complete/",
                           {"assignee_remarks": "Done", **extra},
                           format="multipart")

    def test_completion_file_is_stored_and_linked(self):
        r = self._complete(completion_attachment=SimpleUploadedFile(
            "proof.pdf", PDF, "application/pdf"))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["status"], Task.Status.COMPLETED)
        self.assertTrue(r.data["completion_attachment_url"].startswith(
            "http://testserver/api/media/"))
        self.assertTrue(r.data["completion_attachment_name"].endswith("proof.pdf"))

    def test_completion_without_file_still_works(self):
        r = self._complete()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIsNone(r.data["completion_attachment_url"])

    def test_bad_completion_file_rejected_and_task_stays_open(self):
        r = self._complete(completion_attachment=SimpleUploadedFile(
            "x.pdf", b"MZ\x90\x00" + b"\x00" * 64, "application/pdf"))
        self.assertEqual(r.status_code, 400, r.content)
        self.task.refresh_from_db()
        self.assertNotEqual(self.task.status, Task.Status.COMPLETED)
