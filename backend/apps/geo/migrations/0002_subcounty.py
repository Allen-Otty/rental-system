# Generated for explicit administrative sub-counties.
from django.contrib.gis.db import models as gis_models
import django.contrib.gis.db.models.fields
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("geo", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="SubCounty",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(blank=True, db_index=True, max_length=10)),
                ("name", models.CharField(max_length=100)),
                ("geom", django.contrib.gis.db.models.fields.MultiPolygonField(blank=True, null=True, srid=4326)),
                ("county", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="subcounties", to="geo.county")),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.AddConstraint(
            model_name="subcounty",
            constraint=models.UniqueConstraint(fields=("county", "name"), name="uniq_subcounty_per_county"),
        ),
        migrations.AddField(
            model_name="ward",
            name="subcounty",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="wards", to="geo.subcounty"),
        ),
    ]
