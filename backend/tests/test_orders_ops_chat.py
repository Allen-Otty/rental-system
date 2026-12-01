from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.orders import services as osvc
from apps.orders.models import Offer, Presence, ServiceOrder
from apps.payments import b2c
from apps.payments.models import EscrowHold, MpesaTransaction, Wallet, WalletKind
from apps.services.models import ProviderProfile, ProviderStatus, ServiceCategory
from apps.tenant_requests import mpesa
from tests.conftest import authed, make_user
from tests.test_payments import SECRET, callback
from tests.test_tenancy import make_lease

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _cfg(settings):
    settings.MPESA_BACKEND, settings.PAYOUT_BACKEND = "mock", "mock"
    settings.MPESA_CALLBACK_SECRET = SECRET
    settings.SERVICE_FEE_PERCENT, settings.PLATFORM_FEE_PERCENT = "10", "3"
    mpesa.mock_outbox.clear()
    b2c.mock_outbox.clear()


def make_pro(phone, online=True, approved=True):
    u = make_user(phone, Role.PROVIDER, full_name=f"Pro {phone[-2:]}")
    cat, _ = ServiceCategory.objects.get_or_create(slug="gas", defaults={"name_en": "Gas refill", "name_sw": "Gesi"})
    p = ProviderProfile.objects.create(user=u, business_name=f"Gas {phone[-2:]}", kra_pin="A123456789Z", phone=phone,
                                       status=ProviderStatus.APPROVED if approved else ProviderStatus.PENDING)
    p.categories.add(cat)
    Presence.objects.create(provider=p, online=online)
    return u, p


def pay_for(order_id, customer, amount):
    t = MpesaTransaction.objects.get(purpose="order", ref_id=order_id)
    assert callback(t.checkout_request_id, amount=int(amount), receipt=f"QO{order_id}ABC").status_code == 200


def place(customer, price=350, tip=100):
    r = authed(customer).post("/api/v1/orders/", {"category": "gas", "description": "13kg refill", "pickup": "Depot", "drop_off": "B-04", "price": price, "tip": tip}, format="json")
    assert r.status_code == 201, r.data
    return r.data["id"]


def test_order_flow_pays_the_pro_from_escrow_minus_the_fee_on_the_price_only(tenant):
    pro_user, pro = make_pro("0722000001")
    oid = place(tenant)
    assert ServiceOrder.objects.get(pk=oid).status == "awaiting_payment" and Offer.objects.count() == 0
    pay_for(oid, tenant, 450)
    assert ServiceOrder.objects.get(pk=oid).status == "dispatching" and Offer.objects.get().provider == pro
    assert Wallet.system(WalletKind.ESCROW).balance == 450
    dash = authed(pro_user).get("/api/v1/pro/dashboard/").data
    assert dash["request"]["order"] == oid and dash["request"]["payout"] == "450.00"
    assert authed(pro_user).post(f"/api/v1/orders/{oid}/accept/").status_code == 200
    api = authed(pro_user)
    assert api.post(f"/api/v1/orders/{oid}/advance/", {"to": "delivered"}, format="json").status_code == 400  # in order only
    for step in ("picked_up", "on_the_way", "delivered"):
        assert api.post(f"/api/v1/orders/{oid}/advance/", {"to": step}, format="json").status_code == 200
    tracker = authed(tenant).get("/api/v1/orders/active/").data
    assert tracker["step"] == 3 and tracker["rider"]["name"] == pro.business_name
    assert authed(tenant).post(f"/api/v1/orders/{oid}/confirm/").status_code == 200
    assert Wallet.for_user(pro_user).balance == Decimal("415.00")  # 450 minus 10% of the 350 price
    assert Wallet.system(WalletKind.PLATFORM).balance == Decimal("35.00") and Wallet.system(WalletKind.ESCROW).balance == 0
    assert authed(tenant).post(f"/api/v1/orders/{oid}/confirm/").status_code == 400  # paid once


def test_only_one_pro_wins_and_offline_or_unapproved_pros_get_nothing(tenant):
    a_user, _ = make_pro("0722000001")
    b_user, _ = make_pro("0722000002")
    make_pro("0722000003", online=False)
    make_pro("0722000004", approved=False)
    oid = place(tenant)
    pay_for(oid, tenant, 450)
    assert Offer.objects.filter(order_id=oid).count() == 2
    assert authed(a_user).post(f"/api/v1/orders/{oid}/accept/").status_code == 200
    assert authed(b_user).post(f"/api/v1/orders/{oid}/accept/").status_code == 409
    assert authed(tenant).post(f"/api/v1/orders/{oid}/accept/").status_code == 403


def test_customer_cancel_refunds_to_wallet_and_unanswered_orders_are_given_up(tenant):
    oid = place(tenant)
    pay_for(oid, tenant, 450)  # nobody online
    assert ServiceOrder.objects.get(pk=oid).status == "dispatching"
    out = osvc.run_jobs(now=timezone.now() + timedelta(minutes=11))
    assert out["cancelled"] == 1 and Wallet.for_user(tenant).balance == 450
    oid2 = place(tenant)
    assert authed(tenant).post(f"/api/v1/orders/{oid2}/cancel/").status_code == 200


def test_expired_offers_go_to_the_next_pros_and_delivered_orders_auto_release(tenant):
    make_pro("0722000001")
    oid = place(tenant)
    pay_for(oid, tenant, 450)
    Offer.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert osvc.run_jobs()["expired"] == 1
    u, p = make_pro("0722000009")
    assert osvc.run_jobs()["redispatched"] == 1
    osvc.accept(oid, p)
    for step in ("picked_up", "on_the_way", "delivered"):
        osvc.advance(oid, p, step)
    assert osvc.run_jobs()["released"] == 0
    ServiceOrder.objects.update(delivered_at=timezone.now() - timedelta(hours=25))
    assert osvc.run_jobs()["released"] == 1 and Wallet.for_user(u).balance == Decimal("415.00")


def test_dispute_freezes_the_money_and_staff_split_it(tenant, admin_user):
    pro_user, pro = make_pro("0722000001")
    oid = place(tenant)
    pay_for(oid, tenant, 450)
    osvc.accept(oid, pro)
    r = authed(tenant).post(f"/api/v1/orders/{oid}/dispute/", {"claim": "Never arrived", "note": "78 minutes"}, format="json")
    assert r.status_code == 201
    assert EscrowHold.objects.get(kind="order").status == "frozen" and ServiceOrder.objects.get(pk=oid).status == "disputed"
    assert authed(tenant).post(f"/api/v1/orders/{oid}/confirm/").status_code == 400
    did = r.data["id"]
    assert authed(pro_user).post(f"/api/v1/disputes/{did}/evidence/", {"text": "Bike broke down"}, format="json").status_code == 201
    assert authed(tenant).post(f"/api/v1/admin/disputes/{did}/resolve/", {"outcome": "refund"}, format="json").status_code == 403
    dash = authed(admin_user).get("/api/v1/admin/dashboard/").data
    assert dash["disputes"][0]["ref"] == f"DSP-{did}" and dash["vault"]["held"] == "450.00"
    assert authed(admin_user).post(f"/api/v1/admin/disputes/{did}/resolve/", {"outcome": "split", "payee_amount": 100}, format="json").status_code == 200
    assert Wallet.for_user(pro_user).balance == Decimal("92.22") and Wallet.for_user(tenant).balance == 350 and Wallet.system(WalletKind.PLATFORM).balance == Decimal("7.78")
    assert authed(admin_user).post(f"/api/v1/admin/disputes/{did}/resolve/", {"outcome": "refund"}, format="json").status_code == 400


def test_deposit_refund_by_landlord_and_agree_to_release_by_tenant(landlord, tenant, make_property, make_unit):
    unit = make_unit(make_property(landlord), label="4C", rent=24000)
    lid = make_lease(landlord, unit)
    t = MpesaTransaction.objects.get(pk=authed(tenant).post("/api/v1/payments/deposit/", {"lease": lid}, format="json").data["id"])
    callback(t.checkout_request_id, amount=24000)
    assert authed(tenant).post(f"/api/v1/deposits/{lid}/settle/", {"outcome": "refund"}, format="json").status_code == 400  # not the tenant's call
    assert authed(landlord).post(f"/api/v1/deposits/{lid}/settle/", {"outcome": "refund"}, format="json").status_code == 200
    assert Wallet.for_user(tenant).balance == 24000


def test_deposit_dispute_is_resolved_by_staff(landlord, tenant, admin_user, make_property, make_unit):
    unit = make_unit(make_property(landlord), label="4C", rent=24000)
    lid = make_lease(landlord, unit)
    t = MpesaTransaction.objects.get(pk=authed(tenant).post("/api/v1/payments/deposit/", {"lease": lid}, format="json").data["id"])
    callback(t.checkout_request_id, amount=24000)
    r = authed(landlord).post(f"/api/v1/deposits/{lid}/dispute/", {"claim": "Damaged meter"}, format="json")
    assert r.status_code == 201
    assert authed(landlord).post(f"/api/v1/deposits/{lid}/settle/", {"outcome": "refund"}, format="json").status_code == 400  # frozen
    assert authed(admin_user).post(f"/api/v1/admin/disputes/{r.data['id']}/resolve/", {"outcome": "split", "payee_amount": 4500}, format="json").status_code == 200
    assert Wallet.for_user(tenant).balance == 19500


def test_chat_between_tenant_and_landlord_and_privacy(landlord, landlord2, tenant, make_property, make_unit):
    unit = make_unit(make_property(landlord), label="4C", rent=24000)
    c = authed(tenant).post("/api/v1/conversations/", {"unit": unit.id}, format="json")
    assert c.status_code == 201
    cid = c.data["id"]
    assert authed(tenant).post("/api/v1/conversations/", {"unit": unit.id}, format="json").data["id"] == cid  # one thread per unit
    assert authed(tenant).post(f"/api/v1/conversations/{cid}/messages/", {"body": "Is water gravity fed?"}, format="json").status_code == 201
    assert authed(tenant).post(f"/api/v1/conversations/{cid}/messages/", {"body": "  "}, format="json").status_code == 400
    assert authed(landlord2).get(f"/api/v1/conversations/{cid}/messages/").status_code == 404
    assert authed(landlord).get("/api/v1/conversations/").data[0]["unread"] == 1
    msgs = authed(landlord).get(f"/api/v1/conversations/{cid}/messages/").data
    assert msgs[0]["from"] == "them" and authed(landlord).get("/api/v1/conversations/").data[0]["unread"] == 0
    assert authed(landlord).get(f"/api/v1/conversations/{cid}/messages/?after={msgs[-1]['id']}").data == []
    assert authed(tenant).get("/api/v1/chat/thread/").data["messages"][0]["text"] == "Is water gravity fed?"


def test_agreement_signing_needs_the_landlord_first_and_the_right_password(landlord, landlord2, tenant, make_property, make_unit):
    for u in (landlord, tenant):
        u.set_password("pass-12345")
        u.save()
    unit = make_unit(make_property(landlord), label="4C", rent=24000)
    lid = make_lease(landlord, unit)
    assert authed(tenant).post("/api/v1/agreements/", {"lease": lid}, format="json").status_code == 404
    ag = authed(landlord).post("/api/v1/agreements/", {"lease": lid}, format="json")
    assert ag.status_code == 201 and ag.data["status"] == "draft"
    aid = ag.data["id"]
    sign = lambda u, pw: authed(u).post(f"/api/v1/agreements/{aid}/sign/", {"password": pw}, format="json")
    assert sign(tenant, "pass-12345").status_code == 400  # landlord first
    assert sign(landlord, "wrong").status_code == 400
    assert sign(landlord, "pass-12345").data["status"] == "landlord_signed"
    assert sign(landlord, "pass-12345").status_code == 400  # only once
    assert sign(landlord2, "x").status_code == 404 and authed(landlord2).get(f"/api/v1/agreements/{aid}/").status_code == 404
    done = sign(tenant, "pass-12345")
    assert done.status_code == 200 and done.data["status"] == "signed" and set(done.data["signed"]) == {"landlord", "tenant"}
    from apps.messaging.models import LeaseAgreement
    a = LeaseAgreement.objects.get(pk=aid)
    assert all(s.document_hash == a.document_hash == LeaseAgreement.hash_terms(a.terms) for s in a.signatures.all())


def test_job_runner_url_needs_its_secret(settings, tenant):
    settings.JOBS_SECRET = "jobs-secret"
    assert APIClient().post("/api/v1/ops/run-jobs/wrong/").status_code == 404
    r = APIClient().post("/api/v1/ops/run-jobs/jobs-secret/")
    assert r.status_code == 200 and set(r.data) == {"expired", "redispatched", "cancelled", "released"}
    settings.JOBS_SECRET = ""
    assert APIClient().post("/api/v1/ops/run-jobs//").status_code == 404
