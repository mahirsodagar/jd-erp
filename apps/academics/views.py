from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.master.models import (
    Batch, Classroom, Subject, TimeSlot,
)
from apps.employees.models import Employee

from .attendance_service import (
    attendance_deadline, attendance_window_open,
    batch_attendance_summary, bulk_mark, freeze_attendance,
    notify_absent_students, relock_attendance, roster_for,
    student_attendance_summary, unfreeze_attendance, unlock_attendance,
)
from .cert_notify import (
    notify_certificate_decision, notify_certificate_requested,
)
from .cert_service import (
    build_snapshot, check_eligibility, generate_certificate_no,
    graduate_enrollment, render_certificate_pdf,
)
from .marks_service import (
    build_transcript, grade_submission, marks_sheet, publish_marks,
    save_marks_sheet, set_marks_sheet_published,
    submission_status_after_save, unpublish_marks,
)
from . import lesson_service
from .models import (
    AlumniRecord, Assignment, AssignmentSubmission, Attendance,
    Certificate, Lesson, MarksEntry, ScheduleSlot,
)
from apps.accounts.permissions import own_campus_only

from .permissions import ScheduleAccess, TimetableAccess, has_perm
from .timetable_notify import (
    notify_batch_published, notify_batch_removed, notify_slot,
)
from .serializers import (
    AlumniRecordSerializer, AlumniSelfUpdateSerializer,
    AssignmentSerializer, AssignmentSubmissionSerializer,
    LessonSerializer, LessonReviewSerializer, LessonReopenSerializer,
    AttendanceSerializer, BulkMarkAttendanceSerializer,
    BulkWeeklyPublishSerializer, CertificateIssueSerializer,
    CertificateRejectSerializer, CertificateRequestSerializer,
    MyCertificateRequestSerializer,
    CertificateSerializer, FreezeSerializer, MarksEntrySerializer,
    MarksSheetKeySerializer, MarksSheetPublishSerializer,
    MarksSheetSaveSerializer,
    ScheduleSlotSerializer, StudentSubmitSerializer, SubmissionGradeSerializer,
    WeeklyGridPublishSerializer,
)
from .services import (
    bulk_publish_weekly, bulk_publish_weekly_grid,
    create_slot, detect_conflicts,
)
from apps.common.filenames import content_disposition
from apps.common.pagination import paged_or_capped


def _forced(request, user) -> bool:
    """True when the caller asked to force past a classroom clash AND is
    allowed to. Overriding a room double-booking is its own permission —
    the slot records it via `classroom_conflict_overridden`."""
    if not request.data.get("force", False):
        return False
    return has_perm(user, "academics.schedule.override_conflict")


def _scope(qs, user):
    """Campus-scope mutations."""
    if user.is_superuser or has_perm(user, "academics.schedule.view_all"):
        return qs
    return qs.filter(batch__campus__in=user.campuses.all())


def _read_scope(qs, user):
    """What the Timetable page lists (2026-11-26): everything
    for `academics.schedule.view_all` holders (admin roles, HoD), only
    the caller's OWN classes for everyone else — a faculty member with
    the plain `view` key sees their timetable, not the whole campus's.
    A staff login with no Employee row sees nothing."""
    if user.is_superuser or has_perm(user, "academics.schedule.view_all"):
        return qs
    emp = getattr(user, "employee", None)
    if emp is None:
        return qs.none()
    return qs.filter(instructor=emp)


#: Longest from–to range the calendar gets without the list's row cap.
CALENDAR_MAX_DAYS = 42


def _calendar_scope(qs, user):
    """What the Calendar page shows (`?calendar=1`, 2026-12-21): every
    faculty member's sessions for anyone holding `view_calendar`. Only
    `master.campus.view_own_only` narrows it, to the user's campuses.
    Reading only: edit / delete keep `_scope`."""
    if not has_perm(user, "academics.schedule.view_calendar"):
        return _read_scope(qs, user)
    if own_campus_only(user):
        return qs.filter(batch__campus__in=user.campuses.all())
    return qs


# --- Schedule slot CRUD -----------------------------------------------

class ScheduleSlotListCreateView(APIView):
    permission_classes = [IsAuthenticated, TimetableAccess]

    def get(self, request):
        qs = ScheduleSlot.objects.select_related(
            "batch", "batch__campus", "subject", "instructor", "classroom", "time_slot",
        )
        params = request.query_params
        cap = 1000
        if _truthy(params.get("calendar", "")):
            qs = _calendar_scope(qs, request.user)
            # Everyone's week can pass the cap, and a cut-off calendar
            # would silently miss the last days. Short ranges only.
            start = parse_date(params.get("from") or "")
            end = parse_date(params.get("to") or "")
            if start and end and (end - start).days <= CALENDAR_MAX_DAYS:
                cap = None
        else:
            qs = _read_scope(qs, request.user)
        if v := params.get("campus"):
            qs = qs.filter(batch__campus_id=v)
        if v := params.get("batch"):
            qs = qs.filter(batch_id=v)
        if v := params.get("instructor"):
            qs = qs.filter(instructor_id=v)
        if v := params.get("classroom"):
            qs = qs.filter(classroom_id=v)
        if v := params.get("subject"):
            qs = qs.filter(subject_id=v)
        if v := params.get("status"):
            qs = qs.filter(status=v)
        if v := params.get("date"):
            if d := parse_date(v):
                qs = qs.filter(date=d)
        else:
            if v := params.get("from"):
                if d := parse_date(v):
                    qs = qs.filter(date__gte=d)
            if v := params.get("to"):
                if d := parse_date(v):
                    qs = qs.filter(date__lte=d)
        return paged_or_capped(request, qs, ScheduleSlotSerializer, cap=cap, view=self)

    def post(self, request):
        s = ScheduleSlotSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        slot, report = create_slot(
            batch=d["batch"], subject=d["subject"],
            instructor=d["instructor"], classroom=d.get("classroom"),
            time_slot=d["time_slot"], date=d["date"],
            created_by=request.user,
            force=_forced(request, request.user),
            notes=d.get("notes", ""),
        )
        if not slot:
            code = (http.HTTP_409_CONFLICT
                    if report["errors"]
                    else http.HTTP_400_BAD_REQUEST)
            return Response(report, status=code)
        notify_slot(slot, verb="scheduled", actor=request.user)
        return Response(ScheduleSlotSerializer(slot).data,
                        status=http.HTTP_201_CREATED)


class ScheduleSlotDetailView(APIView):
    permission_classes = [IsAuthenticated, TimetableAccess]

    def _obj(self, pk, *, qs):
        """Same scoping as the list (`_read_scope`) and purge (`_scope`):
        a slot outside the caller's scope does not exist for them."""
        try:
            return qs.get(pk=pk)
        except ScheduleSlot.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        slot = self._obj(pk, qs=_read_scope(ScheduleSlot.objects.all(), request.user))
        return Response(ScheduleSlotSerializer(slot).data)

    def patch(self, request, pk):
        slot = self._obj(pk, qs=_scope(ScheduleSlot.objects.all(), request.user))
        # Re-validate conflicts if a key field changes.
        force = _forced(request, request.user)
        s = ScheduleSlotSerializer(slot, data=request.data, partial=True)
        s.is_valid(raise_exception=True)

        new_batch = s.validated_data.get("batch", slot.batch)
        new_subject = s.validated_data.get("subject", slot.subject)
        new_instr = s.validated_data.get("instructor", slot.instructor)
        new_room = s.validated_data.get("classroom", slot.classroom)
        new_ts = s.validated_data.get("time_slot", slot.time_slot)
        new_date = s.validated_data.get("date", slot.date)

        report = detect_conflicts(
            batch=new_batch, instructor=new_instr,
            classroom=new_room, time_slot=new_ts, date=new_date,
            exclude_id=slot.pk,
        )
        if report["errors"]:
            return Response(report, status=http.HTTP_409_CONFLICT)
        if report["warnings"] and not force:
            return Response(report, status=http.HTTP_400_BAD_REQUEST)

        slot.batch = new_batch
        slot.subject = new_subject
        slot.instructor = new_instr
        slot.classroom = new_room
        slot.time_slot = new_ts
        slot.date = new_date
        slot.notes = s.validated_data.get("notes", slot.notes)
        slot.classroom_conflict_overridden = bool(report["warnings"] and force)
        slot.save()
        notify_slot(slot, verb="updated", actor=request.user)
        return Response(ScheduleSlotSerializer(slot).data)

    def delete(self, request, pk):
        slot = self._obj(pk, qs=_scope(ScheduleSlot.objects.all(), request.user))
        slot.status = ScheduleSlot.Status.CANCELLED
        slot.save(update_fields=["status", "updated_at"])
        notify_slot(slot, verb="cancelled", actor=request.user)
        return Response(status=http.HTTP_204_NO_CONTENT)


def _truthy(v) -> bool:
    return str(v).lower() in ("1", "true", "yes", "on")


class ScheduleSlotPurgeView(APIView):
    """`DELETE` — permanently remove one slot (the plain DELETE above only
    cancels it). Attendance rows cascade, so a slot whose register was
    already taken is refused with 409 unless `?force=1`."""
    permission_classes = [IsAuthenticated, TimetableAccess]

    def delete(self, request, pk):
        try:
            slot = _scope(ScheduleSlot.objects.all(), request.user).get(pk=pk)
        except ScheduleSlot.DoesNotExist as e:
            raise Http404 from e
        marked = Attendance.objects.filter(schedule_slot=slot).count()
        if marked and not _truthy(request.query_params.get("force")):
            return Response(
                {"detail": f"Attendance has been marked for {marked} "
                           "student(s) on this slot. Cancel it instead, or "
                           "force-delete to erase the register too.",
                 "attendance_count": marked},
                status=http.HTTP_409_CONFLICT,
            )
        if slot.status == ScheduleSlot.Status.SCHEDULED:
            notify_slot(slot, verb="removed", actor=request.user)
        slot.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class BulkDeleteScheduleView(APIView):
    """`POST {batch, from, to, force?}` — permanently delete every slot
    of one batch in a date range (undo of a weekly publish). Slots with
    attendance are skipped unless `force` is true."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not has_perm(request.user, "academics.schedule.delete"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        from_date = parse_date(str(request.data.get("from") or ""))
        to_date = parse_date(str(request.data.get("to") or ""))
        batch_id = request.data.get("batch")
        if not (batch_id and from_date and to_date):
            return Response({"detail": "batch, from and to are required."},
                            status=http.HTTP_400_BAD_REQUEST)
        if from_date > to_date:
            return Response({"detail": "from must be on or before to."},
                            status=http.HTTP_400_BAD_REQUEST)
        force = _truthy(request.data.get("force", False))

        qs = _scope(ScheduleSlot.objects.all(), request.user).filter(
            batch_id=batch_id, date__gte=from_date, date__lte=to_date,
        )
        if v := request.data.get("instructor"):
            qs = qs.filter(instructor_id=v)
        with_attendance = set(
            Attendance.objects.filter(schedule_slot__in=qs)
            .values_list("schedule_slot_id", flat=True)
        )
        skipped = 0
        if not force and with_attendance:
            skipped = len(with_attendance)
            qs = qs.exclude(pk__in=with_attendance)

        slots = list(qs.select_related("batch", "subject", "time_slot",
                                       "instructor"))
        live = [s for s in slots if s.status == ScheduleSlot.Status.SCHEDULED]
        if live:
            batch = live[0].batch
            notify_batch_removed(
                batch, instructors={s.instructor for s in live},
                start_date=from_date, end_date=to_date,
                removed=len(live), actor=request.user,
            )
        deleted = len(slots)
        ScheduleSlot.objects.filter(pk__in=[s.pk for s in slots]).delete()
        return Response({"deleted": deleted,
                         "skipped_with_attendance": skipped})


# --- Bulk weekly publish ----------------------------------------------

def _wrong_campus_slots(batch, time_slots):
    """Labels of slots that belong to a campus other than the batch's.
    Slots with no campus (made before 2026-12-23) fit everywhere."""
    return sorted(t.label for t in time_slots
                  if t.campus_id and t.campus_id != batch.campus_id)


class BulkWeeklyPublishView(APIView):
    # Not `ScheduleAccess`: that gates POST on `schedule.add`, and
    # publishing has its own key.
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not has_perm(request.user, "academics.schedule.publish"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        s = BulkWeeklyPublishSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data

        # Resolve FK ids
        try:
            batch = Batch.objects.get(pk=d["batch"])
            subject = Subject.objects.get(pk=d["subject"])
            instructor = Employee.objects.get(pk=d["instructor"])
            time_slot = TimeSlot.objects.get(pk=d["time_slot"])
            classroom = (Classroom.objects.get(pk=d["classroom"])
                         if d.get("classroom") else None)
        except (Batch.DoesNotExist, Subject.DoesNotExist,
                Employee.DoesNotExist, TimeSlot.DoesNotExist,
                Classroom.DoesNotExist) as e:
            return Response({"detail": f"Master id not found: {e}"},
                            status=http.HTTP_400_BAD_REQUEST)
        if _wrong_campus_slots(batch, [time_slot]):
            return Response({"time_slot": "This time slot belongs to another campus."},
                            status=http.HTTP_400_BAD_REQUEST)

        result = bulk_publish_weekly(
            start_date=d["start_date"], end_date=d["end_date"],
            weekday=d["weekday"], batch=batch, subject=subject,
            instructor=instructor, classroom=classroom,
            time_slot=time_slot, created_by=request.user,
            force=d.get("force", False) and _forced(request, request.user),
        )
        notify_batch_published(
            batch, instructors=[instructor],
            start_date=d["start_date"], end_date=d["end_date"],
            created=len(result["created"]), actor=request.user,
        )
        return Response(result, status=http.HTTP_201_CREATED)


class WeeklyGridPublishView(APIView):
    """PHP `schedule.php` "Publish Time Table" equivalent — accepts the
    entire weekday × time_slot grid for one batch and expands it across
    the date range in one transaction."""

    # Not `ScheduleAccess` — see `BulkWeeklyPublishView`.
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not has_perm(request.user, "academics.schedule.publish"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = WeeklyGridPublishSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data

        try:
            batch = Batch.objects.get(pk=d["batch"])
        except Batch.DoesNotExist:
            return Response({"batch": "Not found."},
                            status=http.HTTP_400_BAD_REQUEST)

        # Pre-fetch each unique FK referenced by the cells so we error
        # out cleanly before any row is written.
        subject_ids = {c["subject"] for c in d["cells"]}
        instructor_ids = {c["instructor"] for c in d["cells"]}
        classroom_ids = {c["classroom"] for c in d["cells"]
                         if c.get("classroom")}
        time_slot_ids = {c["time_slot"] for c in d["cells"]}

        subjects = {s.id: s for s in Subject.objects.filter(pk__in=subject_ids)}
        instructors = {e.id: e for e in
                       Employee.objects.filter(pk__in=instructor_ids)}
        classrooms = {c.id: c for c in
                      Classroom.objects.filter(pk__in=classroom_ids)}
        time_slots = {t.id: t for t in
                      TimeSlot.objects.filter(pk__in=time_slot_ids)}

        missing: list[str] = []
        if subject_ids - subjects.keys():
            missing.append(f"subjects: {sorted(subject_ids - subjects.keys())}")
        if instructor_ids - instructors.keys():
            missing.append(f"instructors: {sorted(instructor_ids - instructors.keys())}")
        if classroom_ids - classrooms.keys():
            missing.append(f"classrooms: {sorted(classroom_ids - classrooms.keys())}")
        if time_slot_ids - time_slots.keys():
            missing.append(f"time_slots: {sorted(time_slot_ids - time_slots.keys())}")
        if missing:
            return Response({"detail": "Unknown master ids: " + "; ".join(missing)},
                            status=http.HTTP_400_BAD_REQUEST)
        if wrong := _wrong_campus_slots(batch, time_slots.values()):
            return Response({"detail": "These time slots belong to another campus: "
                                       + ", ".join(wrong)},
                            status=http.HTTP_400_BAD_REQUEST)

        def _resolve(cell):
            return {
                "subject": subjects[cell["subject"]],
                "instructor": instructors[cell["instructor"]],
                "classroom": classrooms.get(cell.get("classroom"))
                if cell.get("classroom") else None,
                "time_slot": time_slots[cell["time_slot"]],
            }

        result = bulk_publish_weekly_grid(
            start_date=d["start_date"], end_date=d["end_date"],
            batch=batch, cells=d["cells"], resolver=_resolve,
            created_by=request.user,
            force=d.get("force", False) and _forced(request, request.user),
        )
        notify_batch_published(
            batch, instructors=instructors.values(),
            start_date=d["start_date"], end_date=d["end_date"],
            created=result["total_created"], actor=request.user,
        )
        return Response(result, status=http.HTTP_201_CREATED)


# --- "My timetable" --------------------------------------------------

class MyTimetableView(APIView):
    """Returns scheduled slots for the requesting user.

    - If the user is linked to an Employee → returns slots where that
      Employee is the instructor.
    - If the user is linked to a Student → returns slots for any of
      that student's active enrollment batches.
    - Otherwise returns an empty list.

    Only SCHEDULED slots unless `?status=any` (every status) or
    `?status=<STATUS>`. The dashboard's Today's Sessions strip reads this
    endpoint so a faculty member only ever sees their own classes — the
    filter is enforced here, not in the browser.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        params = request.query_params
        from_date = parse_date(params.get("from") or "")
        to_date = parse_date(params.get("to") or "")

        qs = ScheduleSlot.objects.select_related(
            "batch", "batch__campus", "subject", "instructor", "classroom", "time_slot",
        )
        status_param = (params.get("status") or "").strip().upper()
        if status_param != "ANY":
            qs = qs.filter(status=status_param or ScheduleSlot.Status.SCHEDULED)
        if from_date:
            qs = qs.filter(date__gte=from_date)
        if to_date:
            qs = qs.filter(date__lte=to_date)

        # Instructor view
        emp = getattr(u, "employee", None)
        if emp is not None:
            qs = qs.filter(instructor=emp)
            return Response(ScheduleSlotSerializer(qs, many=True).data)

        # Student view
        student = getattr(u, "student", None)
        if student is not None:
            batch_ids = list(student.enrollments.values_list("batch_id", flat=True))
            qs = qs.filter(batch_id__in=batch_ids)
            return Response(ScheduleSlotSerializer(qs, many=True).data)

        return Response([])


class MyTimetableSummaryView(APIView):
    """Counts of the requesting employee's own classes, for the dashboard
    "Total Classes" tile (ported from the legacy PHP dashboard, which
    counted every `timetable_pub` row for the instructor).

    `total` is every class ever assigned to the caller that was not
    cancelled; `completed` / `scheduled` split it by status; `today` is
    the non-cancelled count for today; `cancelled` is reported
    separately. Pass `from` / `to` (ISO dates) to restrict the range.
    Students and users without an Employee get all zeros.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        params = request.query_params
        from_date = parse_date(params.get("from") or "")
        to_date = parse_date(params.get("to") or "")

        emp = getattr(request.user, "employee", None)
        zero = {"total": 0, "scheduled": 0, "completed": 0,
                "cancelled": 0, "today": 0}
        if emp is None:
            return Response(zero)

        qs = ScheduleSlot.objects.filter(instructor=emp)
        if from_date:
            qs = qs.filter(date__gte=from_date)
        if to_date:
            qs = qs.filter(date__lte=to_date)

        by_status = {
            row["status"]: row["n"]
            for row in qs.values("status").annotate(n=Count("id"))
        }
        scheduled = by_status.get(ScheduleSlot.Status.SCHEDULED, 0)
        completed = by_status.get(ScheduleSlot.Status.COMPLETED, 0)
        cancelled = by_status.get(ScheduleSlot.Status.CANCELLED, 0)
        today = (
            qs.filter(date=timezone.localdate())
            .exclude(status=ScheduleSlot.Status.CANCELLED)
            .count()
        )
        return Response({
            "total": scheduled + completed,
            "scheduled": scheduled,
            "completed": completed,
            "cancelled": cancelled,
            "today": today,
        })


# --- Conflict-check (dry-run) ----------------------------------------

class ConflictCheckView(APIView):
    """Dry-run check — returns what would happen if a slot was created
    with the given fields. Useful for the HOD UI to give live feedback
    before submitting."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        # A dry run writes nothing, so anyone who may create, publish or
        # edit slots can ask for one.
        if not any(has_perm(request.user, f"academics.schedule.{k}")
                   for k in ("add", "publish", "edit")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            batch = Batch.objects.get(pk=request.data.get("batch"))
            instructor = Employee.objects.get(pk=request.data.get("instructor"))
            time_slot = TimeSlot.objects.get(pk=request.data.get("time_slot"))
        except (Batch.DoesNotExist, Employee.DoesNotExist,
                TimeSlot.DoesNotExist) as e:
            return Response({"detail": f"Master id not found: {e}"},
                            status=http.HTTP_400_BAD_REQUEST)
        classroom_id = request.data.get("classroom")
        classroom = (Classroom.objects.filter(pk=classroom_id).first()
                     if classroom_id else None)
        date = parse_date(request.data.get("date") or "")
        if not date:
            return Response({"date": "Required."}, status=http.HTTP_400_BAD_REQUEST)

        report = detect_conflicts(
            batch=batch, instructor=instructor,
            classroom=classroom, time_slot=time_slot, date=date,
        )
        return Response(report)


# === G.2 — Attendance ================================================

def _can_mark_attendance(user, slot: ScheduleSlot) -> bool:
    """Only the faculty member assigned to the slot (`slot.instructor`)
    may mark it. `academics.attendance.mark` is the admin override for
    corrections — it is deliberately NOT part of the Faculty / HOD
    roles (roles.0005), so another faculty member is refused."""
    if user.is_superuser:
        return True
    emp = getattr(user, "employee", None)
    if emp is not None and slot.instructor_id == emp.id:
        return True
    return has_perm(user, "academics.attendance.mark")


def _is_attendance_admin(user) -> bool:
    """Admin override holders edit any register at any time."""
    return user.is_superuser or has_perm(user, "academics.attendance.mark")


def _attendance_taken(slot: ScheduleSlot) -> bool:
    return Attendance.objects.filter(schedule_slot=slot).exists()


def _edit_locked(user, slot: ScheduleSlot) -> bool:
    """Client rule 2026-12-06: once the assigned faculty member has taken
    attendance, they may not mark or edit it again — "Attendance Already
    Taken". Admins (`academics.attendance.mark` / superuser) edit freely.
    A faculty correction needs an admin to grant edit access, which is the
    existing slot unlock (`attendance_unlocked`) and is consumed by the
    faculty member's next save (see `AttendanceRosterView.post`)."""
    if _is_attendance_admin(user):
        return False
    return _attendance_taken(slot) and not slot.attendance_unlocked


def _user_display_name(user) -> str:
    from apps.fees.services.pdf import user_display_name
    return user_display_name(user)


ALREADY_TAKEN_MESSAGE = (
    "Attendance Already Taken. Attendance for this class has already been "
    "recorded and cannot be changed. If a correction is needed, please "
    "email the Admin team to request edit access."
)


class AttendanceRosterView(APIView):
    """`GET` — returns the slot's roster + each student's current
    attendance row (or null). `POST` — bulk mark.

    Both methods allow the slot's own instructor through; everyone else
    needs `academics.attendance.view_roster` to read and
    `academics.attendance.mark` to write."""
    permission_classes = [IsAuthenticated]

    def _slot(self, pk):
        try:
            return ScheduleSlot.objects.select_related(
                "batch", "subject", "time_slot",
            ).get(pk=pk)
        except ScheduleSlot.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        slot = self._slot(pk)
        if not (_can_mark_attendance(request.user, slot)
                or has_perm(request.user, "academics.attendance.view_roster")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        existing = {
            a.student_id: a
            for a in Attendance.objects.filter(schedule_slot=slot)
            .select_related("marked_by")
        }
        latest = max(existing.values(), key=lambda a: a.marked_at,
                     default=None)
        rows = []
        for enr in roster_for(slot):
            s = enr.student
            a = existing.get(s.id)
            rows.append({
                "student_id": s.id,
                "application_form_id": s.application_form_id,
                "name": s.student_name,
                "status": a.status if a else None,
                "note": a.note if a else "",
                "attendance_id": a.id if a else None,
            })
        return Response({
            "schedule_slot_id": slot.id,
            "date": str(slot.date),
            "subject": slot.subject.name,
            "batch": slot.batch.name,
            "slot_status": slot.status,
            "frozen": slot.attendance_frozen,
            "frozen_at": slot.attendance_frozen_at,
            "frozen_by": (slot.attendance_frozen_by.username
                          if slot.attendance_frozen_by_id else None),
            "window_closes_at": attendance_deadline(slot),
            "window_open": attendance_window_open(slot),
            "unlocked": slot.attendance_unlocked,
            "remarks": slot.notes,
            # Whether THIS user may write the register (assigned faculty
            # or admin override). A view_roster-only reader gets False
            # and the UI locks the register instead of failing on save.
            "can_mark": _can_mark_attendance(request.user, slot),
            # Already-taken lock (2026-12-06). `taken` = any row saved;
            # `edit_locked` = THIS user may not write again until an admin
            # grants edit access (unlock). Admins are never edit-locked.
            "taken": latest is not None,
            "taken_at": latest.marked_at if latest else None,
            "taken_by": (
                _user_display_name(latest.marked_by)
                if latest and latest.marked_by_id else None
            ),
            "edit_locked": _edit_locked(request.user, slot),
            "is_admin": _is_attendance_admin(request.user),
            "roster": rows,
        })

    def post(self, request, pk):
        slot = self._slot(pk)

        if not _can_mark_attendance(request.user, slot):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        # A cancelled class never happened — nobody may mark it, not
        # even an admin. Restore the slot (edit → Scheduled) first.
        if slot.status == ScheduleSlot.Status.CANCELLED:
            return Response(
                {"detail": "This class was cancelled. Attendance cannot "
                           "be marked for a cancelled slot."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        # Faculty mark a register ONCE. A second save is refused until an
        # admin grants edit access (unlock); admins always pass.
        if _edit_locked(request.user, slot):
            return Response({"detail": ALREADY_TAKEN_MESSAGE},
                            status=http.HTTP_400_BAD_REQUEST)

        if slot.attendance_frozen and not has_perm(
            request.user, "academics.attendance.edit_frozen"
        ):
            return Response(
                {"detail": "Attendance is frozen for this slot. "
                           "Unfreeze first or use an admin with "
                           "academics.attendance.edit_frozen."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        # Legacy 15-minute rule; admins holding edit_frozen may still
        # correct a register after the window.
        if not attendance_window_open(slot) and not has_perm(
            request.user, "academics.attendance.edit_frozen"
        ):
            return Response(
                {"detail": "Attendance marking time is closed (15 minutes "
                           "after class start). Please contact the admin "
                           "team."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        s = BulkMarkAttendanceSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        # Legacy made remarks required when the register is first taken
        # and optional on later edits (academics/aget.php:2396 vs :2610).
        remarks = s.validated_data.get("remarks")
        first_marking = not Attendance.objects.filter(
            schedule_slot=slot).exists()
        if first_marking and not (remarks or "").strip():
            return Response(
                {"remarks": ["Remarks are required when taking "
                             "attendance."]},
                status=http.HTTP_400_BAD_REQUEST,
            )

        result = bulk_mark(
            slot=slot, marks=s.validated_data["marks"],
            marked_by=request.user,
        )
        if remarks is not None:
            slot.notes = remarks.strip()
            slot.save(update_fields=["notes"])

        # Admin-granted edit access is single-use: the faculty member's
        # save consumes it, so the register locks again right away.
        if slot.attendance_unlocked and not _is_attendance_admin(request.user):
            relock_attendance(slot=slot, by_user=request.user)

        # Absent SMS/email/WhatsApp go out automatically once the register
        # is saved (institute policy). The helper skips students who were
        # already alerted for this slot, so re-saves don't double-text.
        notified = notify_absent_students(slot)

        return Response({**result, "notified_absent": notified},
                        status=http.HTTP_200_OK)


class AttendanceFreezeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            slot = ScheduleSlot.objects.get(pk=pk)
        except ScheduleSlot.DoesNotExist as e:
            raise Http404 from e
        # Same access rule as marking — instructor or perm holder.
        if not (_can_mark_attendance(request.user, slot)
                or has_perm(request.user, "academics.attendance.freeze")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if slot.attendance_frozen:
            return Response({"detail": "Already frozen."},
                            status=http.HTTP_400_BAD_REQUEST)
        freeze_attendance(slot=slot, by_user=request.user)
        return Response({"frozen": True})


class AttendanceUnfreezeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            slot = ScheduleSlot.objects.get(pk=pk)
        except ScheduleSlot.DoesNotExist as e:
            raise Http404 from e
        # Unfreeze is admin-only.
        if not has_perm(request.user, "academics.attendance.freeze"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if not slot.attendance_frozen:
            return Response({"detail": "Not frozen."},
                            status=http.HTTP_400_BAD_REQUEST)
        unfreeze_attendance(slot=slot, by_user=request.user)
        return Response({"frozen": False})


class AttendanceUnlockView(APIView):
    """`POST` re-opens marking on a slot past its 15-minute window;
    `DELETE` closes it again. Admin-only (legacy freeze checkbox)."""
    permission_classes = [IsAuthenticated]

    def _slot(self, request, pk):
        if not has_perm(request.user, "academics.attendance.freeze"):
            return None, Response({"detail": "Permission denied."},
                                  status=http.HTTP_403_FORBIDDEN)
        try:
            return ScheduleSlot.objects.get(pk=pk), None
        except ScheduleSlot.DoesNotExist as e:
            raise Http404 from e

    def post(self, request, pk):
        slot, denied = self._slot(request, pk)
        if denied:
            return denied
        unlock_attendance(slot=slot, by_user=request.user)
        return Response({"unlocked": True})

    def delete(self, request, pk):
        slot, denied = self._slot(request, pk)
        if denied:
            return denied
        relock_attendance(slot=slot, by_user=request.user)
        return Response({"unlocked": False})


# --- Reports ----------------------------------------------------------

class BatchAttendanceReportView(APIView):
    permission_classes = [IsAuthenticated, ScheduleAccess]

    def get(self, request, pk):
        try:
            batch = Batch.objects.get(pk=pk)
        except Batch.DoesNotExist as e:
            raise Http404 from e
        # Campus membership alone used to be enough here, unlike every
        # other attendance report. It now needs the report permission,
        # scoped to your campuses unless you hold view_all_campuses.
        u = request.user
        if not has_perm(u, "academics.attendance.view_report"):
            raise Http404
        if not (has_perm(u, "academics.attendance.view_all_campuses")
                or u.campuses.filter(pk=batch.campus_id).exists()):
            raise Http404
        params = request.query_params
        from_date = parse_date(params.get("from") or "") or None
        to_date = parse_date(params.get("to") or "") or None
        rows = batch_attendance_summary(
            batch=batch, from_date=from_date, to_date=to_date,
        )
        return Response({
            "batch_id": batch.id,
            "batch_name": batch.name,
            "from": str(from_date) if from_date else None,
            "to": str(to_date) if to_date else None,
            "rows": rows,
        })


class StudentAttendanceReportView(APIView):
    permission_classes = [IsAuthenticated, ScheduleAccess]

    def get(self, request, pk):
        from apps.admissions.models import Student
        try:
            student = Student.objects.get(pk=pk)
        except Student.DoesNotExist as e:
            raise Http404 from e
        # Self, superuser, or HR with the explicit view_report perm.
        # Campus assignment alone is NOT enough — otherwise classmates
        # could see each other.
        u = request.user
        is_self = (student.user_account_id == u.id)
        if not (u.is_superuser or is_self
                or has_perm(u, "academics.attendance.view_report")):
            raise Http404

        params = request.query_params
        from_date = parse_date(params.get("from") or "") or None
        to_date = parse_date(params.get("to") or "") or None
        return Response(student_attendance_summary(
            student=student, from_date=from_date, to_date=to_date,
        ))


class MyAttendanceView(APIView):
    """Logged-in student fetches their own attendance summary."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response(
                {"detail": "No student record linked to this user."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        params = request.query_params
        from_date = parse_date(params.get("from") or "") or None
        to_date = parse_date(params.get("to") or "") or None
        return Response(student_attendance_summary(
            student=student, from_date=from_date, to_date=to_date,
        ))


# === G.3 — Assignments + Marks ======================================

def _is_assignment_owner(user, assignment) -> bool:
    """A faculty 'owns' an assignment they created. Used to gate
    grade/edit. Superusers and holders of `academics.assignment.edit_any`
    / `academics.assignment.delete_any` bypass."""
    if user.is_superuser:
        return True
    return assignment.created_by_id == user.id


# --- Assignment CRUD --------------------------------------------------

class AssignmentListCreateView(APIView):
    """Faculty side: list + create assignments. Students use
    `/api/academics/assignments/me/`."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if not has_perm(u, "academics.assignment.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = Assignment.objects.select_related(
            "subject", "program", "campus", "batch",
        )
        params = request.query_params
        from django.db.models import Q
        if v := params.get("subject"):
            qs = qs.filter(subject_id=v)
        if v := params.get("program"):
            qs = qs.filter(program_id=v)
        if v := params.get("semester"):
            qs = qs.filter(semester_id=v)
        if v := params.get("academic_year"):
            # Batch-bound rows: the batch's year. Program-wide rows
            # (batch=null) have no year of their own, so they are kept
            # whenever any batch of that program (and campus, if set)
            # belongs to the year.
            from django.db.models import Exists, OuterRef
            from apps.master.models import Batch
            yr_batches = Batch.objects.filter(
                academic_year_id=v, program_id=OuterRef("program_id"))
            qs = qs.filter(
                Q(batch__academic_year_id=v)
                | Q(batch__isnull=True, campus__isnull=True,
                    program_id__in=Batch.objects.filter(
                        academic_year_id=v).values("program_id"))
                | (Q(batch__isnull=True, campus__isnull=False)
                   & Exists(yr_batches.filter(
                       campus_id=OuterRef("campus_id"))))
            )
        if v := params.get("campus"):
            # Rows from before the campus field (null) reach every campus.
            qs = qs.filter(Q(campus_id=v) | Q(campus__isnull=True))
        if v := params.get("batch"):
            # Show assignments for this batch plus program-wide ones that
            # reach it (batch=null, same program, its campus or none).
            from apps.master.models import Batch
            b = (Batch.objects.filter(pk=v)
                 .values("program_id", "campus_id").first()) or {}
            qs = qs.filter(
                Q(batch_id=v)
                | Q(batch__isnull=True, program_id=b.get("program_id"),
                    campus__isnull=True)
                | Q(batch__isnull=True, program_id=b.get("program_id"),
                    campus_id=b.get("campus_id"))
            )
        if v := params.get("due_after"):
            if d := parse_date(v):
                qs = qs.filter(due_date__date__gte=d)
        if v := params.get("due_before"):
            if d := parse_date(v):
                qs = qs.filter(due_date__date__lte=d)

        # Campus scope: non-admins only see assignments for batches in
        # their campus(es). This used to key off the Slot module's
        # `academics.schedule.view_all`.
        if not has_perm(u, "academics.assignment.view_all_campuses"):
            mine = u.campuses.all()
            qs = qs.filter(
                Q(batch__campus__in=mine)
                | Q(batch__isnull=True, campus__in=mine)
            )
        return paged_or_capped(request, qs, AssignmentSerializer, cap=500, view=self)

    def post(self, request):
        if not has_perm(request.user, "academics.assignment.create"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = AssignmentSerializer(data=request.data,
                                 context={"request": request})
        s.is_valid(raise_exception=True)
        a = s.save(created_by=request.user)
        if a.is_published:
            from .assignment_notify import schedule_assignment_assigned
            schedule_assignment_assigned(a)
        return Response(s.data, status=http.HTTP_201_CREATED)


class AssignmentDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk):
        try:
            return Assignment.objects.select_related("subject", "batch").get(pk=pk)
        except Assignment.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        if not has_perm(request.user, "academics.assignment.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        return Response(AssignmentSerializer(
            self._obj(pk), context={"request": request}).data)

    def patch(self, request, pk):
        a = self._obj(pk)
        if not (_is_assignment_owner(request.user, a)
                or has_perm(request.user, "academics.assignment.edit_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        was_published = a.is_published
        s = AssignmentSerializer(a, data=request.data, partial=True,
                                 context={"request": request})
        s.is_valid(raise_exception=True)
        a = s.save()
        if a.is_published and not was_published:
            # Unpublished → published: students see it for the first time.
            from .assignment_notify import schedule_assignment_assigned
            schedule_assignment_assigned(a)
        return Response(s.data)

    def delete(self, request, pk):
        a = self._obj(pk)
        if not (_is_assignment_owner(request.user, a)
                or has_perm(request.user, "academics.assignment.delete_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        a.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class AssignmentCopyView(APIView):
    """POST `{"batch": <id>, "due_date"?: iso}` — copy this assignment
    to another batch of the same program (any campus).

    Ported from legacy courseware "Mapping", where one item served
    several batches: here the item is duplicated instead, so the
    original keeps its batch and its submissions untouched. The copy
    shares the same attachment / cover image files (no re-upload),
    keeps title, description, marks, semester and published state, and
    notifies the new batch when published. Needs
    `academics.assignment.create`, like creating one from scratch."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not has_perm(request.user, "academics.assignment.create"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            src = Assignment.objects.select_related("program").get(pk=pk)
        except Assignment.DoesNotExist as e:
            raise Http404 from e
        try:
            batch = (Batch.objects.select_related("program", "campus")
                     .get(pk=request.data.get("batch")))
        except (Batch.DoesNotExist, ValueError, TypeError):
            return Response({"batch": "Batch not found."},
                            status=http.HTTP_400_BAD_REQUEST)
        if not batch.is_active:
            return Response({"batch": "Batch is inactive."},
                            status=http.HTTP_400_BAD_REQUEST)
        if batch.pk == src.batch_id:
            return Response({"batch": "Already assigned to this batch."},
                            status=http.HTTP_400_BAD_REQUEST)
        if src.program_id and batch.program_id != src.program_id:
            return Response(
                {"batch": "Batch must belong to the same program."},
                status=http.HTTP_400_BAD_REQUEST)
        if Assignment.objects.filter(
                batch=batch, subject_id=src.subject_id, title=src.title,
        ).exists():
            return Response(
                {"batch": "This batch already has an assignment with "
                          "the same title for this subject."},
                status=http.HTTP_400_BAD_REQUEST)

        due_date = src.due_date
        if raw := request.data.get("due_date"):
            from rest_framework.exceptions import ValidationError
            from rest_framework.fields import DateTimeField
            try:
                due_date = DateTimeField().to_internal_value(raw)
            except ValidationError:
                return Response({"due_date": "Invalid date/time."},
                                status=http.HTTP_400_BAD_REQUEST)

        copy = Assignment.objects.create(
            subject_id=src.subject_id,
            program=batch.program, campus=batch.campus, batch=batch,
            semester_id=src.semester_id,
            title=src.title, description=src.description,
            max_marks=src.max_marks, due_date=due_date,
            # Same storage path: the file is shared, not duplicated.
            attachment=src.attachment.name or None,
            image=src.image.name or None,
            is_published=src.is_published,
            created_by=request.user,
        )
        if copy.is_published:
            from .assignment_notify import schedule_assignment_assigned
            schedule_assignment_assigned(copy)
        return Response(
            AssignmentSerializer(copy, context={"request": request}).data,
            status=http.HTTP_201_CREATED)


class AssignmentSubmissionsView(APIView):
    """Faculty: list all submissions for an assignment."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            a = Assignment.objects.get(pk=pk)
        except Assignment.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (_is_assignment_owner(u, a)
                or has_perm(u, "academics.assignment.view_submissions")
                or has_perm(u, "academics.assignment.grade")):
            raise Http404
        qs = a.submissions.select_related("student", "graded_by").all()
        return Response(AssignmentSubmissionSerializer(
            qs, many=True, context={"request": request}).data)


# --- Submission grading -----------------------------------------------

class SubmissionGradeView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        try:
            sub = AssignmentSubmission.objects.select_related(
                "assignment", "student",
            ).get(pk=pk)
        except AssignmentSubmission.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (u.is_superuser
                or _is_assignment_owner(u, sub.assignment)
                or has_perm(u, "academics.assignment.grade")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = SubmissionGradeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            grade_submission(
                submission=sub,
                grade=s.validated_data["grade"],
                feedback=s.validated_data.get("feedback", ""),
                graded_by=u,
            )
        except ValueError as e:
            return Response({"detail": str(e)}, status=http.HTTP_400_BAD_REQUEST)
        return Response(AssignmentSubmissionSerializer(
            sub, context={"request": request}).data)


# --- Student-facing assignment endpoints -----------------------------

class MyAssignmentsView(APIView):
    """List assignments visible to the logged-in student (own batches),
    each annotated with their submission status."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response(
                {"detail": "No student record linked to this user."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        from django.db.models import Q

        from apps.admissions.models import Enrollment
        from apps.master.models import Batch
        batch_ids = list(
            Enrollment.objects.filter(
                student=student, status=Enrollment.Status.ACTIVE,
            ).values_list("batch_id", flat=True)
        )
        program_ids = list(
            Batch.objects.filter(id__in=batch_ids)
            .values_list("program_id", flat=True).distinct()
        )
        # Batch-specific assignments for the student's batches, plus
        # program-wide ones (no batch) for those batches' programs.
        qs = Assignment.objects.filter(
            Q(batch_id__in=batch_ids)
            | Q(batch__isnull=True, program_id__in=program_ids),
            is_published=True,
        ).select_related("subject", "program", "batch").order_by("due_date")

        existing = {
            s.assignment_id: s
            for s in AssignmentSubmission.objects.filter(
                student=student, assignment__in=qs,
            )
        }
        ctx = {"request": request}
        rows = []
        for a in qs:
            sub = existing.get(a.id)
            rows.append({
                "assignment": AssignmentSerializer(a, context=ctx).data,
                "submission": (AssignmentSubmissionSerializer(sub, context=ctx).data
                                if sub else None),
            })
        return Response(rows)


class StudentSubmitView(APIView):
    """Student uploads / replaces their submission for an assignment."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response(
                {"detail": "No student record linked to this user."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        try:
            a = Assignment.objects.get(pk=pk, is_published=True)
        except Assignment.DoesNotExist as e:
            raise Http404 from e

        # Roster check.
        from apps.admissions.models import Enrollment
        if not Enrollment.objects.filter(
            student=student, batch=a.batch, status=Enrollment.Status.ACTIVE,
        ).exists():
            return Response({"detail": "Not enrolled in this batch."},
                            status=http.HTTP_403_FORBIDDEN)

        s = StudentSubmitSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        sub, _ = AssignmentSubmission.objects.get_or_create(
            assignment=a, student=student,
        )
        if "file" in s.validated_data and s.validated_data["file"] is not None:
            sub.file = s.validated_data["file"]
        if "text_response" in s.validated_data:
            sub.text_response = s.validated_data["text_response"]
        sub.submitted_at = timezone.now()
        sub.status = submission_status_after_save(sub)
        sub.save()
        from .assignment_notify import schedule_assignment_submitted
        schedule_assignment_submitted(sub)
        return Response(AssignmentSubmissionSerializer(
            sub, context={"request": request}).data, status=http.HTTP_200_OK)


# --- Marks -----------------------------------------------------------

_MARKS_SCOPE_KEY = "academics.marks.view_all_campuses"


def _marks_campus_ok(user, campus_id) -> bool:
    """Campus scope for marks (2026-11-27): institute-wide only with
    `academics.marks.view_all_campuses`, else the caller's campuses."""
    allowed = _record_campus_ids(user, _MARKS_SCOPE_KEY)
    return allowed is None or campus_id in allowed


def _marks_scope(qs, user):
    allowed = _record_campus_ids(user, _MARKS_SCOPE_KEY)
    return qs if allowed is None else qs.filter(batch__campus_id__in=allowed)


class MarksListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if not has_perm(u, "academics.marks.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = _marks_scope(MarksEntry.objects.select_related(
            "student", "subject", "batch", "semester",
        ), u)
        params = request.query_params
        if v := params.get("student"):
            qs = qs.filter(student_id=v)
        if v := params.get("campus"):
            qs = qs.filter(batch__campus_id=v)
        if v := params.get("program"):
            qs = qs.filter(batch__program_id=v)
        if v := params.get("subject"):
            qs = qs.filter(subject_id=v)
        if v := params.get("batch"):
            qs = qs.filter(batch_id=v)
        if v := params.get("semester"):
            qs = qs.filter(semester_id=v)
        if params.get("published") == "1":
            qs = qs.filter(published=True)
        elif params.get("published") == "0":
            qs = qs.filter(published=False)
        return paged_or_capped(request, qs, MarksEntrySerializer, cap=1000, view=self)

    def post(self, request):
        u = request.user
        if not has_perm(u, "academics.marks.enter"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = MarksEntrySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        if not _marks_campus_ok(u, s.validated_data["batch"].campus_id):
            return Response({"detail": "Batch not in your campus scope."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            obj = s.save(entered_by=u)
        except Exception as e:
            return Response({"detail": str(e)}, status=http.HTTP_400_BAD_REQUEST)
        return Response(MarksEntrySerializer(obj).data,
                        status=http.HTTP_201_CREATED)


class MarksDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk):
        try:
            return _marks_scope(
                MarksEntry.objects.select_related("batch"), self.request.user,
            ).get(pk=pk)
        except MarksEntry.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        u = request.user
        if not has_perm(u, "academics.marks.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        return Response(MarksEntrySerializer(self._obj(pk)).data)

    def patch(self, request, pk):
        u = request.user
        m = self._obj(pk)
        if m.published:
            if not has_perm(u, "academics.marks.edit_published"):
                return Response(
                    {"detail": "Marks are published; "
                               "academics.marks.edit_published required."},
                    status=http.HTTP_400_BAD_REQUEST,
                )
        elif not has_perm(u, "academics.marks.enter"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = MarksEntrySerializer(m, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)


class MarksPublishView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        u = request.user
        if not has_perm(u, "academics.marks.publish"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            m = _marks_scope(MarksEntry.objects.select_related("batch"), u).get(pk=pk)
        except MarksEntry.DoesNotExist as e:
            raise Http404 from e
        if m.published:
            return Response({"detail": "Already published."},
                            status=http.HTTP_400_BAD_REQUEST)
        publish_marks(marks=m, by_user=u)
        return Response(MarksEntrySerializer(m).data)


class MarksUnpublishView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        u = request.user
        if not has_perm(u, "academics.marks.unpublish"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            m = _marks_scope(MarksEntry.objects.select_related("batch"), u).get(pk=pk)
        except MarksEntry.DoesNotExist as e:
            raise Http404 from e
        if not m.published:
            return Response({"detail": "Not published."},
                            status=http.HTTP_400_BAD_REQUEST)
        unpublish_marks(marks=m, by_user=u)
        return Response(MarksEntrySerializer(m).data)


class MarksSheetView(APIView):
    """Batch-wise IA/EA entry (legacy academics/marksentry.php).

    `GET ?batch=&semester=&subject=` — roster with current marks.
    `POST` — save the whole sheet; optionally publish it."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if not (has_perm(u, "academics.marks.view")
                or has_perm(u, "academics.marks.enter")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        key = MarksSheetKeySerializer(data=request.query_params)
        key.is_valid(raise_exception=True)
        if not _marks_campus_ok(u, key.validated_data["batch"].campus_id):
            raise Http404
        return Response({
            **marks_sheet(**key.validated_data),
            "can_edit_published": has_perm(u, "academics.marks.edit_published"),
        })

    def post(self, request):
        u = request.user
        if not has_perm(u, "academics.marks.enter"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = MarksSheetSaveSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if not _marks_campus_ok(u, d["batch"].campus_id):
            return Response({"detail": "Batch not in your campus scope."},
                            status=http.HTTP_403_FORBIDDEN)
        if d["publish"] and not has_perm(u, "academics.marks.publish"):
            return Response({"detail": "You cannot publish marks. Save "
                                       "without publishing."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            result = save_marks_sheet(
                batch=d["batch"], semester=d["semester"], subject=d["subject"],
                ia_max=d["ia_max"], ea_max=d["ea_max"], rows=d["rows"],
                entered_by=u, publish=d["publish"],
                can_edit_published=has_perm(u, "academics.marks.edit_published"),
            )
        except ValueError as e:
            return Response(
                {"detail": "Some marks are out of range.",
                 "row_errors": {str(k): v for k, v in e.args[0].items()}},
                status=http.HTTP_400_BAD_REQUEST,
            )
        return Response(result)


class MarksSheetPublishView(APIView):
    """Publish / retract every row of one batch marks sheet."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        s = MarksSheetPublishSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        needed = ("academics.marks.publish" if d["publish"]
                  else "academics.marks.unpublish")
        if not has_perm(request.user, needed):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if not _marks_campus_ok(request.user, d["batch"].campus_id):
            return Response({"detail": "Batch not in your campus scope."},
                            status=http.HTTP_403_FORBIDDEN)
        n = set_marks_sheet_published(
            batch=d["batch"], semester=d["semester"], subject=d["subject"],
            publish=d["publish"], by_user=request.user,
        )
        return Response({"updated": n})


# --- Transcript -------------------------------------------------------

#: Permission key per printed document (2026-11-30). Each is separate
#: from the on-screen `academics.transcript.view_any` so a role can see
#: a transcript without being able to issue the paper.
_TRANSCRIPT_DOC_KEYS = {
    "transcript": "academics.transcript.download",
    "marks-card": "academics.marks_card.download",
}


def _transcript_access(user, student, key: str) -> bool:
    """A student always reaches their own record. Staff need `key` AND
    the student's campus in scope — institute-wide only with
    `academics.marks.view_all_campuses`, else the caller's campuses."""
    if user.is_superuser or student.user_account_id == user.id:
        return True
    return has_perm(user, key) and _marks_campus_ok(user, student.campus_id)


class StudentTranscriptView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from apps.admissions.models import Student
        try:
            student = Student.objects.get(pk=pk)
        except Student.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not _transcript_access(u, student, "academics.transcript.view_any"):
            raise Http404
        only_published = not (u.is_superuser
                              or has_perm(u, "academics.transcript.view_drafts"))
        return Response(build_transcript(
            student=student, only_published=only_published,
        ))


class MyTranscriptView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response(
                {"detail": "No student record linked to this user."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        return Response(build_transcript(student=student, only_published=True))


# --- Printed transcript + marks card (legacy academic_transcript.php /
# academic_report.php). Published marks only: these go to the student.

def _transcript_pdf_response(student, kind: str, request=None) -> HttpResponse:
    """The transcript is one document for every semester. The marks
    card (Statement of Marks) is one sheet per year of study: `?year=N`
    limits it to that year's sheet; without it every year with
    published marks is included."""
    from rest_framework.exceptions import ValidationError

    from .transcript_pdf import (
        NoTranscriptYear, render_marks_card_pdf, render_transcript_pdf, roman,
    )

    parts = []
    if kind == "marks-card":
        raw = (request.query_params.get("year") if request is not None else None) or ""
        year = None
        if raw:
            try:
                year = int(raw)
            except ValueError as e:
                raise ValidationError({"year": "Must be a whole number."}) from e
            if year < 1:
                raise ValidationError({"year": "Must be 1 or more."})
        try:
            pdf = render_marks_card_pdf(student, year=year)
        except NoTranscriptYear as e:
            raise Http404(f"No published marks for Year {roman(year)}.") from e
        label = "Statement of Marks"
        if year:
            parts.append(f"Year {roman(year)}")
    else:
        pdf, label = render_transcript_pdf(student), "Academic Transcript"
    resp = HttpResponse(pdf, content_type="application/pdf")
    name = (student.student_name or student.registration_number
            or student.application_form_id or student.pk)
    resp["Content-Disposition"] = content_disposition(
        [name, label, *parts], ".pdf", inline=True,
    )
    return resp


class StudentTranscriptPdfView(APIView):
    """GET /transcript/student/{pk}/pdf/ and /transcript/student/{pk}/
    marks-card/ — each behind its own download key, campus-scoped like
    the on-screen transcript. 404 either way, so a URL never reveals
    whether the student exists."""

    permission_classes = [IsAuthenticated]
    kind = "transcript"

    def get(self, request, pk):
        from apps.admissions.models import Student
        try:
            student = Student.objects.select_related(
                "institute", "campus", "program", "academic_year",
            ).get(pk=pk)
        except Student.DoesNotExist as e:
            raise Http404 from e
        if not _transcript_access(request.user, student,
                                  _TRANSCRIPT_DOC_KEYS[self.kind]):
            raise Http404
        return _transcript_pdf_response(student, self.kind, request)


class StudentMarksCardPdfView(StudentTranscriptPdfView):
    kind = "marks-card"


class MyTranscriptPdfView(APIView):
    permission_classes = [IsAuthenticated]
    kind = "transcript"

    def get(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response(
                {"detail": "No student record linked to this user."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        return _transcript_pdf_response(student, self.kind, request)


class MyMarksCardPdfView(MyTranscriptPdfView):
    kind = "marks-card"


# === G.5 — Certificates + Alumni ====================================

def _record_campus_ids(user, scope_key: str):
    """Campus ids the caller may see for a Records list, or None for
    institute-wide. `scope_key` is the module's *_all_campuses key."""
    if has_perm(user, scope_key):
        return None
    return list(user.campuses.values_list("pk", flat=True))


class CertificateListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        qs = Certificate.objects.select_related(
            "student", "student__campus",
            "enrollment__program", "enrollment__batch",
            "requested_by", "issued_by",
        )
        # Visibility: own / view_all / superuser
        if not has_perm(u, "academics.certificate.view_all"):
            student = getattr(u, "student", None)
            if student is None:
                return Response([])
            qs = qs.filter(student=student)
        else:
            allowed = _record_campus_ids(
                u, "academics.certificate.view_all_campuses")
            if allowed is not None:
                qs = qs.filter(student__campus_id__in=allowed)
        params = request.query_params
        if v := params.get("campus"):
            qs = qs.filter(student__campus_id=v)
        # Program / batch = the enrollment the certificate was raised
        # against. Portal requests always set one; a staff-raised
        # certificate without one matches on any of the student's
        # enrollments instead of vanishing from the filtered list.
        if v := params.get("program"):
            qs = qs.filter(
                Q(enrollment__program_id=v)
                | Q(enrollment__isnull=True, student__enrollments__program_id=v)
            ).distinct()
        if v := params.get("batch"):
            qs = qs.filter(
                Q(enrollment__batch_id=v)
                | Q(enrollment__isnull=True, student__enrollments__batch_id=v)
            ).distinct()
        if v := params.get("type"):
            qs = qs.filter(type=v)
        if v := params.get("status"):
            qs = qs.filter(status=v)
        if v := params.get("student"):
            qs = qs.filter(student_id=v)
        return Response(CertificateSerializer(qs[:500], many=True).data)

    def post(self, request):
        from apps.admissions.models import Enrollment, Student
        s = CertificateRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data

        try:
            student = Student.objects.get(pk=d["student"])
        except Student.DoesNotExist:
            return Response({"student": "Not found."},
                            status=http.HTTP_400_BAD_REQUEST)
        enrollment = None
        if d.get("enrollment"):
            try:
                enrollment = Enrollment.objects.get(
                    pk=d["enrollment"], student=student,
                )
            except Enrollment.DoesNotExist:
                return Response(
                    {"enrollment": "Not found for this student."},
                    status=http.HTTP_400_BAD_REQUEST,
                )
        else:
            enrollment = (
                student.enrollments
                .order_by("-created_on").first()
            )

        # Permission: self can request; HR/admin can request for others.
        u = request.user
        is_self = (student.user_account_id == u.id)
        if not is_self and not (
            u.is_superuser
            or has_perm(u, "academics.certificate.issue")
            or has_perm(u, "academics.certificate.request_for_others")
        ):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        cert = Certificate.objects.create(
            student=student, enrollment=enrollment,
            type=d["type"],
            purpose=d.get("purpose", ""),
            remarks=d.get("remarks", ""),
            requested_by=u,
        )
        notify_certificate_requested(cert, actor=u)
        return Response(CertificateSerializer(cert).data,
                        status=http.HTTP_201_CREATED)


class CertificateDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk):
        try:
            return Certificate.objects.select_related(
                "student", "enrollment__program", "enrollment__batch",
            ).get(pk=pk)
        except Certificate.DoesNotExist as e:
            raise Http404 from e

    def _can_view(self, user, cert: Certificate) -> bool:
        if user.is_superuser:
            return True
        if cert.student.user_account_id == user.id:
            return True
        if not has_perm(user, "academics.certificate.view_all"):
            return False
        allowed = _record_campus_ids(
            user, "academics.certificate.view_all_campuses")
        return allowed is None or cert.student.campus_id in allowed

    def get(self, request, pk):
        cert = self._obj(pk)
        if not self._can_view(request.user, cert):
            raise Http404
        return Response(CertificateSerializer(cert).data)


class CertificateEligibilityCheckView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        cert = Certificate.objects.filter(pk=pk).first()
        if cert is None:
            raise Http404
        # Only the requester / HR / superuser sees eligibility.
        u = request.user
        if not (u.is_superuser
                or has_perm(u, "academics.certificate.issue")
                or cert.student.user_account_id == u.id):
            raise Http404
        return Response(check_eligibility(
            student=cert.student, enrollment=cert.enrollment,
            cert_type=cert.type,
        ))


class CertificateIssueView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        u = request.user
        if not has_perm(u, "academics.certificate.issue"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            cert = Certificate.objects.select_related(
                "student", "enrollment__program",
                "enrollment__batch", "enrollment__academic_year",
                "student__institute", "student__campus",
            ).get(pk=pk)
        except Certificate.DoesNotExist as e:
            raise Http404 from e
        # Same campus scope as the certificate list.
        allowed = _record_campus_ids(u, "academics.certificate.view_all_campuses")
        if allowed is not None and cert.student.campus_id not in allowed:
            raise Http404

        if cert.status != Certificate.Status.REQUESTED:
            return Response({"detail": f"Cannot issue from status {cert.status}."},
                            status=http.HTTP_400_BAD_REQUEST)

        s = CertificateIssueSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        # Eligibility unless override
        elig = check_eligibility(
            student=cert.student, enrollment=cert.enrollment,
            cert_type=cert.type,
        )
        # True only when the checks failed AND Accounts chose to issue
        # anyway — the No Due sheet then reads "Fee Pending".
        overridden = False
        if not elig["ok"]:
            override = s.validated_data.get("override_eligibility", False)
            if override and not has_perm(u, "academics.certificate.override_eligibility"):
                return Response(
                    {"detail": "override_eligibility requires "
                               "academics.certificate.override_eligibility."},
                    status=http.HTTP_403_FORBIDDEN,
                )
            if not override:
                return Response(
                    {"detail": "Eligibility checks failed.",
                     "reasons": elig["reasons"]},
                    status=http.HTTP_400_BAD_REQUEST,
                )
            overridden = True

        cert.certificate_no = generate_certificate_no(
            cert_type=cert.type,
            institute_code=cert.student.institute.code,
        )
        cert.snapshot = build_snapshot(
            student=cert.student, enrollment=cert.enrollment,
            cert_type=cert.type, fee_override=overridden,
        )
        cert.status = Certificate.Status.ISSUED
        cert.issued_by = u
        cert.issued_at = timezone.now()
        if s.validated_data.get("remarks"):
            cert.remarks = s.validated_data["remarks"]
        cert.save()
        notify_certificate_decision(cert)
        return Response(CertificateSerializer(cert).data)


class CertificateRejectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        u = request.user
        if not has_perm(u, "academics.certificate.reject"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            cert = Certificate.objects.get(pk=pk)
        except Certificate.DoesNotExist as e:
            raise Http404 from e
        allowed = _record_campus_ids(u, "academics.certificate.view_all_campuses")
        if allowed is not None and cert.student.campus_id not in allowed:
            raise Http404
        if cert.status != Certificate.Status.REQUESTED:
            return Response({"detail": "Only pending requests can be rejected."},
                            status=http.HTTP_400_BAD_REQUEST)
        s = CertificateRejectSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        cert.status = Certificate.Status.REJECTED
        cert.remarks = s.validated_data["reason"]
        cert.save(update_fields=["status", "remarks", "updated_at"])
        notify_certificate_decision(cert)
        return Response(CertificateSerializer(cert).data)


class CertificatePdfView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            cert = Certificate.objects.select_related(
                "student", "enrollment__program", "enrollment__batch",
                "student__institute", "student__campus",
            ).get(pk=pk)
        except Certificate.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (u.is_superuser
                or cert.student.user_account_id == u.id
                or (has_perm(u, "academics.certificate.view_all")
                    and (
                        (allowed := _record_campus_ids(
                            u, "academics.certificate.view_all_campuses"))
                        is None
                        or cert.student.campus_id in allowed
                    ))):
            raise Http404
        if cert.status != Certificate.Status.ISSUED:
            return Response(
                {"detail": f"PDF unavailable; status is {cert.status}."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        pdf = render_certificate_pdf(cert)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = content_disposition(
            [cert.student.student_name, cert.get_type_display()], ".pdf", inline=True)
        return resp


class MyCertificatesView(APIView):
    """Student self-service: list own certificates, or raise a request
    for oneself without having to know one's Student id (POST)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response([])
        qs = Certificate.objects.filter(student=student).order_by("-requested_on")
        return Response(CertificateSerializer(qs, many=True).data)

    def post(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response({"detail": "Only students can self-request."},
                            status=http.HTTP_403_FORBIDDEN)
        s = MyCertificateRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data

        # One open request per type at a time — the quick buttons on
        # "My Certificates" would otherwise pile up duplicates.
        if Certificate.objects.filter(
            student=student, type=d["type"],
            status=Certificate.Status.REQUESTED,
        ).exists():
            return Response(
                {"detail": "You already have a pending request for this certificate."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        enrollment = student.enrollments.order_by("-created_on").first()
        cert = Certificate.objects.create(
            student=student, enrollment=enrollment,
            type=d["type"],
            purpose=d.get("purpose", ""),
            remarks=d.get("remarks", ""),
            requested_by=request.user,
        )
        notify_certificate_requested(cert, actor=request.user)
        return Response(CertificateSerializer(cert).data,
                        status=http.HTTP_201_CREATED)


# --- Graduation flow -------------------------------------------------

class EnrollmentGraduateView(APIView):
    """HR transitions an enrollment to ALUMNI; an AlumniRecord is
    auto-created. Lives on academics so the cert/alumni service is
    co-located, even though the URL is mounted under admissions later
    if you prefer."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from apps.admissions.models import Enrollment
        u = request.user
        if not has_perm(u, "academics.certificate.graduate"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            enr = Enrollment.objects.select_related(
                "student", "program", "batch", "academic_year",
            ).get(pk=pk)
        except Enrollment.DoesNotExist as e:
            raise Http404 from e
        if enr.status == Enrollment.Status.ALUMNI:
            return Response({"detail": "Already an alumnus."},
                            status=http.HTTP_400_BAD_REQUEST)
        enr, alumni = graduate_enrollment(enrollment=enr, by_user=u)
        return Response({
            "enrollment_id": enr.id,
            "status": enr.get_status_display(),
            "alumni": AlumniRecordSerializer(alumni).data,
        })


# --- Alumni ----------------------------------------------------------

class AlumniListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        qs = AlumniRecord.objects.select_related(
            "student", "final_program", "final_batch",
        )
        # Default: own record only. HR/admin sees all.
        if not has_perm(u, "academics.alumni.view_all"):
            qs = qs.filter(student__user_account=u)
        else:
            allowed = _record_campus_ids(
                u, "academics.alumni.view_all_campuses")
            if allowed is not None:
                qs = qs.filter(student__campus_id__in=allowed)
        params = request.query_params
        if v := params.get("year"):
            qs = qs.filter(graduation_year=v)
        if v := params.get("campus"):
            qs = qs.filter(student__campus_id=v)
        if v := params.get("program"):
            qs = qs.filter(final_program_id=v)
        if v := params.get("batch"):
            qs = qs.filter(final_batch_id=v)
        if v := params.get("status"):
            qs = qs.filter(current_status=v)
        if q := params.get("search"):
            from django.db.models import Q
            qs = qs.filter(
                Q(student__student_name__icontains=q)
                | Q(student__application_form_id__icontains=q)
                | Q(workplace__icontains=q)
            )
        # no cap: the CSV reads the plain list and needs every row
        return paged_or_capped(request, qs, AlumniRecordSerializer, cap=None, view=self)


class AlumniDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk):
        try:
            return AlumniRecord.objects.select_related(
                "student", "final_program", "final_batch",
            ).get(pk=pk)
        except AlumniRecord.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        a = self._obj(pk)
        u = request.user
        is_self = (a.student.user_account_id == u.id)
        if not (u.is_superuser or is_self
                or (has_perm(u, "academics.alumni.view_all")
                    and (
                        (allowed := _record_campus_ids(
                            u, "academics.alumni.view_all_campuses")) is None
                        or a.student.campus_id in allowed
                    ))):
            raise Http404
        return Response(AlumniRecordSerializer(a).data)

    def patch(self, request, pk):
        a = self._obj(pk)
        u = request.user
        is_self = (a.student.user_account_id == u.id)
        if u.is_superuser or has_perm(u, "academics.alumni.edit"):
            # Same campus scope as GET.
            allowed = _record_campus_ids(u, "academics.alumni.view_all_campuses")
            if not is_self and allowed is not None and a.student.campus_id not in allowed:
                raise Http404
            s = AlumniRecordSerializer(a, data=request.data, partial=True)
        elif is_self:
            s = AlumniSelfUpdateSerializer(a, data=request.data, partial=True)
        else:
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(AlumniRecordSerializer(a).data)


class AlumniMeView(APIView):
    """Convenience endpoint for the alumni panel."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response({"detail": "No student record."},
                            status=http.HTTP_400_BAD_REQUEST)
        a = AlumniRecord.objects.filter(student=student).first()
        if a is None:
            return Response({"detail": "Not in alumni database yet."},
                            status=http.HTTP_404_NOT_FOUND)
        return Response(AlumniRecordSerializer(a).data)


# === G.4 — Online Tests =============================================

from .models import Test as _Test  # noqa: E402  (avoid clobbering test import)
from .models import TestAttempt as _TestAttempt  # noqa: E402
from .models import TestQuestion as _TestQuestion  # noqa: E402
from .models import TestResponse as _TestResponse  # noqa: E402
from .serializers import (  # noqa: E402
    DuplicateTestSerializer, MapTestSerializer, ReviewResponseSerializer,
    SubmitAttemptSerializer, TestAttemptSerializer, TestQuestionSerializer,
    TestQuestionStudentSerializer, TestResponseSerializer, TestSerializer,
)
from .test_service import (  # noqa: E402
    can_attempt_now, duplicate_test, map_test_to_students,
    recompute_total_marks, review_response, submit_attempt, test_report,
)


def _is_test_owner(user, test) -> bool:
    if user.is_superuser:
        return True
    return test.created_by_id == user.id


def _student_owns_attempt(user, attempt) -> bool:
    s = getattr(user, "student", None)
    return s is not None and attempt.student_id == s.id


# --- Test CRUD --------------------------------------------------------

class TestListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if not has_perm(u, "academics.test.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = _Test.objects.select_related("subject", "program", "academic_year")
        if not has_perm(u, "academics.test.view_all"):
            # Faculty default: own tests; others get nothing on this endpoint.
            qs = qs.filter(created_by=u)
        params = request.query_params
        if v := params.get("subject"):
            qs = qs.filter(subject_id=v)
        if v := params.get("status"):
            qs = qs.filter(status=v)
        if v := params.get("program"):
            qs = qs.filter(program_id=v)
        if v := params.get("semester"):
            # Tests carry no semester; it comes from the subject.
            qs = qs.filter(subject__semester_id=v)
        if v := params.get("batch"):
            # Tests carry no batch; a test belongs to a batch when it has
            # been mapped to students actively enrolled in it.
            from apps.admissions.models import Enrollment
            qs = qs.filter(
                attempts__student__enrollments__batch_id=v,
                attempts__student__enrollments__status=Enrollment.Status.ACTIVE,
            ).distinct()
        if v := params.get("campus"):
            # Same idea as batch: a test belongs to a campus when it has
            # been mapped to students actively enrolled there.
            from apps.admissions.models import Enrollment
            qs = qs.filter(
                attempts__student__enrollments__campus_id=v,
                attempts__student__enrollments__status=Enrollment.Status.ACTIVE,
            ).distinct()
        return paged_or_capped(request, qs, TestSerializer, cap=500, view=self)

    def post(self, request):
        if not has_perm(request.user, "academics.test.create"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = TestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save(created_by=request.user)
        return Response(s.data, status=http.HTTP_201_CREATED)


class TestDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk):
        try:
            return _Test.objects.select_related("subject").get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        t = self._obj(pk)
        # Owners keep access to their own test without the view key.
        if not (_is_test_owner(request.user, t)
                or has_perm(request.user, "academics.test.view")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        return Response(TestSerializer(t).data)

    def patch(self, request, pk):
        t = self._obj(pk)
        if not (_is_test_owner(request.user, t)
                or has_perm(request.user, "academics.test.edit_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if t.status != _Test.Status.DRAFT:
            return Response(
                {"detail": "Only DRAFT tests can be edited."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        s = TestSerializer(t, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)

    def delete(self, request, pk):
        t = self._obj(pk)
        if not (_is_test_owner(request.user, t)
                or has_perm(request.user, "academics.test.delete_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if t.attempts.exists():
            return Response(
                {"detail": "Test has attempts; close it instead of deleting."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        t.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Test status transitions ------------------------------------------

class TestPublishView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            t = _Test.objects.get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (_is_test_owner(u, t) or has_perm(u, "academics.test.publish")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if t.status != _Test.Status.DRAFT:
            return Response({"detail": f"Status is {t.status}, expected DRAFT."},
                            status=http.HTTP_400_BAD_REQUEST)
        if t.questions.count() == 0:
            return Response({"detail": "Add at least one question first."},
                            status=http.HTTP_400_BAD_REQUEST)
        recompute_total_marks(t)
        t.status = _Test.Status.PUBLISHED
        t.save(update_fields=["status", "updated_at"])
        return Response(TestSerializer(t).data)


class TestCloseView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            t = _Test.objects.get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (_is_test_owner(u, t) or has_perm(u, "academics.test.publish")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if t.status != _Test.Status.PUBLISHED:
            return Response({"detail": f"Status is {t.status}, expected PUBLISHED."},
                            status=http.HTTP_400_BAD_REQUEST)
        t.status = _Test.Status.CLOSED
        t.save(update_fields=["status", "updated_at"])
        return Response(TestSerializer(t).data)


class TestDuplicateView(APIView):
    """POST `{"name"?, "program"?, "academic_year"?}` — clone this test
    (any status) with all its questions into a NEW DRAFT test, so the
    same paper can be published and mapped to another batch separately.

    A Test carries no batch: the batch is chosen when the copy is
    mapped, exactly like a test created from scratch. The copy keeps
    name (suffixed "(copy)" unless given), instructions, duration,
    subject, program and academic year; attempts / responses stay with
    the original. Allowed for the test's owner or anyone holding
    `academics.test.publish`; the copy is owned by whoever clicks."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            src = _Test.objects.select_related("subject").get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (_is_test_owner(u, src) or has_perm(u, "academics.test.publish")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = DuplicateTestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        copy = duplicate_test(
            src, created_by=u, **s.validated_data,
        )
        return Response(TestSerializer(copy).data,
                        status=http.HTTP_201_CREATED)


# --- Question CRUD ----------------------------------------------------

class TestQuestionListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            t = _Test.objects.get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (_is_test_owner(u, t) or has_perm(u, "academics.test.view_all")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = t.questions.all()
        return Response(TestQuestionSerializer(qs, many=True).data)

    def post(self, request, pk):
        try:
            t = _Test.objects.get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        if t.status != _Test.Status.DRAFT:
            return Response({"detail": "Only DRAFT tests can take new questions."},
                            status=http.HTTP_400_BAD_REQUEST)
        if not (_is_test_owner(request.user, t)
                or has_perm(request.user, "academics.test.edit_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        data = {**request.data, "test": t.id}
        s = TestQuestionSerializer(data=data)
        s.is_valid(raise_exception=True)
        q = s.save()
        recompute_total_marks(t)
        return Response(TestQuestionSerializer(q).data,
                        status=http.HTTP_201_CREATED)


class TestQuestionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk):
        try:
            return _TestQuestion.objects.select_related("test").get(pk=pk)
        except _TestQuestion.DoesNotExist as e:
            raise Http404 from e

    def patch(self, request, pk):
        q = self._obj(pk)
        if q.test.status != _Test.Status.DRAFT:
            return Response({"detail": "Only DRAFT tests can be edited."},
                            status=http.HTTP_400_BAD_REQUEST)
        if not (_is_test_owner(request.user, q.test)
                or has_perm(request.user, "academics.test.edit_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = TestQuestionSerializer(q, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        recompute_total_marks(q.test)
        return Response(s.data)

    def delete(self, request, pk):
        q = self._obj(pk)
        if q.test.status != _Test.Status.DRAFT:
            return Response({"detail": "Only DRAFT tests can be edited."},
                            status=http.HTTP_400_BAD_REQUEST)
        if not (_is_test_owner(request.user, q.test)
                or has_perm(request.user, "academics.test.edit_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        t = q.test
        q.delete()
        recompute_total_marks(t)
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Mapping ----------------------------------------------------------

class TestMapView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            t = _Test.objects.get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        if not (_is_test_owner(request.user, t)
                or has_perm(request.user, "academics.test.publish")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        if t.status != _Test.Status.PUBLISHED:
            return Response({"detail": "Test must be PUBLISHED to map."},
                            status=http.HTTP_400_BAD_REQUEST)
        s = MapTestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        result = map_test_to_students(
            test=t, student_ids=d["student_ids"],
            start_dt=d["start_dt"], end_dt=d["end_dt"],
        )
        return Response(result, status=http.HTTP_201_CREATED)


class TestAttemptsListView(APIView):
    """Faculty: see all attempts for a test."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            t = _Test.objects.get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        if not (_is_test_owner(request.user, t)
                or has_perm(request.user, "academics.test.view_all")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = t.attempts.select_related("student").all()
        return Response(TestAttemptSerializer(qs, many=True).data)


class TestReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            t = _Test.objects.get(pk=pk)
        except _Test.DoesNotExist as e:
            raise Http404 from e
        if not (_is_test_owner(request.user, t)
                or has_perm(request.user, "academics.test.view_all")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        return Response(test_report(t))


# --- Student panel ----------------------------------------------------

class MyTestsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        student = getattr(request.user, "student", None)
        if student is None:
            return Response([])
        qs = _TestAttempt.objects.select_related(
            "test", "test__subject", "student",
        ).filter(student=student).order_by("-start_dt")
        return Response(TestAttemptSerializer(qs, many=True).data)


class AttemptViewWithQuestions(APIView):
    """Student fetches their attempt + question payload (no answer_key)
    when the window is open."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            attempt = _TestAttempt.objects.select_related(
                "test", "test__subject", "student",
            ).get(pk=pk)
        except _TestAttempt.DoesNotExist as e:
            raise Http404 from e

        u = request.user
        is_student = _student_owns_attempt(u, attempt)
        is_faculty = (u.is_superuser
                      or _is_test_owner(u, attempt.test)
                      or has_perm(u, "academics.test.view_all"))
        if not (is_student or is_faculty):
            raise Http404

        body = {"attempt": TestAttemptSerializer(attempt).data}

        if is_student:
            ok, reason = can_attempt_now(attempt)
            body["window_open"] = ok
            if not ok:
                body["window_reason"] = reason
                # Lock down — don't leak questions outside the window.
                if attempt.status not in (
                    _TestAttempt.Status.SUBMITTED,
                    _TestAttempt.Status.GRADED,
                ):
                    return Response(body)
            body["questions"] = TestQuestionStudentSerializer(
                attempt.test.questions.all(), many=True,
            ).data
            # Their own responses (if any) so they can resume.
            body["responses"] = TestResponseSerializer(
                attempt.responses.all(), many=True,
            ).data
        else:
            # Faculty view: full questions + responses.
            body["questions"] = TestQuestionSerializer(
                attempt.test.questions.all(), many=True,
            ).data
            body["responses"] = TestResponseSerializer(
                attempt.responses.all(), many=True,
            ).data

        return Response(body)


class AttemptStartView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            attempt = _TestAttempt.objects.select_related("test").get(pk=pk)
        except _TestAttempt.DoesNotExist as e:
            raise Http404 from e
        if not _student_owns_attempt(request.user, attempt):
            raise Http404
        ok, reason = can_attempt_now(attempt)
        if not ok:
            return Response({"detail": reason},
                            status=http.HTTP_400_BAD_REQUEST)
        if attempt.status == _TestAttempt.Status.NOT_STARTED:
            attempt.started_at = timezone.now()
            attempt.status = _TestAttempt.Status.IN_PROGRESS
            attempt.save(update_fields=["started_at", "status", "updated_at"])
        return Response(TestAttemptSerializer(attempt).data)


class AttemptSubmitView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            attempt = _TestAttempt.objects.select_related("test").get(pk=pk)
        except _TestAttempt.DoesNotExist as e:
            raise Http404 from e
        if not _student_owns_attempt(request.user, attempt):
            raise Http404
        ok, reason = can_attempt_now(attempt)
        if not ok:
            return Response({"detail": reason},
                            status=http.HTTP_400_BAD_REQUEST)
        s = SubmitAttemptSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        if attempt.started_at is None:
            attempt.started_at = timezone.now()
            attempt.save(update_fields=["started_at"])
        result = submit_attempt(
            attempt=attempt, answers=s.validated_data["answers"],
        )
        return Response({"attempt": TestAttemptSerializer(attempt).data,
                         **result})


# --- Faculty review of short answers ---------------------------------

class ResponseReviewView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        try:
            r = _TestResponse.objects.select_related(
                "attempt__test", "question",
            ).get(pk=pk)
        except _TestResponse.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if not (u.is_superuser
                or _is_test_owner(u, r.attempt.test)
                or has_perm(u, "academics.test.review")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = ReviewResponseSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            review_response(
                response=r,
                marks_awarded=s.validated_data["marks_awarded"],
                feedback=s.validated_data.get("feedback", ""),
                reviewed_by=u,
            )
        except ValueError as e:
            return Response({"detail": str(e)},
                            status=http.HTTP_400_BAD_REQUEST)
        return Response(TestResponseSerializer(r).data)


# === G.5 — Lessons ===================================================

def _is_lesson_owner(user, lesson) -> bool:
    return user.is_superuser or lesson.created_by_id == user.id


def _lesson_roles_for(user, lesson) -> set:
    """Reviewer roles this user may act as on the given lesson.

    Identity-based (2026-12-02): only the Employee named as the plan's
    HOD may record the HOD decision, and only the Employee named as its
    P/VP/AM (class_mentor) may record that one. No permission key lets
    anyone decide on someone else's behalf — `academics.lesson.edit_any`
    governs editing, not reviewing. A superuser is the one exception and
    may act in either slot."""
    roles = set()
    emp = getattr(user, "employee", None)
    if emp is not None:
        if lesson.hod_id == emp.id:
            roles.add("HOD")
        if lesson.class_mentor_id == emp.id:
            roles.add("MENTOR")
    if user.is_superuser:
        roles.update({"HOD", "MENTOR"})
    return roles


def _to_review_q(u):
    """Plans whose open slot is this user's. Sequential review: the
    P/VP/AM slot counts only once the HOD approved. Returns a Q that
    matches nothing when the user reviews nothing."""
    from django.db.models import Q
    S = Lesson.ReviewStatus
    hod_open = Q(hod_status=S.PENDING)
    mentor_open = Q(hod_status=S.APPROVED, mentor_status=S.PENDING)
    cond = Q()
    emp = getattr(u, "employee", None)
    if emp is not None:
        cond |= Q(hod_id=emp.id) & hod_open
        cond |= Q(class_mentor_id=emp.id) & mentor_open
    # Same rule as `_lesson_roles_for`: no key widens this, superuser only.
    if u.is_superuser:
        cond |= hod_open | mentor_open
    return cond if cond.children else Q(pk__in=[])


def _lesson_scope_qs(u):
    """Lessons this user may list: campus-scoped unless view_all."""
    qs = Lesson.objects.all()
    if not has_perm(u, "academics.lesson.view_all"):
        qs = qs.filter(batch__campus__in=u.campuses.all())
    return qs


class LessonSummaryView(APIView):
    """Dashboard counts: plans awaiting MY review, and MY plans that
    came back Rejected / Needs improvement."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        S = Lesson.ReviewStatus
        to_review = 0
        if has_perm(u, "academics.lesson.view"):
            to_review = _lesson_scope_qs(u).filter(_to_review_q(u)).count()
        from django.db.models import Q
        needs_attention = Lesson.objects.filter(created_by=u).filter(
            Q(hod_status__in=[S.REJECTED, S.IMPROVE])
            | Q(mentor_status__in=[S.REJECTED, S.IMPROVE])
        ).count()
        return Response({"to_review": to_review,
                         "needs_attention": needs_attention})


class LessonListCreateView(APIView):
    """Faculty/staff: list + create lesson plans. Students read approved
    lessons via `/api/portal/lessons/`."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if not has_perm(u, "academics.lesson.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = Lesson.objects.select_related(
            "batch", "batch__program", "batch__campus", "subject",
            "hod", "class_mentor", "created_by",
        )
        params = request.query_params
        if v := params.get("campus"):
            qs = qs.filter(batch__campus_id=v)
        if v := params.get("program"):
            qs = qs.filter(batch__program_id=v)
        if v := params.get("batch"):
            qs = qs.filter(batch_id=v)
        if v := params.get("subject"):
            qs = qs.filter(subject_id=v)
        if params.get("mine"):
            qs = qs.filter(created_by=u)
        if params.get("to_review"):
            qs = qs.filter(_to_review_q(u))

        # Campus scope for non-privileged users. No longer widened by
        # the Slot module's `academics.schedule.view_all`.
        if not has_perm(u, "academics.lesson.view_all"):
            qs = qs.filter(batch__campus__in=u.campuses.all())

        rows = list(qs[:500])
        if v := params.get("status"):
            rows = [lsn for lsn in rows if lsn.overall_status == v]
        return Response(LessonSerializer(rows, many=True).data)

    def post(self, request):
        if not has_perm(request.user, "academics.lesson.create"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = LessonSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        lesson = s.save(created_by=request.user)
        lesson_service.submit_lesson(lesson=lesson, actor=request.user)
        return Response(LessonSerializer(lesson).data,
                        status=http.HTTP_201_CREATED)


class LessonDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk):
        try:
            return Lesson.objects.select_related(
                "batch", "batch__program", "batch__campus", "subject",
                "hod", "class_mentor", "created_by",
            ).get(pk=pk)
        except Lesson.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        lesson = self._obj(pk)
        u = request.user
        # Same gate + campus scope as the list: owners, and viewers whose
        # campus scope covers the batch (students have neither).
        if not (_is_lesson_owner(u, lesson)
                or (has_perm(u, "academics.lesson.view")
                    and (has_perm(u, "academics.lesson.view_all")
                         or u.campuses.filter(pk=lesson.batch.campus_id).exists()))):
            raise Http404
        return Response(
            LessonSerializer(lesson, context={"with_history": True}).data)

    def patch(self, request, pk):
        lesson = self._obj(pk)
        if not (_is_lesson_owner(request.user, lesson)
                or has_perm(request.user, "academics.lesson.edit_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        # Approved by both reviewers ⇒ frozen, for everyone.
        try:
            lesson_service.ensure_editable(lesson)
        except lesson_service.LessonStateError as e:
            return Response({"detail": str(e)},
                            status=http.HTTP_400_BAD_REQUEST)
        s = LessonSerializer(lesson, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        # Editing the plan invalidates prior reviews — send it back for
        # a fresh decision from both reviewers (counts as a resubmission
        # when a decision had already been recorded).
        lesson_service.reset_reviews(lesson=lesson, actor=request.user)
        lesson.refresh_from_db()
        return Response(
            LessonSerializer(lesson, context={"with_history": True}).data)

    def delete(self, request, pk):
        lesson = self._obj(pk)
        if not (_is_lesson_owner(request.user, lesson)
                or has_perm(request.user, "academics.lesson.delete_any")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        # Approved plans are permanent (reopen instead).
        try:
            lesson_service.ensure_deletable(lesson)
        except lesson_service.LessonStateError as e:
            return Response({"detail": str(e)},
                            status=http.HTTP_400_BAD_REQUEST)
        lesson.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class LessonReopenView(APIView):
    """Admin unlock of an approved plan (key academics.lesson.reopen)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not has_perm(request.user, "academics.lesson.reopen"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            lesson = Lesson.objects.select_related(
                "batch", "subject", "hod", "class_mentor", "created_by",
            ).get(pk=pk)
        except Lesson.DoesNotExist as e:
            raise Http404 from e
        s = LessonReopenSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        try:
            lesson_service.reopen_lesson(
                lesson=lesson, actor=request.user,
                remarks=s.validated_data.get("remarks", ""),
            )
        except lesson_service.LessonStateError as e:
            return Response({"detail": str(e)},
                            status=http.HTTP_400_BAD_REQUEST)
        return Response(
            LessonSerializer(lesson, context={"with_history": True}).data)


class LessonReviewView(APIView):
    """HOD / Class Mentor records their decision on a lesson plan."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            lesson = Lesson.objects.select_related(
                "batch", "subject", "hod", "class_mentor", "created_by",
            ).get(pk=pk)
        except Lesson.DoesNotExist as e:
            raise Http404 from e
        s = LessonReviewSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        role = s.validated_data["role"]
        allowed = _lesson_roles_for(request.user, lesson)
        if role not in allowed:
            return Response(
                {"detail": "You are not assigned to review this lesson "
                           "in that role."},
                status=http.HTTP_403_FORBIDDEN,
            )
        try:
            lesson_service.review_lesson(
                lesson=lesson, role=role,
                decision=s.validated_data["decision"],
                remarks=s.validated_data.get("remarks", ""),
                reviewer=request.user,
            )
        except (ValueError, lesson_service.LessonStateError) as e:
            return Response({"detail": str(e)},
                            status=http.HTTP_400_BAD_REQUEST)
        return Response(
            LessonSerializer(lesson, context={"with_history": True}).data)
