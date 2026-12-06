"""Closing Report module — read endpoint (composite report) plus the
inline awards / portfolio / remarks upsert.

Read is gated on ``academics.closing_report.view``; the awards upsert on
``academics.closing_report.edit``. Both are scoped to the caller's
campuses unless they hold ``academics.closing_report.view_all_campuses``.

The sheet carries no personal contact data (name, application id,
attendance % and the three award columns only), so unlike the Batch
Report roster it needs no ``admissions.student.view_sensitive`` check.
"""

from django.http import Http404
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.admissions.models import Enrollment, Student
from apps.master.models import Batch

from . import closing_report as reports
from .permissions import has_perm


def _can_view(user) -> bool:
    return user.is_superuser or has_perm(user, "academics.closing_report.view")


def _can_edit(user) -> bool:
    return user.is_superuser or has_perm(user, "academics.closing_report.edit")


def _deny():
    return Response({"detail": "Permission denied."},
                    status=http.HTTP_403_FORBIDDEN)


def _in_scope(user, batch) -> bool:
    """Campus scope, mirroring the Batch Report."""
    if has_perm(user, "academics.closing_report.view_all_campuses"):
        return True
    return user.campuses.filter(pk=batch.campus_id).exists()


def _get_batch(pk):
    try:
        return (Batch.objects
                .select_related("program", "campus", "academic_year", "mentor")
                .get(pk=pk))
    except Batch.DoesNotExist as e:
        raise Http404 from e


class ClosingReportView(APIView):
    """GET — full closing report for one batch."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not _can_view(request.user):
            return _deny()
        batch = _get_batch(pk)
        if not _in_scope(request.user, batch):
            raise Http404
        return Response(reports.closing_report(batch))


class ClosingAwardSaveView(APIView):
    """PATCH — upsert awards / portfolio / remarks for one student in a
    batch. Body: ``{student, batch, awards?, portfolio?, remarks?}`` —
    only the supplied text fields are written."""

    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if not _can_edit(request.user):
            return _deny()
        batch = _get_batch(pk)
        if not _in_scope(request.user, batch):
            raise Http404
        data = request.data or {}
        student_id = data.get("student")
        if not student_id:
            return Response({"detail": "student is required."},
                            status=http.HTTP_400_BAD_REQUEST)
        try:
            student = Student.objects.get(pk=student_id)
        except Student.DoesNotExist as e:
            raise Http404 from e
        if not Enrollment.objects.filter(student=student, batch=batch).exists():
            return Response({"detail": "Student is not enrolled in this batch."},
                            status=http.HTTP_400_BAD_REQUEST)

        fields = {k: data[k] for k in ("awards", "portfolio", "remarks")
                  if k in data}
        if not fields:
            return Response({"detail": "Nothing to update."},
                            status=http.HTTP_400_BAD_REQUEST)

        obj = reports.save_award(
            student=student, batch=batch, user=request.user, **fields,
        )
        return Response({
            "student": obj.student_id,
            "batch": obj.batch_id,
            "awards": obj.awards,
            "portfolio": obj.portfolio,
            "remarks": obj.remarks,
        })


class ClosingExternalLinkSaveView(APIView):
    """PATCH — upsert the batch-level External link section (Visits /
    Workshops / Display; text or a URL). Body: any of the three keys —
    only the supplied ones are written. Same `edit` key and campus scope
    as the awards."""

    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        if not _can_edit(request.user):
            return _deny()
        batch = _get_batch(pk)
        if not _in_scope(request.user, batch):
            raise Http404
        data = request.data or {}
        fields = {k: data[k] for k in reports.EXTERNAL_LINK_FIELDS if k in data}
        if not fields:
            return Response({"detail": "Nothing to update."},
                            status=http.HTTP_400_BAD_REQUEST)
        for k, v in fields.items():
            if v is not None and not isinstance(v, str):
                return Response({k: ["Must be text."]},
                                status=http.HTTP_400_BAD_REQUEST)
        reports.save_external_links(batch=batch, user=request.user, **fields)
        return Response({"batch": batch.id, **reports.external_links_for(batch)})
