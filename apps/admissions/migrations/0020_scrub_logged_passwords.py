"""Remove plaintext passwords already copied into the audit log.

`Student.portal_password` was logged until it was excluded in apps.py, and
`User.visible_password` was logged for a few days after it was added. The
entries stay (who, when, which field); only the values are replaced.
"""

from django.db import migrations

TARGETS = (
    ("admissions", "student", "portal_password"),
    ("accounts", "user", "visible_password"),
)
REMOVED = ["[removed]", "[removed]"]


def scrub(apps, schema_editor):
    LogEntry = apps.get_model("auditlog", "LogEntry")
    db = schema_editor.connection.alias
    for app_label, model, field in TARGETS:
        entries = LogEntry.objects.using(db).filter(
            content_type__app_label=app_label,
            content_type__model=model,
            changes__has_key=field,
        ).only("pk", "changes")
        batch = []
        for entry in entries.iterator(chunk_size=500):
            if entry.changes[field] == REMOVED:
                continue
            entry.changes[field] = list(REMOVED)
            batch.append(entry)
            if len(batch) >= 500:
                LogEntry.objects.using(db).bulk_update(batch, ["changes"])
                batch = []
        if batch:
            LogEntry.objects.using(db).bulk_update(batch, ["changes"])


class Migration(migrations.Migration):

    dependencies = [
        ("admissions", "0019_enrollment_fee_from_schedule"),
        ("auditlog", "0015_alter_logentry_changes"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        # Not reversible in effect: the values are gone on purpose.
        migrations.RunPython(scrub, migrations.RunPython.noop),
    ]
