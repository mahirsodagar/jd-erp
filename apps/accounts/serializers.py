from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db.models import Q
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from apps.roles.models import Permission

User = get_user_model()


def _linked_employee_inactive(user) -> bool:
    """True when `user` is the portal account of an employee whose HR
    status is Inactive. Imported lazily: employees depends on accounts."""
    from apps.employees.models import Employee

    return Employee.objects.filter(
        user_account=user, status=Employee.Status.INACTIVE,
    ).exists()


class TenantTokenObtainSerializer(serializers.Serializer):
    """Login serializer — accepts username or email in `identifier`.

    The `authenticate(request, ...)` call routes through django-axes so
    failed attempts increment the lockout counter.
    """

    identifier = serializers.CharField(write_only=True)
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        request = self.context.get("request")
        user = authenticate(
            request=request,
            username=attrs["identifier"],
            password=attrs["password"],
        )
        if user is None:
            raise serializers.ValidationError({"detail": "Invalid credentials."})
        if not user.is_active:
            raise serializers.ValidationError({"detail": "Account disabled."})
        # Belt and braces: an employee deactivated in HR is blocked even
        # if their portal account was somehow left enabled.
        if _linked_employee_inactive(user):
            raise serializers.ValidationError({"detail": "Account disabled."})

        refresh = RefreshToken.for_user(user)
        attrs["user"] = user
        attrs["tokens"] = {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
        }
        return attrs


class UserSerializer(serializers.ModelSerializer):
    roles = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()
    modules = serializers.SerializerMethodField()
    campuses = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    is_student = serializers.SerializerMethodField()
    is_parent = serializers.SerializerMethodField()
    is_employee = serializers.SerializerMethodField()
    employee_id = serializers.SerializerMethodField()
    is_relieving_approver = serializers.SerializerMethodField()
    is_reporting_manager = serializers.SerializerMethodField()
    visible_password = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "full_name",
            "is_active", "is_staff", "is_superuser",
            "is_student", "is_parent", "is_employee", "employee_id",
            "is_relieving_approver", "is_reporting_manager",
            "campuses", "campus_access",
            "date_joined", "last_login",
            "roles", "permissions", "modules",
            "visible_password",
        ]
        read_only_fields = [
            "id", "is_superuser", "date_joined", "last_login",
            "roles", "permissions", "modules",
            "campuses", "campus_access",
            "is_student", "is_parent", "is_employee",
            "employee_id", "is_relieving_approver", "is_reporting_manager",
            "visible_password",
        ]

    def get_visible_password(self, obj):
        """The plain-text copy, only for callers who could set it anyway
        (`accounts.user.reset_password`, or a superuser). Everyone else,
        including the user reading their own profile, gets "". Needs the
        request in the serializer context; without one it stays hidden."""
        from .permissions import has_perm

        request = self.context.get("request")
        viewer = getattr(request, "user", None)
        if viewer is None or not viewer.is_authenticated:
            return ""
        if not (viewer.is_superuser
                or has_perm(viewer, "accounts.user.reset_password")):
            return ""
        return obj.visible_password or ""

    def get_is_reporting_manager(self, obj):
        """True when at least one employee reports to this user (L1), or
        this user is the snapshotted manager on a daily-report access
        request. Gates the Daily Report Access menu entry — deciding a
        request as the manager needs no permission key."""
        emp = getattr(obj, "employee", None)
        from apps.audit_reports.models import DailyReportAccess
        from apps.leaves.permissions import manager_email_q
        if emp is not None and emp.direct_reports_l1.filter(is_deleted=False).exists():
            return True
        return DailyReportAccess.objects.filter(manager_email_q(obj)).exists()

    def get_is_relieving_approver(self, obj):
        """True when this employee sits on a Relieving Managers chain
        (any institute, any level) or is the snapshotted approver on an
        application. Gates the Relieving Dashboard menu entry — no
        permission key, because deciding a level needs none."""
        emp = getattr(obj, "employee", None)
        if emp is None:
            return False
        from apps.relieving.models import RelievingApproval, RelievingManager
        return (
            RelievingManager.objects.filter(approver=emp).exists()
            or RelievingApproval.objects.filter(approver=emp).exists()
        )

    def get_roles(self, obj):
        return list(obj.roles.values_list("name", flat=True))

    def get_permissions(self, obj):
        # Superusers bypass per-permission gating (mirrors Django's
        # User.has_perm behavior). Send them the full catalogue so the
        # frontend can treat any check as satisfied.
        qs = Permission.objects.all() if obj.is_superuser else (
            Permission.objects.filter(roles__users=obj).distinct()
        )
        keys = list(qs.values_list("key", flat=True))
        # `master.campus.view_own_only` switches the campus-wide keys off
        # on the backend (see accounts.permissions.role_has); hide them
        # here too so the frontend's `useCan` checks agree.
        from .permissions import is_campus_wide_key, own_campus_only
        if own_campus_only(obj):
            keys = [k for k in keys if not is_campus_wide_key(k)]
        return keys

    def get_modules(self, obj):
        qs = Permission.objects.all() if obj.is_superuser else (
            Permission.objects.filter(roles__users=obj).distinct()
        )
        return sorted(set(qs.values_list("module", flat=True)))

    def get_is_student(self, obj):
        # Reverse OneToOne from admissions.Student.user_account
        return getattr(obj, "student", None) is not None

    def get_is_parent(self, obj):
        # Reverse FK from admissions.Student.parent_user_account
        from apps.admissions.models import Student
        return Student.objects.filter(parent_user_account=obj).exists()

    def get_is_employee(self, obj):
        # Reverse OneToOne from employees.Employee.user_account
        return getattr(obj, "employee", None) is not None

    def get_employee_id(self, obj):
        emp = getattr(obj, "employee", None)
        return emp.id if emp is not None else None


class UserCreateSerializer(serializers.ModelSerializer):
    temporary_password = serializers.CharField(write_only=True, min_length=8)
    role_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True,
    )
    campus_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True,
    )

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "full_name", "is_active", "is_staff",
            "temporary_password", "role_ids", "campus_ids",
            "campus_access",
        ]
        read_only_fields = ["id"]

    def create(self, validated_data):
        password = validated_data.pop("temporary_password")
        role_ids = validated_data.pop("role_ids", [])
        campus_ids = validated_data.pop("campus_ids", [])
        validate_password(password)
        user = User.objects.create_user(password=password, **validated_data)
        if role_ids:
            user.roles.set(role_ids)
        if campus_ids:
            user.campuses.set(campus_ids)
        return user


class MeUpdateSerializer(serializers.ModelSerializer):
    """Self-service profile edit — limited to the fields a user is
    allowed to change about themselves. Username, roles, campuses, and
    privilege flags stay admin-only."""

    class Meta:
        model = User
        fields = ["full_name", "email"]

    def validate_email(self, value):
        qs = User.objects.filter(email__iexact=value)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                "Another account already uses this email.",
            )
        # Leave / comp-off / daily-report approvals match the approver on
        # email (apps.leaves.permissions.manager_emails), so taking a
        # colleague's HR address as your login email would make you their
        # approver. Only HR edits employee emails.
        from apps.employees.models import Employee

        own_emp_id = getattr(getattr(self.instance, "employee", None), "pk", None)
        taken = Employee.objects.filter(
            Q(email_primary__iexact=value) | Q(email_alternate__iexact=value),
        ).exclude(pk=own_emp_id)
        if taken.exists():
            raise serializers.ValidationError(
                "This email belongs to an employee record and cannot be "
                "used as your login email.",
            )
        return value


class UserUpdateSerializer(serializers.ModelSerializer):
    role_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True,
    )
    campus_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True,
    )

    class Meta:
        model = User
        fields = ["full_name", "email", "is_active", "is_staff",
                  "role_ids", "campus_ids", "campus_access"]

    def update(self, instance, validated_data):
        role_ids = validated_data.pop("role_ids", None)
        campus_ids = validated_data.pop("campus_ids", None)
        for k, v in validated_data.items():
            setattr(instance, k, v)
        instance.save()
        if role_ids is not None:
            instance.roles.set(role_ids)
        if campus_ids is not None:
            instance.campuses.set(campus_ids)
        return instance


class AdminResetPasswordSerializer(serializers.Serializer):
    """Admin sets a new password for a user. The password is treated as
    'temporary' only by convention — there is no forced change-on-first-
    login flow per spec."""

    new_password = serializers.CharField(min_length=8)

    def validate_new_password(self, value):
        validate_password(value)
        return value


class ChangePasswordSerializer(serializers.Serializer):
    """User changes their own password — must supply the current one."""

    current_password = serializers.CharField()
    new_password = serializers.CharField(min_length=8)

    def validate(self, attrs):
        user = self.context["request"].user
        if not user.check_password(attrs["current_password"]):
            raise serializers.ValidationError({"current_password": "Incorrect."})
        validate_password(attrs["new_password"], user=user)
        return attrs


class ForgotPasswordSerializer(serializers.Serializer):
    """Anonymous: user supplies their email to start a reset."""

    email = serializers.EmailField()


class ResetPasswordSerializer(serializers.Serializer):
    """Anonymous: complete a reset with the (uid, token) emailed earlier.

    Validates the signed token via Django's `default_token_generator`,
    then sets the new password.
    """

    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(min_length=8)

    def validate(self, attrs):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_str
        from django.utils.http import urlsafe_base64_decode

        try:
            user_id = force_str(urlsafe_base64_decode(attrs["uid"]))
            user = User.objects.get(pk=int(user_id))
        except (ValueError, TypeError, OverflowError, User.DoesNotExist) as e:
            raise serializers.ValidationError(
                {"uid": "Invalid reset link."},
            ) from e

        if not default_token_generator.check_token(user, attrs["token"]):
            raise serializers.ValidationError(
                {"token": "Reset link is invalid or has expired."},
            )

        validate_password(attrs["new_password"], user=user)
        attrs["user"] = user
        return attrs
