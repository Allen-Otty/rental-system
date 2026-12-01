"""Wallet ledger, escrow, M-Pesa STK handling and payouts. Every money movement goes through post()."""
import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.phone import normalise_phone
from apps.audit.utils import log_action
from apps.tenant_requests.mpesa import MpesaError, stk_push

from .models import (EscrowHold, HoldStatus, LedgerEntry, MpesaTransaction, Payout, PayoutStatus, TxnPurpose, TxnStatus, Wallet,
                     WalletKind)

log = logging.getLogger(__name__)
CENT = Decimal("0.01")


class InsufficientFunds(Exception):
    pass


class HandlerRefused(Exception):
    """A payment arrived that the handler can't apply (e.g. already paid). The txn is parked for staff review."""


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(CENT, ROUND_HALF_UP)


def fee_split(amount, percent):
    amount = money(amount)
    fee = money(amount * Decimal(str(percent)) / 100)
    return fee, amount - fee


@transaction.atomic
def post(wallet, amount, kind, *, ref_type="", ref_id=None, memo="") -> LedgerEntry:
    """Add a signed amount to a wallet (row-locked) and write the ledger line. Never lets a user wallet go below zero."""
    amount = money(amount)
    w = Wallet.objects.select_for_update().get(pk=wallet.pk)
    new = w.balance + amount
    if new < 0 and w.kind == WalletKind.USER:
        raise InsufficientFunds("Not enough money in the wallet.")
    w.balance = new
    w.save(update_fields=["balance", "updated_at"])
    return LedgerEntry.objects.create(wallet=w, amount=amount, balance_after=new, kind=kind, ref_type=ref_type, ref_id=ref_id, memo=memo[:160])


# ---------- STK push ----------
HANDLERS = {}


def register(purpose):
    def deco(fn):
        HANDLERS[purpose] = fn
        return fn
    return deco


def start_stk(user, purpose, ref_id, amount, phone=None, description="Makao") -> MpesaTransaction:
    amount = money(amount)
    if amount < 1 or amount != amount.to_integral_value():
        raise ValueError("M-Pesa takes whole shillings, at least KES 1.")
    msisdn = normalise_phone(phone or user.phone)
    txn = MpesaTransaction.objects.create(payer=user, purpose=purpose, ref_id=ref_id, phone=msisdn, amount=amount)
    try:
        merchant_id, checkout_id = stk_push(msisdn, amount, f"{purpose[:4].upper()}{ref_id}", description)
    except MpesaError:
        txn.status = TxnStatus.FAILED
        txn.result_desc = "Could not send the prompt."
        txn.save(update_fields=["status", "result_desc"])
        raise
    txn.merchant_request_id, txn.checkout_request_id = merchant_id, checkout_id
    txn.save(update_fields=["merchant_request_id", "checkout_request_id"])
    return txn


def handle_stk_callback(cb) -> bool:
    """Apply Safaricom's result to a MpesaTransaction. Returns False when the checkout id isn't ours. Idempotent."""
    checkout_id, code = cb["CheckoutRequestID"], int(cb["ResultCode"])
    with transaction.atomic():
        txn = MpesaTransaction.objects.select_for_update().filter(checkout_request_id=checkout_id).first()
        if not txn:
            return False
        if txn.status != TxnStatus.PENDING:
            return True
        txn.result_code, txn.result_desc = code, str(cb.get("ResultDesc", ""))[:255]
        txn.completed_at = timezone.now()
        if code != 0:
            txn.status = TxnStatus.CANCELLED if code == 1032 else TxnStatus.FAILED
        else:
            meta = {i.get("Name"): i.get("Value") for i in cb.get("CallbackMetadata", {}).get("Item", [])}
            txn.mpesa_receipt = str(meta.get("MpesaReceiptNumber", ""))[:32]
            try:
                paid = Decimal(str(meta.get("Amount")))
            except Exception:
                paid = None
            if paid is None or paid != txn.amount or not txn.mpesa_receipt:
                txn.status = TxnStatus.MISMATCH  # money moved but we won't act on a wrong amount; staff review
            else:
                try:
                    with transaction.atomic():
                        HANDLERS[txn.purpose](txn)
                    txn.status = TxnStatus.SUCCESS
                except HandlerRefused as e:
                    txn.status, txn.result_desc = TxnStatus.MISMATCH, str(e)[:255]
        txn.save()
        log_action(None, f"mpesa.{txn.status}", txn, purpose=txn.purpose, ref=txn.ref_id, receipt=txn.mpesa_receipt)
    return True


# ---------- Escrow ----------
@transaction.atomic
def hold_funds(*, kind, ref_id, payer, payee, amount, fee_percent, fee_fixed=None, memo="") -> EscrowHold:
    if EscrowHold.objects.filter(kind=kind, ref_id=ref_id).exists():
        raise HandlerRefused("Funds are already held for this.")
    hold = EscrowHold.objects.create(kind=kind, ref_id=ref_id, payer=payer, payee=payee, amount=money(amount), fee_percent=fee_percent, fee_fixed=fee_fixed)
    post(Wallet.system(WalletKind.ESCROW), amount, f"{kind}_in", ref_type="hold", ref_id=hold.id, memo=memo)
    return hold


@transaction.atomic
def settle_hold(hold_id, outcome, *, payee_amount=None, actor=None) -> EscrowHold:
    """outcome: release (to payee, minus the fee), refund (to payer), or split (payee_amount to payee, rest to payer)."""
    hold = EscrowHold.objects.select_for_update().get(pk=hold_id)
    if hold.status not in (HoldStatus.HELD, HoldStatus.FROZEN):
        raise ValueError("This money has already been settled.")
    escrow = Wallet.system(WalletKind.ESCROW)
    total = hold.amount
    if outcome == "release":
        to_payee, to_payer, status = total, Decimal("0"), HoldStatus.RELEASED
    elif outcome == "refund":
        to_payee, to_payer, status = Decimal("0"), total, HoldStatus.REFUNDED
    elif outcome == "split":
        to_payee = money(payee_amount if payee_amount is not None else -1)
        if not (0 < to_payee < total):
            raise ValueError("A split needs an amount between zero and the total.")
        to_payer, status = total - to_payee, HoldStatus.SPLIT
    else:
        raise ValueError("Unknown outcome.")
    if to_payee and not hold.payee_id:
        raise ValueError("There is nobody to release this to yet.")
    post(escrow, -total, "escrow_out", ref_type="hold", ref_id=hold.id)
    if to_payee:
        if hold.fee_fixed is not None:
            fee = money(hold.fee_fixed * to_payee / total)
            net = to_payee - fee
        else:
            fee, net = fee_split(to_payee, hold.fee_percent)
        post(Wallet.for_user(hold.payee), net, "escrow_release", ref_type="hold", ref_id=hold.id)
        if fee:
            post(Wallet.system(WalletKind.PLATFORM), fee, "platform_fee", ref_type="hold", ref_id=hold.id)
    if to_payer:
        post(Wallet.for_user(hold.payer), to_payer, "escrow_refund", ref_type="hold", ref_id=hold.id)
    hold.status, hold.settled_at = status, timezone.now()
    hold.save(update_fields=["status", "settled_at"])
    log_action(actor, f"escrow.{outcome}", hold, amount=str(total), to_payee=str(to_payee))
    return hold


# ---------- Payouts ----------
@transaction.atomic
def request_payout(user, amount, phone=None) -> Payout:
    amount = money(amount)
    if amount < settings.PAYOUT_MIN_KES or amount != amount.to_integral_value():
        raise ValueError(f"The smallest payout is KES {settings.PAYOUT_MIN_KES}, in whole shillings.")
    p = Payout.objects.create(user=user, amount=amount, phone=normalise_phone(phone or user.phone), originator_id=uuid.uuid4().hex[:20])
    post(Wallet.for_user(user), -amount, "payout_hold", ref_type="payout", ref_id=p.id)
    return p


def run_payouts(limit=100, actor=None):
    """Send queued payouts to M-Pesa (B2C). Returns (sent, failed_to_send)."""
    from . import b2c

    sent = failed = 0
    with transaction.atomic():
        queue = list(Payout.objects.select_for_update(skip_locked=True).filter(status=PayoutStatus.QUEUED).order_by("id")[:limit])
        for p in queue:
            try:
                state, ref = b2c.send(p)
            except b2c.B2CError as e:
                p.result_desc = str(e)[:255]
                p.save(update_fields=["result_desc"])
                failed += 1
                continue
            p.status = PayoutStatus.PAID if state == "paid" else PayoutStatus.PROCESSING
            if state == "paid":
                p.mpesa_receipt, p.processed_at = ref, timezone.now()
            p.save()
            log_action(actor, "payout.sent", p, amount=str(p.amount), state=p.status)
            sent += 1
    return sent, failed


@transaction.atomic
def finish_payout(originator_id, success, receipt="", desc=""):
    p = Payout.objects.select_for_update().filter(originator_id=originator_id).first()
    if not p or p.status in (PayoutStatus.PAID, PayoutStatus.FAILED):
        return False
    p.processed_at, p.result_desc = timezone.now(), desc[:255]
    if success:
        p.status, p.mpesa_receipt = PayoutStatus.PAID, receipt[:32]
    else:
        p.status = PayoutStatus.FAILED
        post(Wallet.for_user(p.user), p.amount, "payout_return", ref_type="payout", ref_id=p.id, memo="Payout failed, money returned")
    p.save()
    log_action(None, f"payout.{p.status}", p)
    return True
