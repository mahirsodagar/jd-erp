from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from apps.common.upload_paths import student_document_path, student_photo_path


PHONE = RegexValidator(
    regex=r"^\+?[1-9]\d{7,14}$",
    message="Phone must be in international format (e.g. +919900112233).",
)

# UIDAI numbers are 12 digits and never start with 0 or 1. Stored without
# spaces so a search matches however the student typed it; the UI adds the
# 4-4-4 grouping back for display.
AADHAAR = RegexValidator(
    regex=r"^[2-9]\d{11}$",
    message="Aadhaar must be 12 digits and cannot start with 0 or 1.",
)


class Student(models.Model):
    """Personal data + parents + addresses + program/campus context.

    Mirrors the PHP `student_master` schema (modern table). Lifecycle
    state lives on `Enrollment`, not here — a Student can exist without
    an Enrollment (e.g. application submitted but fee unpaid).
    """

    class Gender(models.TextChoices):
        MALE = "M", "Male"
        FEMALE = "F", "Female"
        OTHER = "O", "Other"

    class StudyMedium(models.TextChoices):
        ENGLISH = "E", "English"
        HINDI = "H", "Hindi"
        OTHER = "O", "Other"

    class Category(models.TextChoices):
        GENERAL = "GEN", "General"
        OBC = "OBC", "OBC"
        SC = "SC", "SC"
        ST = "ST", "ST"
        EWS = "EWS", "EWS"
        OTHER = "OTHER", "Other"

    class Nationality(models.TextChoices):
        INDIAN = "INDIAN", "Indian"
        OTHERS = "OTHERS", "Others"

    class BloodGroup(models.TextChoices):
        A_POS = "A+", "A+"
        A_NEG = "A-", "A-"
        B_POS = "B+", "B+"
        B_NEG = "B-", "B-"
        O_POS = "O+", "O+"
        O_NEG = "O-", "O-"
        AB_POS = "AB+", "AB+"
        AB_NEG = "AB-", "AB-"

    # Application identifier — unique form number, auto-generated.
    application_form_id = models.CharField(
        max_length=30, unique=True, blank=True,
        help_text="Auto-generated as {INSTITUTE}-{YYYY}-{seq} on first save.",
    )
    # Institute-assigned registration / enrollment number. Filled
    # manually by HR after admission; shown in place of
    # application_form_id on the student detail page.
    registration_number = models.CharField(
        max_length=50, blank=True, db_index=True,
        help_text=(
            "Institute-assigned registration / enrolment number. Filled "
            "manually by HR and shown on the student profile."
        ),
    )

    # Identity
    student_name = models.CharField(max_length=160)
    father_name = models.CharField(max_length=160, blank=True)
    mother_name = models.CharField(max_length=160, blank=True)
    gender = models.CharField(max_length=1, choices=Gender.choices)
    dob = models.DateField()
    category = models.CharField(
        max_length=10, choices=Category.choices, default=Category.GENERAL,
    )
    study_medium = models.CharField(
        max_length=1, choices=StudyMedium.choices, default=StudyMedium.ENGLISH,
    )
    nationality = models.CharField(max_length=10, choices=Nationality.choices)
    # Government ID. Optional: overseas applicants have none, and the
    # number often arrives later than the rest of the form. Not unique —
    # a duplicate means two rows for one person, which is a data-quality
    # question for staff rather than something to block a submit on.
    aadhaar_number = models.CharField(
        max_length=12, blank=True, db_index=True, validators=[AADHAAR],
        help_text="12-digit UIDAI number, stored unformatted.",
    )
    blood_group = models.CharField(max_length=5, choices=BloodGroup.choices, blank=True)

    # Academic placement (program/campus chosen at application)
    institute = models.ForeignKey(
        "master.Institute", on_delete=models.PROTECT, related_name="students",
    )
    campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="students",
    )
    program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="students",
    )
    course = models.ForeignKey(
        "master.Course", null=True, blank=True,
        on_delete=models.PROTECT, related_name="students",
    )
    academic_year = models.ForeignKey(
        "master.AcademicYear", on_delete=models.PROTECT, related_name="students",
    )

    # Current address
    current_address = models.TextField(blank=True)
    current_city = models.ForeignKey(
        "master.City", null=True, blank=True,
        on_delete=models.PROTECT, related_name="current_students",
    )
    current_state = models.ForeignKey(
        "master.State", null=True, blank=True,
        on_delete=models.PROTECT, related_name="current_students",
    )
    current_pincode = models.CharField(max_length=10, blank=True)

    # Permanent address
    permanent_address = models.TextField(blank=True)
    permanent_city = models.ForeignKey(
        "master.City", null=True, blank=True,
        on_delete=models.PROTECT, related_name="permanent_students",
    )
    permanent_state = models.ForeignKey(
        "master.State", null=True, blank=True,
        on_delete=models.PROTECT, related_name="permanent_students",
    )
    permanent_pincode = models.CharField(max_length=10, blank=True)

    # Contacts
    student_mobile = models.CharField(max_length=15, validators=[PHONE])
    father_mobile = models.CharField(max_length=15, blank=True, validators=[PHONE])
    mother_mobile = models.CharField(max_length=15, blank=True, validators=[PHONE])
    student_email = models.EmailField()
    father_email = models.EmailField(blank=True)
    mother_email = models.EmailField(blank=True)
    institute_email = models.EmailField(
        blank=True,
        help_text="Optional institute-issued email.",
    )
    # Plain-text copy of the portal password, kept so staff can read it
    # back from the student page at any time (client decision, 2026-11-13).
    # The User row still holds the hashed password used for login.
    # Kept in sync whenever the student changes it themselves
    # (`apps.admissions.services.sync_portal_password`).
    portal_password = models.CharField(
        max_length=128, blank=True,
        help_text="Current portal password (shown to staff as-is).",
    )

    father_occupation = models.CharField(max_length=120, blank=True)
    mother_occupation = models.CharField(max_length=120, blank=True)

    # Photo
    photo = models.ImageField(upload_to=student_photo_path, blank=True, null=True)

    # Consent captured on the public application form. Stamped once, when
    # the student first ticks each box, and never cleared — the form is a
    # permanent record, and a returning student must not be asked to
    # re-agree to something they already agreed to. Also what the
    # application PDF prints as evidence of acceptance.
    declaration_accepted_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the student affirmed the declaration.",
    )
    rules_accepted_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the student accepted the rules & regulations.",
    )

    # Linkage
    user_account = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="student",
        help_text="User account used by the student to log into the student panel.",
    )
    parent_user_account = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="parent_of_student",
        help_text="User account used by the parent to log into the parent panel.",
    )
    lead_origin = models.OneToOneField(
        "leads.Lead", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="promoted_student",
        help_text="The lead this student was promoted from.",
    )

    # Audit
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="students_created",
    )
    created_on = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="students_updated",
    )
    updated_on = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_on",)
        indexes = [
            models.Index(fields=["application_form_id"]),
            models.Index(fields=["student_email"]),
            models.Index(fields=["student_mobile"]),
            models.Index(fields=["campus", "academic_year"]),
        ]

    def __str__(self):
        return f"{self.application_form_id} — {self.student_name}"


class StudentDocument(models.Model):
    """Educational background certificates + scanned IDs (PHP `extradata`)."""

    class Header(models.TextChoices):
        SSLC = "SSLC", "10th / SSLC"
        PUC = "PUC", "12th / PUC / Equivalent"
        DIPLOMA = "DIPLOMA", "Diploma"
        UG = "UG", "Undergraduate"
        PG = "PG", "Postgraduate"
        AADHAAR = "AADHAAR", "Aadhaar"
        PASSPORT = "PASSPORT", "Passport"
        PAN = "PAN", "PAN"
        PHOTO = "PHOTO", "Passport-size Photo"
        OTHER = "OTHER", "Other"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="documents",
    )
    header = models.CharField(max_length=20, choices=Header.choices)
    regno_yearpassing = models.CharField(max_length=80, blank=True)
    school_college = models.CharField(max_length=200, blank=True)
    university_board = models.CharField(max_length=200, blank=True)
    certificate_no = models.CharField(max_length=80, blank=True)
    percent_obtained = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
    )
    file = models.FileField(upload_to=student_document_path, null=True, blank=True)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="docs_uploaded",
    )
    uploaded_on = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-uploaded_on",)


class StudentRemark(models.Model):
    """Free-form admin notes attached to a student. Append-only from
    the UI — older notes stay readable so context isn't lost."""

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="remarks",
    )
    note = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="student_remarks_created",
    )
    created_on = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_on",)


class Enrollment(models.Model):
    """The "Admission" — a Student joining a Batch in a Program/Campus/Year/Sem.

    PHP enrollment_status maps roughly: 1=Pending, 2=Active, 3=Promoted,
    4=Dropped, 5=Alumni.
    """

    class Status(models.IntegerChoices):
        PENDING = 1, "Pending"
        ACTIVE = 2, "Active"
        PROMOTED = 3, "Promoted"
        DROPPED = 4, "Dropped"
        ALUMNI = 5, "Alumni"

    student = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="enrollments",
    )
    program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="enrollments",
    )
    course = models.ForeignKey(
        "master.Course", null=True, blank=True,
        on_delete=models.PROTECT, related_name="enrollments",
    )
    semester = models.ForeignKey(
        "master.Semester", on_delete=models.PROTECT, related_name="enrollments",
    )
    campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="enrollments",
    )
    batch = models.ForeignKey(
        "master.Batch", on_delete=models.PROTECT, related_name="enrollments",
    )
    academic_year = models.ForeignKey(
        "master.AcademicYear", on_delete=models.PROTECT, related_name="enrollments",
    )
    fee_template = models.ForeignKey(
        "master.FeeTemplate", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="enrollments",
        help_text="The template picked at enrolment. Several can be active "
                  "for one year/campus/program; blank means the first match.",
    )
    fee_from_schedule = models.BooleanField(
        default=False, editable=False,
        help_text="Enrolment brought over from the old ERP: what is due is "
                  "the sum of its own installments. No fee template is ever "
                  "applied, or each old semester would be charged in full.",
    )

    status = models.PositiveSmallIntegerField(
        choices=Status.choices, default=Status.PENDING,
    )
    elective_subjects = models.TextField(blank=True)

    entry_date = models.DateField(null=True, blank=True)
    entry_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="enrollments_created",
    )
    created_on = models.DateTimeField(auto_now_add=True)
    updated_on = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_on",)
        indexes = [
            models.Index(fields=["student", "status"]),
            models.Index(fields=["batch", "status"]),
            models.Index(fields=["academic_year", "status"]),
        ]

    def __str__(self):
        return f"{self.student.student_name} → {self.batch.name} (sem {self.semester.number})"


class StudentStatusChange(models.Model):
    """Drop Out / Re-activate history for a student.

    Legacy Student Search → Actions → "Drop Out" prompted for remarks, set
    `student_master.active_status = 3` and wrote the remarks to `logs`
    (includes/save.php:1208). Here lifecycle lives on Enrollment, so a
    dropout moves the live (ACTIVE / PENDING) enrollments to DROPPED and
    this row records who, when, why — and each enrollment's previous
    status so a re-activation can put it back exactly.
    """

    class Action(models.TextChoices):
        DROPOUT = "DROPOUT", "Dropout"
        REACTIVATE = "REACTIVATE", "Re-activated"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="status_changes",
    )
    action = models.CharField(max_length=12, choices=Action.choices)
    remarks = models.TextField()
    # [{"enrollment": id, "from": status, "to": status}, ...]
    enrollments = models.JSONField(default=list)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="student_status_changes",
    )
    created_on = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_on", "-id")


class BatchTransfer(models.Model):
    """One student moved from one batch to another.

    Legacy Program/Batch Transfer (academics/asave.php) overwrote the
    enrolment row and kept only the two batch ids in `student_logs`.
    The enrolment is still updated in place here — fees, attendance and
    marks stay attached to it — but this row keeps the full before/after
    placement and the reason, so the move can be read back later.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="batch_transfers",
    )
    enrollment = models.ForeignKey(
        Enrollment, on_delete=models.CASCADE, related_name="transfers",
    )

    from_batch = models.ForeignKey(
        "master.Batch", on_delete=models.PROTECT, related_name="+",
    )
    from_program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="+",
    )
    from_campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="+",
    )
    from_semester = models.ForeignKey(
        "master.Semester", on_delete=models.PROTECT, related_name="+",
    )
    from_academic_year = models.ForeignKey(
        "master.AcademicYear", on_delete=models.PROTECT, related_name="+",
    )

    to_batch = models.ForeignKey(
        "master.Batch", on_delete=models.PROTECT, related_name="+",
    )
    to_program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="+",
    )
    to_campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="+",
    )
    to_semester = models.ForeignKey(
        "master.Semester", on_delete=models.PROTECT, related_name="+",
    )
    to_academic_year = models.ForeignKey(
        "master.AcademicYear", on_delete=models.PROTECT, related_name="+",
    )

    remarks = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="batch_transfers_made",
    )
    created_on = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_on", "-id")

    def __str__(self):
        return (f"{self.student_id}: {self.from_batch_id} → "
                f"{self.to_batch_id}")
