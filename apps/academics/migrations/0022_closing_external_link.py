# Closing Report "External link" section (2026-12-06): batch-level
# Visits / Workshops / Display text-or-link fields above Awards & Portfolio.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('academics', '0021_lesson_review_log'),
        ('master', '0031_campus_gstin_letterhead'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ClosingExternalLink',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('visits', models.TextField(blank=True)),
                ('workshops', models.TextField(blank=True)),
                ('display', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('batch', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='closing_external_link', to='master.batch')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='closing_external_links_created', to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
