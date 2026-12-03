import secrets

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status as http
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasPerm
from apps.common.csv_export import csv_response, fmt_date, wants_csv

from .models import Department, Designation, Employee, EmployeeDocument, Holiday
from .pagination import EmployeePagination
from .permissions import (
    EmployeeAccessPolicy,
    can_view_all_campuses,
    filter_visible,
    has_perm,
    is_self,
)
from .services_idcard import render_id_card
from .serializers import (
    DepartmentSerializer,
    DesignationSerializer,
    EmployeeCreateSerializer,
    EmployeeDetailSerializer,
    EmployeeDocumentSerializer,
    EmployeeListSerializer,
    EmployeeSelfUpdateSerializer,
    EmployeeUpdateSerializer,
    HolidaySerializer,
    PortalAccountSerializer,
    StatusToggleSerializer,
)
from .services import (
    generate_emp_code, make_thumbnail, provision_portal_user, regenerate_qr,
    sync_portal_account,
)
from apps.common.filenames import content_disposition

User = get_user_model()


# --- Department / Designation (master CRUD) ----------------------------
#
# Listing is open to any authenticated user (so the Add Employee form can
# populate dropdowns); CUD requires `employees.master.manage`.

class _MasterListCreate(APIView):
    """Departments / Designations. Reads used to be open to any
    authenticated user; they now need `employees.master.view` like every
    other suffix on this base."""

    model = None
    serializer = None
    perm_base = "employees.master"

    def get_permissions(self):
        return [IsAuthenticated(), HasPerm()]

    def get(self, request):
        qs = self.model.objects.all()
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(self.serializer(qs, many=True).data)

    def post(self, request):
        s = self.serializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=http.HTTP_201_CREATED)


class DepartmentListCreateView(_MasterListCreate):
    model = Department
    serializer = DepartmentSerializer


def _designation_role_guard(request):
    """A designation's `role` is granted automatically to every employee
    provisioned with it, so changing it is a role assignment and needs
    `accounts.user.assign_roles`, not just the HR master key."""
    if "role" in request.data and request.data.get("role") not in (None, "") \
            and not has_perm(request.user, "accounts.user.assign_roles"):
        return Response(
            {"role": "Linking a role to a designation needs accounts.user.assign_roles."},
            status=http.HTTP_403_FORBIDDEN,
        )
    return None


class DesignationListCreateView(_MasterListCreate):
    model = Designation
    serializer = DesignationSerializer

    def post(self, request):
        if (denied := _designation_role_guard(request)) is not None:
            return denied
        return super().post(request)


class _MasterDetail(APIView):
    model = None
    serializer = None
    perm_base = "employees.master"

    def get_permissions(self):
        return [IsAuthenticated(), HasPerm()]

    def _obj(self, pk):
        try:
            return self.model.objects.get(pk=pk)
        except self.model.DoesNotExist as e:
            raise Http404 from e

    def get(self, request, pk):
        return Response(self.serializer(self._obj(pk)).data)

    def patch(self, request, pk):
        obj = self._obj(pk)
        s = self.serializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(self.serializer(obj).data)

    def delete(self, request, pk):
        obj = self._obj(pk)
        obj.is_active = False
        obj.save(update_fields=["is_active"])
        return Response(status=http.HTTP_204_NO_CONTENT)


class DepartmentDetailView(_MasterDetail):
    model = Department
    serializer = DepartmentSerializer


class DesignationDetailView(_MasterDetail):
    model = Designation
    serializer = DesignationSerializer

    def patch(self, request, pk):
        if (denied := _designation_role_guard(request)) is not None:
            return denied
        return super().patch(request, pk)


# --- Holiday Calendar (HR) ----------------------------------------------
#
# Legacy hr/holiday_calender.php: every employee sees their own campus's
# holidays for a year. Reading is open to any signed-in user (a campus
# holiday list is not sensitive, and `?campus=` lets HR look at another
# campus); writes need `hr.holiday.add/edit/delete`.

class HolidayListCreateView(APIView):
    perm_base = "hr.holiday"

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsAuthenticated(), HasPerm()]

    def get(self, request):
        campus = request.query_params.get("campus")
        if not campus:
            emp = getattr(request.user, "employee", None)
            campus = emp.campus_id if emp else None
        if not campus:
            return Response([])
        qs = Holiday.objects.filter(campus_id=campus).select_related("campus")
        if (year := request.query_params.get("year", "")).isdigit():
            qs = qs.filter(date__year=int(year))
        return Response(HolidaySerializer(qs, many=True).data)

    def post(self, request):
        s = HolidaySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save(created_by=request.user)
        return Response(s.data, status=http.HTTP_201_CREATED)


class HolidayDetailView(APIView):
    perm_base = "hr.holiday"

    def get_permissions(self):
        return [IsAuthenticated(), HasPerm()]

    def _obj(self, pk):
        try:
            return Holiday.objects.get(pk=pk)
        except Holiday.DoesNotExist as e:
            raise Http404 from e

    def patch(self, request, pk):
        s = HolidaySerializer(self._obj(pk), data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)

    def delete(self, request, pk):
        self._obj(pk).delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Employees ---------------------------------------------------------

def _apply_filters(qs, params):
    if v := params.get("campus"):
        qs = qs.filter(campus_id=v)
    if v := params.get("department"):
        qs = qs.filter(department_id=v)
    if v := params.get("designation"):
        qs = qs.filter(designation_id=v)
    if v := params.get("institute"):
        qs = qs.filter(institute_id=v)
    if v := params.get("employment_type"):
        qs = qs.filter(employment_type=v)
    if v := params.get("status"):
        qs = qs.filter(status=v)
    if v := params.get("gender"):
        qs = qs.filter(gender=v)
    if v := params.get("nationality"):
        qs = qs.filter(nationality=v)
    if params.get("teaching") in ("1", "true", "True"):
        # Teaching staff for every faculty / instructor / mentor picker:
        # the HR-set `is_teaching` flag, whatever the designation, so an
        # HOD who also teaches is listed (client, 2026-11-25). Until
        # then it was designation == Faculty only. Login roles are no
        # use here: every employee holds the baseline Faculty role.
        qs = qs.filter(is_teaching=True)
    if v := params.get("roles"):
        # Comma-separated login-role names (case-insensitive), e.g.
        # "Faculty,HOD" — employees whose linked user holds any of them.
        from django.db.models import Q
        names = [n.strip() for n in v.split(",") if n.strip()]
        match = Q()
        for n in names:
            match |= Q(user_account__roles__name__iexact=n)
        if names:
            qs = qs.filter(match).distinct()
    if v := params.get("created_after"):
        if d := parse_date(v):
            qs = qs.filter(created_on__date__gte=d)
    if v := params.get("created_before"):
        if d := parse_date(v):
            qs = qs.filter(created_on__date__lte=d)
    if q := params.get("search"):
        from django.db.models import Q
        qs = qs.filter(
            Q(emp_code__icontains=q)
            | Q(first_name__icontains=q)
            | Q(family_name__icontains=q)
            | Q(email_primary__icontains=q)
            | Q(mobile_primary__icontains=q)
        )
    return qs


def _apply_ordering(qs, params):
    allowed = {"emp_code", "first_name", "date_of_joining", "created_on"}
    raw = params.get("ordering", "-created_on")
    fields = []
    for token in raw.split(","):
        bare = token.lstrip("-")
        if bare in allowed:
            fields.append(token)
    # `pk` breaks ties (e.g. employees imported with the same
    # `created_on`), so a row can't repeat or go missing between pages.
    return qs.order_by(*(fields or ["-created_on"]), "-pk")


def _employees_csv(qs):
    """Every field HR keys in on the employee form, one row each.
    Photos, QR codes and uploaded documents are files, so they're left
    out."""
    qs = qs.select_related(
        "current_city", "current_state", "permanent_city", "permanent_state",
        "reporting_manager_1", "reporting_manager_2",
        "reporting_manager_3", "reporting_manager_4",
        "user_account",
    )

    def name(e):
        return e.full_name if e else ""

    def row(i, e):
        return [
            i, e.emp_code, e.first_name, e.middle_name, e.family_name,
            fmt_date(e.dob), e.get_gender_display(),
            e.get_nationality_display(), e.blood_group, e.qualification,
            e.aadhaar_number,
            e.get_employment_type_display(),
            e.get_employment_category_display() if e.employment_category else "",
            fmt_date(e.date_of_appointment), fmt_date(e.date_of_joining),
            e.designation.name, e.department.name, e.campus.name,
            e.institute.name,
            name(e.reporting_manager_1), name(e.reporting_manager_2),
            name(e.reporting_manager_3), name(e.reporting_manager_4),
            e.mobile_primary, e.mobile_alternate,
            e.email_primary, e.email_alternate,
            e.current_address,
            e.current_city.name if e.current_city else "",
            e.current_state.name if e.current_state else "",
            e.permanent_address,
            e.permanent_city.name if e.permanent_city else "",
            e.permanent_state.name if e.permanent_state else "",
            e.get_status_display(), e.status_reason,
            e.user_account.username if e.user_account else "",
            fmt_date(e.created_on),
        ]

    return csv_response(
        "Employee Master.csv",
        ["Sl no", "Emp code", "First name", "Middle name", "Family name",
         "DOB", "Gender", "Nationality", "Blood group", "Qualification",
         "Aadhaar number",
         "Employment type", "Employment category", "Date of appointment",
         "Date of joining", "Designation", "Department", "Campus",
         "Institute", "Reporting manager 1", "Reporting manager 2",
         "Reporting manager 3", "Reporting manager 4", "Mobile",
         "Alternate mobile", "Email", "Alternate email", "Current address",
         "Current city", "Current state", "Permanent address",
         "Permanent city", "Permanent state", "Status", "Status reason",
         "Portal login", "Created on"],
        (row(i, e) for i, e in
         enumerate(qs.iterator(chunk_size=2000), start=1)),
    )


class EmployeeOptionsView(APIView):
    """Staff directory for dropdowns — mentor, HOD, reviewer, faculty.

    The HR list (`/api/employees/`) needs `employees.employee.view`,
    which the baseline Faculty role deliberately lacks, so every
    "pick a mentor" dropdown came back empty for faculty logins. This
    endpoint is open to any signed-in staff user and returns only what a
    picker needs: id, code, name, designation, department, campus. No
    contact details, no pay, no documents.

    Active employees only unless `?all=1`. Optional `?campus=<id>` and
    `?teaching=1` (HR's teaching-staff flag, for faculty pickers).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        # Students have a portal of their own; they never pick staff here.
        if getattr(u, "student", None) is not None and not u.is_superuser:
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = Employee.objects.select_related(
            "designation", "department", "campus",
        )
        if request.query_params.get("all") != "1":
            qs = qs.filter(status=Employee.Status.ACTIVE)
        if v := request.query_params.get("campus"):
            qs = qs.filter(campus_id=v)
        if request.query_params.get("teaching") in ("1", "true", "True"):
            qs = qs.filter(is_teaching=True)
        qs = qs.order_by("first_name", "family_name", "emp_code")
        return Response([
            {
                "id": e.id,
                "emp_code": e.emp_code,
                "full_name": e.full_name,
                "designation": e.designation.name if e.designation_id else "",
                "department": e.department.name if e.department_id else "",
                "campus_id": e.campus_id,
                "campus": e.campus.name if e.campus_id else "",
                "is_teaching": e.is_teaching,
            }
            for e in qs
        ])


class EmployeeListCreateView(APIView):
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    pagination_class = EmployeePagination

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), EmployeeAccessPolicy()]
        return [IsAuthenticated()]   # create perm checked manually below

    def get(self, request):
        params = request.query_params

        if params.get("include_deleted") == "1":
            if not (request.user.is_superuser
                    or has_perm(request.user, "employees.employee.manage_deleted")):
                return Response({"detail": "Permission denied."},
                                status=http.HTTP_403_FORBIDDEN)
            qs = Employee.all_objects.all()
        else:
            qs = Employee.objects.all()

        qs = filter_visible(qs, request.user)
        qs = _apply_filters(qs, params)
        qs = _apply_ordering(qs, params)
        qs = qs.select_related(
            "designation", "department", "campus", "institute",
        )

        # Same filters and campus scoping as the list, but every matching
        # row rather than one page.
        if wants_csv(request):
            return _employees_csv(qs)

        paginator = EmployeePagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        ser = EmployeeListSerializer(page, many=True, context={"request": request})
        return paginator.get_paginated_response(ser.data)

    def post(self, request):
        if not has_perm(request.user, "employees.employee.create"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        s = EmployeeCreateSerializer(data=request.data)
        s.is_valid(raise_exception=True)

        campus = s.validated_data["campus"]
        if not (request.user.is_superuser
                or has_perm(request.user, "employees.employee.add_in_any_campus")
                or request.user.campuses.filter(pk=campus.pk).exists()):
            return Response({"detail": "Campus not in your scope."},
                            status=http.HTTP_403_FORBIDDEN)

        with transaction.atomic():
            data = dict(s.validated_data)
            photo = data.pop("photo", None)
            if not data.get("emp_code"):
                data["emp_code"] = generate_emp_code(campus_code=campus.code)

            emp = Employee(**data, created_by=request.user, updated_by=request.user)
            emp.save()
            if photo:
                emp.photo.save("photo.jpg", make_thumbnail(photo), save=True)
            regenerate_qr(emp)
            # Always provision a portal user so HR can grant extra access
            # later from the Users page. `temp_password` is non-None only
            # for freshly-created accounts.
            user, temp_password = provision_portal_user(employee=emp)

        payload = EmployeeDetailSerializer(
            emp, context={"request": request},
        ).data
        # Surface the new login once — the only chance to show it.
        if temp_password:
            payload["portal_account"] = {
                "username": user.username,
                "temporary_password": temp_password,
                "note": ("Share this with the employee now. The password is "
                         "shown once; reset it from the Users page later."),
            }
        return Response(payload, status=http.HTTP_201_CREATED)


class EmployeeDetailView(APIView):
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    permission_classes = [IsAuthenticated, EmployeeAccessPolicy]

    def _obj(self, request, pk, *, with_deleted: bool = False):
        manager = Employee.all_objects if with_deleted else Employee.objects
        try:
            emp = manager.get(pk=pk)
        except Employee.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, emp)
        return emp

    def get(self, request, pk):
        emp = self._obj(request, pk)
        return Response(EmployeeDetailSerializer(emp, context={"request": request}).data)

    def patch(self, request, pk):
        emp = self._obj(request, pk)
        u = request.user

        full_edit = u.is_superuser or has_perm(u, "employees.employee.edit")
        self_edit = is_self(u, emp)

        if full_edit:
            cls = EmployeeUpdateSerializer
        elif self_edit:
            cls = EmployeeSelfUpdateSerializer
        else:
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        s = cls(emp, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        # Moving an employee to another campus needs the same scope as
        # hiring into it (see EmployeeListCreateView.post).
        new_campus = s.validated_data.get("campus")
        if (new_campus is not None and new_campus.pk != emp.campus_id
                and not (u.is_superuser
                         or has_perm(u, "employees.employee.add_in_any_campus")
                         or u.campuses.filter(pk=new_campus.pk).exists())):
            return Response({"detail": "Target campus not in your scope."},
                            status=http.HTTP_403_FORBIDDEN)
        photo = s.validated_data.pop("photo", None)
        for k, v in s.validated_data.items():
            setattr(emp, k, v)
        emp.updated_by = u
        emp.save()
        # Keep the portal login in step (email + name) with the master.
        sync_portal_account(emp)
        if photo is not None:
            emp.photo.save("photo.jpg", make_thumbnail(photo), save=True)
        return Response(EmployeeDetailSerializer(emp, context={"request": request}).data)

    def delete(self, request, pk):
        emp = self._obj(request, pk)
        if not (request.user.is_superuser
                or has_perm(request.user, "employees.employee.delete")):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        emp.soft_delete(user=request.user)
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Employee documents ------------------------------------------------

class EmployeeDocumentListCreateView(APIView):
    """List an employee's supporting documents, or attach a new one.

    Read is scoped by `EmployeeAccessPolicy` (same as viewing the
    employee); attaching requires `employees.employee.edit`.
    """

    parser_classes = [MultiPartParser, FormParser, JSONParser]
    permission_classes = [IsAuthenticated, EmployeeAccessPolicy]

    def _employee(self, request, pk):
        try:
            emp = Employee.objects.get(pk=pk)
        except Employee.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, emp)
        return emp

    def get(self, request, pk):
        emp = self._employee(request, pk)
        if not has_perm(request.user, "employees.document.view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        docs = emp.documents.all()
        return Response(
            EmployeeDocumentSerializer(
                docs, many=True, context={"request": request},
            ).data
        )

    def post(self, request, pk):
        emp = self._employee(request, pk)
        if not has_perm(request.user, "employees.document.add"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        s = EmployeeDocumentSerializer(
            data=request.data, context={"request": request},
        )
        s.is_valid(raise_exception=True)
        doc = s.save(employee=emp, uploaded_by=request.user)
        return Response(
            EmployeeDocumentSerializer(doc, context={"request": request}).data,
            status=http.HTTP_201_CREATED,
        )


class EmployeeDocumentDetailView(APIView):
    """Delete a single document. Requires `employees.document.delete`."""

    permission_classes = [IsAuthenticated, EmployeeAccessPolicy]

    def delete(self, request, pk, doc_id):
        try:
            emp = Employee.objects.get(pk=pk)
        except Employee.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, emp)

        if not has_perm(request.user, "employees.document.delete"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        try:
            doc = emp.documents.get(pk=doc_id)
        except EmployeeDocument.DoesNotExist as e:
            raise Http404 from e

        doc.file.delete(save=False)
        doc.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


# --- Status toggle -----------------------------------------------------

class _StatusBase(APIView):
    permission_classes = [IsAuthenticated, EmployeeAccessPolicy, HasPerm]
    required_perm = "employees.employee.change_status"
    target_status: int = 0
    require_reason: bool = False

    def post(self, request, pk):
        try:
            emp = Employee.objects.get(pk=pk)
        except Employee.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, emp)

        s = StatusToggleSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        if self.require_reason and not s.validated_data.get("reason"):
            return Response({"reason": "Reason is required (≥ 5 chars)."},
                            status=http.HTTP_400_BAD_REQUEST)

        emp.set_status(
            self.target_status,
            reason=s.validated_data.get("reason", ""),
            user=request.user,
        )
        return Response(EmployeeDetailSerializer(emp, context={"request": request}).data)


class EmployeeActivateView(_StatusBase):
    target_status = Employee.Status.ACTIVE


class EmployeeDeactivateView(_StatusBase):
    target_status = Employee.Status.INACTIVE
    require_reason = True


# --- Files: ID card + QR -----------------------------------------------

class EmployeeIdCardView(APIView):
    """GET /api/employees/{pk}/id-card.pdf — the staff ID card (front +
    back) in the institute's design. Needs `employees.employee.id_card`
    on top of the usual employee scope."""

    permission_classes = [IsAuthenticated, EmployeeAccessPolicy]

    def get(self, request, pk):
        if not has_perm(request.user, "employees.employee.id_card"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            emp = Employee.objects.select_related(
                "institute", "designation", "department",
            ).get(pk=pk)
        except Employee.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, emp)
        pdf = render_id_card(emp)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = content_disposition(
            [emp.full_name or emp.emp_code, "ID Card"], ".pdf", inline=True)
        return resp


class EmployeeQrView(APIView):
    permission_classes = [IsAuthenticated, EmployeeAccessPolicy]

    def get(self, request, pk):
        try:
            emp = Employee.objects.get(pk=pk)
        except Employee.DoesNotExist as e:
            raise Http404 from e
        self.check_object_permissions(request, emp)
        if not emp.qr_code:
            regenerate_qr(emp)
        return HttpResponse(emp.qr_code.read(), content_type="image/png")


# --- Portal account ----------------------------------------------------

class EmployeePortalAccountView(APIView):
    """HR creates a `User` for the employee and links it via OneToOne.

    Returns the temporary password ONCE in the response — there is no
    email delivery on PA free. Caller must copy it now or reset later.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        u = request.user
        if not has_perm(u, "employees.employee.provision_portal"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)

        try:
            emp = Employee.objects.get(pk=pk)
        except Employee.DoesNotExist as e:
            raise Http404 from e
        # Campus scope, as on the employee detail endpoint.
        if not (u.is_superuser
                or has_perm(u, "employees.employee.view_all_campuses")
                or u.campuses.filter(pk=emp.campus_id).exists()):
            raise Http404

        if emp.user_account_id:
            return Response({"detail": "Portal account already exists."},
                            status=http.HTTP_409_CONFLICT)

        s = PortalAccountSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        # Handing out roles is `accounts.user.assign_roles`, whoever the
        # account is for — provision_portal alone creates a role-less
        # login (the designation's default role still applies).
        if s.validated_data.get("role_ids") and not has_perm(u, "accounts.user.assign_roles"):
            return Response(
                {"role_ids": "Assigning roles needs accounts.user.assign_roles."},
                status=http.HTTP_403_FORBIDDEN,
            )

        username = s.validated_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            return Response({"username": "Username already in use."},
                            status=http.HTTP_400_BAD_REQUEST)

        temp_pw = secrets.token_urlsafe(12)
        with transaction.atomic():
            user = User.objects.create_user(
                username=username,
                email=emp.email_primary,
                full_name=emp.full_name,
                password=temp_pw,
            )
            if role_ids := s.validated_data.get("role_ids"):
                user.roles.set(role_ids)
            user.campuses.add(emp.campus)
            emp.user_account = user
            emp.save(update_fields=["user_account"])

        return Response(
            {
                "user_id": user.id,
                "username": user.username,
                "temporary_password": temp_pw,
                "note": ("Save this password now — it is shown once. "
                         "Email delivery is not configured on this host."),
            },
            status=http.HTTP_201_CREATED,
        )
