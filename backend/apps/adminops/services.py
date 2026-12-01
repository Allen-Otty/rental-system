from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.utils import timezone

from apps.audit.utils import log_action
from apps.payments import services as pay
from apps.payments.models import EscrowHold, HoldKind, HoldStatus
from apps.tenancy.models import Lease

from .models import Dispute, DisputeStatus


def _party_ids(kind, ref_id):
    """Returns (subject, customer_or_tenant, provider_or_landlord)."""
    if kind == "order":
        from apps.orders.models import ServiceOrder

        o = ServiceOrder.objects.select_related("provider__user").get(pk=ref_id)
        return o, o.customer, (o.provider.user if o.provider_id else None)
    lease = Lease.objects.select_related("unit__property__landlord", "tenant").get(pk=ref_id)
    return lease, lease.tenant, lease.unit.property.landlord


@transaction.atomic
def open_dispute(kind, ref_id, user, claim="", note="") -> Dispute:
    if kind not in ("order", "deposit"):
        raise ValueError("Unknown kind of dispute.")
    try:
        subject, a, b = _party_ids(kind, ref_id)
    except ObjectDoesNotExist:
        raise ValueError("Nothing to dispute here.")
    if user.id not in (getattr(a, "id", None), getattr(b, "id", None)):
        raise ValueError("Only the people involved can open a dispute.")
    hold = EscrowHold.objects.select_for_update().filter(kind=HoldKind(kind), ref_id=ref_id).first()
    if not hold or hold.status != HoldStatus.HELD:
        raise ValueError("There is no money held to dispute.")
    if Dispute.objects.filter(kind=kind, ref_id=ref_id, status=DisputeStatus.OPEN).exists():
        raise ValueError("A dispute is already open.")
    if kind == "order":
        from apps.orders.models import ACTIVE, OrderStatus

        if subject.status not in (*ACTIVE, OrderStatus.DELIVERED):
            raise ValueError("This order can't be disputed now.")
        subject.status = OrderStatus.DISPUTED
        subject.save(update_fields=["status"])
    hold.status = HoldStatus.FROZEN
    hold.save(update_fields=["status"])
    other = b if user.id == getattr(a, "id", None) else a
    d = Dispute.objects.create(kind=kind, ref_id=ref_id, opened_by=user, against=other, amount=hold.amount, claim=claim, note=note)
    log_action(user, "dispute.opened", d, kind=kind, ref=ref_id)
    return d


@transaction.atomic
def resolve_dispute(dispute_id, outcome, actor, payee_amount=None) -> Dispute:
    d = Dispute.objects.select_for_update().get(pk=dispute_id)
    if d.status != DisputeStatus.OPEN:
        raise ValueError("This dispute is already resolved.")
    hold = EscrowHold.objects.get(kind=d.kind, ref_id=d.ref_id)
    pay.settle_hold(hold.id, outcome, payee_amount=payee_amount, actor=actor)
    if d.kind == "order":
        from apps.orders.models import OrderStatus, ServiceOrder

        ServiceOrder.objects.filter(pk=d.ref_id).update(status=OrderStatus.CANCELLED if outcome == "refund" else OrderStatus.COMPLETED,
                                                        completed_at=timezone.now())
    d.status, d.resolution, d.resolved_by, d.resolved_at = DisputeStatus.RESOLVED, outcome, actor, timezone.now()
    d.payee_amount = pay.money(payee_amount) if payee_amount is not None else None
    d.save()
    log_action(actor, "dispute.resolved", d, outcome=outcome)
    return d
