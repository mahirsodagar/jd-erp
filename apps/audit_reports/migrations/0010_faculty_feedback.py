"""Faculty Self-Appraisal → Faculty Feedback (HOD → faculty).

Client (2026-11-30): "Faculty Feedback is not self-appraisal — it is
given by the HOD to the faculty and the audit team can see the report."
Same text fields, so the table is renamed rather than replaced, and the
author (`given_by`, the HOD's employee row) is added. Uniqueness becomes
one entry per faculty per quarter per author.
"""

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("audit_reports", "0009_courseendreport_report_type"),
        ("employees", "0013_employee_is_teaching"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameModel(
            old_name="FacultySelfAppraisal",
            new_name="FacultyFeedback",
        ),
        migrations.AlterField(
            model_name="facultyfeedback",
            name="faculty",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="faculty_feedback_received",
                to="employees.employee",
            ),
        ),
        migrations.AlterField(
            model_name="facultyfeedback",
            name="auditor_reviewed_by",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="faculty_feedback_reviewed",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="facultyfeedback",
            name="submitted_by",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="faculty_feedback_submitted",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="facultyfeedback",
            name="given_by",
            field=models.ForeignKey(
                blank=True, null=True,
                help_text="The HOD who gave this feedback.",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="faculty_feedback_given",
                to="employees.employee",
            ),
        ),
        migrations.AlterUniqueTogether(
            name="facultyfeedback",
            unique_together={("faculty", "year", "quarter", "given_by")},
        ),
    ]
