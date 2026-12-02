from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.properties.models import Unit, UnitStatus
from apps.tenancy.models import (
    Lease, LeaseStatus, RentalApplicationStatus, RentalBooking, RentalBookingStatus,
)


class Command(BaseCommand):
    help = "Expire unconfirmed rental reservations and safely release their units."

    def handle(self, *args, **options):
        now = timezone.now()
        expired = 0
        with transaction.atomic():
            bookings = RentalBooking.objects.select_for_update().filter(
                status=RentalBookingStatus.RESERVED, expires_at__lte=now
            ).select_related("unit")
            for booking in bookings:
                booking.status = RentalBookingStatus.EXPIRED
                booking.save(update_fields=["status", "updated_at"])
                RentalBooking.objects.filter(pk=booking.pk).values("application_id")
                RentalBooking.objects.filter(pk=booking.pk).first().application.__class__.objects.filter(
                    pk=booking.application_id
                ).update(status=RentalApplicationStatus.REJECTED)
                active_lease = Lease.objects.filter(unit=booking.unit, status=LeaseStatus.ACTIVE).exists()
                active_booking = RentalBooking.objects.filter(
                    unit=booking.unit,
                    status__in=[RentalBookingStatus.RESERVED, RentalBookingStatus.CONFIRMED],
                ).exclude(pk=booking.pk).exists()
                if not active_lease and not active_booking:
                    Unit.objects.filter(pk=booking.unit_id, status=UnitStatus.RESERVED).update(
                        status=UnitStatus.AVAILABLE
                    )
                expired += 1
        self.stdout.write(self.style.SUCCESS(f"Expired {expired} rental reservation(s)."))
