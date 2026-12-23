from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.text import slugify
from apps.common.upload_paths import (
    campus_image_path, institute_handbook_path, institute_logo_path,
    institute_signature_path,
)


class InstituteDeletionRefused(Exception):
    """Raised when something tries to delete an Institute row."""


class InstituteQuerySet(models.QuerySet):
    def delete(self):
        raise InstituteDeletionRefused(
            "Institutes are never deleted — set is_active=False instead."
        )


class Institute(models.Model):
    """Top-level legal entity.

    An Institute owns Programs (legacy `program_master.inst_id`); it does
    NOT own Campuses. A campus hosts whichever programs are offered
    there, so a single campus can serve several institutes at once —
    reach them via `Campus.institutes`.

    **Never deleted** (user rule 2026-11-06): the two institutes are the
    legal entities every receipt, payment route and program hangs off,
    so a row can only be disabled (`is_active=False`). The API has no
    DELETE, the admin has no delete action, and both `Institute.delete`
    and `Institute.objects.delete()` refuse — a stray script can't
    cascade through programs and enrolments either.
    """

    objects = InstituteQuerySet.as_manager()

    name = models.CharField(max_length=160, unique=True)
    code = models.CharField(max_length=20, unique=True)
    logo = models.ImageField(
        upload_to=institute_logo_path, blank=True, null=True,
        help_text="Used on ID cards and printed reports.",
    )
    email_domain = models.CharField(
        max_length=120, blank=True,
        help_text=(
            "Domain used for personalised student portal emails — e.g. "
            "`jdift.in`. When blank, falls back to `<code>.in` "
            "lowercased."
        ),
    )
    # --- Letterhead ----------------------------------------------------
    # Printed on the fee receipt and the fee undertaking. Kept on the
    # institute rather than in settings because the two entities bill
    # from different addresses under different GSTINs, and finance
    # changes these without a deploy.

    class LetterheadPlacement(models.TextChoices):
        LEFT = "LEFT", "Under the logo, left-aligned"
        RIGHT = "RIGHT", "Opposite the logo, right-aligned"

    letterhead_placement = models.CharField(
        max_length=5, choices=LetterheadPlacement.choices,
        default=LetterheadPlacement.LEFT,
        help_text=(
            "Which of the two printed stationery layouts this institute "
            "uses. LEFT puts the address block under the logo and the "
            "Fee Payment Schedule footer at the left margin. RIGHT sets the "
            "address opposite the logo, the Fee Payment Schedule footer at the "
            "right margin, and — matching the printed JD School of "
            "Design receipt — right-aligns the student/father name rows "
            "and 'Issued By'."
        ),
    )
    signature = models.ImageField(
        upload_to=institute_signature_path, blank=True, null=True,
        help_text="Authorised signatory's signature. Not printed on any "
                  "document at present (the Fee Payment Schedule and receipts "
                  "are issued unsigned); kept for future letters.",
    )
    letterhead_title = models.CharField(
        max_length=80, blank=True,
        help_text="Line above the address block, e.g. 'Corporate Center'.",
    )
    address = models.TextField(
        blank=True,
        help_text="Billing address, one line per line. Printed as-is.",
    )
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    gstin = models.CharField(
        max_length=20, blank=True,
        help_text="Printed on receipts. Blank = the GSTIN line is omitted.",
    )
    payee_name = models.CharField(
        max_length=160, blank=True,
        help_text="Legal entity cheques/DDs are drawn in favour of — e.g. "
                  "'JD Educational Trust'. Blank falls back to the "
                  "institute name.",
    )
    # --- Student handbook -----------------------------------------------
    # Each institute has its own handbook (JDIFT diploma rules vs JDSD
    # degree rules differ on fees, attendance, late-fee interest, ID card
    # replacement cost...). "Send handbook" on the student page attaches
    # this file; with no file the send is refused rather than mailing a
    # body that promises an attachment it doesn't carry.
    handbook_pdf = models.FileField(
        upload_to=institute_handbook_path, blank=True, null=True,
        help_text="Student handbook PDF emailed to every student after "
                  "enrolment via 'Send handbook'.",
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        raise InstituteDeletionRefused(
            f"Institute {self.code!r} cannot be deleted — disable it instead."
        )

    @property
    def cheque_payee(self) -> str:
        return self.payee_name.strip() or self.name


class University(models.Model):
    """The degree-awarding body a Program is affiliated to.

    Normalises the free-text `Program.certification` column, whose help
    text was literally "e.g. BESTIU, BCU, JD." Note that JD is NOT a
    university — JD-certified programs have no university, which is the
    same thing both institutes' 2026 terms say in writing ("our
    institution ... does not award or confer academic degrees").
    """

    name = models.CharField(max_length=200, unique=True)
    code = models.CharField(
        max_length=20, unique=True,
        help_text="Short code as used on programs, e.g. MSBCU, BESTIU.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)
        verbose_name_plural = "Universities"

    def __str__(self):
        return f"{self.name} ({self.code})"


class State(models.Model):
    name = models.CharField(max_length=80, unique=True)
    code = models.CharField(
        max_length=4, unique=True,
        help_text="ISO-style state code (e.g. KA, GA, MH).",
    )
    is_union_territory = models.BooleanField(default=False)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class City(models.Model):
    name = models.CharField(max_length=120)
    state = models.ForeignKey(State, on_delete=models.PROTECT, related_name="cities")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)
        unique_together = (("name", "state"),)

    def __str__(self):
        return f"{self.name}, {self.state.code}"


class Campus(models.Model):
    """A physical location. Institute-agnostic, as in legacy
    `campus_master` — which stored only (campus_name, campus_shname).

    A campus belongs to no single institute: it hosts programs, and each
    program names its own institute. Use `Campus.institutes` for the set
    of institutes present at this campus.
    """

    name = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=20, unique=True, help_text="Short code, e.g. BLR, GOA.")
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    # Printed on the back of student and staff ID cards (client,
    # 2026-11-24: every centre's card must carry that centre's address)
    # and, since 2026-12-02, as the letterhead address on fee receipts
    # and the Fee Payment Schedule for students of this centre. One line
    # per row; blank falls back to the institute's corporate block
    # (`Institute.address`), which is also what the 2026 reference cards
    # were printed with.
    address = models.TextField(
        blank=True,
        help_text="Centre address, one line per row (2-3 short lines). "
                  "Printed on ID cards and as the letterhead on fee "
                  "receipts / Fee Payment Schedule. Blank prints the "
                  "institute's corporate address.",
    )
    phone = models.CharField(
        max_length=40, blank=True,
        help_text="Centre contact number printed on ID cards and the "
                  "receipt letterhead.",
    )
    gstin = models.CharField(
        max_length=20, blank=True,
        help_text="GSTIN of this centre, printed on fee receipts in place "
                  "of the institute's (e.g. the Goa registration). Blank "
                  "prints the institute's GSTIN.",
    )
    phone_alt = models.CharField(
        max_length=40, blank=True,
        help_text="Second contact number (staff cards print both).",
    )
    image = models.ImageField(
        upload_to=campus_image_path, blank=True, null=True,
        help_text="Shown on the dashboard campus cards (PHP `campus_img`).",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)
        verbose_name_plural = "Campuses"

    def __str__(self):
        return f"{self.name} ({self.code})"

    @property
    def institutes(self):
        """Institutes with at least one active program at this campus.

        Derived, not stored — the same fact legacy expressed by joining
        `program_master` on FIND_IN_SET(campus_id) and reading inst_id.
        """
        return (Institute.objects
                .filter(programs__campuses=self, programs__is_active=True)
                .distinct()
                .order_by("name"))


class Program(models.Model):
    """Academic program — the join between an Institute and its campuses.

    Ports legacy `program_master`: `institute` is inst_id, `degree` is
    degree_id, and `campuses` replaces the comma-separated campus_id
    column that was queried with FIND_IN_SET.

    This is the ONLY place the institute is recorded for academic data.
    Resolve a student's / lead's institute through their program, never
    through their campus.
    """

    class Category(models.TextChoices):
        REGULAR = "REGULAR", "Regular Course (1-4 yrs)"
        SHORT = "SHORT", "Short Course (3-11 mo)"
        NEW = "NEW", "Newly launched"

    name = models.CharField(max_length=160, unique=True)
    code = models.CharField(max_length=30, unique=True)
    institute = models.ForeignKey(
        Institute, on_delete=models.PROTECT,
        related_name="programs", null=True, blank=True,
        help_text="Owning institute (legacy `program_master.inst_id`). "
                  "Nullable only for legacy rows that could not be "
                  "backfilled — set it on every new program.",
    )
    degree = models.ForeignKey(
        "master.Degree", on_delete=models.PROTECT,
        related_name="programs", null=True, blank=True,
        help_text="Legacy `program_master.degree_id`.",
    )
    degree_type = models.CharField(
        max_length=40, blank=True,
        help_text="Free-text degree label, e.g. B.Des, M.Des, Diploma. "
                  "Kept alongside `degree` because the policy / terms "
                  "documents are picked off this string "
                  "(common.program_policies.is_diploma()) — do not drop it.",
    )
    category = models.CharField(
        max_length=10, choices=Category.choices, default=Category.REGULAR,
        db_index=True,
        help_text="Reporting / grouping only. Lead assignment rotates over "
                  "all counsellors regardless of category.",
    )
    university = models.ForeignKey(
        "master.University", on_delete=models.PROTECT,
        related_name="programs", null=True, blank=True,
        help_text="Degree-awarding body. Null for JD-certified programs, "
                  "which no university confers.",
    )
    certification = models.CharField(
        max_length=20, blank=True,
        help_text="Legacy free-text affiliation code (BESTIU, BCU, JD). "
                  "Superseded by `university`; kept because existing rows "
                  "and reports still read it.",
    )
    duration_months = models.PositiveSmallIntegerField(null=True, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    id_card_affiliation = models.CharField(
        max_length=120, blank=True,
        help_text="Affiliation line printed on the student ID card, e.g. "
                  "\"Affiliated to Dr. MS Bengaluru City University\". "
                  "Blank prints nothing.",
    )

    campuses = models.ManyToManyField(
        Campus, related_name="programs", blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return f"{self.name} ({self.code})"


class AcademicYear(models.Model):
    """e.g. 2026-27. Most reports filter by this."""

    code = models.CharField(max_length=10, unique=True, help_text="e.g. 26-27")
    full_name = models.CharField(max_length=20, blank=True, help_text="e.g. 2026-2027")
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ("-start_date",)

    def __str__(self):
        return self.full_name or self.code


class Course(models.Model):
    """A PROGRAM YEAR — one year of a Program, spanning its semesters.

    This is legacy `course_master`, whose screen is titled "Add Program
    year" (masters/course.php:83): `course_name` is the year's label
    ("Year 1"), `program_id` its program, and `sem_id` a COMMA-SEPARATED
    list of the semester numbers the year covers. PHP resolved the year
    for a semester with:

        SELECT * FROM course_master
        WHERE FIND_IN_SET(<sem>, sem_id) AND program_id = <program>

    `semesters` below is that CSV, normalised. The model keeps the name
    `Course` because Student.course, Enrollment.course and
    FeeTemplate.course all point at it; everything user-facing says
    "Program year".
    """

    name = models.CharField(
        max_length=160,
        help_text='Year label, e.g. "Year 1" (legacy `course_name`).',
    )
    code = models.CharField(max_length=30, unique=True)
    program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="courses",
    )
    semesters = models.ManyToManyField(
        "master.Semester", related_name="courses", blank=True,
        help_text="Semesters this year covers — the normalised form of "
                  "legacy `course_master.sem_id`, which held them as a "
                  "comma-separated list queried with FIND_IN_SET.",
    )
    duration_months = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)
        unique_together = (("name", "program"),)
        verbose_name = "Program year"
        verbose_name_plural = "Program years"

    def __str__(self):
        return f"{self.name} ({self.code})"

    @classmethod
    def for_semester(cls, *, program, semester):
        """The program year covering `semester`, or None.

        Django equivalent of the PHP FIND_IN_SET lookup above. Returns
        the first match — legacy allowed several rows to claim the same
        semester and simply took them in id order.
        """
        return (cls.objects
                .filter(program=program, semesters=semester, is_active=True)
                .order_by("pk")
                .first())


class Degree(models.Model):
    """UG / PG / Diploma / Certificate."""

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class Semester(models.Model):
    """Sem 1..N *of one Program*.

    Semesters used to be global — a single "Semester 1" row shared by
    every program — which is why `Course.semesters` and
    `CurriculumMapping` both had to re-state the program alongside it.
    Each program now owns its own numbered set, so a semester implies
    its program.
    """

    program = models.ForeignKey(
        "master.Program", on_delete=models.CASCADE,
        related_name="semesters", null=True, blank=True,
        help_text="Owning program. Nullable only for rows that predate "
                  "this field — set it on every new semester.",
    )
    name = models.CharField(max_length=40, help_text="e.g. Semester 1")
    number = models.PositiveSmallIntegerField()
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("program", "number")
        constraints = [
            models.UniqueConstraint(
                fields=["program", "number"],
                name="uniq_semester_program_number",
            ),
            models.UniqueConstraint(
                fields=["program", "name"],
                name="uniq_semester_program_name",
            ),
        ]

    def __str__(self):
        if self.program_id:
            return f"{self.name} ({self.program.code})"
        return self.name


class Batch(models.Model):
    """Cohort: students who started together at a campus in a program/year."""

    name = models.CharField(max_length=120)
    short_name = models.CharField(max_length=30, blank=True)
    program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="batches",
    )
    campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="batches",
    )
    academic_year = models.ForeignKey(
        AcademicYear, on_delete=models.PROTECT, related_name="batches",
    )
    start_semester = models.ForeignKey(
        "master.Semester", on_delete=models.PROTECT,
        related_name="batches_starting", null=True, blank=True,
        help_text="Semester this cohort ENTERS at. Informational only — "
                  "a batch persists across semesters, and a student's "
                  "current semester lives on their Enrollment, which is "
                  "what promotion advances.",
    )
    mentor = models.ForeignKey(
        "employees.Employee", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="mentored_batches",
        help_text="Class / batch mentor.",
    )
    feedback_link = models.URLField(blank=True)
    feedback_link_enabled = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        unique_together = (("name", "program", "campus", "academic_year"),)

    def __str__(self):
        return f"{self.name} — {self.campus.code} {self.academic_year.code}"


class Subject(models.Model):
    """Taught entity, belonging to one (Program, Semester).

    Ports legacy `subject_master`, whose columns are
    `subject_name, subject_code, credits, program_id, sem_id, iselective`.
    The timetable's subject dropdown filters on exactly this pair, as
    the PHP schedule screen did:

        select * from subject_master
        where program_id = <program> and sem_id = <sem>

    `CurriculumMapping` (legacy `instur_program_sem_sub`) is the separate,
    additional table that adds the INSTRUCTOR dimension — who teaches a
    subject. It does not replace these two fields; PHP carried both.
    """

    name = models.CharField(max_length=160)
    code = models.CharField(max_length=30, unique=True)
    program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT,
        related_name="subjects", null=True, blank=True,
        help_text="Legacy `subject_master.program_id`. Nullable only for "
                  "rows created before this field existed — set it on "
                  "every new subject.",
    )
    semester = models.ForeignKey(
        "master.Semester", on_delete=models.PROTECT,
        related_name="subjects", null=True, blank=True,
        help_text="Legacy `subject_master.sem_id`.",
    )
    credits = models.PositiveSmallIntegerField(null=True, blank=True)
    is_elective = models.BooleanField(
        default=False,
        help_text="Legacy `subject_master.iselective`. Elective subjects "
                  "may share one timetable slot with other electives, and "
                  "their attendance roster is limited to the students who "
                  "chose them (Enrollment.elective_subjects).",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return f"{self.name} ({self.code})"


class CurriculumMapping(models.Model):
    """Which Subject is taught in which (Program, Semester), and by whom.

    Ports legacy `instur_program_sem_sub` — the table the PHP subject
    dropdowns filtered on (`where program_id=... and instur_id=...`).

    `instructor` is nullable so the same table serves both jobs: rows
    without one describe the curriculum (this subject belongs to this
    program/semester), rows with one also record the teaching
    assignment. Legacy always set it.
    """

    program = models.ForeignKey(
        "master.Program", on_delete=models.CASCADE,
        related_name="curriculum",
    )
    semester = models.ForeignKey(
        "master.Semester", on_delete=models.PROTECT,
        related_name="curriculum",
    )
    subject = models.ForeignKey(
        "master.Subject", on_delete=models.PROTECT,
        related_name="curriculum",
    )
    instructor = models.ForeignKey(
        "employees.Employee", on_delete=models.SET_NULL,
        related_name="curriculum", null=True, blank=True,
        help_text="Legacy `instur_id`. Null = curriculum row only.",
    )

    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="curriculum_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("program", "semester__number", "subject__name")
        verbose_name = "Curriculum mapping"
        verbose_name_plural = "Curriculum mappings"
        constraints = [
            models.UniqueConstraint(
                fields=["program", "semester", "subject", "instructor"],
                condition=models.Q(instructor__isnull=False),
                name="uniq_curriculum_prog_sem_sub_instr",
            ),
            # NULLs compare as distinct in SQL, so the constraint above
            # would not stop duplicate curriculum-only rows. Cover them
            # with a partial unique index of their own.
            models.UniqueConstraint(
                fields=["program", "semester", "subject"],
                condition=models.Q(instructor__isnull=True),
                name="uniq_curriculum_prog_sem_sub_noinstr",
            ),
        ]
        indexes = [
            models.Index(fields=["program", "semester"]),
            models.Index(fields=["instructor", "program"]),
        ]

    def __str__(self):
        who = self.instructor_id or "—"
        return f"{self.program.code} S{self.semester.number} {self.subject.code} ({who})"


class Classroom(models.Model):
    """Physical room. Per-campus."""

    name = models.CharField(max_length=80)
    code = models.CharField(max_length=20)
    campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="classrooms",
    )
    capacity = models.PositiveSmallIntegerField(null=True, blank=True)
    description = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("campus", "name")
        unique_together = (("code", "campus"),)

    def __str__(self):
        return f"{self.name} ({self.campus.code})"


class TimeSlot(models.Model):
    """Reusable time blocks for scheduling, shared across academic
    years. They were per-year until 2026-11-23; the client did not want
    to re-create the same slots every year.

    Since 2026-12-23 each slot belongs to a campus, and Publish
    Timetable offers only the picked campus's slots. A slot with no
    campus (those made before then) is offered at every campus until
    someone assigns it one."""

    label = models.CharField(max_length=40,
                             help_text="e.g. Slot 1, Forenoon")
    campus = models.ForeignKey(
        "master.Campus", null=True, blank=True, on_delete=models.PROTECT,
        related_name="time_slots",
        help_text="Blank = offered at every campus (slots made before "
                  "time slots were per campus).",
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ("sort_order", "start_time")
        constraints = [
            models.UniqueConstraint(
                fields=("campus", "label"), name="timeslot_label_per_campus",
            ),
            models.UniqueConstraint(
                fields=("label",), condition=models.Q(campus__isnull=True),
                name="timeslot_label_unique_no_campus",
            ),
        ]

    def __str__(self):
        # `start_time` / `end_time` may be a `datetime.time` (loaded
        # from DB) or a plain string (just-assigned). Coerce safely.
        return f"{self.label} ({self.start_time}-{self.end_time})"


class FeeTemplate(models.Model):
    """Fee structure for an enrollment context (PHP `fee_master`).

    Keyed on (academic_year, campus, program). The template holds the
    headline numbers; per-student installments + receipts live in the
    `fees` app.
    """

    name = models.CharField(max_length=200)
    academic_year = models.ForeignKey(
        "master.AcademicYear", on_delete=models.PROTECT, related_name="fee_templates",
    )
    campus = models.ForeignKey(
        "master.Campus", on_delete=models.PROTECT, related_name="fee_templates",
    )
    program = models.ForeignKey(
        "master.Program", on_delete=models.PROTECT, related_name="fee_templates",
    )
    course = models.ForeignKey(
        "master.Course", null=True, blank=True,
        on_delete=models.PROTECT, related_name="fee_templates",
        help_text="Optional — leave blank for program-wide fee.",
    )

    application_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0,
        help_text="One-time non-refundable fee at application time.",
    )
    course_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0,
        help_text="Tuition / course fee for the period.",
    )
    registration_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("10000.00"),
        help_text="Mandatory yearly registration charge, CARVED OUT of "
                  "total_fee (not added on top) — it is part of the course "
                  "fee, scheduled as its own installment and payable in "
                  "full every academic year. Concessions cannot reduce it. "
                  "Set to 0 to disable for this template.",
    )
    other_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0,
        help_text="Misc fees (uniform, transport, etc.).",
    )
    total_fee = models.DecimalField(
        max_digits=10, decimal_places=2,
        help_text="The sum payable. Stored explicitly (not computed) "
                  "so admins can override after concessions/discounts.",
    )

    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-academic_year__start_date", "campus", "program")
        indexes = [
            models.Index(fields=["academic_year", "campus", "program"]),
        ]

    def __str__(self):
        return self.name


class LeadSource(models.Model):
    """Master list of where a lead came from (Website, Walk-in, etc.).
    Admin-managed so values can be added/disabled without code changes.
    """

    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ("sort_order", "name")

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name
