"""Self-appraisal keys → Faculty Feedback keys.

Client (2026-11-30): Faculty Feedback is given by the HOD on a faculty
member and read by the audit team; it is not a self-appraisal. The audit
side keys (view_all / review / edit_any / delete_any) move across to the
new names so the audit roles keep their access. `submit` and `view_own`
are NOT carried over: they sat on every Faculty login, and only the HOD
role should give feedback now — grant them to HOD from the Roles page.
The old keys are deleted, which also takes them off Faculty.

Reversing recreates the old keys with the audit grants; the dropped
Faculty grants are not restored.
"""

from django.db import migrations

MOVE = {
    "audit.self_appraisal.view_all": (
        "audit.faculty_feedback.view_all",
        "See every faculty feedback entry (audit team)"),
    "audit.self_appraisal.review": (
        "audit.faculty_feedback.review",
        "Record auditor remarks on faculty feedback"),
    "audit.self_appraisal.edit_any": (
        "audit.faculty_feedback.edit_any", "Edit anyone's faculty feedback"),
    "audit.self_appraisal.delete_any": (
        "audit.faculty_feedback.delete_any", "Delete anyone's faculty feedback"),
}
DROP = ("audit.self_appraisal.submit", "audit.self_appraisal.view_own")
NEW_ONLY = {
    "audit.faculty_feedback.submit":
        "Give quarterly feedback on a faculty member (HOD)",
    "audit.faculty_feedback.view_own": "See the faculty feedback I have given",
}


def forward(apps, schema_editor):
    Permission = apps.get_model("roles", "Permission")
    for old_key, (new_key, label) in MOVE.items():
        new, _ = Permission.objects.get_or_create(
            key=new_key, defaults={"module": "audit", "label": label})
        old = Permission.objects.filter(key=old_key).first()
        if old is not None:
            for role in old.roles.all():
                role.permissions.add(new)
            old.delete()
    Permission.objects.filter(key__in=DROP).delete()
    for key, label in NEW_ONLY.items():
        Permission.objects.get_or_create(
            key=key, defaults={"module": "audit", "label": label})


def backward(apps, schema_editor):
    Permission = apps.get_model("roles", "Permission")
    for old_key, (new_key, label) in MOVE.items():
        old, _ = Permission.objects.get_or_create(
            key=old_key, defaults={"module": "audit", "label": label})
        new = Permission.objects.filter(key=new_key).first()
        if new is not None:
            for role in new.roles.all():
                role.permissions.add(old)
            new.delete()
    Permission.objects.filter(key__in=list(NEW_ONLY)).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("roles", "0006_faculty_drop_sessions_view_all"),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
