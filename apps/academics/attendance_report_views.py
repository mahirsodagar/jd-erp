"""Attendance Report module — read-only report endpoints (five tabs +
per-module date grid). All gated on `academics.attendance.view_report`.
The per-slot student modal reuses the existing roster endpoint."""

from django.http import Http404, HttpResponse
from django.utils.dateparse import parse_date
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.master.models import Batch

from . import attendance_reports as reports
from . import shortage_letter
from .permissions import has_perm
from apps.common.csv_export import stream_csv_response, wants_csv
from apps.common.filenames import content_disposition
from apps.common.pagination import ClampedPagination


def _can(user) -> bool:
    return user.is_superuser or has_perm(user, "academics.attendance.view_report")


def _deny():
    return Response({"detail": "Permission denied."},
                    status=http.HTTP_403_FORBIDDEN)


def _int(params, key):
    v = params.get(key)
    return int(v) if v and str(v).isdigit() else None


def _common_filters(params) -> dict:
    """Filters shared by the Activity + Instructor-log reports."""
    return {
        "from_date": parse_date(params.get("from") or "") or None,
        "to_date": parse_date(params.get("to") or "") or None,
        "academic_year": _int(params, "academic_year"),
        "campus": _int(params, "campus"),
        "program": _int(params, "program"),
        "batch": _int(params, "batch"),
    }


def _slot_report(request, qs, build, *, filename, header, csv_row):
    """A slot report in one of three shapes:

    * `?page=`       one page, `{count, next, previous, results}` (screen)
    * `?output=csv`  every matching row, streamed
    * neither        plain list of every row, for a web build older than
                     the paging. Slow without filters.
    """
    if wants_csv(request):
        return stream_csv_response(
            filename, header, (csv_row(r) for r in reports.iter_rows(qs, build)))
    if not request.query_params.get("page"):
        return Response(list(reports.iter_rows(qs, build)))
    paginator = ClampedPagination()
    return paginator.get_paginated_response(
        build(paginator.paginate_queryset(qs, request)))


def _activity_response(request, filename, **filters):
    return _slot_report(
        request, reports.activity_slots(**filters), reports.activity_rows,
        filename=filename, header=reports.ACTIVITY_CSV_HEADER,
        csv_row=reports.activity_csv_row)


class ActivityReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can(request.user):
            return _deny()
        return _activity_response(request, "Activity Report",
                                  **_common_filters(request.query_params))


class InstructorLogView(APIView):
    """Per-faculty teaching activity. Split off `view_report` — it reads
    as a performance view of a named colleague, not a class register.
    Newest first by default (like Activity); `?order=asc` flips it."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not has_perm(request.user,
                        "academics.attendance.view_instructor_log"):
            return _deny()
        p = request.query_params
        return _activity_response(
            request, "Instructor Log",
            instructor=pk,
            order="asc" if p.get("order") == "asc" else "desc",
            from_date=parse_date(p.get("from") or "") or None,
            to_date=parse_date(p.get("to") or "") or None,
            academic_year=_int(p, "academic_year"),
            campus=_int(p, "campus"),
        )


class RemarksReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can(request.user):
            return _deny()
        p = request.query_params
        qs = reports.remarks_slots(
            batch=_int(p, "batch"),
            subject=_int(p, "subject"),
            from_date=parse_date(p.get("from") or "") or None,
            to_date=parse_date(p.get("to") or "") or None,
        )
        return _slot_report(
            request, qs, reports.remarks_rows, filename="Remarks Report",
            header=reports.REMARKS_CSV_HEADER,
            csv_row=reports.remarks_csv_row)


class BatchWiseReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not _can(request.user):
            return _deny()
        try:
            batch = Batch.objects.get(pk=pk)
        except Batch.DoesNotExist as e:
            raise Http404 from e
        p = request.query_params
        return Response(reports.batch_wise_report(
            batch=batch,
            from_date=parse_date(p.get("from") or "") or None,
            to_date=parse_date(p.get("to") or "") or None,
            semester=_int(p, "semester"),
        ))


class ProgramWiseReportView(APIView):
    """Program Wise tab: one row per batch of the program."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not _can(request.user):
            return _deny()
        from apps.master.models import Program
        try:
            program = Program.objects.get(pk=pk)
        except Program.DoesNotExist as e:
            raise Http404 from e
        p = request.query_params
        return Response(reports.program_wise_report(
            program=program,
            campus=_int(p, "campus"),
            academic_year=_int(p, "academic_year"),
            from_date=parse_date(p.get("from") or "") or None,
            to_date=parse_date(p.get("to") or "") or None,
        ))


class ShortageLetterView(APIView):
    """GET — Shortage of Attendance letter PDF (legacy Batch-Wise
    "Shortage of Attendance (Download)"). `?student=<id>` for one
    student, omitted for every shortage student on one PDF. Takes the
    same from / to / semester filters as the Batch-Wise report."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not _can(request.user):
            return _deny()
        try:
            batch = Batch.objects.get(pk=pk)
        except Batch.DoesNotExist as e:
            raise Http404 from e
        p = request.query_params
        to_date = parse_date(p.get("to") or "") or None
        student = _int(p, "student")
        from_date = parse_date(p.get("from") or "") or None
        subjects, rows = shortage_letter.shortage_rows(
            batch=batch,
            from_date=from_date,
            to_date=to_date,
            semester=_int(p, "semester"),
            student_id=student,
        )
        if not rows:
            return Response(
                {"detail": ("This student is not below 75% attendance."
                            if student else
                            "No student in this report is below 75% attendance.")},
                status=http.HTTP_400_BAD_REQUEST,
            )
        from datetime import date
        as_of = min(to_date, date.today()) if to_date else date.today()
        pdf = shortage_letter.render_shortage_letters(
            batch=batch, subjects=subjects, rows=rows, as_of=as_of,
            from_date=from_date, summary=student is None)
        who = ((rows[0].get("name") or rows[0]["application_form_id"] or student)
               if student else batch.name)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = content_disposition(
            [who, "Shortage of Attendance"], ".pdf")
        return resp


class BatchSemestersView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not _can(request.user):
            return _deny()
        try:
            batch = Batch.objects.get(pk=pk)
        except Batch.DoesNotExist as e:
            raise Http404 from e
        return Response(reports.batch_semesters(batch))


class StudentWiseReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not _can(request.user):
            return _deny()
        from apps.admissions.models import Student
        try:
            student = Student.objects.get(pk=pk)
        except Student.DoesNotExist as e:
            raise Http404 from e
        p = request.query_params
        return Response(reports.student_wise_report(
            student=student,
            from_date=parse_date(p.get("from") or "") or None,
            to_date=parse_date(p.get("to") or "") or None,
        ))


class ModuleGridView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can(request.user):
            return _deny()
        p = request.query_params
        subject_id = _int(p, "subject")
        batch_id = _int(p, "batch")
        if not subject_id or not batch_id:
            return Response({"detail": "subject and batch are required."},
                            status=http.HTTP_400_BAD_REQUEST)
        try:
            batch = Batch.objects.get(pk=batch_id)
        except Batch.DoesNotExist as e:
            raise Http404 from e
        return Response(reports.module_grid(
            subject_id=subject_id,
            batch=batch,
            from_date=parse_date(p.get("from") or "") or None,
            to_date=parse_date(p.get("to") or "") or None,
        ))
