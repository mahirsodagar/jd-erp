from datetime import date

from django.contrib.auth import get_user_model
from rest_framework import serializers

from apps.common.file_validation import SecureFileField
from apps.common.media_urls import signed_media_url

from .models import Department, Designation, Employee, EmployeeDocument, Holiday
from .services import PHOTO_MAX_BYTES, validate_photo

# PDF / JPG / JPEG / PNG only — jpg and jpeg both sniff as image/jpeg.
DOCUMENT_ALLOWED_MIMES = frozenset({
    "image/jpeg", "image/png", "application/pdf",
})

User = get_user_model()


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ["id", "name", "is_active", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class DesignationSerializer(serializers.ModelSerializer):
    role_name = serializers.CharField(source="role.name", read_only=True, default="")

    class Meta:
        model = Designation
        fields = [
            "id", "name", "is_active",
            "role", "role_name",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "role_name", "created_at", "updated_at"]


class EmployeeDocumentSerializer(serializers.ModelSerializer):
    # Magic-byte validated: only real PDF/JPEG/PNG bytes pass, regardless
    # of the filename or client Content-Type.
    file = SecureFileField(
        allowed_mimes=DOCUMENT_ALLOWED_MIMES, max_size_mb=5, write_only=True,
    )
    file_url = serializers.SerializerMethodField()
    uploaded_by_name = serializers.CharField(
        source="uploaded_by.username", read_only=True, default="",
    )

    class Meta:
        model = EmployeeDocument
        fields = [
            "id", "employee", "name",
            "file", "file_url",
            "uploaded_by", "uploaded_by_name", "created_at",
        ]
        read_only_fields = [
            "id", "employee", "file_url",
            "uploaded_by", "uploaded_by_name", "created_at",
        ]

    def get_file_url(self, obj):
        if not obj.file:
            return None
        request = self.context.get("request")
        return signed_media_url(request, obj.file, download_name=obj.name)

    def validate_name(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("Document name is required.")
        return value


class EmployeeListSerializer(serializers.ModelSerializer):
    """Compact list payload — no addresses, no manager chain."""

    full_name = serializers.CharField(read_only=True)
    designation = serializers.CharField(source="designation.name", read_only=True)
    department = serializers.CharField(source="department.name", read_only=True)
    campus = serializers.CharField(source="campus.name", read_only=True)
    campus_id = serializers.IntegerField(read_only=True)
    photo_url = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = [
            "id", "emp_code", "full_name",
            "designation", "department", "campus", "campus_id",
            "is_teaching",
            "email_primary", "mobile_primary",
            "photo_url", "status", "date_of_joining",
        ]
        read_only_fields = fields

    def get_photo_url(self, obj):
        return signed_media_url(self.context.get("request"), obj.photo)


class EmployeeDetailSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    designation_name = serializers.CharField(source="designation.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    campus_name = serializers.CharField(source="campus.name", read_only=True)
    institute_name = serializers.CharField(source="institute.name", read_only=True)

    employment_category_label = serializers.CharField(
        source="get_employment_category_display", read_only=True, default="",
    )
    photo_url = serializers.SerializerMethodField()
    qr_url = serializers.SerializerMethodField()
    portal_username = serializers.SerializerMethodField()
    status_changed_by_name = serializers.SerializerMethodField()
    documents = EmployeeDocumentSerializer(many=True, read_only=True)

    class Meta:
        model = Employee
        fields = [
            "id", "emp_code",
            "first_name", "middle_name", "family_name", "full_name",
            "dob", "nationality", "blood_group", "gender", "qualification",
            "aadhaar_number",
            "employment_type",
            "employment_category", "employment_category_label",
            "date_of_appointment", "date_of_joining",
            "designation", "designation_name", "is_teaching",
            "department", "department_name",
            "campus", "campus_name",
            "institute", "institute_name",
            "reporting_manager_1", "reporting_manager_2",
            "reporting_manager_3", "reporting_manager_4",
            "current_address", "current_city", "current_state",
            "permanent_address", "permanent_city", "permanent_state",
            "mobile_primary", "mobile_alternate",
            "email_primary", "email_alternate",
            "photo_url", "qr_url",
            "status", "status_reason", "status_changed_at",
            "status_changed_by_name", "is_deleted",
            "user_account", "portal_username",
            "documents",
            "created_by", "created_on", "updated_by", "updated_on",
        ]
        read_only_fields = fields

    # Personal, family and address fields — withheld from staff who lack
    # `employees.employee.view_sensitive`. Mirrors
    # `StudentDetailSerializer.SENSITIVE_FIELDS`; identity and posting
    # (name, code, designation, department, campus) stay visible so the
    # record is still usable as a directory entry.
    SENSITIVE_FIELDS = (
        "dob", "nationality", "blood_group", "gender", "qualification",
        "aadhaar_number",
        "current_address", "current_city", "current_state",
        "permanent_address", "permanent_city", "permanent_state",
        "mobile_primary", "mobile_alternate",
        "email_primary", "email_alternate",
    )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self._can_view_sensitive(instance):
            for f in self.SENSITIVE_FIELDS:
                data.pop(f, None)
        return data

    def _can_view_sensitive(self, obj) -> bool:
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        # An employee always sees their own record in full — the
        # self-edit form depends on it.
        if obj.user_account_id and obj.user_account_id == user.id:
            return True
        return user.roles.filter(
            permissions__key="employees.employee.view_sensitive",
        ).exists()

    def get_photo_url(self, obj):
        request = self.context.get("request")
        return signed_media_url(request, obj.photo)

    def get_qr_url(self, obj):
        request = self.context.get("request")
        return signed_media_url(request, obj.qr_code)

    def get_status_changed_by_name(self, obj):
        u = obj.status_changed_by
        return (u.full_name or u.username) if u else ""

    def get_portal_username(self, obj):
        if not self._can_view_credentials(obj):
            return ""
        return getattr(obj.user_account, "username", "") if obj.user_account_id else ""

    def _can_view_credentials(self, obj) -> bool:
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        # Hide from the employee themselves; show to HR / admins who
        # can edit employees.
        if obj.user_account_id and obj.user_account_id == user.id:
            return False
        return user.roles.filter(
            permissions__key="employees.employee.provision_portal",
        ).exists()


class _EmployeeWriteBase(serializers.ModelSerializer):
    """Shared validators for create/update."""

    photo = serializers.ImageField(required=False, allow_null=True,
                                   max_length=PHOTO_MAX_BYTES)

    def validate_photo(self, file):
        if file is None:
            return file
        try:
            validate_photo(file)
        except ValueError as e:
            raise serializers.ValidationError(str(e))
        return file

    def validate(self, attrs):
        dob = attrs.get("dob") or getattr(self.instance, "dob", None)
        doj = attrs.get("date_of_joining") or getattr(self.instance, "date_of_joining", None)
        doa = attrs.get("date_of_appointment") or getattr(self.instance, "date_of_appointment", None)

        if dob and dob >= date.today():
            raise serializers.ValidationError({"dob": "DOB must be in the past."})
        if dob and doj:
            age = (doj - dob).days // 365
            if age < 18:
                raise serializers.ValidationError(
                    {"dob": "Employee must be at least 18 years old at joining."}
                )
        if doa and doj and doj < doa:
            raise serializers.ValidationError(
                {"date_of_joining": "Cannot be earlier than date_of_appointment."}
            )

        # State/city consistency
        for prefix in ("current", "permanent"):
            city = attrs.get(f"{prefix}_city") or getattr(self.instance, f"{prefix}_city", None)
            state = attrs.get(f"{prefix}_state") or getattr(self.instance, f"{prefix}_state", None)
            if city and state and city.state_id != state.id:
                raise serializers.ValidationError(
                    {f"{prefix}_city": f"City does not belong to {state.name}."}
                )

        # Manager != self
        if self.instance:
            for f in ("reporting_manager_1", "reporting_manager_2",
                      "reporting_manager_3", "reporting_manager_4"):
                mgr = attrs.get(f)
                if mgr and mgr.id == self.instance.id:
                    raise serializers.ValidationError(
                        {f: "Reporting manager cannot be the employee themselves."}
                    )
        return attrs


def default_is_teaching(designation) -> bool:
    """Faculty-designated staff teach unless HR says otherwise."""
    from django.conf import settings
    names = {
        n.strip().lower()
        for n in getattr(settings, "TIMETABLE_FACULTY_DESIGNATIONS", ["Faculty"])
        if n and n.strip()
    }
    return bool(designation) and designation.name.strip().lower() in names


class EmployeeCreateSerializer(_EmployeeWriteBase):
    def validate(self, attrs):
        attrs = super().validate(attrs)
        # Not sent by the caller: derive from the designation so a new
        # Faculty hire lands in the pickers without HR ticking anything.
        if "is_teaching" not in self.initial_data:
            attrs["is_teaching"] = default_is_teaching(attrs.get("designation"))
        return attrs

    class Meta:
        model = Employee
        fields = [
            "emp_code",
            "first_name", "middle_name", "family_name",
            "dob", "nationality", "blood_group", "gender", "qualification",
            "aadhaar_number",
            "employment_type", "employment_category",
            "date_of_appointment", "date_of_joining",
            "designation", "department", "campus", "institute",
            "is_teaching",
            "reporting_manager_1", "reporting_manager_2",
            "reporting_manager_3", "reporting_manager_4",
            "current_address", "current_city", "current_state",
            "permanent_address", "permanent_city", "permanent_state",
            "mobile_primary", "mobile_alternate",
            "email_primary", "email_alternate",
            "photo",
        ]
        extra_kwargs = {
            "emp_code": {"required": False, "allow_blank": True},
            "employment_category": {"required": True, "allow_blank": False},
            # Optional — matches PHP behaviour. The first employee
            # (director) has nobody to report to, and PHP never enforced
            # this either, so leaving it blank is allowed.
            "reporting_manager_1": {"required": False, "allow_null": True},
        }


class EmployeeUpdateSerializer(_EmployeeWriteBase):
    """HR/admin update — `emp_code` is read-only after create."""

    def validate_email_primary(self, value):
        # The portal account mirrors this address (services.sync_portal_account)
        # and User.email is unique, so refuse an address another login holds.
        from django.contrib.auth import get_user_model
        own = getattr(self.instance, "user_account_id", None)
        clash = get_user_model().objects.filter(email__iexact=value)
        if own:
            clash = clash.exclude(pk=own)
        if clash.exists():
            raise serializers.ValidationError(
                "Another portal user already has this email.")
        return value

    class Meta:
        model = Employee
        fields = [
            "first_name", "middle_name", "family_name",
            "dob", "nationality", "blood_group", "gender", "qualification",
            "aadhaar_number",
            "employment_type", "employment_category",
            "date_of_appointment", "date_of_joining",
            "designation", "department", "campus", "institute",
            "is_teaching",
            "reporting_manager_1", "reporting_manager_2",
            "reporting_manager_3", "reporting_manager_4",
            "current_address", "current_city", "current_state",
            "permanent_address", "permanent_city", "permanent_state",
            "mobile_primary", "mobile_alternate",
            "email_primary", "email_alternate",
            "photo",
        ]


class EmployeeSelfUpdateSerializer(_EmployeeWriteBase):
    """Self-edit — strict allow-list per scope §3.4."""

    class Meta:
        model = Employee
        fields = [
            "mobile_alternate", "email_alternate",
            "permanent_address", "photo",
        ]


class StatusToggleSerializer(serializers.Serializer):
    reason = serializers.CharField(min_length=5, max_length=400, required=False, allow_blank=True)


class PortalAccountSerializer(serializers.Serializer):
    username = serializers.CharField(min_length=3, max_length=64)
    role_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False,
    )
    send_credentials = serializers.BooleanField(required=False, default=False)


class HolidaySerializer(serializers.ModelSerializer):
    campus_name = serializers.CharField(source="campus.name", read_only=True)

    class Meta:
        model = Holiday
        fields = ["id", "campus", "campus_name", "date", "name"]
        read_only_fields = ["id", "campus_name"]
        validators = []  # uniqueness reported below with a readable message

    def validate(self, attrs):
        campus = attrs.get("campus", getattr(self.instance, "campus", None))
        day = attrs.get("date", getattr(self.instance, "date", None))
        clash = Holiday.objects.filter(campus=campus, date=day)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                {"date": "This campus already has a holiday on that date."})
        return attrs
