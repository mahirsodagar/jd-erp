"""Admin review marker on 0-Hour and Batch-mentor reports (2026-12-02).

Client: the dashboard should show admins how many filled reports are
waiting for their review. Module end and Faculty Feedback already carry
a review state; these two did not, so each gains reviewed_at /
reviewed_by / review_remarks. Daily reports are out of scope on purpose.
"""

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("audit_reports", "0010_faculty_feedback"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="batchmentorreport",
            name="reviewed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="batchmentorreport",
            name="reviewed_by",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="batch_mentor_reviews",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="batchmentorreport",
            name="review_remarks",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="zerohourreport",
            name="reviewed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="zerohourreport",
            name="reviewed_by",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="zero_hour_reviews",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="zerohourreport",
            name="review_remarks",
            field=models.TextField(blank=True),
        ),
    ]
