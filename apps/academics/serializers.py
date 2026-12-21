from decimal import Decimal

from rest_framework import serializers

from apps.common.media_urls import SignedFilesMixin, signed_media_url

from apps.common.file_validation import (
    DOCUMENT_MIMES, IMAGE_MIMES, PHOTO_MIMES, SecureFileField,
)
from apps.master.models import (
    AcademicYear, Batch, Program, Semester, Subject,
)

from .models import (
    AlumniRecord, Assignment, AssignmentSubmission, Attendance, Certificate,
    Lesson, LessonReviewLog, MarksEntry, ScheduleSlot,
)


class ScheduleSlotSerializer(serializers.ModelSerializer):
    batch_name = serializers.CharField(source="batch.name", read_only=True)
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    instructor_name = serializers.CharField(source="instructor.full_name", read_only=True)
    instructor_code = serializers.CharField(source="instructor.emp_code", read_only=True)
    classroom_name = serializers.CharField(source="classroom.name", read_only=True, default="")
    time_slot_label = serializers.CharField(source="time_slot.label", read_only=True)
    start_time = serializers.TimeField(source="time_slot.start_time", read_only=True)
    end_time = serializers.TimeField(source="time_slot.end_time", read_only=True)
    campus_id = serializers.IntegerField(source="batch.campus_id", read_only=True)
    campus_name = serializers.CharField(source="batch.campus.name", read_only=True, default="")

    class Meta:
        model = ScheduleSlot
        fields = [
            "id",
            "batch", "batch_name",
            "subject", "subject_name", "subject_code",
            "instructor", "instructor_name", "instructor_code",
            "classroom", "classroom_name",
            "time_slot", "time_slot_label", "start_time", "end_time",
            "date", "status", "notes",
            "classroom_conflict_overridden",
            "campus_id", "campus_name",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "batch_name", "subject_name", "subject_code",
            "instructor_name", "instructor_code", "classroom_name",
            "time_slot_label", "start_time", "end_time", "campus_id", "campus_name",
            "classroom_conflict_overridden",
            "created_by", "created_at", "updated_at",
        ]
        # Disable auto-detected UniqueTogetherValidators — the service
        # layer enforces conflicts and returns a structured 409.
        validators = []


class BulkWeeklyPublishSerializer(serializers.Serializer):
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    weekday = serializers.IntegerField(min_value=0, max_value=6)
    batch = serializers.IntegerField()
    subject = serializers.IntegerField()
    instructor = serializers.IntegerField()
    classroom = serializers.IntegerField(required=False, allow_null=True)
    time_slot = serializers.IntegerField()
    force = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError(
                {"end_date": "Must be on or after start_date."}
            )
        return attrs


class _GridCellSerializer(serializers.Serializer):
    """One cell in the weekly grid editor — a (weekday × time_slot)
    position assigned to a subject/instructor/classroom."""

    weekday = serializers.IntegerField(min_value=0, max_value=6)
    time_slot = serializers.IntegerField()
    subject = serializers.IntegerField()
    instructor = serializers.IntegerField()
    classroom = serializers.IntegerField(required=False, allow_null=True)


class WeeklyGridPublishSerializer(serializers.Serializer):
    """Payload for `POST /schedule/bulk-weekly-grid/` — the PHP-style
    "publish whole grid" action. The cells list holds all populated
    (weekday × time_slot) positions for the batch; the server expands
    each over the date range matching its weekday and inserts the
    resulting ScheduleSlot rows in one transaction."""

    batch = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    force = serializers.BooleanField(required=False, default=False)
    cells = _GridCellSerializer(many=True)

    def validate(self, attrs):
        if attrs["end_date"] < attrs["start_date"]:
            raise serializers.ValidationError(
                {"end_date": "Must be on or after start_date."}
            )
        if not attrs["cells"]:
            raise serializers.ValidationError(
                {"cells": "Provide at least one filled cell."}
            )
        # Reject duplicates within the submitted grid — two cells with
        # the same (weekday, time_slot) collide before we even hit the
        # DB conflict check.
        seen: set[tuple[int, int]] = set()
        for i, c in enumerate(attrs["cells"]):
            key = (c["weekday"], c["time_slot"])
            if key in seen:
                raise serializers.ValidationError(
                    {"cells": (
                        f"Duplicate cell at index {i}: weekday "
                        f"{c['weekday']} × time_slot {c['time_slot']} "
                        "already specified."
                    )}
                )
            seen.add(key)
        return attrs


# --- G.2 — Attendance --------------------------------------------------

class AttendanceSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.student_name", read_only=True)
    application_form_id = serializers.CharField(
        source="student.application_form_id", read_only=True,
    )
    marked_by_name = serializers.CharField(
        source="marked_by.username", read_only=True, default="",
    )

    class Meta:
        model = Attendance
        fields = [
            "id", "schedule_slot", "student",
            "student_name", "application_form_id",
            "status", "note",
            "marked_by", "marked_by_name", "marked_at", "created_at",
        ]
        read_only_fields = [
            "id", "student_name", "application_form_id",
            "marked_by", "marked_by_name", "marked_at", "created_at",
        ]


class AttendanceMarkItemSerializer(serializers.Serializer):
    student = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Attendance.Status.choices)
    note = serializers.CharField(required=False, allow_blank=True, max_length=200)


class BulkMarkAttendanceSerializer(serializers.Serializer):
    marks = AttendanceMarkItemSerializer(many=True)
    # Slot-level "Remarks if any (syllabus completed)" — legacy
    # timetable_pub.remarks, stored on ScheduleSlot.notes.
    remarks = serializers.CharField(required=False, allow_blank=True,
                                    max_length=400)
    # `notify_absent` used to be an opt-in flag here; absence alerts now
    # go out automatically on every save (older clients may still send
    # the key — it is ignored).


class FreezeSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, max_length=200)


class RosterEntrySerializer(serializers.Serializer):
    """One row per student in the slot's batch — current attendance
    status if marked, else None."""
    student_id = serializers.IntegerField()
    application_form_id = serializers.CharField()
    name = serializers.CharField()
    status = serializers.CharField(allow_null=True)
    note = serializers.CharField(allow_blank=True)
    attendance_id = serializers.IntegerField(allow_null=True)


# === G.3 — Assignments + Marks ======================================

class AssignmentSerializer(SignedFilesMixin, serializers.ModelSerializer):
    signed_files = ("attachment", "image")

    subject_name = serializers.CharField(source="subject.name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    program_name = serializers.CharField(source="program.name", read_only=True,
                                         default="")
    campus_name = serializers.CharField(source="campus.name", read_only=True,
                                        default="")
    batch_name = serializers.CharField(source="batch.name", read_only=True,
                                       default="")
    semester_name = serializers.CharField(source="semester.name", read_only=True,
                                          default="")
    submission_count = serializers.SerializerMethodField()
    graded_count = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()
    # Students open these from the portal, so the bytes are checked here.
    attachment = SecureFileField(
        allowed_mimes=DOCUMENT_MIMES | PHOTO_MIMES, max_size_mb=25,
        required=False, allow_null=True,
    )
    image = SecureFileField(
        allowed_mimes=IMAGE_MIMES, max_size_mb=5,
        required=False, allow_null=True,
    )

    class Meta:
        model = Assignment
        fields = [
            "id", "subject", "subject_name", "subject_code",
            "program", "program_name", "campus", "campus_name",
            "batch", "batch_name",
            "semester", "semester_name",
            "title", "description", "max_marks",
            "due_date", "attachment", "image", "image_url", "is_published",
            "submission_count", "graded_count",
            "created_by", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "subject_name", "subject_code", "program_name", "campus_name",
            "batch_name", "semester_name", "image_url",
            "submission_count", "graded_count",
            "created_by", "created_at", "updated_at",
        ]

    def validate(self, attrs):
        # `program` is required; `batch` is optional. On a partial update
        # fall back to the instance's current values.
        program = attrs.get("program") or getattr(self.instance, "program", None)
        batch = attrs.get("batch")
        if batch is None and self.instance is not None and "batch" not in attrs:
            batch = self.instance.batch
        if program is None:
            raise serializers.ValidationError(
                {"program": "This field is required."}
            )
        # `campus` is required on create; rows from before the field keep
        # their null (every campus) until someone edits the targeting.
        campus = attrs.get("campus")
        if campus is None and self.instance is not None and "campus" not in attrs:
            campus = self.instance.campus
        if campus is None and self.instance is None:
            raise serializers.ValidationError(
                {"campus": "This field is required."}
            )
        # When a batch is chosen it must belong to the selected program
        # and campus — otherwise the targeting is contradictory.
        if batch is not None and batch.program_id != program.id:
            raise serializers.ValidationError(
                {"batch": "Batch does not belong to the selected program."}
            )
        if (batch is not None and campus is not None
                and batch.campus_id != campus.id):
            raise serializers.ValidationError(
                {"batch": "Batch does not belong to the selected campus."}
            )
        # Same for the subject; legacy subjects with no program pass.
        subject = attrs.get("subject") or getattr(self.instance, "subject", None)
        if (subject is not None and subject.program_id
                and subject.program_id != program.id):
            raise serializers.ValidationError(
                {"subject": "Subject does not belong to the selected program."}
            )
        # Semesters are per-program; legacy semesters with no program pass.
        semester = attrs.get("semester") or getattr(self.instance, "semester", None)
        if (semester is not None and semester.program_id
                and semester.program_id != program.id):
            raise serializers.ValidationError(
                {"semester": "Semester does not belong to the selected program."}
            )
        return attrs

    def get_image_url(self, obj):
        if not obj.image:
            return None
        request = self.context.get("request")
        return signed_media_url(request, obj.image)

    def get_submission_count(self, obj):
        return obj.submissions.count()

    def get_graded_count(self, obj):
        return obj.submissions.filter(
            status=AssignmentSubmission.Status.GRADED
        ).count()


class AssignmentSubmissionSerializer(SignedFilesMixin, serializers.ModelSerializer):
    signed_files = ("file",)

    student_name = serializers.CharField(source="student.student_name", read_only=True)
    application_form_id = serializers.CharField(
        source="student.application_form_id", read_only=True,
    )
    assignment_title = serializers.CharField(source="assignment.title", read_only=True)
    assignment_due = serializers.DateTimeField(source="assignment.due_date", read_only=True)
    max_marks = serializers.DecimalField(
        source="assignment.max_marks", max_digits=5, decimal_places=1,
        read_only=True,
    )
    graded_by_name = serializers.CharField(
        source="graded_by.username", read_only=True, default="",
    )

    class Meta:
        model = AssignmentSubmission
        fields = [
            "id", "assignment", "assignment_title", "assignment_due", "max_marks",
            "student", "student_name", "application_form_id",
            "file", "text_response",
            "submitted_at", "extended_due_date",
            "status", "grade", "feedback",
            "graded_by", "graded_by_name", "graded_at",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "assignment_title", "assignment_due", "max_marks",
            "student_name", "application_form_id",
            "status", "graded_by", "graded_by_name", "graded_at",
            "created_at", "updated_at",
        ]


class SubmissionGradeSerializer(serializers.Serializer):
    grade = serializers.DecimalField(max_digits=5, decimal_places=1)
    feedback = serializers.CharField(required=False, allow_blank=True, max_length=2000)


class MarksEntrySerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.student_name", read_only=True)
    application_form_id = serializers.CharField(
        source="student.application_form_id", read_only=True,
    )
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    semester_number = serializers.IntegerField(source="semester.number", read_only=True)
    semester_name = serializers.CharField(source="semester.name", read_only=True)
    batch_name = serializers.CharField(source="batch.name", read_only=True)
    total_marks = serializers.FloatField(read_only=True)
    total_max = serializers.FloatField(read_only=True)
    percentage = serializers.FloatField(read_only=True)
    published_by_name = serializers.CharField(
        source="published_by.username", read_only=True, default="",
    )

    class Meta:
        model = MarksEntry
        fields = [
            "id",
            "student", "student_name", "application_form_id",
            "subject", "subject_name", "subject_code",
            "batch", "batch_name",
            "semester", "semester_number", "semester_name",
            "ia_marks", "ia_max", "ea_marks", "ea_max",
            "total_marks", "total_max", "percentage",
            "published", "published_at",
            "published_by", "published_by_name",
            "entered_by", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "student_name", "application_form_id",
            "subject_name", "subject_code",
            "batch_name", "semester_number", "semester_name",
            "total_marks", "total_max", "percentage",
            "published", "published_at",
            "published_by", "published_by_name",
            "entered_by", "created_at", "updated_at",
        ]
        # Disable auto unique-validators — we let the model's
        # IntegrityError surface as 400 / 409 from the view.
        validators = []

    #: Identity of a mark row; fixed once created (a PATCH could
    #: otherwise re-point someone's marks at another student / subject).
    _KEY_FIELDS = ("student", "subject", "batch", "semester")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance is not None:
            for name in self._KEY_FIELDS:
                if name in self.fields:
                    self.fields[name].read_only = True

    def validate(self, attrs):
        ia = attrs.get("ia_marks", getattr(self.instance, "ia_marks", None))
        ia_max = attrs.get("ia_max", getattr(self.instance, "ia_max", 0))
        ea = attrs.get("ea_marks", getattr(self.instance, "ea_marks", None))
        ea_max = attrs.get("ea_max", getattr(self.instance, "ea_max", 0))
        if ia is not None and ia_max is not None and float(ia) > float(ia_max):
            raise serializers.ValidationError(
                {"ia_marks": f"IA {ia} exceeds max {ia_max}."}
            )
        if ea is not None and ea_max is not None and float(ea) > float(ea_max):
            raise serializers.ValidationError(
                {"ea_marks": f"EA {ea} exceeds max {ea_max}."}
            )
        return attrs


class MarksSheetKeySerializer(serializers.Serializer):
    """Identifies one batch marks sheet; subject / semester must belong
    to the batch's program."""
    batch = serializers.PrimaryKeyRelatedField(queryset=Batch.objects.all())
    semester = serializers.PrimaryKeyRelatedField(queryset=Semester.objects.all())
    subject = serializers.PrimaryKeyRelatedField(queryset=Subject.objects.all())

    def validate(self, attrs):
        prog = attrs["batch"].program_id
        if attrs["semester"].program_id and attrs["semester"].program_id != prog:
            raise serializers.ValidationError(
                {"semester": "Semester does not belong to the batch's program."})
        if attrs["subject"].program_id and attrs["subject"].program_id != prog:
            raise serializers.ValidationError(
                {"subject": "Subject does not belong to the batch's program."})
        return attrs


class MarksSheetRowSerializer(serializers.Serializer):
    student = serializers.IntegerField()
    ia_marks = serializers.DecimalField(max_digits=5, decimal_places=1,
                                        allow_null=True, required=False)
    ea_marks = serializers.DecimalField(max_digits=5, decimal_places=1,
                                        allow_null=True, required=False)


class MarksSheetSaveSerializer(MarksSheetKeySerializer):
    ia_max = serializers.DecimalField(max_digits=5, decimal_places=1,
                                      min_value=Decimal("0.1"))
    ea_max = serializers.DecimalField(max_digits=5, decimal_places=1,
                                      min_value=Decimal("0.1"))
    rows = MarksSheetRowSerializer(many=True)
    publish = serializers.BooleanField(required=False, default=False)


class MarksSheetPublishSerializer(MarksSheetKeySerializer):
    publish = serializers.BooleanField()


class StudentSubmitSerializer(serializers.Serializer):
    # Same rule as the portal's SubmitAssignmentSerializer: real
    # document / image bytes only, 25 MB.
    file = SecureFileField(
        allowed_mimes=DOCUMENT_MIMES | PHOTO_MIMES, max_size_mb=25,
        required=False, allow_null=True,
    )
    text_response = serializers.CharField(required=False, allow_blank=True)


# === G.5 — Certificates + Alumni ====================================

class CertificateSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.student_name", read_only=True)
    application_form_id = serializers.CharField(
        source="student.application_form_id", read_only=True,
    )
    program_name = serializers.CharField(
        source="enrollment.program.name", read_only=True, default="",
    )
    batch_name = serializers.CharField(
        source="enrollment.batch.name", read_only=True, default="",
    )
    requested_by_name = serializers.CharField(
        source="requested_by.username", read_only=True, default="",
    )
    issued_by_name = serializers.CharField(
        source="issued_by.username", read_only=True, default="",
    )
    campus_name = serializers.CharField(
        source="student.campus.name", read_only=True, default="",
    )
    # Outstanding fee balance, only on OPEN NOC / No Dues requests —
    # that is the one eligibility rule for both, so the staff list can
    # show "Clear" / "Due ₹x" and approve in place. Null elsewhere.
    fee_balance = serializers.SerializerMethodField()

    def get_fee_balance(self, obj):
        if obj.status != Certificate.Status.REQUESTED or obj.type not in (
                Certificate.Type.NO_DUES, Certificate.Type.NOC):
            return None
        if obj.enrollment_id is None:
            return None
        try:
            from apps.fees.services.balance import enrollment_balance
            return str(enrollment_balance(obj.enrollment)["balance"])
        except Exception:  # noqa: BLE001 — a balance hiccup must not break the list
            return None

    class Meta:
        model = Certificate
        fields = [
            "id", "student", "student_name", "application_form_id",
            "campus_name",
            "enrollment", "program_name", "batch_name",
            "type", "status", "certificate_no",
            "purpose", "remarks", "snapshot", "fee_balance",
            "requested_by", "requested_by_name", "requested_on",
            "issued_by", "issued_by_name", "issued_at",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "student_name", "application_form_id", "campus_name",
            "program_name", "batch_name",
            "status", "certificate_no", "snapshot", "fee_balance",
            "requested_by", "requested_by_name", "requested_on",
            "issued_by", "issued_by_name", "issued_at",
            "created_at", "updated_at",
        ]


# Types that can still be requested. NOC was withdrawn on client request
# (2026-11-25); the enum value stays so existing rows keep rendering.
REQUESTABLE_CERT_TYPES = [
    (v, label) for v, label in Certificate.Type.choices
    if v != Certificate.Type.NOC
]


class CertificateRequestSerializer(serializers.Serializer):
    student = serializers.IntegerField()
    enrollment = serializers.IntegerField(required=False, allow_null=True)
    type = serializers.ChoiceField(choices=REQUESTABLE_CERT_TYPES)
    purpose = serializers.CharField(required=False, allow_blank=True, max_length=200)
    remarks = serializers.CharField(required=False, allow_blank=True)


class MyCertificateRequestSerializer(serializers.Serializer):
    """Self-request: the student is taken from request.user."""
    type = serializers.ChoiceField(choices=REQUESTABLE_CERT_TYPES)
    purpose = serializers.CharField(required=False, allow_blank=True, max_length=200)
    remarks = serializers.CharField(required=False, allow_blank=True)


class CertificateIssueSerializer(serializers.Serializer):
    remarks = serializers.CharField(required=False, allow_blank=True)
    override_eligibility = serializers.BooleanField(default=False)


class CertificateRejectSerializer(serializers.Serializer):
    reason = serializers.CharField(min_length=3, max_length=400)


class AlumniRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.student_name", read_only=True)
    application_form_id = serializers.CharField(
        source="student.application_form_id", read_only=True,
    )
    program_name = serializers.CharField(source="final_program.name", read_only=True)
    batch_name = serializers.CharField(source="final_batch.name", read_only=True)

    class Meta:
        model = AlumniRecord
        fields = [
            "id", "student", "student_name", "application_form_id",
            "graduation_year",
            "final_program", "program_name",
            "final_batch", "batch_name",
            "final_percentage",
            "current_status", "workplace", "job_title",
            "linkedin_url", "last_known_email", "last_known_phone",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "student_name", "application_form_id",
            "program_name", "batch_name",
            "created_at", "updated_at",
        ]


class AlumniSelfUpdateSerializer(serializers.ModelSerializer):
    """What an alumnus can update on their own record."""

    class Meta:
        model = AlumniRecord
        fields = [
            "current_status", "workplace", "job_title",
            "linkedin_url", "last_known_email", "last_known_phone",
        ]


# === G.4 — Online Tests =============================================

from .models import Test, TestAttempt, TestQuestion, TestResponse  # noqa: E402


class TestQuestionSerializer(serializers.ModelSerializer):
    class Meta:
        model = TestQuestion
        fields = ["id", "test", "description", "type", "options",
                  "answer_key", "marks", "sort_order"]
        read_only_fields = ["id"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A question stays in the test it was created in; ownership is
        # checked on the source test only.
        if self.instance is not None:
            self.fields["test"].read_only = True

    def validate(self, attrs):
        qtype = attrs.get("type") or getattr(self.instance, "type", "")
        opts = attrs.get("options") or getattr(self.instance, "options", [])
        key = attrs.get("answer_key") or getattr(self.instance, "answer_key", "")
        if qtype == TestQuestion.Type.MCQ:
            if not isinstance(opts, list) or len(opts) < 2:
                raise serializers.ValidationError(
                    {"options": "MCQ needs at least 2 options."}
                )
            if not key:
                raise serializers.ValidationError(
                    {"answer_key": "MCQ requires an answer_key (option index)."}
                )
            try:
                idx = int(key)
            except (TypeError, ValueError):
                raise serializers.ValidationError(
                    {"answer_key": "MCQ answer_key must be an option index."}
                )
            if idx < 0 or idx >= len(opts):
                raise serializers.ValidationError(
                    {"answer_key": f"Index out of range (have {len(opts)} options)."}
                )
        return attrs


class TestQuestionStudentSerializer(serializers.ModelSerializer):
    """Question shape exposed to students — no answer_key leaked."""
    class Meta:
        model = TestQuestion
        fields = ["id", "description", "type", "options", "marks", "sort_order"]
        read_only_fields = fields


class TestSerializer(serializers.ModelSerializer):
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    question_count = serializers.SerializerMethodField()

    class Meta:
        model = Test
        fields = ["id", "name", "instructions", "duration_min",
                  "subject", "subject_name", "subject_code",
                  "program", "academic_year",
                  "status", "total_marks", "question_count",
                  "created_by", "created_at", "updated_at"]
        read_only_fields = ["id", "subject_name", "subject_code",
                            "status", "total_marks", "question_count",
                            "created_by", "created_at", "updated_at"]

    def get_question_count(self, obj):
        return obj.questions.count()


class TestAttemptSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.student_name", read_only=True)
    application_form_id = serializers.CharField(
        source="student.application_form_id", read_only=True,
    )
    test_name = serializers.CharField(source="test.name", read_only=True)
    duration_min = serializers.IntegerField(source="test.duration_min", read_only=True)
    total_marks = serializers.DecimalField(
        source="test.total_marks", max_digits=5, decimal_places=1, read_only=True,
    )

    class Meta:
        model = TestAttempt
        fields = ["id", "test", "test_name", "duration_min", "total_marks",
                  "student", "student_name", "application_form_id",
                  "start_dt", "end_dt",
                  "started_at", "submitted_at", "status", "total_score",
                  "created_at", "updated_at"]
        read_only_fields = ["id", "test_name", "duration_min", "total_marks",
                            "student_name", "application_form_id",
                            "started_at", "submitted_at", "status", "total_score",
                            "created_at", "updated_at"]


class MapTestSerializer(serializers.Serializer):
    student_ids = serializers.ListField(
        child=serializers.IntegerField(), allow_empty=False,
    )
    start_dt = serializers.DateTimeField()
    end_dt = serializers.DateTimeField()

    def validate(self, attrs):
        if attrs["end_dt"] <= attrs["start_dt"]:
            raise serializers.ValidationError(
                {"end_dt": "end_dt must be after start_dt."}
            )
        return attrs


class DuplicateTestSerializer(serializers.Serializer):
    """Optional overrides for `POST /tests/<pk>/duplicate/`. Anything
    left out is copied from the source test."""
    name = serializers.CharField(max_length=200, required=False,
                                 allow_blank=True)
    program = serializers.PrimaryKeyRelatedField(
        queryset=Program.objects.all(), required=False, allow_null=True,
    )
    academic_year = serializers.PrimaryKeyRelatedField(
        queryset=AcademicYear.objects.all(), required=False, allow_null=True,
    )


class SubmitAnswerSerializer(serializers.Serializer):
    question = serializers.IntegerField()
    answer = serializers.CharField(allow_blank=True)


class SubmitAttemptSerializer(serializers.Serializer):
    answers = SubmitAnswerSerializer(many=True)


class TestResponseSerializer(serializers.ModelSerializer):
    question_description = serializers.CharField(
        source="question.description", read_only=True,
    )
    question_type = serializers.CharField(source="question.type", read_only=True)
    question_marks = serializers.DecimalField(
        source="question.marks", max_digits=5, decimal_places=1, read_only=True,
    )
    student_name = serializers.CharField(
        source="attempt.student.student_name", read_only=True,
    )

    class Meta:
        model = TestResponse
        fields = ["id", "attempt", "question",
                  "question_description", "question_type", "question_marks",
                  "student_name",
                  "answer", "marks_awarded", "is_auto_graded", "feedback",
                  "reviewed_by", "reviewed_at",
                  "created_at", "updated_at"]
        read_only_fields = fields


class ReviewResponseSerializer(serializers.Serializer):
    marks_awarded = serializers.DecimalField(max_digits=5, decimal_places=1)
    feedback = serializers.CharField(required=False, allow_blank=True, max_length=2000)


# === Lessons ========================================================

class LessonSerializer(serializers.ModelSerializer):
    """Staff-facing lesson plan, including both review states."""

    batch_name = serializers.CharField(source="batch.name", read_only=True)
    program = serializers.IntegerField(source="batch.program_id", read_only=True)
    program_name = serializers.CharField(
        source="batch.program.name", read_only=True,
    )
    campus = serializers.IntegerField(source="batch.campus_id", read_only=True)
    campus_name = serializers.CharField(
        source="batch.campus.name", read_only=True,
    )
    subject_name = serializers.CharField(
        source="subject.name", read_only=True, default="",
    )
    subject_code = serializers.CharField(
        source="subject.code", read_only=True, default="",
    )
    # Subject name, or the legacy Unit text for rows older than the picker.
    title = serializers.CharField(read_only=True)
    hod_name = serializers.CharField(source="hod.full_name", read_only=True)
    class_mentor_name = serializers.CharField(
        source="class_mentor.full_name", read_only=True,
    )
    overall_status = serializers.CharField(read_only=True)
    # Approved by both ⇒ frozen; the UI hides Edit and the API rejects it.
    is_locked = serializers.BooleanField(read_only=True)
    # Sequential review: P/VP/AM slot is open only after the HOD approved.
    mentor_can_review = serializers.BooleanField(read_only=True)
    # Person's name (account full name → Employee name → username), the
    # same rule receipts use for "Issued by".
    created_by_name = serializers.SerializerMethodField()
    # Full timeline; only on the detail endpoint (context with_history).
    history = serializers.SerializerMethodField()

    class Meta:
        model = Lesson
        fields = [
            "id", "batch", "batch_name",
            "program", "program_name", "campus", "campus_name",
            "subject", "subject_name", "subject_code", "title",
            "unit", "assignment",
            "submission_due_date", "submission_due_desc",
            "hod", "hod_name", "class_mentor", "class_mentor_name",
            "module_project", "module_project_due",
            "sem_end_project", "sem_end_project_due",
            "visits_workshops",
            "hod_status", "hod_remarks", "hod_decided_at",
            "mentor_status", "mentor_remarks", "mentor_decided_at",
            "overall_status", "is_locked", "mentor_can_review",
            "revision", "resubmitted_at",
            "created_by", "created_by_name", "created_at", "updated_at",
            "history",
        ]
        read_only_fields = [
            "id", "batch_name", "hod_name", "class_mentor_name",
            "hod_status", "hod_remarks", "hod_decided_at",
            "mentor_status", "mentor_remarks", "mentor_decided_at",
            "overall_status", "is_locked", "mentor_can_review",
            "revision", "resubmitted_at",
            "created_by", "created_by_name", "created_at", "updated_at",
            "history",
        ]

    def get_created_by_name(self, obj) -> str:
        from apps.fees.services.pdf import user_display_name
        return user_display_name(obj.created_by)

    def get_history(self, obj):
        if not self.context.get("with_history"):
            return None
        rows = obj.review_logs.select_related("actor", "actor__employee")
        return LessonReviewLogSerializer(rows, many=True).data

    def validate(self, attrs):
        inst = self.instance
        # Subject is mandatory for new plans and must belong to the
        # batch's program (legacy rows may still have only `unit`).
        batch = attrs.get("batch", getattr(inst, "batch", None))
        subject = attrs.get("subject", getattr(inst, "subject", None))
        if "subject" in attrs or "batch" in attrs or inst is None:
            if subject is None:
                raise serializers.ValidationError(
                    {"subject": "Pick a subject."},
                )
            if (batch is not None and subject.program_id is not None
                    and subject.program_id != batch.program_id):
                raise serializers.ValidationError({
                    "subject": "This subject is not part of the batch's "
                               "program.",
                })
        # At least one form of submission deadline must be provided. On a
        # partial update, fall back to the instance's existing values.
        due_date = attrs.get(
            "submission_due_date",
            getattr(inst, "submission_due_date", None),
        )
        due_desc = attrs.get(
            "submission_due_desc",
            getattr(inst, "submission_due_desc", ""),
        )
        if not due_date and not (due_desc or "").strip():
            raise serializers.ValidationError({
                "submission_due_desc": (
                    "Provide a submission date or a descriptive note "
                    "(e.g. 'after the 4th session')."
                ),
            })
        return attrs


class LessonReviewLogSerializer(serializers.ModelSerializer):
    """One line of a lesson plan's timeline."""

    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = LessonReviewLog
        fields = ["id", "revision", "role", "action", "remarks",
                  "actor", "actor_name", "created_at"]
        read_only_fields = fields

    def get_actor_name(self, obj) -> str:
        from apps.fees.services.pdf import user_display_name
        return user_display_name(obj.actor)


class LessonReviewSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=[("HOD", "HOD"),
                                            ("MENTOR", "Mentor")])
    decision = serializers.ChoiceField(
        choices=[("APPROVED", "Approved"), ("REJECTED", "Rejected"),
                 ("IMPROVE", "Needs improvement")],
    )
    remarks = serializers.CharField(required=False, allow_blank=True,
                                    max_length=2000)


class LessonReopenSerializer(serializers.Serializer):
    remarks = serializers.CharField(required=False, allow_blank=True,
                                    max_length=2000)
