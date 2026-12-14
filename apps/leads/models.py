from django.conf import settings
from django.db import models


class Lead(models.Model):
    class Status(models.TextChoices):
        # Pipeline stages, in order. A fresh lead starts at NEW_LEAD and
        # the counsellor moves it along; APPLICATION_SUBMITTED and
        # ENROLLED are set by the system when those events happen.
        NEW_LEAD = "new_lead", "New Lead"
        CONTACTED = "contacted", "Lead Contacted"
        INTERESTED = "interested", "Interested"
        COUNSELLING_SCHEDULED = "counselling_scheduled", "Counselling Scheduled"
        ACTIVE = "active", "Active"
        NON_RESPONSIVE = "non_responsive", "Non Responsive"
        APPLICATION_SUBMITTED = "application_submitted", "Application Submitted"
        INACTIVE = "inactive", "Inactive Lead"
        ENROLLED = "enrolled", "Enrolled"

    # Statuses where the lead is still being worked — follow-ups are
    # expected and an overdue hot follow-up counts.
    OPEN_STATUSES = (
        "new_lead", "contacted", "interested", "counselling_scheduled", "active",
    )

    class Occurrence(models.IntegerChoices):
        PRIMARY = 1, "Primary"
        SECONDARY = 2, "Secondary"
        TERTIARY = 3, "Tertiary"
        REPEATED = 4, "Repeated (4+)"

    name = models.CharField(max_length=160)
    email = models.EmailField()
    phone = models.CharField(max_length=32)
    phone_normalized = models.CharField(
        max_length=20, blank=True, db_index=True,
        help_text="Last 10 digits of phone, used for dedup matching.",
    )
    alternative_phone = models.CharField(max_length=32, blank=True)
    alternative_email = models.EmailField(blank=True)

    # Parent contact captured at lead creation. Required by the Add Lead
    # form (validated at the API layer in LeadCreateSerializer); kept
    # `blank=True` on the model so historical rows stay valid and
    # subsequent edits via LeadUpdateSerializer aren't forced to refill.
    father_mobile = models.CharField(max_length=32, blank=True)
    father_email = models.EmailField(blank=True)

    # Self-fill application form token. Generated when staff clicks
    # "Send application link". The link stays valid for re-edits so the
    # student can add missing details after a counsellor review — close
    # the form via `application_locked_for_student` to stop that.
    application_token = models.UUIDField(
        null=True, blank=True, unique=True, db_index=True,
        help_text="UUID embedded in the public application link.",
    )
    #: Set the first time the form link is sent — see payments.short_links.
    application_short_code = models.CharField(
        max_length=12, unique=True, null=True, blank=True, editable=False,
        help_text="Code in the short application link (/a/<code>).",
    )
    application_token_sent_at = models.DateTimeField(null=True, blank=True)

    # Counsellor-controlled kill switch. While True, the public POST is
    # rejected with 403 ("form closed by counsellor"); GET still works so
    # the student can see what was submitted. Staff edits via the
    # authenticated admissions endpoints are unaffected.
    application_locked_for_student = models.BooleanField(
        default=False, db_index=True,
    )
    application_locked_at = models.DateTimeField(null=True, blank=True)
    application_locked_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="application_locks_set",
    )

    # --- Application fee (manual reconciliation) ---------------------
    # Counsellor sends a fee link (UPI / QR / bank email) → student pays
    # → counsellor or accounts marks it paid here. Application form link
    # is gated on `application_fee_paid_at` being non-null.
    application_fee_paid_at = models.DateTimeField(null=True, blank=True)
    application_fee_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
    )
    application_fee_mode = models.CharField(
        max_length=10, blank=True,
        help_text="CASH / CHEQUE / DD / ONLINE / UPI / NEFT / RTGS",
    )
    application_fee_ref = models.CharField(
        max_length=120, blank=True,
        help_text="UPI txn id / cheque no / bank ref / receipt no.",
    )
    application_fee_notes = models.TextField(blank=True)
    application_fee_recorded_by = models.ForeignKey(
        "accounts.User", null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="application_fees_recorded",
    )
    # Reserved from the campus receipt series (same numbering as course
    # fee receipts) when the fee is marked paid, so the application fee
    # receipt PDF carries a real number. Reserved lazily on first
    # download for leads marked paid before this field existed.
    application_fee_receipt_no = models.CharField(
        max_length=40, blank=True, db_index=True,
    )
    # Stamped each time the fee-payment link (UPI / QR / bank email) is
    # sent. Mirrors `application_token_sent_at`; lets the UI show
    # "Resend fee link" once the first one has gone out.
    fee_link_sent_at = models.DateTimeField(null=True, blank=True)

    occurrence_number = models.PositiveSmallIntegerField(
        default=1, db_index=True,
        help_text="1=Primary, 2=Secondary, 3=Tertiary, 4+=Repeated.",
    )

    campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="leads",
    )
    program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="leads",
    )
    source = models.ForeignKey(
        "master.LeadSource", on_delete=models.PROTECT, related_name="leads",
    )

    assign_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_leads",
        help_text="Counsellor handling this lead. Auto-filled by round-robin "
                  "when omitted; null if the pool was empty at create time.",
    )

    status = models.CharField(
        max_length=32, choices=Status.choices, default=Status.NEW_LEAD, db_index=True,
    )

    remarks = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)

    is_repeated = models.BooleanField(default=False, db_index=True)
    duplicate_of = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="duplicates",
        help_text="If is_repeated, points to the earliest matching lead.",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="leads_created",
        help_text="Null for automated leads from the intake endpoint.",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["email"]),
            models.Index(fields=["phone"]),
            models.Index(fields=["status", "assign_to"]),
        ]

    def __str__(self):
        return f"{self.name} <{self.email}>"


class Counsellor(models.Model):
    """An employee flagged as a counsellor.

    Replaces the per-category counsellor pools: there is now one flat
    list. Every counsellor is an Employee, and the Employee must have a
    portal `user_account` — `Lead.assign_to` points at a User, so an
    employee with no login cannot hold a lead.

    Assignment is campus-wise (2026-11-12): a lead rotates through the
    active counsellors whose `Employee.campus` is the lead's campus, and
    the lead-assignment pickers offer only that campus's counsellors. A
    counsellor's campus is the employee record's campus — move the
    employee in HR to move the counsellor.
    """

    employee = models.OneToOneField(
        "employees.Employee", on_delete=models.CASCADE,
        related_name="counsellor",
    )
    sort_order = models.PositiveSmallIntegerField(
        default=100,
        help_text="Stable rotation order — counsellors with a lower "
                  "sort_order get leads first.",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Paused counsellors are skipped by the round-robin but "
                  "keep the leads they already hold.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sort_order", "id")

    def __str__(self):
        return self.employee.full_name

    @property
    def user(self):
        """The portal account leads get assigned to. None if HR has not
        provisioned one (or cleared it after the fact)."""
        return self.employee.user_account


class CounsellorRotation(models.Model):
    """One round-robin pointer per campus.

    The pool model carried its pointer on the pool row; the flat list
    has no such row, so this stands in as the thing `select_for_update`
    locks — that lock is what stops two concurrent lead creates handing
    the same counsellor both leads. Rows are created on first use per
    campus. The legacy global row (pk=1, campus NULL) from the flat-list
    migration is left in place but no longer consulted.
    """

    SINGLETON_PK = 1

    campus = models.OneToOneField(
        "master.Campus", on_delete=models.CASCADE,
        related_name="counsellor_rotation", null=True, blank=True,
    )
    pointer = models.PositiveIntegerField(
        default=0,
        help_text="Round-robin offset; advanced after each assignment.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Counsellor rotation [{self.campus_id}] @ {self.pointer}"


class LeadFollowup(models.Model):
    class Type(models.TextChoices):
        PHONE_CALL = "phone_call", "Phone call"
        EMAIL = "email", "Email"
        WHATSAPP = "whatsapp", "WhatsApp"
        SMS = "sms", "SMS"
        VISIT = "visit", "Campus visit"
        MEETING = "meeting", "Meeting"
        OTHER = "other", "Other"

    class Outcome(models.TextChoices):
        """Per JD Lead-to-Admission Process PDF, Phase 4."""
        HOT = "HOT", "Hot"
        WARM = "WARM", "Warm"
        COLD = "COLD", "Cold"
        NOT_ANSWERING = "NOT_ANSWERING", "Not Answering"
        NOT_CONNECTED = "NOT_CONNECTED", "Not Connected"
        ENROLLED = "ENROLLED", "Enrolled"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="followups")
    followup_type = models.CharField(max_length=32, choices=Type.choices)
    notes = models.TextField(blank=True)
    next_followup_date = models.DateField(null=True, blank=True, db_index=True)

    # F.4 — mandatory outcome on every interaction.
    outcome_category = models.CharField(
        max_length=20, choices=Outcome.choices, blank=True, db_index=True,
        help_text="Required after Module F.4. Drives drip automation.",
    )
    outcome_disposition = models.CharField(
        max_length=80, blank=True,
        help_text="Sub-disposition within the category, e.g. 'feels Fees is high'.",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="followups_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["lead", "outcome_category"]),
        ]


class LeadStatusHistory(models.Model):
    """Append-only log of every status change. Written automatically
    by the status-change service — no manual API."""

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="status_history")
    old_status = models.CharField(max_length=32, blank=True)
    new_status = models.CharField(max_length=32)
    note = models.CharField(max_length=400, blank=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="status_changes",
    )
    changed_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-changed_at",)
        verbose_name_plural = "Lead status histories"


class LeadCommunication(models.Model):
    """Record-only log of communications counselors have sent.
    No outbound delivery — that's a future module."""

    class Type(models.TextChoices):
        EMAIL = "email", "Email"
        SMS = "sms", "SMS"
        WHATSAPP = "whatsapp", "WhatsApp"
        CALL = "call", "Phone call"
        OTHER = "other", "Other"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="communications")
    type = models.CharField(max_length=20, choices=Type.choices)
    subject = models.CharField(max_length=200, blank=True)
    message = models.TextField(blank=True)
    sent_at = models.DateTimeField(
        help_text="When the communication was actually sent.",
    )
    logged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="communications_logged",
    )
    logged_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-sent_at",)


class LeadUtm(models.Model):
    """Marketing attribution data. One-to-one with Lead."""

    lead = models.OneToOneField(Lead, on_delete=models.CASCADE, related_name="utm")
    utm_source = models.CharField(max_length=120, blank=True)
    utm_campaign = models.CharField(max_length=160, blank=True)
    utm_medium = models.CharField(max_length=120, blank=True)
    utm_term = models.CharField(max_length=160, blank=True)
    utm_content = models.CharField(max_length=200, blank=True)


# --- Website (Forminator) webhook ---------------------------------------
#
# Port of legacy `admin/webhooks/webhook.php`. The public website posts
# raw Forminator payloads (name_1, select_1, hidden_8 ...) that carry
# free-text campus / course / form names. These two models translate
# those strings into master rows and keep every raw payload so nothing
# is lost when a mapping is missing.

class WebsiteValueMap(models.Model):
    """Admin-managed translation of a website string to a master row.

    `website_value` is stored normalised (see website_webhook.normalise)
    so "Fashion-Designing-Courses" and "Fashion Designing Courses" share
    one row. The special value "*" is the fallback used when nothing
    else matches, so a lead is still created instead of being dropped.
    """

    class Kind(models.TextChoices):
        CAMPUS = "campus", "Campus"
        PROGRAM = "program", "Program"
        SOURCE = "source", "Lead source"

    kind = models.CharField(max_length=10, choices=Kind.choices, db_index=True)
    website_value = models.CharField(
        max_length=200,
        help_text='Normalised website text, or "*" for the fallback row.',
    )
    campus = models.ForeignKey(
        "master.Campus", null=True, blank=True, on_delete=models.CASCADE,
        related_name="+",
    )
    program = models.ForeignKey(
        "master.Program", null=True, blank=True, on_delete=models.CASCADE,
        related_name="+",
    )
    source = models.ForeignKey(
        "master.LeadSource", null=True, blank=True, on_delete=models.CASCADE,
        related_name="+",
    )
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = (("kind", "website_value"),)
        ordering = ("kind", "website_value")

    def __str__(self):
        return f"{self.kind}: {self.website_value!r}"

    @property
    def target(self):
        return {
            self.Kind.CAMPUS: self.campus,
            self.Kind.PROGRAM: self.program,
            self.Kind.SOURCE: self.source,
        }[self.kind]


class WebsiteLeadEvent(models.Model):
    """One row per webhook call, stored BEFORE any mapping runs — the
    replacement for the legacy log.txt. Lets admissions see dropped or
    mis-mapped submissions and lets us replay them after fixing a map."""

    class Status(models.TextChoices):
        CREATED = "created", "Lead created"
        DUPLICATE = "duplicate", "Lead created (duplicate)"
        FAILED = "failed", "Failed"

    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    remote_ip = models.GenericIPAddressField(null=True, blank=True)
    form_title = models.CharField(max_length=200, blank=True, db_index=True)
    payload = models.JSONField()
    status = models.CharField(max_length=10, choices=Status.choices, db_index=True)
    error = models.TextField(blank=True)
    warnings = models.JSONField(
        default=list, blank=True,
        help_text="Values that fell back to a default (unmapped campus/course/source).",
    )
    lead = models.ForeignKey(
        Lead, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="website_events",
    )

    class Meta:
        ordering = ("-received_at",)

    def __str__(self):
        return f"{self.received_at:%Y-%m-%d %H:%M} {self.form_title} [{self.status}]"


# Entrance Exam models live in a separate module for readability; re-export
# them here so Django registers them under the `leads` app_label.
from .mail_models import (  # noqa: E402,F401
    InboundLeadEmail,
    LeadMailRule,
    LeadMailSyncState,
)
from .exam_models import (  # noqa: E402,F401
    EntranceExam,
    EntranceExamAttachment,
    EntranceExamAttempt,
    EntranceExamQuestion,
    EntranceExamResponse,
)
