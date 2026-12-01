# Lesson plans: resubmission tracking (2026-12-01). `revision` counts how
# many times the author sent the plan for review; `resubmitted_at` is the
# last time an edit reset the reviews.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('academics', '0019_lesson_subject'),
    ]

    operations = [
        migrations.AddField(
            model_name='lesson',
            name='revision',
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name='lesson',
            name='resubmitted_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
