# Generated for explicit property and saved-search sub-county relationships.
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("geo", "0002_subcounty"),
        ("properties", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="property",
            name="subcounty",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="properties", to="geo.subcounty"),
        ),
        migrations.AddField(
            model_name="savedsearch",
            name="subcounty",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="+", to="geo.subcounty"),
        ),
        migrations.AlterField(
            model_name="savedsearch",
            name="kind",
            field=models.CharField(choices=[("radius", "Around a point"), ("area", "County / sub-county / constituency / ward"), ("polygon", "Drawn area")], max_length=12),
        ),
    ]
