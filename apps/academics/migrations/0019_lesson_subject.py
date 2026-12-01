# Lesson plans: free-text "Unit" replaced by a Subject picker (2026-12-01).
# `unit` stays as the legacy title of rows created before this change.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('academics', '0018_alter_assignment_attachment_alter_assignment_image_and_more'),
        ('master', '0030_alter_campus_image_alter_institute_handbook_pdf_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='lesson',
            name='subject',
            field=models.ForeignKey(
                blank=True,
                help_text="Subject this plan covers; from the batch's program.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='lessons',
                to='master.subject',
            ),
        ),
        migrations.AlterField(
            model_name='lesson',
            name='unit',
            field=models.CharField(
                blank=True,
                help_text='Legacy free-text title; superseded by `subject`.',
                max_length=200,
            ),
        ),
    ]
