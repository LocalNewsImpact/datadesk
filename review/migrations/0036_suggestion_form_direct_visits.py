from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("review", "0035_suggestion_form_wording"),
    ]

    operations = [
        migrations.AddField(
            model_name="suggestionform",
            name="direct_visits",
            field=models.BooleanField(default=False),
        ),
    ]
