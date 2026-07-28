from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0031_rename_onefit_to_pinnacle_performance'),
    ]

    operations = [
        migrations.AddField(
            model_name='profile',
            name='email_verified',
            field=models.BooleanField(
                default=True,
                help_text=(
                    'True after the user confirms ownership of their email address. '
                    'New signups set this False until verified.'
                ),
            ),
        ),
    ]
