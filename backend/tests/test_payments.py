from datetime import date, timedelta
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.payments import b2c, services
from apps.payments.models import EscrowHold, MpesaTransaction, Payout, Wallet, WalletKind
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
    settings.PLATFORM_FEE_PERCENT = "3"
    mpesa.mock_outbox.clear()
    b2c.mock_outbox.clear()


@pytest.fixture
def lease_setup(landlord, tenant, make_property, make_unit):
    unit = make_unit(make_property(landlord), label="4C", rent=24000)
    lease_id = make_lease(landlord, unit)
    inv = RentInvoice.objects.create(lease_id=lease_id, period=first_of_month(date.today()), amount=24000, due_date=date.today() + timedelta(days=3))
    return lease_id, inv


def callback(checkout_id, code=0, amount=None, receipt="QK1234567"):
    cb = {"CheckoutRequestID": checkout_id, "ResultCode": code, "ResultDesc": "ok"}
    if code == 0:
        cb["CallbackMetadata"] = {"Item": [{"Name": "Amount", "Value": amount}, {"Name": "MpesaReceiptNumber", "Value": receipt}]}
    return APIClient().post(f"/api/v1/payments/mpesa/callback/{SECRET}/", {"Body": {"stkCallback": cb}}, format="json")


def test_rent_paid_by_stk_is_recorded_and_split_between_landlord_and_platform(landlord, tenant, lease_setup):
    _, inv = lease_setup
    r = authed(tenant).post("/api/v1/payments/rent/", {"invoice": inv.id, "amount": 10000}, format="json")
    assert r.status_code == 201 and r.data["status"] == "pending"
    assert mpesa.mock_outbox[-1]["amount"] == 10000 and inv.balance() == 24000  # nothing recorded until Safaricom confirms
    txn = MpesaTransaction.objects.get(pk=r.data["id"])
    assert callback(txn.checkout_request_id, amount=10000).status_code == 200
    txn.refresh_from_db()
    assert txn.status == "success" and inv.balance() == 14000 and inv.payments.get().reference == "QK1234567"
    assert Wallet.for_user(landlord).balance == Decimal("9700.00")
    assert Wallet.system(WalletKind.PLATFORM).balance == Decimal("300.00")
    assert authed(tenant).get(f"/api/v1/payments/transactions/{txn.id}/").data["status"] == "success"


def test_callbacks_are_idempotent_and_wrong_amounts_are_parked(landlord, tenant, lease_setup):
    _, inv = lease_setup
    a = authed(tenant).post("/api/v1/payments/rent/", {"invoice": inv.id, "amount": 5000}, format="json").data["id"]
    t1 = MpesaTransaction.objects.get(pk=a)
    callback(t1.checkout_request_id, amount=5000)
    callback(t1.checkout_request_id, amount=5000)  # Safaricom retries
    assert inv.payments.count() == 1 and Wallet.for_user(landlord).balance == Decimal("4850.00")
    inv2 = RentInvoice.objects.create(lease=inv.lease, period=first_of_month(date.today() + timedelta(days=40)), amount=1000, due_date=date.today())
    b = authed(tenant).post("/api/v1/payments/rent/", {"invoice": inv2.id}, format="json").data["id"]
    t2 = MpesaTransaction.objects.get(pk=b)
    callback(t2.checkout_request_id, amount=999, receipt="QK7654321")
    t2.refresh_from_db()
    assert t2.status == "mismatch" and inv2.payments.count() == 0


def test_cancelled_prompt_records_nothing_and_only_the_tenant_can_pay(landlord, tenant, lease_setup, landlord2):
    _, inv = lease_setup
    t = MpesaTransaction.objects.get(pk=authed(tenant).post("/api/v1/payments/rent/", {"invoice": inv.id}, format="json").data["id"])
    callback(t.checkout_request_id, code=1032)
    t.refresh_from_db()
    assert t.status == "cancelled" and inv.payments.count() == 0
    assert authed(landlord2).post("/api/v1/payments/rent/", {"invoice": inv.id}, format="json").status_code == 404
    assert authed(tenant).post("/api/v1/payments/rent/", {"invoice": inv.id, "amount": 99999}, format="json").status_code == 400


def test_deposit_goes_to_escrow_and_a_split_pays_both_sides(landlord, tenant, lease_setup):
    lease_id, _ = lease_setup
    t = MpesaTransaction.objects.get(pk=authed(tenant).post("/api/v1/payments/deposit/", {"lease": lease_id}, format="json").data["id"])
    callback(t.checkout_request_id, amount=24000)
    hold = EscrowHold.objects.get(kind="deposit", ref_id=lease_id)
    assert Wallet.system(WalletKind.ESCROW).balance == 24000 and Wallet.for_user(landlord).balance == 0
    services.settle_hold(hold.id, "split", payee_amount=6000)
    assert Wallet.for_user(landlord).balance == Decimal("5820.00") and Wallet.for_user(tenant).balance == 18000
    assert Wallet.system(WalletKind.ESCROW).balance == 0 and Wallet.system(WalletKind.PLATFORM).balance == Decimal("180.00")
    with pytest.raises(ValueError):
        services.settle_hold(hold.id, "refund")  # settled exactly once
    assert authed(tenant).post("/api/v1/payments/deposit/", {"lease": lease_id}, format="json").status_code == 400


def test_payout_debits_the_wallet_and_a_failed_one_comes_back(landlord, tenant, lease_setup):
    w = Wallet.for_user(landlord)
    services.post(w, 5000, "rent_in")
    api = authed(landlord)
    assert api.post("/api/v1/wallet/payouts/", {"amount": 50}, format="json").status_code == 400  # below the minimum
    assert api.post("/api/v1/wallet/payouts/", {"amount": 9000}, format="json").status_code == 400  # more than the balance
    r = api.post("/api/v1/wallet/payouts/", {"amount": 2000}, format="json")
    assert r.status_code == 201
    w.refresh_from_db()
    assert w.balance == 3000
    assert authed(tenant).post("/api/v1/admin/payouts/run/").status_code == 403
    admin = _admin()
    assert authed(admin).post("/api/v1/admin/payouts/run/").data == {"sent": 1, "failed": 0}
    assert Payout.objects.get().status == "paid" and b2c.mock_outbox[-1]["amount"] == 2000
    p2 = services.request_payout(landlord, 1000)
    services.finish_payout(p2.originator_id, False, desc="Insufficient float")
    w.refresh_from_db()
    assert w.balance == 3000 - 0 and Payout.objects.get(pk=p2.id).status == "failed"
    assert authed(landlord).get("/api/v1/wallet/").data["balance"] == "3000.00"


def test_tenant_summary_shows_what_is_owed(tenant, lease_setup):
    r = authed(tenant).get("/api/v1/mpesa/summary/")
    assert r.status_code == 200 and r.data["total"] == "24000.00" and r.data["items"][0][1] == "24000.00"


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
