from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.csv_export import csv_response, fmt_date, wants_csv
from apps.common.pagination import paged_or_capped

from .models import Task
from .serializers import TaskPatchSerializer, is_portal_account
from .serializers import (
    CompleteTaskSerializer, LateStatusSerializer, TaskCreateSerializer,
    TaskSerializer,
)
from .services import (
    notify_task_assigned, notify_task_completed, notify_task_late_status,
)


def _has_perm(user, key: str) -> bool:
    return user.is_authenticated and (
        user.is_superuser
        or user.roles.filter(permissions__key=key).exists()
    )


def _scope_for(user):
    """Default visibility — match JD_ERP's `created_by=$userid OR
    task_assign=$userid`. Superusers and users with `tasks.view_all`
    see everything (mirrors the All-Tasks report)."""
    base = Task.objects.select_related("assignee", "created_by")
    if _has_perm(user, "tasks.view_all"):
        return base
    return base.filter(Q(created_by=user) | Q(assignee=user))


class TaskListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = _scope_for(request.user)

        # ?status=pending|completed|incomplete|overdue (default: all).
        # "pending" means every OPEN task — Pending, Incomplete and
        # Overdue — so a task the assignee flagged late stays on the
        # Pending tab and the dashboard until it is completed.
        s = request.query_params.get("status")
        if s == "pending":
            qs = qs.exclude(status=Task.Status.COMPLETED)
        elif s == "completed":
            qs = qs.filter(status=Task.Status.COMPLETED)
        elif s == "incomplete":
            qs = qs.filter(status=Task.Status.INCOMPLETE)
        elif s == "overdue":
            qs = qs.filter(status=Task.Status.OVERDUE)

        # ?scope=mine_created | mine_assigned filters the user's own slice.
        scope = request.query_params.get("scope")
        if scope == "mine_created":
            qs = qs.filter(created_by=request.user)
        elif scope == "mine_assigned":
            qs = qs.filter(assignee=request.user)

        # ?q= — task name / remarks / assignee / creator.
        if q := (request.query_params.get("q") or "").strip():
            qs = qs.filter(
                Q(name__icontains=q) | Q(description__icontains=q)
                | Q(assignee__full_name__icontains=q)
                | Q(created_by__full_name__icontains=q))

        # ?all=1 forces the unscoped report view (still gated by perms in
        # _scope_for — non-perm users just get their normal scope).
        if wants_csv(request):
            return self._csv(qs)
        return paged_or_capped(request, qs, TaskSerializer, cap=None, view=self)

    def _csv(self, qs):
        # Same columns as the legacy JD_ERP "Tasks Report.csv".
        return csv_response("Tasks Report.csv", [
            "Sl No", "Task Name", "Task Remark", "Task End Date", "Status",
            "Task Assigned To", "Task Created By", "Created On",
        ], ([
            i, t.name, t.description, fmt_date(t.end_date),
            t.get_status_display(),
            t.assignee.full_name or t.assignee.username,
            t.created_by.full_name or t.created_by.username,
            fmt_date(t.created_at),
        ] for i, t in enumerate(qs.iterator(chunk_size=500), start=1)))

    def post(self, request):
        # Tasks are a staff tool: student / parent portal logins can
        # neither raise them nor be assigned one (2026-11-27).
        if is_portal_account(request.user):
            return Response({"detail": "Tasks are available to staff accounts only."},
                            status=http.HTTP_403_FORBIDDEN)
        s = TaskCreateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        task = Task.objects.create(
            **s.validated_data, created_by=request.user,
        )
        # Best-effort email — never block the API on it.
        try:
            notify_task_assigned(task=task)
        except Exception:
            pass
        return Response(
            TaskSerializer(task, context={"request": request}).data, status=http.HTTP_201_CREATED,
        )


class TaskDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _obj(self, pk: int, user) -> Task:
        try:
            return _scope_for(user).get(pk=pk)
        except Task.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        return Response(TaskSerializer(self._obj(pk, request.user), context={"request": request}).data)

    def patch(self, request, pk):
        """PHP allowed the creator to edit name/description/end_date
        inline; the assignee separately edits their own `assignee_remarks`.
        We enforce the same rule per-field here."""
        task = self._obj(pk, request.user)
        if task.status == Task.Status.COMPLETED:
            return Response(
                {"detail": "Completed tasks cannot be edited."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        is_creator = (task.created_by_id == request.user.id
                      or request.user.is_superuser)
        is_assignee = task.assignee_id == request.user.id
        data = request.data

        creator_fields = {"name", "description", "end_date"}
        assignee_fields = {"assignee_remarks"}

        sent = set(data.keys())
        disallowed = set()
        if not is_creator:
            disallowed |= (sent & creator_fields)
        if not is_assignee and not is_creator:
            disallowed |= (sent & assignee_fields)
        # Reassignment is creator-only.
        if "assignee" in sent and not is_creator:
            disallowed.add("assignee")

        if disallowed:
            return Response(
                {"detail": f"Cannot edit: {sorted(disallowed)}."},
                status=http.HTTP_403_FORBIDDEN,
            )

        # Validate through a serializer: raw request values used to be
        # setattr'd (an int `assignee` 500'd, `end_date` was unparsed).
        s = TaskPatchSerializer(task, data=data, partial=True)
        s.is_valid(raise_exception=True)
        old_assignee_id = task.assignee_id
        for f, v in s.validated_data.items():
            setattr(task, f, v)
        task.save()
        if task.assignee_id != old_assignee_id:
            task.refresh_from_db()
            notify_task_assigned(task=task)
        return Response(TaskSerializer(task, context={"request": request}).data)

    def delete(self, request, pk):
        """Only the creator deletes their own task.

        The assignee used to be able to delete as well, which let an
        inconvenient assignment be made to disappear along with the
        record that it was ever made. `tasks.delete_any` is the admin
        override.
        """
        task = self._obj(pk, request.user)
        if not (task.created_by_id == request.user.id
                or _has_perm(request.user, "tasks.delete_any")):
            return Response(
                {"detail": "Only the task's creator can delete it."},
                status=http.HTTP_403_FORBIDDEN,
            )
        task.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class TaskCompleteView(APIView):
    """Assignee marks the task done. Saves a `task_assign_remarks`
    note at the same time, like the PHP screen."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            task = Task.objects.select_related(
                "assignee", "created_by",
            ).get(pk=pk)
        except Task.DoesNotExist as e:
            raise Http404 from e

        if task.assignee_id != request.user.id and not request.user.is_superuser:
            return Response({"detail": "Only the assignee can complete this task."},
                            status=http.HTTP_403_FORBIDDEN)
        if task.status == Task.Status.COMPLETED:
            return Response({"detail": "Task is already completed."},
                            status=http.HTTP_400_BAD_REQUEST)

        s = CompleteTaskSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        task.assignee_remarks = s.validated_data["assignee_remarks"]
        task.status = Task.Status.COMPLETED
        task.completed_at = timezone.now()
        fields = ["assignee_remarks", "status", "completed_at", "updated_at"]
        upload = s.validated_data.get("completion_attachment")
        if upload:
            task.completion_attachment = upload
            fields.append("completion_attachment")
        task.save(update_fields=fields)
        try:
            notify_task_completed(task=task)
        except Exception:
            pass
        return Response(TaskSerializer(task, context={"request": request}).data)


class TaskLateStatusView(APIView):
    """Assignee records an open task whose end date has passed as
    Incomplete or Overdue (client request 2026-11-21). Remarks are
    required, like completing. The task stays open: it can still be
    completed later, or switched between the two late statuses."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            task = Task.objects.select_related(
                "assignee", "created_by",
            ).get(pk=pk)
        except Task.DoesNotExist as e:
            raise Http404 from e

        if task.assignee_id != request.user.id and not request.user.is_superuser:
            return Response({"detail": "Only the assignee can update this task's status."},
                            status=http.HTTP_403_FORBIDDEN)
        if task.status == Task.Status.COMPLETED:
            return Response({"detail": "Task is already completed."},
                            status=http.HTTP_400_BAD_REQUEST)
        if task.end_date >= timezone.localdate():
            return Response(
                {"detail": "Incomplete / Overdue can only be set after the "
                           "task's end date has passed."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        s = LateStatusSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        task.assignee_remarks = s.validated_data["assignee_remarks"]
        task.status = int(s.validated_data["status"])
        task.save(update_fields=["assignee_remarks", "status", "updated_at"])
        try:
            notify_task_late_status(task=task)
        except Exception:
            pass
        return Response(TaskSerializer(task, context={"request": request}).data)
