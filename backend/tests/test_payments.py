from datetime import date, timedelta
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.payments import b2c, services
from apps.payments.models import MpesaTransaction, Payout, Wallet
from apps.tenancy.models import RentInvoice
from apps.tenancy.services import first_of_month
from apps.tenant_requests import mpesa
from tests.conftest import authed
from tests.test_tenancy import make_lease

SECRET = "test-callback-secret"


@pytest.fixture(autouse=True)
def _mpesa(settings):
    settings.MPESA_BACKEND = "mock"
    settings.PAYOUT_BACKEND = "mock"
    settings.MPESA_CALLBACK_SECRET = SECRET
    mpesa.mock_outbox.clear()
    b2c.mock_outbox.clear()


@pytest.fixture
def lease_setup(landlord, tenant, make_property, make_unit):
    unit = make_unit(make_property(landlord), label="4C", rent=24000)
    lease_id = make_lease(landlord, unit)
    invoice = RentInvoice.objects.create(
        lease_id=lease_id, period=first_of_month(date.today()), amount=24000,
        due_date=date.today() + timedelta(days=3)
    )
    return lease_id, invoice


def callback(checkout_id, code=0, amount=None, receipt="QK1234567"):
    payload = {"CheckoutRequestID": checkout_id, "ResultCode": code, "ResultDesc": "ok"}
    if code == 0:
        payload["CallbackMetadata"] = {"Item": [
            {"Name": "Amount", "Value": amount},
            {"Name": "MpesaReceiptNumber", "Value": receipt},
        ]}
    return APIClient().post(
        f"/api/v1/payments/mpesa/callback/{SECRET}/",
        {"Body": {"stkCallback": payload}},
        format="json",
    )


def test_rent_and_deposit_stk_are_disabled_until_direct_landlord_payments_exist(tenant, landlord2, lease_setup):
    lease_id, invoice = lease_setup
    tenant_api = authed(tenant)
    rent = tenant_api.post("/api/v1/payments/rent/", {"invoice": invoice.id}, format="json")
    deposit = tenant_api.post("/api/v1/payments/deposit/", {"lease": lease_id}, format="json")
    assert rent.status_code == deposit.status_code == 409
    assert rent.data["code"] == deposit.data["code"] == "DIRECT_LANDLORD_PAYMENT_REQUIRED"
    assert MpesaTransaction.objects.count() == 0
    assert mpesa.mock_outbox == []
    assert authed(landlord2).post("/api/v1/payments/rent/", {"invoice": invoice.id}, format="json").status_code == 404


def test_tenant_summary_does_not_expose_platform_shortcode(tenant, lease_setup):
    response = authed(tenant).get("/api/v1/mpesa/summary/")
    assert response.status_code == 200
    assert response.data["total"] == "24000.00"
    assert response.data["items"][0][1] == "24000.00"
    assert response.data["payment_mode"] == "direct_to_landlord_setup_required"
    assert response.data["paybill"] is None and response.data["account"] is None


def test_payout_debits_the_wallet_and_failed_one_comes_back(landlord, tenant):
    wallet = Wallet.for_user(landlord)
    services.post(wallet, 5000, "service_order_release")
    api = authed(landlord)
    assert api.post("/api/v1/wallet/payouts/", {"amount": 50}, format="json").status_code == 400
    assert api.post("/api/v1/wallet/payouts/", {"amount": 9000}, format="json").status_code == 400
    response = api.post("/api/v1/wallet/payouts/", {"amount": 2000}, format="json")
    assert response.status_code == 201
    wallet.refresh_from_db()
    assert wallet.balance == 3000
    assert authed(tenant).post("/api/v1/admin/payouts/run/").status_code == 403
    admin = _admin()
    assert authed(admin).post("/api/v1/admin/payouts/run/").data == {"sent": 1, "failed": 0}
    assert Payout.objects.get().status == "paid"
    assert b2c.mock_outbox[-1]["amount"] == 2000
    payout = services.request_payout(landlord, 1000)
    services.finish_payout(payout.originator_id, False, desc="Insufficient float")
    wallet.refresh_from_db()
    assert wallet.balance == Decimal("3000.00")
    assert Payout.objects.get(pk=payout.id).status == "failed"
    assert api.get("/api/v1/wallet/").data["balance"] == "3000.00"


def _admin():
    from apps.accounts.models import Role
    from tests.conftest import make_user
    return make_user("0711999999", Role.ADMIN)


def test_landlord_payment_destination_requires_admin_verification_before_tenant_display(
    landlord, landlord2, tenant, admin_user, lease_setup
):
    response = authed(landlord).post(
        "/api/v1/payment-destinations/",
        {
            "method": "mpesa_till",
            "label": "Main rent Till",
            "account_name": "Landlord Business",
            "account_reference": "1234567",
            "is_primary": True,
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    destination_id = response.data["id"]
    assert response.data["is_verified"] is False
    assert authed(landlord2).get("/api/v1/payment-destinations/").data["count"] == 0
    summary = authed(tenant).get("/api/v1/mpesa/summary/")
    assert summary.data["payment_destinations"] == []
    assert summary.data["payment_mode"] == "direct_to_landlord_setup_required"

    assert authed(tenant).post(
        "/api/v1/payment-destinations/",
        {"method": "mpesa_till", "label": "Bad", "account_name": "Tenant", "account_reference": "7654321"},
        format="json",
    ).status_code == 403
    verified = authed(admin_user).post(f"/api/v1/payment-destinations/{destination_id}/verify/")
    assert verified.status_code == 200 and verified.data["is_verified"] is True
    summary = authed(tenant).get("/api/v1/mpesa/summary/")
    assert summary.data["payment_mode"] == "direct_to_landlord"
    assert summary.data["payment_destinations"][0]["account_reference"] == "1234567"
    assert summary.data["payment_destinations"][0]["account_name"] == "Landlord Business"
