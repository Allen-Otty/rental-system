# Generated for rental applications and time-limited reservations.
import apps.tenancy.models
import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0001_initial"),
        ("properties", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="RentalApplication",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("message", models.TextField(blank=True, max_length=1500)),
                ("employment_status", models.CharField(blank=True, max_length=60)),
                ("monthly_income", models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ("occupants", models.PositiveSmallIntegerField(default=1, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(20)])),
                ("move_in_date", models.DateField()),
                ("terms_accepted", models.BooleanField(default=False)),
                ("status", models.CharField(choices=[("submitted", "Submitted"), ("under_review", "Under review"), ("approved", "Approved"), ("rejected", "Rejected"), ("withdrawn", "Withdrawn")], db_index=True, default="submitted", max_length=12)),
                ("landlord_note", models.TextField(blank=True, max_length=1500)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("applicant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rental_applications", to=settings.AUTH_USER_MODEL)),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="reviewed_rental_applications", to=settings.AUTH_USER_MODEL)),
                ("unit", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="applications", to="properties.unit")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddConstraint(
            model_name="rentalapplication",
            constraint=models.UniqueConstraint(condition=models.Q(("status__in", ["submitted", "under_review", "approved"])), fields=("unit", "applicant"), name="one_active_rental_application_per_tenant_unit"),
        ),
        migrations.CreateModel(
            name="RentalBooking",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("agreed_rent", models.DecimalField(decimal_places=2, max_digits=10, validators=[django.core.validators.MinValueValidator(1)])),
                ("deposit_amount", models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                ("expires_at", models.DateTimeField(db_index=True, default=apps.tenancy.models._booking_expiry)),
                ("status", models.CharField(choices=[("reserved", "Reserved"), ("confirmed", "Confirmed by tenant"), ("cancelled", "Cancelled"), ("expired", "Expired"), ("converted", "Converted to tenancy")], db_index=True, default="reserved", max_length=12)),
                ("confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("application", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="booking", to="tenancy.rentalapplication")),
                ("landlord", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="landlord_rental_bookings", to=settings.AUTH_USER_MODEL)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rental_bookings", to=settings.AUTH_USER_MODEL)),
                ("unit", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rental_bookings", to="properties.unit")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddConstraint(
            model_name="rentalbooking",
            constraint=models.UniqueConstraint(condition=models.Q(("status__in", ["reserved", "confirmed"])), fields=("unit",), name="one_active_booking_per_unit"),
        ),
    ]
