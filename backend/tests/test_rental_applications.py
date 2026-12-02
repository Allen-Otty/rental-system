from datetime import date, timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.properties.models import UnitStatus
from apps.tenancy.models import RentalApplication, RentalBooking
from tests.conftest import authed
from tests.test_tenancy import make_lease

pytestmark = pytest.mark.django_db


def application_payload(unit):
    return {
        "unit": unit.id,
        "message": "I would like to rent this home.",
        "employment_status": "Employed",
        "monthly_income": "65000.00",
        "occupants": 2,
        "move_in_date": (date.today() + timedelta(days=14)).isoformat(),
        "terms_accepted": True,
    }


def test_tenant_applies_landlord_reviews_and_reservation_converts_to_lease(
    tenant, landlord, landlord2, make_property, make_unit
):
    landlord.landlord_verified = True
    landlord.save()
    unit = make_unit(make_property(landlord), "A-04", rent=24000)
    tenant_api = authed(tenant)
    response = tenant_api.post("/api/v1/applications/", application_payload(unit), format="json")
    assert response.status_code == 201, response.data
    application_id = response.data["id"]
    assert response.data["status"] == "submitted"
    assert response.data["applicant_phone"] == tenant.phone

    duplicate = tenant_api.post("/api/v1/applications/", application_payload(unit), format="json")
    assert duplicate.status_code == 400
    assert authed(landlord2).get(f"/api/v1/applications/{application_id}/").status_code == 404

    manager = authed(landlord)
    review = manager.post(
        f"/api/v1/applications/{application_id}/review/",
        {"status": "under_review", "landlord_note": "Checking details"},
        format="json",
    )
    assert review.status_code == 200 and review.data["status"] == "under_review"

    approved = manager.post(
        f"/api/v1/applications/{application_id}/review/",
        {"status": "approved", "landlord_note": "Approved"},
        format="json",
    )
    assert approved.status_code == 200, approved.data
    booking_id = approved.data["booking"]["id"]
    assert approved.data["booking"]["status"] == "reserved"
    unit.refresh_from_db()
    assert unit.status == UnitStatus.RESERVED

    confirmed = tenant_api.post(f"/api/v1/rental-bookings/{booking_id}/confirm/")
    assert confirmed.status_code == 200 and confirmed.data["status"] == "confirmed"
    lease_id = make_lease(landlord, unit)
    booking = RentalBooking.objects.get(pk=booking_id)
    assert booking.status == "converted"
    unit.refresh_from_db()
    assert unit.status == UnitStatus.OCCUPIED


def test_application_requires_terms_and_future_move_in(tenant, landlord, make_property, make_unit):
    landlord.landlord_verified = True
    landlord.save()
    unit = make_unit(make_property(landlord), "A-05")
    payload = application_payload(unit)
    payload["terms_accepted"] = False
    assert authed(tenant).post("/api/v1/applications/", payload, format="json").status_code == 400
    payload["terms_accepted"] = True
    payload["move_in_date"] = (date.today() - timedelta(days=1)).isoformat()
    assert authed(tenant).post("/api/v1/applications/", payload, format="json").status_code == 400


def test_tenant_can_cancel_reservation_and_unit_returns_to_available(
    tenant, landlord, make_property, make_unit
):
    landlord.landlord_verified = True
    landlord.save()
    unit = make_unit(make_property(landlord), "A-06")
    created = authed(tenant).post("/api/v1/applications/", application_payload(unit), format="json")
    app_id = created.data["id"]
    approved = authed(landlord).post(
        f"/api/v1/applications/{app_id}/review/", {"status": "approved"}, format="json"
    )
    booking_id = approved.data["booking"]["id"]
    cancelled = authed(tenant).post(f"/api/v1/rental-bookings/{booking_id}/cancel/")
    assert cancelled.status_code == 200
    unit.refresh_from_db()
    assert unit.status == UnitStatus.AVAILABLE
    assert RentalApplication.objects.get(pk=app_id).status == "withdrawn"


def test_expired_unconfirmed_reservations_release_the_unit(
    tenant, landlord, make_property, make_unit
):
    landlord.landlord_verified = True
    landlord.save()
    unit = make_unit(make_property(landlord), "A-07")
    created = authed(tenant).post("/api/v1/applications/", application_payload(unit), format="json")
    approved = authed(landlord).post(
        f"/api/v1/applications/{created.data['id']}/review/", {"status": "approved"}, format="json"
    )
    booking = RentalBooking.objects.get(pk=approved.data["booking"]["id"])
    booking.expires_at = timezone.now() - timedelta(minutes=1)
    booking.save(update_fields=["expires_at"])
    call_command("expire_bookings")
    booking.refresh_from_db()
    unit.refresh_from_db()
    assert booking.status == "expired"
    assert unit.status == UnitStatus.AVAILABLE
    assert RentalApplication.objects.get(pk=created.data["id"]).status == "rejected"
