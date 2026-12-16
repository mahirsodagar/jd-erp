"""HR / mentor-side student-leave views.

Mirrors the legacy academics/student_leaves.php (mentor approval console,
scoped by batch mentor) and academics/student_leave_report.php (admin
report + delete, campus-scoped). Student-side apply/list lives in
apps/portal.
"""

from django.db.models import Q
from django.http import Http404
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import role_has
from apps.common.csv_export import csv_response, fmt_date, wants_csv
from apps.common.pagination import paged_or_capped

from . import services
from .models import StudentLeaveApplication
from .serializers import (
    DecideStudentLeaveSerializer, StudentLeaveApplicationSerializer,
)


def _has_perm(user, key: str) -> bool:
    # `role_has` hides campus-wide keys for `master.campus.view_own_only`.
    return user.is_authenticated and (user.is_superuser or role_has(user, key))


def _is_mentor_of(user, application) -> bool:
    """True when this user is the batch mentor on that application.

    Mentorship is carried as a denormalised `batch_mentor_email` (legacy
    PHP port), so it is matched by email rather than by FK.
    """
    email = (application.batch_mentor_email or "").lower()
    return bool(email) and email in _mentor_emails(user)


def _mentor_emails(user) -> list[str]:
    """Emails identifying this user as a batch mentor: the account email plus
    the linked employee's primary email (batch_mentor_email is stored as the
    mentor's Employee.email_primary)."""
    emails = []
    if user.email:
        emails.append(user.email.lower())
    emp = getattr(user, "employee", None)
    if emp and emp.email_primary:
        e = emp.email_primary.lower()
        if e not in emails:
            emails.append(e)
    return emails


def _apply_student_filters(qs, params):
    """Campus / program / batch narrowing shared by the mentor console
    and the report. Campus and program sit on the student; batch lives
    on the enrollment, so any enrollment in that batch counts (same rule
    as the Students list)."""
    if v := params.get("campus"):
        qs = qs.filter(student__campus_id=v)
    if v := params.get("program"):
        qs = qs.filter(student__program_id=v)
    if v := params.get("batch"):
        from django.db.models import Exists, OuterRef

        from apps.admissions.models import Enrollment
        qs = qs.filter(Exists(Enrollment.objects.filter(
            student=OuterRef("student_id"), batch_id=v,
        )))
    return qs


class StudentLeaveListView(APIView):
    """Mentor console (default): leaves whose batch mentor is the current
    user. ``?scope=all`` returns every leave for staff holding
    ``student_leaves.view_all`` (used by the report page)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        scope = request.query_params.get("scope", "mine")
        qs = (StudentLeaveApplication.objects
              .select_related("student", "student__campus", "decided_by"))

        if scope == "all":
            if not _has_perm(request.user, "student_leaves.view_all"):
                return Response({"detail": "Permission denied."},
                                status=http.HTTP_403_FORBIDDEN)
        else:
            emails = _mentor_emails(request.user)
            q = Q(pk__in=[])  # no email → no leaves
            for e in emails:
                q |= Q(batch_mentor_email__iexact=e)
            qs = qs.filter(q)

        if v := request.query_params.get("status"):
            qs = qs.filter(status=v)
        if v := request.query_params.get("student"):
            qs = qs.filter(student_id=v)
        qs = _apply_student_filters(qs, request.query_params)
        return paged_or_capped(request, qs, StudentLeaveApplicationSerializer,
                               cap=None, view=self)


class StudentLeaveReportView(APIView):
    """Admin report — campus-scoped. ``student_leaves.report.view_all`` sees
    all campuses; ``student_leaves.report.view`` is limited to the user's
    campuses (legacy role_id==16 vs campus restriction)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        all_campuses = u.is_superuser or _has_perm(u, "student_leaves.report.view_all")
        if not (all_campuses or _has_perm(u, "student_leaves.report.view")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        qs = (StudentLeaveApplication.objects
              .select_related("student", "student__campus", "decided_by")
              .order_by("-created_at"))
        if not all_campuses:
            qs = qs.filter(student__campus__in=u.campuses.all())

        params = request.query_params
        if v := params.get("status"):
            qs = qs.filter(status=v)
        qs = _apply_student_filters(qs, params)
        if wants_csv(request):
            return self._csv(qs)
        return paged_or_capped(request, qs, StudentLeaveApplicationSerializer,
                               cap=5000, view=self)

    def _csv(self, qs):
        # Legacy JD_ERP "Student Leave Report.csv" columns (minus "Action").
        return csv_response("Student Leave Report.csv", [
            "Sl No", "Student ID", "Student Name", "Leave Start Date",
            "Leave End Date", "Days", "Leave Remarks", "Status",
            "Approver Remarks", "Batch Mentor", "Module Mentor", "Campus",
            "Created On",
        ], ([
            i, a.student.application_form_id, a.student.student_name,
            fmt_date(a.leave_date), fmt_date(a.leave_edate), a.days,
            a.student_remarks, a.get_status_display(), a.approver_remarks,
            a.batch_mentor_email, a.module_mentor_email,
            a.student.campus.name if a.student.campus_id else "",
            fmt_date(a.created_at),
        ] for i, a in enumerate(qs.iterator(chunk_size=500), start=1)))


class StudentLeaveDecideView(APIView):
    """Approve or reject one application.

    Approving and rejecting are separate permissions, and both are
    scoped the same way the console list is: you may only decide leaves
    for batches you mentor, unless you hold `student_leaves.view_all`.
    Previously `student_leaves.decide` let you act on any application
    by id, even one the console would never show you.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            app = StudentLeaveApplication.objects.select_related("student").get(pk=pk)
        except StudentLeaveApplication.DoesNotExist as e:
            raise Http404 from e

        s = DecideStudentLeaveSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        decision = s.validated_data["decision"]
        needed = (
            "student_leaves.approve"
            if decision == StudentLeaveApplication.Status.APPROVED
            else "student_leaves.reject"
        )
        if not _has_perm(request.user, needed):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if not (_has_perm(request.user, "student_leaves.view_all")
                or _is_mentor_of(request.user, app)):
            return Response(
                {"detail": "You are not the batch mentor for this student."},
                status=http.HTTP_403_FORBIDDEN,
            )

        try:
            services.decide_leave(
                application=app,
                decision=s.validated_data["decision"],
                remarks=s.validated_data.get("remarks", ""),
                decided_by=request.user,
            )
        except ValueError as e:
            return Response({"detail": str(e)},
                            status=http.HTTP_400_BAD_REQUEST)
        return Response(StudentLeaveApplicationSerializer(app).data)


class StudentLeaveDeleteView(APIView):
    """Legacy student_leave_report.php delete — privileged HR only."""
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        if not _has_perm(request.user, "student_leaves.delete"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            app = StudentLeaveApplication.objects.get(pk=pk)
        except StudentLeaveApplication.DoesNotExist as e:
            raise Http404 from e
        app.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)
