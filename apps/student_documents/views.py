"""Staff-side document-request views. Student-side apply/list lives in
apps/portal."""

from django.http import Http404
from rest_framework import status as http
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import role_has
from apps.common.pagination import paged_or_capped

from . import services
from .models import DocumentRequest
from .serializers import DecideDocumentSerializer, DocumentRequestSerializer


def _has_perm(user, key: str) -> bool:
    # `role_has` hides campus-wide keys for `master.campus.view_own_only`.
    return user.is_authenticated and (user.is_superuser or role_has(user, key))


class DocumentRequestListView(APIView):
    """Staff: list document requests, scoped to the caller's campuses
    unless they hold `student_documents.view_all`."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        all_campuses = _has_perm(u, "student_documents.view_all")
        if not (all_campuses or _has_perm(u, "student_documents.view")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = (DocumentRequest.objects
              .select_related("student", "decided_by"))
        if not all_campuses:
            qs = qs.filter(student__campus__in=u.campuses.all())
        if v := request.query_params.get("status"):
            qs = qs.filter(status=v)
        if v := request.query_params.get("doc_type"):
            qs = qs.filter(doc_type=v)
        if v := request.query_params.get("student"):
            qs = qs.filter(student_id=v)
        # Campus / program sit on the student; batch lives on the
        # enrollment (any enrollment in it counts — same rule as the
        # Students list and student leaves).
        if v := request.query_params.get("campus"):
            qs = qs.filter(student__campus_id=v)
        if v := request.query_params.get("program"):
            qs = qs.filter(student__program_id=v)
        if v := request.query_params.get("batch"):
            from django.db.models import Exists, OuterRef

            from apps.admissions.models import Enrollment
            qs = qs.filter(Exists(Enrollment.objects.filter(
                student=OuterRef("student_id"), batch_id=v,
            )))
        return paged_or_capped(request, qs, DocumentRequestSerializer,
                               cap=None, view=self)


class DocumentRequestDecideView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        try:
            obj = DocumentRequest.objects.select_related(
                "student").get(pk=pk)
        except DocumentRequest.DoesNotExist as e:
            raise Http404 from e

        s = DecideDocumentSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        u = request.user
        needed = (
            "student_documents.approve"
            if s.validated_data["decision"] == DocumentRequest.Status.APPROVED
            else "student_documents.reject"
        )
        if not _has_perm(u, needed):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        # Same campus scope as the list — otherwise a request you could
        # never see could still be decided by id.
        if not (_has_perm(u, "student_documents.view_all")
                or u.campuses.filter(pk=obj.student.campus_id).exists()):
            return Response(
                {"detail": "This request is outside your campus scope."},
                status=http.HTTP_403_FORBIDDEN,
            )

        try:
            services.decide_document(
                request_obj=obj,
                decision=s.validated_data["decision"],
                remarks=s.validated_data.get("remarks", ""),
                attachment=s.validated_data.get("attachment"),
                decided_by=request.user,
            )
        except ValueError as e:
            return Response({"detail": str(e)},
                            status=http.HTTP_400_BAD_REQUEST)
        return Response(
            DocumentRequestSerializer(obj, context={"request": request}).data
        )
