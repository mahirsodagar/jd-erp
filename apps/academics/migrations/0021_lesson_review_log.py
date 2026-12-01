# Lesson plans (2026-12-01): staff-only, so `display_date` (student
# visibility gate) goes; new append-only LessonReviewLog timeline.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('academics', '0020_lesson_revision'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveField(
            model_name='lesson',
            name='display_date',
        ),
        migrations.CreateModel(
            name='LessonReviewLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('revision', models.PositiveIntegerField()),
                ('role', models.CharField(choices=[('AUTHOR', 'Author'), ('HOD', 'HOD'), ('MENTOR', 'P/VP/AM'), ('ADMIN', 'Admin')], max_length=8)),
                ('action', models.CharField(choices=[('SUBMITTED', 'Submitted'), ('RESUBMITTED', 'Resubmitted'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected'), ('IMPROVE', 'Needs improvement'), ('REOPENED', 'Reopened for edit')], max_length=12)),
                ('remarks', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='lesson_review_logs', to=settings.AUTH_USER_MODEL)),
                ('lesson', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='review_logs', to='academics.lesson')),
            ],
            options={
                'ordering': ('created_at', 'id'),
            },
        ),
    ]
