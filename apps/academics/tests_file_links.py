"""Staff pages link straight to `attachment` / `file`, so the API must
return signed links there: nginx answers 404 for a plain /media/ URL."""

import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory

from apps.academics import tests_copy_to_batch as fixtures
from apps.academics.serializers import (
    AssignmentSerializer, AssignmentSubmissionSerializer,
)
from apps.admissions.models import StudentDocument
from apps.admissions.serializers import StudentDocumentSerializer

_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=_MEDIA, MEDIA_ACCEL_PREFIX="")
class FileLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.CopyToBatchTests.setUpTestData.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_MEDIA, ignore_errors=True)

    def _opens(self, serializer, obj, field, body):
        ctx = {"request": APIRequestFactory().get("/")}
        url = serializer(obj, context=ctx).data[field]
        self.assertTrue(url.startswith("http://testserver/api/media/"), url)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), body)

    def test_assignment_attachment(self):
        self._opens(AssignmentSerializer, self.assignment, "attachment",
                    b"%PDF-1.4 x")

    def test_no_attachment_is_null(self):
        self.assignment.attachment = None
        self.assertIsNone(AssignmentSerializer(self.assignment).data["attachment"])

    def test_submission_file(self):
        sub = self.assignment.submissions.get()
        sub.file = SimpleUploadedFile("work.pdf", b"%PDF-1.4 s")
        sub.save()
        self._opens(AssignmentSubmissionSerializer, sub, "file", b"%PDF-1.4 s")

    def test_student_document(self):
        doc = StudentDocument.objects.create(
            student=self.s1, file=SimpleUploadedFile("tc.pdf", b"%PDF-1.4 d"))
        self._opens(StudentDocumentSerializer, doc, "file", b"%PDF-1.4 d")
