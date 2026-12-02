from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


# --- 1. Faculty daily activity log ----------------------------------

class FacultyDailyReport(models.Model):
    """Instructor's daily log, one row per (faculty, date).

    Mirrors PHP `faculty_daily_report`: a monthly grid where each day
    carries three description + hours pairs — academic documentation,
    non-academic work, and others."""

    faculty = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT,
        related_name="daily_reports",
    )
    date = models.DateField(db_index=True)

    academic_description = models.TextField(
        blank=True, help_text="Academic documentation — classes, prep, etc.",
    )
    academic_hours = models.DecimalField(
        max_digits=4, decimal_places=1, default=0,
    )
    non_academic_description = models.TextField(
        blank=True, help_text="Committee work, mentoring, admin tasks etc.",
    )
    non_academic_hours = models.DecimalField(
        max_digits=4, decimal_places=1, default=0,
    )
    others_description = models.TextField(blank=True)
    others_hours = models.DecimalField(
        max_digits=4, decimal_places=1, default=0,
    )

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="faculty_daily_reports",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-date", "faculty")
        unique_together = (("faculty", "date"),)
        indexes = [models.Index(fields=["faculty", "date"])]

    def __str__(self):
        return f"{self.faculty_id} on {self.date}"


# --- 2. Admin daily report ------------------------------------------

class AdminDailyReport(models.Model):
    """Admin/HR users log two slots per day — a simple monthly grid for
    accountability. PHP `admin_daily_report`."""

    rep_date = models.DateField(db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="admin_daily_reports",
    )
    slot1 = models.TextField(
        blank=True, help_text="Activities in the 9:30-12:30 slot.",
    )
    slot2 = models.TextField(
        blank=True, help_text="Activities in the 1:30-5:30 slot.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-rep_date", "user")
        unique_together = (("rep_date", "user"),)

    def __str__(self):
        return f"{self.user_id} on {self.rep_date}"


# --- 2b. Month-wise freeze: access requests -------------------------

class DailyReportAccess(models.Model):
    """A request to edit a frozen month of one's own daily report.

    Daily reports (faculty + admin) lock month-wise once the month is
    over (see `freeze.py`). To edit a locked month the employee raises
    one of these; their reporting manager approves it; an admin holding
    `audit.daily_report.unlock` then grants access until a date. Only a
    GRANTED, unexpired row unlocks the month.

    `manager_email` is a snapshot of `Employee.reporting_manager_1`'s
    primary email at request time, matched the same way leave does
    (`apps.leaves.permissions.manager_email_q`).
    """

    class ReportType(models.TextChoices):
        FACULTY = "FACULTY", "Faculty daily report"
        ADMIN = "ADMIN", "Admin daily report"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Awaiting manager"
        MANAGER_APPROVED = "MANAGER_APPROVED", "Manager approved — awaiting admin"
        REJECTED = "REJECTED", "Rejected"
        GRANTED = "GRANTED", "Access granted"
        REVOKED = "REVOKED", "Revoked"

    OPEN_STATUSES = (Status.PENDING, Status.MANAGER_APPROVED, Status.GRANTED)

    report_type = models.CharField(max_length=8, choices=ReportType.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="daily_report_access_requests",
    )
    employee = models.ForeignKey(
        "employees.Employee", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="daily_report_access_requests",
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()  # 1..12
    reason = models.TextField()

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING,
        db_index=True,
    )

    # Step 1 — reporting manager
    manager_email = models.EmailField(blank=True, db_index=True)
    manager_decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    manager_decided_at = models.DateTimeField(null=True, blank=True)
    manager_remarks = models.TextField(blank=True)

    # Step 2 — admin grant
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    granted_at = models.DateTimeField(null=True, blank=True)
    access_until = models.DateField(
        null=True, blank=True,
        help_text="Last day (inclusive) the month stays editable.",
    )
    grant_remarks = models.TextField(blank=True)

    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["user", "report_type", "year", "month"]),
            models.Index(fields=["status", "created_at"]),
        ]

    def __str__(self):
        return (f"{self.get_report_type_display()} {self.year}-{self.month:02d} "
                f"for user {self.user_id} [{self.status}]")

    @property
    def month_label(self) -> str:
        from datetime import date as _d
        return _d(self.year, self.month, 1).strftime("%B %Y")


# --- 3. Course-end report -------------------------------------------

class CourseEndReport(models.Model):
    """Filed when an instructor completes a course in a batch. Used by
    HOD/auditor to track delivery quality."""

    instructor = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT,
        related_name="course_end_reports",
    )
    subject = models.ForeignKey(
        "master.Subject", on_delete=models.PROTECT,
        related_name="course_end_reports",
    )
    batch = models.ForeignKey(
        "master.Batch", on_delete=models.PROTECT,
        related_name="course_end_reports",
    )
    completed_on = models.DateField()

    class ReportType(models.TextChoices):
        MID_MODULE = "MID_MODULE", "Mid Module"
        END_MODULE = "END_MODULE", "End Module"
        EMERGENCY_STOP = "EMERGENCY_STOP", "Emergency Stop"

    # Where in the module this report is filed (client, 2026-11-27).
    # Rows filed before the field existed are all end-of-module reports.
    report_type = models.CharField(
        max_length=20, choices=ReportType.choices,
        default=ReportType.END_MODULE,
    )

    summary = models.TextField()
    learning_outcomes = models.TextField(blank=True)
    challenges = models.TextField(blank=True)
    suggestions = models.TextField(blank=True)

    avg_attendance_pct = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
    )
    avg_marks_pct = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
    )

    hod_status = models.CharField(
        max_length=10,
        choices=[("PENDING", "Pending"), ("APPROVED", "Approved"),
                 ("RETURNED", "Returned for revision")],
        default="PENDING",
    )
    hod_remarks = models.TextField(blank=True)
    hod_reviewed_at = models.DateTimeField(null=True, blank=True)
    hod_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="course_end_reviews",
    )

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="course_end_submissions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-completed_on",)
        # One report per type: a mid-module report must not block the
        # end-module one for the same subject and batch.
        unique_together = (("instructor", "subject", "batch", "report_type"),)

    def __str__(self):
        return f"CourseEnd {self.subject_id}/{self.batch_id} by {self.instructor_id}"


# --- 4. Batch mentor monthly report ---------------------------------

class BatchMentorReport(models.Model):
    """Class teacher's monthly read-out: engagement, concerns, risks."""

    batch = models.ForeignKey(
        "master.Batch", on_delete=models.PROTECT,
        related_name="mentor_reports",
    )
    mentor = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT,
        related_name="batch_mentor_reports",
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()  # 1..12

    avg_attendance_pct = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
    )
    avg_marks_pct = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
    )

    behavioural_notes = models.TextField(blank=True)
    academic_concerns = models.TextField(blank=True)
    dropout_risks = models.TextField(blank=True)
    initiatives = models.TextField(blank=True)
    additional_remarks = models.TextField(blank=True)

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="batch_mentor_submissions",
    )
    # Admin review marker (2026-12-02): the dashboard counts filled
    # reports with no `reviewed_at`; "Mark as reviewed" sets it. Any edit
    # to the report clears it so the changed version is reviewed again.
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="batch_mentor_reviews",
    )
    review_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-year", "-month")
        unique_together = (("batch", "year", "month"),)

    def __str__(self):
        return f"{self.batch_id} {self.year}-{self.month:02d}"


# --- 5. Student feedback --------------------------------------------

class StudentFeedback(models.Model):
    """Mid-course or end-of-course feedback. Anonymous-to-instructor in
    the API (we expose only aggregates), but auditors can see who said
    what."""

    class FeedbackType(models.TextChoices):
        MIDWAY = "MIDWAY", "Mid-course"
        END = "END", "End-of-course"

    student = models.ForeignKey(
        "admissions.Student", on_delete=models.PROTECT,
        related_name="feedback_given",
    )
    subject = models.ForeignKey(
        "master.Subject", on_delete=models.PROTECT,
        related_name="feedback_received",
    )
    instructor = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT,
        related_name="feedback_received",
    )
    batch = models.ForeignKey(
        "master.Batch", on_delete=models.PROTECT,
        related_name="feedback",
    )

    type = models.CharField(max_length=10, choices=FeedbackType.choices)

    rating_overall = models.PositiveSmallIntegerField(
        help_text="1 (poor) to 5 (excellent)",
    )
    rating_clarity = models.PositiveSmallIntegerField(default=0)
    rating_engagement = models.PositiveSmallIntegerField(default=0)
    rating_responsiveness = models.PositiveSmallIntegerField(default=0)

    what_worked = models.TextField(blank=True)
    suggestions = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        unique_together = (("student", "subject", "instructor", "batch", "type"),)
        indexes = [
            models.Index(fields=["instructor", "type"]),
            models.Index(fields=["subject", "batch", "type"]),
        ]


# --- 6. Faculty feedback (HOD → faculty) -----------------------------

class FacultyFeedback(models.Model):
    """Quarterly feedback an HOD gives on a faculty member (2026-11-30,
    client: "Faculty Feedback is not self-appraisal"). The audit team
    reads it and adds auditor remarks; the faculty member never sees it.

    Was `FacultySelfAppraisal` (faculty wrote about themselves) — same
    text fields, different author. `given_by` is the HOD's employee row;
    null on rows that predate the change or were filed by a superuser
    with no employee record."""

    class Quarter(models.IntegerChoices):
        Q1 = 1, "Q1 (Apr-Jun)"
        Q2 = 2, "Q2 (Jul-Sep)"
        Q3 = 3, "Q3 (Oct-Dec)"
        Q4 = 4, "Q4 (Jan-Mar)"

    faculty = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT,
        related_name="faculty_feedback_received",
    )
    given_by = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.PROTECT,
        related_name="faculty_feedback_given",
        help_text="The HOD who gave this feedback.",
    )
    year = models.PositiveSmallIntegerField()
    quarter = models.PositiveSmallIntegerField(choices=Quarter.choices)

    achievements = models.TextField(blank=True)
    challenges = models.TextField(blank=True)
    plans = models.TextField(blank=True)

    green_flags = models.TextField(
        blank=True,
        help_text="Notable positives — mentorship, initiatives, results.",
    )
    red_flags = models.TextField(
        blank=True,
        help_text="Areas needing improvement.",
    )

    auditor_remarks = models.TextField(blank=True)
    auditor_reviewed_at = models.DateTimeField(null=True, blank=True)
    auditor_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="faculty_feedback_reviewed",
    )

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="faculty_feedback_submitted",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-year", "-quarter")
        unique_together = (("faculty", "year", "quarter", "given_by"),)

    def __str__(self):
        return f"{self.faculty_id} {self.year} Q{self.quarter} by {self.given_by_id}"


# --- 7. Compliance flag (generic anomaly tracker) -------------------

class ComplianceFlag(models.Model):
    """Auditor logs a note against a faculty / batch / student.

    Two polarities share this table (see ``kind``):
      * FLAG 🚩 — a negative anomaly (missed deadline, low attendance,
        pending submission …). Resolvable; feeds monthly compliance
        summaries.
      * STAR ⭐ — a positive recognition (outstanding performance,
        timely completion, excellent feedback, innovation …). Carries a
        1–5 ``stars`` rating and is a permanent record (never resolved).
    """

    class Kind(models.TextChoices):
        FLAG = "FLAG", "Flag"
        STAR = "STAR", "Star"

    class Severity(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"

    class Category(models.TextChoices):
        # Flag (negative) categories.
        TIMETABLE = "TIMETABLE", "Timetable / class compliance"
        ATTENDANCE = "ATTENDANCE", "Attendance / freeze compliance"
        REPORTING = "REPORTING", "Daily report not submitted"
        FEEDBACK = "FEEDBACK", "Negative feedback trend"
        ACADEMIC = "ACADEMIC", "Academic outcome concern"
        OTHER = "OTHER", "Other"
        # Star (positive) categories.
        PERFORMANCE = "PERFORMANCE", "Outstanding performance"
        TIMELINESS = "TIMELINESS", "Timely completion of tasks"
        STUDENT_FEEDBACK = "STUDENT_FEEDBACK", "Excellent student feedback"
        INNOVATION = "INNOVATION", "Innovation"
        ACHIEVEMENT_OTHER = "ACHIEVEMENT_OTHER", "Other achievement"

    # Which polarities each category belongs to — used by the serializer
    # to reject a star category on a flag and vice-versa.
    FLAG_CATEGORIES = frozenset({
        Category.TIMETABLE, Category.ATTENDANCE, Category.REPORTING,
        Category.FEEDBACK, Category.ACADEMIC, Category.OTHER,
    })
    STAR_CATEGORIES = frozenset({
        Category.PERFORMANCE, Category.TIMELINESS, Category.STUDENT_FEEDBACK,
        Category.INNOVATION, Category.ACHIEVEMENT_OTHER,
    })

    kind = models.CharField(
        max_length=5, choices=Kind.choices, default=Kind.FLAG,
        db_index=True,
    )

    target_faculty = models.ForeignKey(
        "employees.Employee", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="compliance_flags",
    )
    target_batch = models.ForeignKey(
        "master.Batch", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="compliance_flags",
    )
    target_student = models.ForeignKey(
        "admissions.Student", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="compliance_flags",
    )
    target_description = models.CharField(
        max_length=200, blank=True,
        help_text="Free-text target if no FK fits.",
    )

    category = models.CharField(max_length=20, choices=Category.choices)
    severity = models.CharField(
        max_length=10, choices=Severity.choices, default=Severity.MEDIUM,
        help_text="Applies to flags. Ignored for stars.",
    )
    # 1–5 rating; set only for stars (null for flags).
    stars = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="Star rating 1–5. Set only when kind=STAR.",
    )
    description = models.TextField()

    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="compliance_resolved",
    )
    resolution_remarks = models.TextField(blank=True)

    raised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="compliance_raised",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["resolved_at"]),
            models.Index(fields=["category", "severity"]),
            models.Index(fields=["kind", "resolved_at"]),
        ]

    def __str__(self):
        badge = f"{self.stars}★" if self.kind == self.Kind.STAR else self.severity
        return f"[{badge}/{self.category}] {self.description[:40]}"


# --- 8. Dynamic audit form builder ----------------------------------
#
# A generic, user-defined form: an authorised user designs fields of
# arbitrary types, any employee fills a published form, and submissions
# surface in the Audit area. Shape mirrors the entrance-exam feature
# (apps/leads/exam_models.py): definition -> typed fields -> per-user
# submission -> one answer row per field.

class AuditForm(models.Model):
    """Staff-built audit / feedback form. Field rows hang off this."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        CLOSED = "CLOSED", "Closed"

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.DRAFT,
    )
    roles = models.ManyToManyField(
        "roles.Role", related_name="audit_forms", blank=True,
        help_text="Only users holding one of these roles can see and fill "
                  "the form.",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="audit_forms_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["status"])]

    def __str__(self):
        return self.title


class AuditFormField(models.Model):
    """A single field in an AuditForm."""

    class Type(models.TextChoices):
        TEXT = "TEXT", "Text box"
        TEXTAREA = "TEXTAREA", "Long text"
        RADIO = "RADIO", "Radio (single choice)"
        DROPDOWN = "DROPDOWN", "Dropdown (single select)"
        MULTISELECT = "MULTISELECT", "Multi-select"
        CHECKBOX = "CHECKBOX", "Checkboxes (multi choice)"
        RATING = "RATING", "Star rating"
        DATE = "DATE", "Date"
        TIME = "TIME", "Time"
        DATETIME = "DATETIME", "Date & time"

    # Field types that draw their value from `options`.
    SINGLE_CHOICE_TYPES = {"RADIO", "DROPDOWN"}
    MULTI_CHOICE_TYPES = {"MULTISELECT", "CHECKBOX"}

    form = models.ForeignKey(
        AuditForm, on_delete=models.CASCADE, related_name="fields",
    )
    label = models.CharField(max_length=300)
    field_type = models.CharField(max_length=12, choices=Type.choices)
    options = models.JSONField(
        default=list, blank=True,
        help_text="Choice types: list of option strings. Others: ignored.",
    )
    required = models.BooleanField(default=False)
    help_text = models.CharField(max_length=300, blank=True)
    config = models.JSONField(
        default=dict, blank=True,
        help_text='Type-specific config, e.g. {"max_rating": 5}.',
    )
    sort_order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ("form", "sort_order", "id")

    def __str__(self):
        return f"{self.label} ({self.field_type})"


class AuditSubmission(models.Model):
    """One fill of an AuditForm. Employees may submit more than once."""

    form = models.ForeignKey(
        AuditForm, on_delete=models.CASCADE, related_name="submissions",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="audit_submissions",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["form", "created_at"])]

    def __str__(self):
        return f"submission {self.id} of {self.form_id}"


class AuditAnswer(models.Model):
    """One answer per (submission, field). `value` is normalised per
    field type: scalar for text/choice/rating/date, list for multi."""

    submission = models.ForeignKey(
        AuditSubmission, on_delete=models.CASCADE, related_name="answers",
    )
    field = models.ForeignKey(
        AuditFormField, on_delete=models.CASCADE, related_name="answers",
    )
    value = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ("submission", "field__sort_order", "field_id")
        unique_together = (("submission", "field"),)

    def __str__(self):
        return f"answer {self.id} of submission {self.submission_id}"


# --- 9. Zero-Hour report --------------------------------------------
#
# Filled by a class mentor / responsible faculty after a batch's
# "0-Hour" session (a readiness check-in). Lives under Academics for
# the person filling it; the Audit team reviews the collected reports
# date-wise. Independent of the other reports — its own fixed schema.

class ZeroHourReport(models.Model):
    """One 0-Hour session read-out for a batch on a given date."""

    report_date = models.DateField(
        db_index=True,
        help_text="Date the 0-Hour session was conducted.",
    )
    batch = models.ForeignKey(
        "master.Batch", on_delete=models.PROTECT,
        related_name="zero_hour_reports",
    )
    mentor = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT,
        related_name="zero_hour_reports",
        help_text="Class mentor.",
    )

    # 3-4: strength + how many attended the 0-Hour session.
    batch_strength = models.PositiveIntegerField()
    zero_hour_attendance = models.PositiveIntegerField(
        help_text="Students present for the 0-Hour session.",
    )

    # 5-6: batch attendance averages across the month.
    avg_attendance_first_half = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="Average batch attendance, 1st–15th of the month (%).",
    )
    avg_attendance_month_end = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="Average batch attendance at month end (%).",
    )

    # 7-8: agenda + outcome.
    agenda = models.TextField(blank=True)
    outcome = models.TextField(blank=True)

    # 9-10: activities + remarks.
    activities = models.TextField(
        blank=True,
        help_text="Activities planned / completed for the batch.",
    )
    remarks = models.TextField(blank=True)

    # 18-19: HOD / Principal escalation.
    hod_discussion = models.TextField(
        blank=True,
        help_text="Batch issues discussed with HOD / Principal + outcomes.",
    )
    action_taken = models.TextField(
        blank=True,
        help_text="Action taken on the issues addressed.",
    )

    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="zero_hour_submissions",
    )
    # Admin review marker — same contract as BatchMentorReport.
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="zero_hour_reviews",
    )
    review_remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-report_date", "-created_at")
        indexes = [
            models.Index(fields=["report_date"]),
            models.Index(fields=["batch", "report_date"]),
        ]

    def __str__(self):
        return f"0-Hour {self.batch_id} on {self.report_date}"
