"""Change history of one student, read from django-auditlog.

Nothing extra is stored: the log already records every save on these
models. This module gathers the rows that belong to a student and turns
raw values (ids, choice codes, UTC strings) into text staff can read.
"""

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from auditlog.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.db.models import Q

from apps.academics.models import Certificate
from apps.fees.models import Concession, FeeReceipt, Installment, OtherFee
from apps.fees.services.pdf import user_display_name

from .models import Enrollment, Student, StudentDocument
from .permissions import has_perm
from .serializers import StudentDetailSerializer

IST = ZoneInfo("Asia/Kolkata")
MAX_TEXT = 300

#: category -> (label, keys the viewer needs, models). The keys are the
#: ones that open the same section on the student page.
CATEGORIES = {
    "details": ("Student details", (), (Student,)),
    "documents": (
        "Documents", ("admissions.document.view",), (StudentDocument,)),
    "enrollments": (
        "Enrollments", ("admissions.enrollment.view",), (Enrollment,)),
    "fees": (
        "Fees", ("admissions.student.view_fees", "fees.receipt.view"),
        (Installment, OtherFee, FeeReceipt, Concession)),
    "certificates": (
        "Certificates", ("academics.certificate.view_all",), (Certificate,)),
}
CATEGORY_OF = {m: key for key, (_, _, ms) in CATEGORIES.items() for m in ms}

MODEL_LABELS = {
    Student: "Student record",
    StudentDocument: "Document",
    Enrollment: "Enrollment",
    Installment: "Installment",
    OtherFee: "Other fee",
    FeeReceipt: "Fee receipt",
    Concession: "Concession",
    Certificate: "Certificate",
}

ACTIONS = {
    LogEntry.Action.CREATE: "added",
    LogEntry.Action.UPDATE: "changed",
    LogEntry.Action.DELETE: "deleted",
}

#: Bookkeeping columns: the row itself already says who and when.
HIDDEN_FIELDS = {
    "id", "created_by", "created_on", "created_at", "updated_by",
    "updated_on", "updated_at", "entry_user", "uploaded_by", "uploaded_on",
    "received_by", "cancelled_by", "cancelled_on", "requested_by",
    "requested_on", "approver", "decided_on", "issued_by", "issued_at",
    "snapshot", "fee_from_schedule",
}

#: Changes logged before the actor was recorded still name the person in
#: one of these columns, when that column was part of the change.
ACTOR_FIELDS = (
    "updated_by", "cancelled_by", "approver", "issued_by", "received_by",
    "created_by", "entry_user", "uploaded_by", "requested_by",
)

SENSITIVE_FIELDS = frozenset(StudentDetailSerializer.SENSITIVE_FIELDS)
#: Never shown to anyone. No longer logged; rows from before that keep the
#: field name with its value removed (admissions.0020).
SECRET_FIELDS = frozenset({"portal_password"})

FIELD_LABELS = {
    "course": "Program year",
    "dob": "Date of birth",
    "sgst": "SGST", "cgst": "CGST", "igst": "IGST",
    "user_account": "Portal account",
    "parent_user_account": "Parent portal account",
    "lead_origin": "Lead",
    "regno_yearpassing": "Reg. no / year of passing",
    "instrument_ref": "Payment reference",
}


def visible_categories(user):
    return [
        {"key": key, "label": label}
        for key, (label, perms, _) in CATEGORIES.items()
        if all(has_perm(user, p) for p in perms)
    ]


def _deleted_ids(model, fk, parent_ids):
    """Ids of deleted `model` rows whose `fk` was one of `parent_ids`."""
    match = Q()
    for pk in parent_ids:
        match |= Q(**{f"changes__{fk}__0": str(pk)})
    if not match:
        return set()
    return set(
        LogEntry.objects.filter(
            match, content_type=ContentType.objects.get_for_model(model),
            action=LogEntry.Action.DELETE,
        ).values_list("object_id", flat=True)
    )


def _is_noise(entry):
    """An update that only touched bookkeeping columns."""
    return (
        entry.action == LogEntry.Action.UPDATE
        and not set(entry.changes or {}) - HIDDEN_FIELDS
    )


def student_history(student, user, category=None):
    """Log entries for `student` that `user` may see, newest first."""
    allowed = {c["key"] for c in visible_categories(user)}
    if category:
        allowed &= {category}

    enrollment_ids = set(student.enrollments.values_list("pk", flat=True))
    enrollment_ids |= _deleted_ids(Enrollment, "student", [student.pk])

    match = Q()
    for model, key in CATEGORY_OF.items():
        if key not in allowed:
            continue
        if model is Student:
            ids = {student.pk}
        elif model is Enrollment:
            ids = enrollment_ids
        else:
            # Certificate has both columns; `student` is the owner.
            if model in (StudentDocument, Certificate):
                fk, parents = "student", [student.pk]
            else:
                fk, parents = "enrollment", enrollment_ids
            ids = set(model.objects.filter(
                **{f"{fk}__in": parents}).values_list("pk", flat=True))
            ids |= _deleted_ids(model, fk, parents)
        if ids:
            match |= Q(
                content_type=ContentType.objects.get_for_model(model),
                object_id__in=ids,
            )
    if not match:
        return []
    # One student has at most a few hundred rows, so the noise is dropped
    # here and the page count stays right.
    return [
        e for e in LogEntry.objects.filter(
            # Ids can be handed out again after a reset: rows older than
            # the record belong to somebody else.
            match, timestamp__gte=student.created_on)
        .select_related("content_type", "actor", "actor__employee")
        .order_by("-timestamp", "-pk")
        if not _is_noise(e)
    ]


def _field(model, name):
    try:
        return model._meta.get_field(name)
    except FieldDoesNotExist:
        return None


def _is_blank(raw):
    return raw is None or raw in ("", "None")


def _collect_fk_ids(entries):
    """{related model: ids} for every FK value the page will print."""
    wanted = {get_user_model(): set()}
    for e in entries:
        model = e.content_type.model_class()
        for name, pair in (e.changes or {}).items():
            field = _field(model, name)
            if not isinstance(field, models.ForeignKey):
                continue
            wanted.setdefault(field.related_model, set()).update(
                int(v) for v in pair if str(v).isdigit())
    return wanted


def _load_names(entries):
    names = {}
    for model, ids in _collect_fk_ids(entries).items():
        rows = model._default_manager.filter(pk__in=ids)
        if model is get_user_model():
            rows = rows.select_related("employee")
        for row in rows:
            if model is get_user_model():
                text = user_display_name(row)
            else:
                text = getattr(row, "receipt_no", "") or str(row)
            names[(model, str(row.pk))] = text
    return names


def _display(field, raw, names):
    if _is_blank(raw):
        return ""
    raw = str(raw)
    if field is None:
        return raw[:MAX_TEXT]
    if isinstance(field, models.ForeignKey):
        if not raw.isdigit():
            return raw[:MAX_TEXT]
        return names.get((field.related_model, raw), f"#{raw} (deleted)")
    if field.choices:
        return next(
            (str(label) for value, label in field.flatchoices
             if str(value) == raw), raw)
    if isinstance(field, models.BooleanField):
        return {"True": "Yes", "False": "No"}.get(raw, raw)
    try:
        if isinstance(field, models.DateTimeField):
            # auditlog stores datetimes as naive UTC.
            at = datetime.fromisoformat(raw)
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            return at.astimezone(IST).strftime("%d-%m-%y, %I:%M %p")
        if isinstance(field, models.DateField):
            return date.fromisoformat(raw).strftime("%d-%m-%y")
    except ValueError:
        return raw
    if isinstance(field, models.FileField):
        return raw.rsplit("/", 1)[-1]
    return raw[:MAX_TEXT] + ("…" if len(raw) > MAX_TEXT else "")


def _label(field, name):
    if name in FIELD_LABELS:
        return FIELD_LABELS[name]
    text = str(field.verbose_name) if field is not None else name
    return text.replace("_", " ").capitalize()


def _changes(entry, model, names, sensitive):
    rows = []
    for name, pair in (entry.changes or {}).items():
        if name in HIDDEN_FIELDS or not isinstance(pair, (list, tuple)):
            continue
        field = _field(model, name)
        hidden = name in SECRET_FIELDS or (
            model is Student and name in SENSITIVE_FIELDS and not sensitive)
        rows.append({
            "field": name,
            "label": _label(field, name),
            "old": "" if hidden else _display(field, pair[0], names),
            "new": "" if hidden else _display(field, pair[1], names),
            "hidden": hidden,
        })
    return sorted(rows, key=lambda r: r["label"])


def _summary(entry, model, names):
    """Which row it was, when the student has several of them."""
    if model is Student:
        return ""
    if model in (StudentDocument, Certificate):
        name = "header" if model is StudentDocument else "type"
        pair = (entry.changes or {}).get(name)
        if pair:
            raw = pair[0] if _is_blank(pair[1]) else pair[1]
        else:
            raw = model.objects.filter(
                pk=entry.object_id).values_list(name, flat=True).first()
        return _display(_field(model, name), raw, names)
    if model is Enrollment:
        # "Name → batch (sem n)": the student's name is on the page already.
        return entry.object_repr.split(" → ", 1)[-1]
    return entry.object_repr


def _actor_name(entry, student, names):
    actor = entry.actor
    if actor is not None:
        name = user_display_name(actor)
        if actor.pk == student.user_account_id:
            return f"{name} (student)"
        if actor.pk == student.parent_user_account_id:
            return f"{name} (parent)"
        return name
    for field in ACTOR_FIELDS:
        pair = (entry.changes or {}).get(field)
        if pair and not _is_blank(pair[1]):
            return names.get((get_user_model(), str(pair[1])), "")
    return ""


def history_rows(entries, student, user):
    """JSON rows for one page of `student_history`."""
    names = _load_names(entries)
    sensitive = has_perm(user, "admissions.student.view_sensitive")
    rows = []
    for e in entries:
        model = e.content_type.model_class()
        rows.append({
            "id": e.pk,
            "category": CATEGORY_OF[model],
            "category_label": CATEGORIES[CATEGORY_OF[model]][0],
            "title": f"{MODEL_LABELS[model]} {ACTIONS.get(e.action, 'changed')}",
            "summary": _summary(e, model, names),
            "actor_name": _actor_name(e, student, names),
            "timestamp": e.timestamp,
            # A new or deleted row lists every column; the summary says it.
            "changes": (
                _changes(e, model, names, sensitive)
                if e.action == LogEntry.Action.UPDATE else []),
        })
    return rows
