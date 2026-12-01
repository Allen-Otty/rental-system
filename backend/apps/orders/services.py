from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.utils import log_action
from apps.payments import services as pay
from apps.payments.models import EscrowHold, HoldKind, HoldStatus, TxnPurpose
from apps.services.models import ProviderProfile, ProviderStatus

from .models import ACTIVE, Offer, OfferStatus, OrderStatus, ServiceOrder

BATCH = 5
GIVE_UP_AFTER = timedelta(minutes=10)


def hold_for(order):
    return EscrowHold.objects.filter(kind=HoldKind.ORDER, ref_id=order.id).first()


@pay.register(TxnPurpose.ORDER)
def order_paid(txn):
    order = ServiceOrder.objects.select_for_update().get(pk=txn.ref_id)
    if order.status != OrderStatus.AWAITING_PAYMENT:
        raise pay.HandlerRefused("This order was not waiting for payment.")
    fee = pay.money(order.price * Decimal(str(settings.SERVICE_FEE_PERCENT)) / 100)  # on the price; tips go to the pro in full
    pay.hold_funds(kind=HoldKind.ORDER, ref_id=order.id, payer=order.customer, payee=None, amount=txn.amount, fee_percent=0, fee_fixed=fee, memo="Service order")
    order.status, order.paid_at = OrderStatus.DISPATCHING, timezone.now()
    order.save(update_fields=["status", "paid_at"])
    dispatch(order)


def candidates(order):
    already = order.offers.values_list("provider_id", flat=True)
    return (ProviderProfile.objects.filter(status=ProviderStatus.APPROVED, categories=order.category, presence__online=True)
            .exclude(pk__in=already).exclude(user=order.customer).order_by("id"))


def dispatch(order, now=None):
    """Offer the job to the next few online pros. The first to accept gets it."""
    now = now or timezone.now()
    exp = now + timedelta(seconds=settings.ORDER_OFFER_SECONDS)
    made = [Offer(order=order, provider=p, expires_at=exp) for p in candidates(order)[:BATCH]]
    Offer.objects.bulk_create(made)
    return len(made)


@transaction.atomic
def accept(order_id, provider):
    order = ServiceOrder.objects.select_for_update().get(pk=order_id)
    offer = Offer.objects.select_for_update().filter(order=order, provider=provider).first()
    if not offer or order.status != OrderStatus.DISPATCHING or order.provider_id or offer.status != OfferStatus.PENDING or offer.expires_at < timezone.now():
        raise ValueError("This job is no longer available.")
    order.provider, order.status, order.accepted_at = provider, OrderStatus.ACCEPTED, timezone.now()
    order.save(update_fields=["provider", "status", "accepted_at"])
    order.offers.exclude(pk=offer.pk).filter(status=OfferStatus.PENDING).update(status=OfferStatus.EXPIRED)
    offer.status = OfferStatus.ACCEPTED
    offer.save(update_fields=["status"])
    EscrowHold.objects.filter(kind=HoldKind.ORDER, ref_id=order.id).update(payee=provider.user)
    log_action(provider.user, "order.accepted", order)
    return order


@transaction.atomic
def advance(order_id, provider, to):
    from .models import STEPS

    order = ServiceOrder.objects.select_for_update().get(pk=order_id, provider=provider)
    flow = [OrderStatus.ACCEPTED] + STEPS
    if to not in STEPS or order.status not in flow or flow.index(order.status) + 1 != flow.index(to):
        raise ValueError("That is not the next step.")
    order.status = to
    if to == OrderStatus.DELIVERED:
        order.delivered_at = timezone.now()
    order.save(update_fields=["status", "delivered_at"])
    return order


@transaction.atomic
def complete(order_id, actor=None):
    """The customer is happy (or the auto-release timer ran out): pay the pro from escrow."""
    order = ServiceOrder.objects.select_for_update().get(pk=order_id)
    if order.status != OrderStatus.DELIVERED:
        raise ValueError("Only a delivered order can be confirmed.")
    pay.settle_hold(hold_for(order).id, "release", actor=actor)
    order.status, order.completed_at = OrderStatus.COMPLETED, timezone.now()
    order.save(update_fields=["status", "completed_at"])
    return order


@transaction.atomic
def cancel(order_id, actor=None, reason="cancelled"):
    order = ServiceOrder.objects.select_for_update().get(pk=order_id)
    if order.status not in (OrderStatus.AWAITING_PAYMENT, OrderStatus.DISPATCHING):
        raise ValueError("Too late to cancel. Open a dispute if something is wrong.")
    hold = hold_for(order)
    if hold and hold.status == HoldStatus.HELD:
        pay.settle_hold(hold.id, "refund", actor=actor)
    order.offers.filter(status=OfferStatus.PENDING).update(status=OfferStatus.EXPIRED)
    order.status = OrderStatus.CANCELLED
    order.save(update_fields=["status"])
    log_action(actor, f"order.{reason}", order)
    return order


def run_jobs(now=None):
    """Housekeeping, safe to run every minute: expire offers, re-dispatch, give up on unanswered jobs, auto-release."""
    now = now or timezone.now()
    out = {"expired": 0, "redispatched": 0, "cancelled": 0, "released": 0}
    out["expired"] = Offer.objects.filter(status=OfferStatus.PENDING, expires_at__lt=now).update(status=OfferStatus.EXPIRED)
    for order in ServiceOrder.objects.filter(status=OrderStatus.DISPATCHING, provider__isnull=True):
        if order.offers.filter(status=OfferStatus.PENDING).exists():
            continue
        if now - order.paid_at > GIVE_UP_AFTER:
            cancel(order.id, reason="no_pro_found")  # refunds the customer's escrow
            out["cancelled"] += 1
        elif dispatch(order, now):
            out["redispatched"] += 1
    cutoff = now - timedelta(hours=settings.ORDER_AUTO_RELEASE_HOURS)
    for order in ServiceOrder.objects.filter(status=OrderStatus.DELIVERED, delivered_at__lt=cutoff):
        complete(order.id)
        out["released"] += 1
    return out
