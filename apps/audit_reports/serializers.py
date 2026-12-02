from django.utils.dateparse import parse_date, parse_datetime, parse_time
from rest_framework import serializers

from apps.roles.models import Role

from .models import (
    AdminDailyReport, AuditAnswer, AuditForm, AuditFormField, AuditSubmission,
    BatchMentorReport, ComplianceFlag, CourseEndReport, DailyReportAccess,
    FacultyDailyReport, FacultyFeedback, StudentFeedback, ZeroHourReport,
)


# --- Month-wise freeze: access requests ------------------------------

class DailyReportAccessSerializer(serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    emp_code = serializers.CharField(source="employee.emp_code", read_only=True, default="")
    month_label = serializers.CharField(read_only=True)
    manager_decided_by_name = serializers.SerializerMethodField()
    granted_by_name = serializers.SerializerMethodField()
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = DailyReportAccess
        fields = [
            "id", "report_type", "user", "user_name", "employee", "emp_code",
            "year", "month", "month_label", "reason", "status",
            "manager_email", "manager_decided_by", "manager_decided_by_name",
            "manager_decided_at", "manager_remarks",
            "granted_by", "granted_by_name", "granted_at", "access_until",
            "grant_remarks", "revoked_at", "is_active",
            "created_at", "updated_at",
        ]
        read_only_fields = [f for f in fields
                            if f not in ("report_type", "year", "month", "reason")]

    @staticmethod
    def _name(u):
        if u is None:
            return ""
        return u.full_name or u.username

    def get_user_name(self, obj):
        emp = obj.employee
        return emp.full_name if emp is not None else self._name(obj.user)

    def get_manager_decided_by_name(self, obj):
        return self._name(obj.manager_decided_by)

    def get_granted_by_name(self, obj):
        return self._name(obj.granted_by)

    def get_is_active(self, obj):
        """GRANTED and not yet past `access_until`."""
        from django.utils import timezone
        return (obj.status == DailyReportAccess.Status.GRANTED
                and obj.access_until is not None
                and obj.access_until >= timezone.localdate())

    def validate_month(self, v):
        if not 1 <= v <= 12:
            raise serializers.ValidationError("month must be 1..12.")
        return v

    def validate_reason(self, v):
        v = (v or "").strip()
        if len(v) < 5:
            raise serializers.ValidationError("Give a reason (at least 5 characters).")
        return v


class DailyReportAccessDecisionSerializer(serializers.Serializer):
    approve = serializers.BooleanField()
    remarks = serializers.CharField(required=False, allow_blank=True, default="")


class DailyReportAccessGrantSerializer(serializers.Serializer):
    access_until = serializers.DateField()
    remarks = serializers.CharField(required=False, allow_blank=True, default="")


class FacultyDailyReportSerializer(serializers.ModelSerializer):
    faculty_name = serializers.CharField(source="faculty.full_name", read_only=True)
    faculty_code = serializers.CharField(source="faculty.emp_code", read_only=True)

    class Meta:
        model = FacultyDailyReport
        fields = [
            "id", "faculty", "faculty_name", "faculty_code", "date",
            "academic_description", "academic_hours",
            "non_academic_description", "non_academic_hours",
            "others_description", "others_hours",
            "submitted_by", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "faculty_name", "faculty_code",
            "submitted_by", "created_at", "updated_at",
        ]
        # The list/create view upserts on (faculty, date) via
        # update_or_create, so drop DRF's auto UniqueTogetherValidator —
        # otherwise re-posting an existing day (an edit) 400s with
        # "faculty, date must make a unique set" before the upsert runs.
        validators = []


class AdminDailyReportSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = AdminDailyReport
        fields = ["id", "rep_date", "user", "user_name",
                  "slot1", "slot2", "created_at", "updated_at"]
        read_only_fields = ["id", "user_name", "created_at", "updated_at"]
        # The list/create view upserts on (user, rep_date) via
        # update_or_create, so drop DRF's auto UniqueTogetherValidator —
        # otherwise re-posting an existing day (an edit) 400s with
        # "rep_date, user must make a unique set" before the upsert runs.
        validators = []


class CourseEndReportSerializer(serializers.ModelSerializer):
    instructor_name = serializers.CharField(source="instructor.full_name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    batch_name = serializers.CharField(source="batch.name", read_only=True)
    # A report's program is its batch's program — not stored separately.
    program = serializers.IntegerField(source="batch.program_id", read_only=True)
    program_name = serializers.CharField(source="batch.program.name", read_only=True)
    report_type_label = serializers.CharField(
        source="get_report_type_display", read_only=True)

    class Meta:
        model = CourseEndReport
        fields = [
            "id",
            "instructor", "instructor_name",
            "program", "program_name",
            "subject", "subject_code",
            "batch", "batch_name",
            "completed_on", "report_type", "report_type_label",
            "summary", "learning_outcomes", "challenges", "suggestions",
            "avg_attendance_pct", "avg_marks_pct",
            "hod_status", "hod_remarks", "hod_reviewed_at", "hod_reviewed_by",
            "submitted_by", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "instructor_name", "subject_code", "batch_name",
            "program_name", "report_type_label",
            "hod_status", "hod_remarks", "hod_reviewed_at", "hod_reviewed_by",
            "submitted_by", "created_at", "updated_at",
        ]

    def validate(self, attrs):
        batch = attrs.get("batch") or getattr(self.instance, "batch", None)
        subject = attrs.get("subject") or getattr(self.instance, "subject", None)
        if (batch and subject and subject.program_id
                and subject.program_id != batch.program_id):
            raise serializers.ValidationError(
                {"subject": "Subject does not belong to the batch's program."})
        return attrs


class CourseEndReviewSerializer(serializers.Serializer):
    hod_status = serializers.ChoiceField(
        choices=[("APPROVED", "Approved"), ("RETURNED", "Returned")],
    )
    hod_remarks = serializers.CharField(required=False, allow_blank=True)


class ReportReviewSerializer(serializers.Serializer):
    """Body of the "Mark as reviewed" call on 0-Hour / Batch-mentor."""
    review_remarks = serializers.CharField(
        required=False, allow_blank=True, max_length=2000, default="")


class BatchMentorReportSerializer(serializers.ModelSerializer):
    batch_name = serializers.CharField(source="batch.name", read_only=True)
    mentor_name = serializers.CharField(source="mentor.full_name", read_only=True)
    reviewed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = BatchMentorReport
        fields = [
            "id",
            "batch", "batch_name",
            "mentor", "mentor_name",
            "year", "month",
            "avg_attendance_pct", "avg_marks_pct",
            "behavioural_notes", "academic_concerns", "dropout_risks",
            "initiatives", "additional_remarks",
            "reviewed_at", "reviewed_by", "reviewed_by_name", "review_remarks",
            "submitted_by", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "batch_name", "mentor_name",
            "reviewed_at", "reviewed_by", "reviewed_by_name", "review_remarks",
            "submitted_by", "created_at", "updated_at",
        ]

    def get_reviewed_by_name(self, obj) -> str:
        return _user_label(obj.reviewed_by)


def _user_label(user) -> str:
    if user is None:
        return ""
    return user.full_name or user.username


class ZeroHourReportSerializer(serializers.ModelSerializer):
    batch_name = serializers.CharField(source="batch.name", read_only=True)
    program_name = serializers.CharField(source="batch.program.name", read_only=True)
    mentor_name = serializers.CharField(source="mentor.full_name", read_only=True)
    submitted_by_name = serializers.CharField(
        source="submitted_by.full_name", read_only=True, default="",
    )
    reviewed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ZeroHourReport
        fields = [
            "id",
            "report_date",
            "batch", "batch_name", "program_name",
            "mentor", "mentor_name",
            "batch_strength", "zero_hour_attendance",
            "avg_attendance_first_half", "avg_attendance_month_end",
            "agenda", "outcome",
            "activities", "remarks",
            "hod_discussion", "action_taken",
            "reviewed_at", "reviewed_by", "reviewed_by_name", "review_remarks",
            "submitted_by", "submitted_by_name",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "batch_name", "program_name", "mentor_name",
            "reviewed_at", "reviewed_by", "reviewed_by_name", "review_remarks",
            "submitted_by", "submitted_by_name", "created_at", "updated_at",
        ]

    def get_reviewed_by_name(self, obj) -> str:
        return _user_label(obj.reviewed_by)

    def validate(self, attrs):
        # Attendance can't exceed strength. On PATCH, fall back to the
        # stored value for whichever field isn't being changed.
        strength = attrs.get(
            "batch_strength", getattr(self.instance, "batch_strength", None))
        present = attrs.get(
            "zero_hour_attendance",
            getattr(self.instance, "zero_hour_attendance", None))
        if strength is not None and present is not None and present > strength:
            raise serializers.ValidationError(
                {"zero_hour_attendance":
                 "0-Hour attendance can't exceed batch strength."})
        return attrs


class StudentFeedbackSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.student_name", read_only=True)
    instructor_name = serializers.CharField(source="instructor.full_name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    batch_name = serializers.CharField(source="batch.name", read_only=True)

    class Meta:
        model = StudentFeedback
        fields = [
            "id",
            "student", "student_name",
            "subject", "subject_code",
            "instructor", "instructor_name",
            "batch", "batch_name",
            "type",
            "rating_overall", "rating_clarity", "rating_engagement",
            "rating_responsiveness",
            "what_worked", "suggestions",
            "created_at",
        ]
        read_only_fields = [
            "id", "student_name", "instructor_name", "subject_code",
            "batch_name", "created_at",
        ]


class FacultyFeedbackSerializer(serializers.ModelSerializer):
    faculty_name = serializers.CharField(source="faculty.full_name", read_only=True)
    given_by_name = serializers.CharField(
        source="given_by.full_name", read_only=True, default="")

    class Meta:
        model = FacultyFeedback
        fields = [
            "id",
            "faculty", "faculty_name",
            "given_by", "given_by_name",
            "year", "quarter",
            "achievements", "challenges", "plans",
            "green_flags", "red_flags",
            "auditor_remarks", "auditor_reviewed_at", "auditor_reviewed_by",
            "submitted_by", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "faculty_name", "given_by", "given_by_name",
            "auditor_remarks", "auditor_reviewed_at", "auditor_reviewed_by",
            "submitted_by", "created_at", "updated_at",
        ]
        # The view checks the (faculty, year, quarter, author) rule itself
        # so the message can name the quarter; keep DRF's generic unique
        # validator out of the way.
        validators = []


class FacultyFeedbackReviewSerializer(serializers.Serializer):
    auditor_remarks = serializers.CharField(allow_blank=True, max_length=2000)


class ComplianceFlagSerializer(serializers.ModelSerializer):
    raised_by_name = serializers.CharField(
        source="raised_by.username", read_only=True, default="",
    )
    resolved_by_name = serializers.CharField(
        source="resolved_by.username", read_only=True, default="",
    )

    class Meta:
        model = ComplianceFlag
        fields = [
            "id", "kind",
            "target_faculty", "target_batch", "target_student",
            "target_description",
            "category", "severity", "stars", "description",
            "resolved_at", "resolved_by", "resolved_by_name",
            "resolution_remarks",
            "raised_by", "raised_by_name", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id",
            "resolved_at", "resolved_by", "resolved_by_name",
            "raised_by", "raised_by_name",
            "created_at", "updated_at",
        ]

    def validate(self, attrs):
        kind = attrs.get("kind", ComplianceFlag.Kind.FLAG)
        category = attrs.get("category")
        stars = attrs.get("stars")
        if kind == ComplianceFlag.Kind.STAR:
            if category not in ComplianceFlag.STAR_CATEGORIES:
                raise serializers.ValidationError(
                    {"category": "Not a valid star category."},
                )
            if stars is None or not (1 <= stars <= 5):
                raise serializers.ValidationError(
                    {"stars": "A star rating from 1 to 5 is required."},
                )
            # Severity is a flag concept — never persist it on a star.
            attrs["severity"] = ComplianceFlag.Severity.MEDIUM
        else:
            if category not in ComplianceFlag.FLAG_CATEGORIES:
                raise serializers.ValidationError(
                    {"category": "Not a valid flag category."},
                )
            # Stars never apply to a flag.
            attrs["stars"] = None
        return attrs


class ResolveFlagSerializer(serializers.Serializer):
    resolution_remarks = serializers.CharField(min_length=3, max_length=2000)


# === Dynamic audit form builder =====================================

class AuditFormFieldSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditFormField
        fields = [
            "id", "label", "field_type", "options", "required",
            "help_text", "config", "sort_order",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        ftype = attrs.get("field_type")
        options = attrs.get("options") or []
        choice_types = (
            AuditFormField.SINGLE_CHOICE_TYPES
            | AuditFormField.MULTI_CHOICE_TYPES
        )
        if ftype in choice_types and not options:
            raise serializers.ValidationError(
                {"options": f"{ftype} fields need at least one option."}
            )
        return attrs


class AuditFormRoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = ["id", "name"]
        read_only_fields = fields


class AuditFormSerializer(serializers.ModelSerializer):
    fields = AuditFormFieldSerializer(many=True)
    field_count = serializers.IntegerField(
        source="fields.count", read_only=True,
    )
    roles = AuditFormRoleSerializer(many=True, read_only=True)
    role_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Role.objects.all(),
        source="roles", write_only=True, required=False,
    )
    created_by_name = serializers.CharField(
        source="created_by.full_name", read_only=True, default="",
    )

    class Meta:
        model = AuditForm
        fields = [
            "id", "title", "description", "status",
            "roles", "role_ids",
            "fields", "field_count",
            "created_by", "created_by_name", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "field_count", "roles",
            "created_by", "created_by_name", "created_at", "updated_at",
        ]

    def validate(self, attrs):
        # A published form must target at least one role, otherwise no
        # regular user could ever see it. On PATCH, fall back to the
        # form's existing roles when role_ids isn't supplied.
        status = attrs.get("status", getattr(self.instance, "status", None))
        if "roles" in attrs:
            roles = attrs["roles"]
        elif self.instance is not None:
            roles = list(self.instance.roles.all())
        else:
            roles = []
        if status == AuditForm.Status.PUBLISHED and not roles:
            raise serializers.ValidationError(
                {"role_ids": "Select at least one role before publishing."}
            )
        return attrs

    def _write_fields(self, form, fields_data):
        form.fields.all().delete()
        AuditFormField.objects.bulk_create([
            AuditFormField(form=form, **fd) for fd in fields_data
        ])

    def create(self, validated_data):
        fields_data = validated_data.pop("fields", [])
        roles = validated_data.pop("roles", None)
        form = AuditForm.objects.create(**validated_data)
        if roles is not None:
            form.roles.set(roles)
        self._write_fields(form, fields_data)
        return form

    def update(self, instance, validated_data):
        fields_data = validated_data.pop("fields", None)
        roles = validated_data.pop("roles", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if roles is not None:
            instance.roles.set(roles)
        if fields_data is not None:
            self._write_fields(instance, fields_data)
        return instance


class AuditAnswerSerializer(serializers.ModelSerializer):
    field_label = serializers.CharField(source="field.label", read_only=True)
    field_type = serializers.CharField(source="field.field_type", read_only=True)

    class Meta:
        model = AuditAnswer
        fields = ["id", "field", "field_label", "field_type", "value"]
        read_only_fields = fields


class AuditSubmissionSerializer(serializers.ModelSerializer):
    form_title = serializers.CharField(source="form.title", read_only=True)
    submitted_by_name = serializers.CharField(
        source="submitted_by.full_name", read_only=True, default="",
    )
    answers = AuditAnswerSerializer(many=True, read_only=True)

    class Meta:
        model = AuditSubmission
        fields = [
            "id", "form", "form_title",
            "submitted_by", "submitted_by_name",
            "created_at", "answers",
        ]
        read_only_fields = fields


class SubmitAnswerSerializer(serializers.Serializer):
    field = serializers.IntegerField()
    value = serializers.JSONField(required=False, allow_null=True)


class SubmitAuditFormSerializer(serializers.Serializer):
    """Validates a fill against the form's field definitions. Pass the
    AuditForm in the serializer context as `form`."""

    answers = SubmitAnswerSerializer(many=True)

    def validate(self, attrs):
        form = self.context["form"]
        fields = {f.id: f for f in form.fields.all()}
        by_field = {}
        for ans in attrs["answers"]:
            fid = ans["field"]
            if fid not in fields:
                raise serializers.ValidationError(
                    f"Field {fid} does not belong to this form."
                )
            by_field[fid] = self._clean_value(fields[fid], ans.get("value"))

        # Required-field enforcement.
        for fid, field in fields.items():
            if field.required and self._is_empty(by_field.get(fid)):
                raise serializers.ValidationError(
                    {str(fid): f"'{field.label}' is required."}
                )
        attrs["cleaned"] = by_field
        return attrs

    @staticmethod
    def _is_empty(value):
        return value is None or value == "" or value == []

    def _clean_value(self, field, value):
        ftype = field.field_type
        if self._is_empty(value):
            return None
        if ftype in AuditFormField.SINGLE_CHOICE_TYPES:
            if value not in field.options:
                raise serializers.ValidationError(
                    {field.label: f"'{value}' is not a valid option."}
                )
            return value
        if ftype in AuditFormField.MULTI_CHOICE_TYPES:
            if not isinstance(value, list):
                raise serializers.ValidationError(
                    {field.label: "Expected a list of options."}
                )
            bad = [v for v in value if v not in field.options]
            if bad:
                raise serializers.ValidationError(
                    {field.label: f"Invalid option(s): {bad}."}
                )
            return value
        if ftype == "RATING":
            try:
                n = int(value)
            except (TypeError, ValueError):
                raise serializers.ValidationError(
                    {field.label: "Rating must be a number."}
                )
            max_rating = int(field.config.get("max_rating", 5))
            if not (1 <= n <= max_rating):
                raise serializers.ValidationError(
                    {field.label: f"Rating must be 1–{max_rating}."}
                )
            return n
        if ftype in ("DATE", "TIME", "DATETIME"):
            parser = {
                "DATE": parse_date, "TIME": parse_time,
                "DATETIME": parse_datetime,
            }[ftype]
            if not isinstance(value, str) or parser(value) is None:
                raise serializers.ValidationError(
                    {field.label: f"Invalid {ftype.lower()} value."}
                )
            return value
        # TEXT / TEXTAREA
        return str(value)
