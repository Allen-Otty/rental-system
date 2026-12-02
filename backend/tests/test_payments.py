from datetime import date, timedelta
from decimal import Decimal

import pytest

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

def test_late_second_rent_payment_is_parked_for_reconciliation(landlord, tenant, lease_setup):
    _, inv = lease_setup
    first = services.start_stk(tenant, "rent", inv.id, 20000)
    second = services.start_stk(tenant, "rent", inv.id, 10000)
    assert callback(first.checkout_request_id, amount=20000, receipt="LATE-FIRST").status_code == 200
    assert callback(second.checkout_request_id, amount=10000, receipt="LATE-SECOND").status_code == 200
    second.refresh_from_db()
    assert second.status == "mismatch"
    assert inv.payments.count() == 1
    assert inv.balance() == Decimal("4000.00")
    assert Wallet.for_user(landlord).balance == Decimal("19400.00")
    assert Wallet.system(WalletKind.PLATFORM).balance == Decimal("600.00")
