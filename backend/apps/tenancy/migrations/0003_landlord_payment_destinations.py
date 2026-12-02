# Generated for verified landlord-owned payment destinations.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0002_rental_applications_bookings"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LandlordPaymentDestination",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("method", models.CharField(choices=[("mpesa_till", "M-Pesa Till"), ("mpesa_paybill", "M-Pesa Paybill"), ("bank", "Bank transfer")], max_length=16)),
                ("label", models.CharField(max_length=80)),
                ("account_name", models.CharField(max_length=120)),
                ("account_reference", models.CharField(max_length=64)),
                ("paybill_account", models.CharField(blank=True, max_length=64)),
                ("bank_name", models.CharField(blank=True, max_length=100)),
                ("phone_number", models.CharField(blank=True, max_length=16)),
                ("instructions", models.CharField(blank=True, max_length=300)),
                ("is_primary", models.BooleanField(default=False)),
                ("is_active", models.BooleanField(default=True)),
                ("is_verified", models.BooleanField(db_index=True, default=False)),
                ("verified_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("landlord", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="payment_destinations", to=settings.AUTH_USER_MODEL)),
                ("verified_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="verified_payment_destinations", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-is_primary", "label"]},
        ),
        migrations.AddConstraint(
            model_name="landlordpaymentdestination",
            constraint=models.UniqueConstraint(fields=("landlord", "method", "account_reference"), name="unique_landlord_payment_destination"),
        ),
        migrations.AddConstraint(
            model_name="landlordpaymentdestination",
            constraint=models.UniqueConstraint(condition=models.Q(("is_primary", True)), fields=("landlord",), name="one_primary_payment_destination_per_landlord"),
        ),
    ]
