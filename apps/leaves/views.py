import csv

from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasPerm
from apps.common.pagination import paged_or_capped, paged_rows
from apps.employees.models import Employee

from .models import (
    CompOffApplication, LeaveAllocation, LeaveApplication, LeaveType,
)
from .permissions import (
    LeaveAccessPolicy, get_employee_for, has_perm, is_manager_for,
    manager_email_q,
)
from .serializers import (
    BulkAllocationSerializer,
    CompOffApplicationSerializer,
    CompOffApplyInputSerializer,
    DecisionSerializer,
    LeaveAllocationSerializer,
    LeaveApplicationSerializer,
    LeaveApplyInputSerializer,
    LeaveTypeSerializer,
)
from .services import guards, notifications
from .services import balance as balance_service
from .services.balance import all_balances, cl_dashboard, compute_balance
from .services.day_count import count_days


# --- LeaveType ---------------------------------------------------------

class LeaveTypeListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsAuthenticated(), HasPerm()]
    perm_base = "leaves.type"

    def get(self, request):
        qs = LeaveType.objects.all()
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(LeaveTypeSerializer(qs, many=True).data)

    def post(self, request):
        s = LeaveTypeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=http.HTTP_201_CREATED)


class LeaveTypeDetailView(APIView):
    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "leaves.type"

    def patch(self, request, pk):
        obj = get_object_or_404(LeaveType, pk=pk)
        s = LeaveTypeSerializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)

    def delete(self, request, pk):
        obj = get_object_or_404(LeaveType, pk=pk)
        obj.is_active = False
        obj.save(update_fields=["is_active"])
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Allocations (HR bulk grant — legacy assign_leaves.php) -------------

def _scope_allocations(qs, user):
    """Campus scope for allocations. Used to key off
    `leaves.application.view_all` — a different resource's permission."""
    if has_perm(user, "leaves.allocation.view_all_campuses"):
        return qs
    return qs.filter(employee__campus__in=user.campuses.all())


class AllocationListCreateView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        # Allocations list every colleague's entitlements; this used to
        # be readable by any authenticated user.
        if not has_perm(request.user, "leaves.allocation.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = LeaveAllocation.objects.select_related(
            "employee", "leave_type", "created_by"
        )
        qs = _scope_allocations(qs, request.user)
        params = request.query_params
        if v := params.get("employee"):
            qs = qs.filter(employee_id=v)
        if v := params.get("leave_type"):
            qs = qs.filter(leave_type_id=v)
        if v := params.get("campus"):
            qs = qs.filter(employee__campus_id=v)
        if v := params.get("department"):
            qs = qs.filter(employee__department_id=v)
        return paged_or_capped(request, qs, LeaveAllocationSerializer, cap=1000, view=self)

    def post(self, request):
        if not has_perm(request.user, "leaves.allocation.add"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        s = LeaveAllocationSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save(created_by=request.user)
        return Response(s.data, status=http.HTTP_201_CREATED)


class AllocationDetailView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def delete(self, request, pk):
        if not has_perm(request.user, "leaves.allocation.delete"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)
        try:
            alloc = LeaveAllocation.objects.get(pk=pk)
        except LeaveAllocation.DoesNotExist as e:
            raise Http404 from e
        # Balances are scoped to the window, so any pending or approved
        # leave dated inside it is charged against this grant.
        consumed = LeaveApplication.objects.filter(
            employee=alloc.employee, leave_type=alloc.leave_type,
            from_date__gte=alloc.start_date, from_date__lte=alloc.end_date,
            status__in=(LeaveApplication.Status.PENDING,
                        LeaveApplication.Status.APPROVED),
        ).exists()
        if consumed:
            return Response(
                {"detail": "Allocation already consumed by pending or approved leaves."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        alloc.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class BulkAllocationView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def post(self, request):
        if not has_perm(request.user, "leaves.allocation.add"):
            return Response({"detail": "Permission denied."}, status=http.HTTP_403_FORBIDDEN)

        s = BulkAllocationSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        created, skipped = [], []
        with transaction.atomic():
            for emp_id in d["employee_ids"]:
                try:
                    emp = Employee.objects.get(pk=emp_id)
                except Employee.DoesNotExist:
                    skipped.append({"employee": emp_id, "reason": "not found"})
                    continue
                exists = LeaveAllocation.objects.filter(
                    employee=emp, leave_type=d["leave_type"],
                    start_date=d["start_date"], end_date=d["end_date"],
                ).exists()
                if exists:
                    if d["skip_existing"]:
                        skipped.append({"employee": emp_id, "reason": "already allocated"})
                        continue
                    return Response(
                        {"detail": f"Duplicate allocation for employee {emp_id}."},
                        status=http.HTTP_400_BAD_REQUEST,
                    )
                alloc = LeaveAllocation.objects.create(
                    employee=emp, leave_type=d["leave_type"],
                    count=d["count"], start_date=d["start_date"], end_date=d["end_date"],
                    created_by=request.user,
                )
                created.append(alloc.id)
        return Response({"created": created, "skipped": skipped},
                        status=http.HTTP_201_CREATED)


# --- Leave applications ------------------------------------------------

def _scope_applications(qs, user, scope: str):
    if scope == "all":
        if not (user.is_superuser or has_perm(user, "leaves.application.view_all")):
            return qs.none()
        return qs
    if scope == "team":
        # Legacy: manager sees leaves whose manager_mail snapshot names
        # them (login email or either employee email — see manager_emails).
        return qs.filter(manager_email_q(user))
    me = get_employee_for(user)
    if me is None:
        return qs.none()
    return qs.filter(employee=me)


class LeaveApplicationListCreateView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        scope = request.query_params.get("scope", "self")
        qs = LeaveApplication.objects.select_related(
            "employee", "leave_type", "approved_by"
        )
        qs = _scope_applications(qs, request.user, scope)
        params = request.query_params
        if v := params.get("status"):
            qs = qs.filter(status=v)
        if v := params.get("leave_type"):
            qs = qs.filter(leave_type_id=v)
        if v := params.get("employee"):
            qs = qs.filter(employee_id=v)
        return paged_or_capped(request, qs, LeaveApplicationSerializer, cap=500, view=self)

    def post(self, request):
        s = LeaveApplyInputSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data

        # Always self — applying on someone else's behalf is not a
        # supported action.
        target = get_employee_for(request.user)
        if target is None:
            return Response(
                {"detail": "No employee profile linked to this user."},
                status=http.HTTP_400_BAD_REQUEST,
            )

        # Legacy day count — plain calendar days (no weekend/holiday netting).
        days = count_days(
            employee=target, leave_type=d["leave_type"],
            from_date=d["from_date"], to_date=d["to_date"],
            from_session=d["from_session"],
        )

        # Manager email snapshot (default: reporting manager 1).
        manager_email = d.get("manager_email") or ""
        if not manager_email:
            rm = target.reporting_manager_1
            manager_email = rm.email_primary if rm else ""
        if not manager_email:
            return Response(
                {"manager_email": "No manager email available."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        if guards.routes_to_self(target, manager_email):
            return Response({"manager_email": guards.SELF_ROUTE_MESSAGE},
                            status=http.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            # Serialise concurrent applies by the same employee so two
            # requests can't both pass the overlap/balance checks.
            Employee.objects.select_for_update().filter(pk=target.pk).first()

            clash = guards.find_overlap(
                employee=target, from_date=d["from_date"], to_date=d["to_date"],
                from_session=d["from_session"],
            )
            if clash:
                return Response({"detail": guards.overlap_message(clash)},
                                status=http.HTTP_400_BAD_REQUEST)

            # The leave is charged to the allocation window covering its
            # from_date; an enforced type with no such window is refused.
            if not guards.has_allocation_for(target, d["leave_type"], d["from_date"]):
                return Response(
                    {"detail": guards.no_allocation_message(d["leave_type"], d["from_date"])},
                    status=http.HTTP_400_BAD_REQUEST,
                )
            available = guards.available_balance(
                target, d["leave_type"], on_date=d["from_date"],
            )
            if available is not None and days > available:
                return Response(
                    {"detail": guards.balance_message(d["leave_type"], days, available)},
                    status=http.HTTP_400_BAD_REQUEST,
                )

            app = LeaveApplication.objects.create(
                employee=target,
                leave_type=d["leave_type"],
                from_date=d["from_date"], to_date=d["to_date"],
                from_session=d["from_session"], count=days,
                reason=d["reason"],
                manager_email=manager_email,
                cc_emails=d.get("cc_emails", "") or "",
            )
        notifications.notify_leave_applied(app)
        return Response(LeaveApplicationSerializer(app).data,
                        status=http.HTTP_201_CREATED)


class LeaveApplicationDetailView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request, pk):
        try:
            app = LeaveApplication.objects.select_related(
                "employee", "leave_type", "approved_by"
            ).get(pk=pk)
        except LeaveApplication.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        me = get_employee_for(u)
        allowed = (
            u.is_superuser
            or has_perm(u, "leaves.application.view_all")
            or (me and app.employee_id == me.id)
            or is_manager_for(u, app)
        )
        if not allowed:
            raise Http404
        return Response(LeaveApplicationSerializer(app).data)

    def delete(self, request, pk):
        # Legacy leave_report.php delete — privileged HR only.
        if not (request.user.is_superuser
                or has_perm(request.user, "leaves.report.delete")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            app = LeaveApplication.objects.get(pk=pk)
        except LeaveApplication.DoesNotExist as e:
            raise Http404 from e
        app.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class LeaveDecisionView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def patch(self, request, pk):
        try:
            app = LeaveApplication.objects.select_related("employee", "leave_type").get(pk=pk)
        except LeaveApplication.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if app.status != LeaveApplication.Status.PENDING:
            return Response({"detail": "Application is not pending."},
                            status=http.HTTP_400_BAD_REQUEST)

        s = DecisionSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        decision = s.validated_data["status"]

        # The applicant's own manager decides without any key; anyone
        # else needs the matching override for that outcome. Nobody
        # decides their own request, override key or not.
        me = get_employee_for(u)
        if me is not None and me.pk == app.employee_id:
            return Response({"detail": "You cannot decide your own leave."},
                            status=http.HTTP_403_FORBIDDEN)
        is_manager = is_manager_for(u, app)
        override = (
            "leaves.application.approve_any"
            if decision == LeaveApplication.Status.APPROVED
            else "leaves.application.reject_any"
        )
        if not (is_manager or has_perm(u, override)):
            return Response({"detail": "Not the manager for this leave."},
                            status=http.HTTP_403_FORBIDDEN)

        with transaction.atomic():
            # Same lock as apply: two approvals for one employee are
            # serialised so both can't pass the balance re-check.
            Employee.objects.select_for_update().filter(pk=app.employee_id).first()
            app.refresh_from_db(fields=["status"])
            if app.status != LeaveApplication.Status.PENDING:
                return Response({"detail": "Application is not pending."},
                                status=http.HTTP_400_BAD_REQUEST)

            # Re-check on approve: pending rows filed before these guards
            # existed, or an allocation deleted since apply, could
            # otherwise still overdraw the balance or double-book a day.
            if decision == LeaveApplication.Status.APPROVED:
                clash = guards.find_overlap(
                    employee=app.employee, from_date=app.from_date, to_date=app.to_date,
                    from_session=app.from_session, exclude_id=app.id,
                    statuses=(LeaveApplication.Status.APPROVED,),
                )
                if clash:
                    return Response({"detail": guards.overlap_message(clash)},
                                    status=http.HTTP_400_BAD_REQUEST)
                if not guards.has_allocation_for(app.employee, app.leave_type, app.from_date):
                    return Response(
                        {"detail": guards.no_allocation_message(app.leave_type, app.from_date)},
                        status=http.HTTP_400_BAD_REQUEST,
                    )
                # Apply already reserved this request against the other
                # pendings, and the lock above serialises approvals, so
                # here it only has to fit in granted − approved.
                available = guards.available_balance(
                    app.employee, app.leave_type, on_date=app.from_date,
                    include_pending=False,
                )
                if available is not None and app.count > available:
                    return Response(
                        {"detail": guards.balance_message(app.leave_type, app.count, available)},
                        status=http.HTTP_400_BAD_REQUEST,
                    )

            app.status = decision
            app.approver_remarks = s.validated_data.get("remarks", "")
            app.approved_by = me
            app.decided_on = timezone.now()
            app.save(update_fields=["status", "approver_remarks", "approved_by", "decided_on"])

        notifications.notify_leave_decision(app)
        return Response(LeaveApplicationSerializer(app).data)


class LeaveBalancesView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        emp_id = request.query_params.get("employee_id")
        if emp_id:
            if not (request.user.is_superuser
                    or has_perm(request.user, "leaves.application.view_all")):
                return Response({"detail": "HR perm required to query other employees."},
                                status=http.HTTP_403_FORBIDDEN)
            try:
                emp = Employee.objects.get(pk=emp_id)
            except Employee.DoesNotExist as e:
                raise Http404 from e
        else:
            emp = get_employee_for(request.user)
            if emp is None:
                return Response({"detail": "No employee profile linked to this user."},
                                status=http.HTTP_400_BAD_REQUEST)
        # Optional ?on=YYYY-MM-DD picks the allocation window (default today).
        on_date = parse_date(request.query_params.get("on") or "") or None
        return Response(all_balances(emp, on_date))


class LeaveDashboardView(APIView):
    """Legacy leave_apply.php dashboard counters (current Jun–May leave year + CL accrual)."""
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        emp = get_employee_for(request.user)
        if emp is None:
            return Response({"detail": "No employee profile linked to this user."},
                            status=http.HTTP_400_BAD_REQUEST)
        return Response(cl_dashboard(emp))


# --- Comp-off (legacy compoff_apply.php) -------------------------------

class CompOffListCreateView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        scope = request.query_params.get("scope", "self")
        qs = CompOffApplication.objects.select_related("employee", "approver")
        if scope == "all":
            if not (request.user.is_superuser
                    or has_perm(request.user, "leaves.compoff.view_all")):
                return Response([], status=http.HTTP_200_OK)
        elif scope == "team":
            # Same as leave: matched on the manager_email snapshot.
            qs = qs.filter(manager_email_q(request.user))
        else:
            me = get_employee_for(request.user)
            qs = qs.filter(employee=me) if me else qs.none()
        return Response(CompOffApplicationSerializer(qs[:500], many=True).data)

    def post(self, request):
        from decimal import Decimal
        s = CompOffApplyInputSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        target = get_employee_for(request.user)
        if target is None:
            return Response({"detail": "No employee profile linked."},
                            status=http.HTTP_400_BAD_REQUEST)
        # Manager email snapshot (default: reporting manager 1), as leave.
        manager_email = d.get("manager_email") or ""
        if not manager_email:
            rm = target.reporting_manager_1
            manager_email = rm.email_primary if rm else ""
        if not manager_email:
            return Response(
                {"manager_email": "No reporting manager is set on your "
                                  "profile. Ask HR to set one, or enter "
                                  "your manager's email."},
                status=http.HTTP_400_BAD_REQUEST,
            )
        if guards.routes_to_self(target, manager_email):
            return Response({"manager_email": guards.SELF_ROUTE_MESSAGE},
                            status=http.HTTP_400_BAD_REQUEST)
        if guards.compoff_in_future(d["worked_date"]):
            return Response({"worked_date": guards.COMPOFF_FUTURE_MESSAGE},
                            status=http.HTTP_400_BAD_REQUEST)
        count = Decimal("1.0") if (d["worked_session_1"] + d["worked_session_2"] == 2) else Decimal("0.5")
        with transaction.atomic():
            Employee.objects.select_for_update().filter(pk=target.pk).first()
            # One worked session earns comp-off once.
            clash = guards.find_compoff_clash(
                employee=target, worked_date=d["worked_date"],
                session_1=d["worked_session_1"], session_2=d["worked_session_2"],
            )
            if clash:
                return Response({"detail": guards.compoff_clash_message(clash)},
                                status=http.HTTP_400_BAD_REQUEST)
            co = CompOffApplication.objects.create(
                employee=target,
                worked_date=d["worked_date"],
                worked_session_1=d["worked_session_1"],
                worked_session_2=d["worked_session_2"],
                count=count,
                reason=d["reason"],
                manager_email=manager_email,
                cc_emails=d.get("cc_emails", "") or "",
            )
        notifications.notify_compoff_applied(co)
        return Response(CompOffApplicationSerializer(co).data,
                        status=http.HTTP_201_CREATED)


class CompOffDecisionView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def patch(self, request, pk):
        try:
            co = CompOffApplication.objects.select_related("employee").get(pk=pk)
        except CompOffApplication.DoesNotExist as e:
            raise Http404 from e
        u = request.user
        if co.status != CompOffApplication.Status.PENDING:
            return Response({"detail": "Already decided."},
                            status=http.HTTP_400_BAD_REQUEST)
        s = DecisionSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        decision = s.validated_data["status"]

        me = get_employee_for(u)
        if me is not None and me.pk == co.employee_id:
            return Response({"detail": "You cannot decide your own comp-off."},
                            status=http.HTTP_403_FORBIDDEN)
        is_manager = is_manager_for(u, co)
        override = (
            "leaves.compoff.approve_any"
            if decision == CompOffApplication.Status.APPROVED
            else "leaves.compoff.reject_any"
        )
        if not (is_manager or has_perm(u, override)):
            return Response({"detail": "Not the manager for this comp-off."},
                            status=http.HTTP_403_FORBIDDEN)
        with transaction.atomic():
            Employee.objects.select_for_update().filter(pk=co.employee_id).first()
            co.refresh_from_db(fields=["status"])
            if co.status != CompOffApplication.Status.PENDING:
                return Response({"detail": "Already decided."},
                                status=http.HTTP_400_BAD_REQUEST)
            if decision == CompOffApplication.Status.APPROVED:
                clash = guards.find_compoff_clash(
                    employee=co.employee, worked_date=co.worked_date,
                    session_1=co.worked_session_1, session_2=co.worked_session_2,
                    exclude_id=co.id,
                )
                if clash and clash.status == CompOffApplication.Status.APPROVED:
                    return Response({"detail": guards.compoff_clash_message(clash)},
                                    status=http.HTTP_400_BAD_REQUEST)
            co.status = decision
            co.approver = me
            co.approver_remarks = s.validated_data.get("remarks", "")
            co.decided_on = timezone.now()
            co.save(update_fields=["status", "approver", "approver_remarks", "decided_on"])
        notifications.notify_compoff_decision(co)
        return Response(CompOffApplicationSerializer(co).data)


class ReportingManagerView(APIView):
    """GET — `{"manager": {...} | null}`: the caller's reporting manager 1.
    Shown on the apply forms so the employee sees where a request goes."""
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        me = get_employee_for(request.user)
        rm = me.reporting_manager_1 if me else None
        return Response({"manager": rm and {
            "id": rm.id, "name": rm.full_name,
            "emp_code": rm.emp_code, "email": rm.email_primary,
        }})


class ManagerOptionsView(APIView):
    """GET — `{"managers": [{id, name, emp_code, email}, ...]}`: every
    active employee with an email **at the caller's campus**, for the
    "Manager email" dropdown on the apply forms. Any signed-in employee
    may read it; the applicant is left out since a leave cannot be
    routed to oneself. (The reporting manager is shown separately by
    ReportingManagerView, so one from another campus stays selectable.)
    A caller with no employee profile sees every campus."""
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        me = get_employee_for(request.user)
        qs = (
            Employee.objects
            .filter(status=Employee.Status.ACTIVE)
            .exclude(email_primary="")
            .order_by("first_name", "family_name", "emp_code")
        )
        if me is not None:
            qs = qs.filter(campus_id=me.campus_id).exclude(pk=me.pk)
        return Response({"managers": [
            {"id": e.id, "name": e.full_name,
             "emp_code": e.emp_code, "email": e.email_primary}
            for e in qs
        ]})


class CompOffBalanceView(APIView):
    permission_classes = [IsAuthenticated, LeaveAccessPolicy]

    def get(self, request):
        me = get_employee_for(request.user)
        if me is None:
            return Response({"detail": "No employee profile linked."},
                            status=http.HTTP_400_BAD_REQUEST)
        comp_off_type = balance_service.comp_off_type()
        if comp_off_type is None:
            return Response({"earned": "0.0", "used": "0.0", "balance": "0.0"})
        return Response(compute_balance(me, comp_off_type))


# --- Reports (legacy leave_report.php) ---------------------------------

def _scope_report(qs, user):
    if user.is_superuser or has_perm(user, "leaves.report.view_all"):
        return qs
    if has_perm(user, "leaves.report.view"):
        return qs.filter(employee__campus__in=user.campuses.all())
    return qs.none()


class LeaveReportSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if not (u.is_superuser
                or has_perm(u, "leaves.report.view")
                or has_perm(u, "leaves.report.view_all")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        params = request.query_params
        start = parse_date(params.get("start_date") or "")
        end = parse_date(params.get("end_date") or "")
        if not start or not end:
            return Response({"detail": "start_date and end_date are required."},
                            status=http.HTTP_400_BAD_REQUEST)

        # Any leave touching the range, including ones that start before
        # it or end after it, so a month-straddling leave shows up in
        # both months' reports.
        qs = LeaveApplication.objects.select_related(
            "employee", "employee__campus", "employee__department",
            "leave_type", "approved_by",
        ).filter(from_date__lte=end, to_date__gte=start)
        qs = _scope_report(qs, u)
        if v := params.get("campus"):
            qs = qs.filter(employee__campus_id=v)
        if v := params.get("department"):
            qs = qs.filter(employee__department_id=v)
        if v := params.get("leave_type"):
            qs = qs.filter(leave_type_id=v)
        if v := params.get("status"):
            qs = qs.filter(status=v)
        # Every word must match, so "asha rao" finds first + family name.
        for word in (params.get("search") or "").split():
            qs = qs.filter(
                Q(employee__first_name__icontains=word)
                | Q(employee__middle_name__icontains=word)
                | Q(employee__family_name__icontains=word)
                | Q(employee__emp_code__icontains=word)
            )

        if (params.get("output") or "").lower() == "csv":
            return self._csv(qs)

        def row(a):
            return {
                "id": a.id,
                "emp_code": a.employee.emp_code,
                "employee": a.employee.full_name,
                "campus": a.employee.campus.name,
                "department": a.employee.department.name,
                "leave_type": a.leave_type.name,
                "applied_for": a.leave_type.get_category_display(),
                "from_date": a.from_date,
                "to_date": a.to_date,
                "count": str(a.count),
                "reason": a.reason,
                "status": a.get_status_display(),
                "approver": a.approved_by.full_name if a.approved_by else "",
                "approver_remarks": a.approver_remarks,
                "applied_on": a.applied_on,
                "decided_on": a.decided_on,
            }

        if params.get("page"):
            return paged_rows(request, qs, lambda page: [row(a) for a in page],
                              view=self)
        rows = [row(a) for a in qs[:5000]]
        return Response({"count": len(rows), "rows": rows})

    def _csv(self, qs):
        # Legacy JD_ERP "Leave Report.csv" columns, plus code / campus /
        # department / decided-on which this report also filters by.
        resp = HttpResponse(content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="Leave Report.csv"'
        resp.write("﻿")  # BOM so Excel reads UTF-8
        w = csv.writer(resp)
        w.writerow(["Sl No.", "Employee Code", "Employee Name", "Campus",
                    "Department", "Leave From", "Leave To", "Employee Remarks",
                    "Leave Count", "Leave Type", "Applied For", "Approver Name",
                    "Approver Remarks", "Leave Status", "Applied On",
                    "Decided On"])
        for i, a in enumerate(qs.iterator(), start=1):
            w.writerow([
                i, a.employee.emp_code, a.employee.full_name,
                a.employee.campus.name, a.employee.department.name,
                a.from_date.strftime("%d-%m-%Y"),
                a.to_date.strftime("%d-%m-%Y"), a.reason, a.count,
                a.leave_type.name, a.leave_type.get_category_display(),
                a.approved_by.full_name if a.approved_by else "",
                a.approver_remarks,
                a.get_status_display(),
                timezone.localtime(a.applied_on).strftime("%d-%m-%Y"),
                (timezone.localtime(a.decided_on).strftime("%d-%m-%Y")
                 if a.decided_on else ""),
            ])
        return resp
