import hmac
import logging
from datetime import date

from django.conf import settings
from django.db import transaction
from django.http import Http404
from rest_framework import permissions, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformStaff
from apps.tenancy.models import Lease, LeaseStatus, RentInvoice, RentPayment
from apps.tenant_requests.mpesa import MpesaError

from . import services
from .models import EscrowHold, LedgerEntry, MpesaTransaction, Payout, PayoutStatus, TxnPurpose, Wallet

log = logging.getLogger(__name__)


def _txn_json(t):
    return {"id": t.id, "status": t.status, "amount": str(t.amount), "purpose": t.purpose, "receipt": t.mpesa_receipt, "detail": t.result_desc}


class PaymentThrottle:
    throttle_scope = "pay"


class _StkView(PaymentThrottle, APIView):
    def _start(self, request, purpose, ref_id, amount, label):
        try:
            txn = services.start_stk(request.user, purpose, ref_id, amount, request.data.get("phone") or None, label)
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        except MpesaError as e:
            return Response({"detail": str(e)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(_txn_json(txn), status=status.HTTP_201_CREATED)


class PayRentView(_StkView):
    """Tenant pays (part of) an invoice by M-Pesa. Rent is recorded only when Safaricom confirms."""

    def post(self, request):
        try:
            inv = RentInvoice.objects.select_related("lease").get(pk=request.data.get("invoice"))
        except (RentInvoice.DoesNotExist, ValueError, TypeError):
            raise Http404
        if inv.lease.tenant_id != request.user.id:
            raise Http404
        bal = inv.balance()
        if bal <= 0:
            raise ValidationError({"detail": "This invoice is already paid."})
        amount = request.data.get("amount") or bal
        try:
            amt = services.money(amount)
        except Exception:
            raise ValidationError({"amount": "Enter an amount."})
        if amt > bal:
            raise ValidationError({"amount": f"The balance is KES {bal}."})
        if MpesaTransaction.objects.filter(purpose=TxnPurpose.RENT, ref_id=inv.id, payer=request.user, status="pending",
                                           created_at__gte=_minutes_ago(2)).exists():
            raise ValidationError({"detail": "A payment prompt was just sent. Check your phone."})
        return self._start(request, TxnPurpose.RENT, inv.id, amt, "Rent")


class PayDepositView(_StkView):
    def post(self, request):
        try:
            lease = Lease.objects.get(pk=request.data.get("lease"), tenant=request.user)
        except (Lease.DoesNotExist, ValueError, TypeError):
            raise Http404
        if lease.deposit_paid or lease.deposit_amount <= 0:
            raise ValidationError({"detail": "There is no deposit to pay."})
        return self._start(request, TxnPurpose.DEPOSIT, lease.id, lease.deposit_amount, "Deposit")


def _minutes_ago(n):
    from datetime import timedelta
    from django.utils import timezone
    return timezone.now() - timedelta(minutes=n)


class TransactionView(APIView):
    """The app polls this after the PIN prompt to see whether it was paid."""

    def get(self, request, pk):
        try:
            t = MpesaTransaction.objects.get(pk=pk, payer=request.user)
        except MpesaTransaction.DoesNotExist:
            raise Http404
        return Response(_txn_json(t))


class WalletView(APIView):
    def get(self, request):
        w = Wallet.for_user(request.user)
        return Response({
            "balance": str(w.balance),
            "entries": [{"id": e.id, "amount": str(e.amount), "kind": e.kind, "memo": e.memo, "created_at": e.created_at} for e in w.entries.all()[:25]],
            "payouts": [{"id": p.id, "amount": str(p.amount), "status": p.status, "requested_at": p.requested_at} for p in request.user.payouts.all()[:10]],
            "held_for_you": str(sum((h.amount for h in EscrowHold.objects.filter(payee=request.user, status__in=["held", "frozen"])), 0)),
        })


class PayoutRequestView(PaymentThrottle, APIView):
    def post(self, request):
        try:
            p = services.request_payout(request.user, request.data.get("amount") or 0, request.data.get("phone") or None)
        except services.InsufficientFunds:
            raise ValidationError({"amount": "That is more than your wallet balance."})
        except ValueError as e:
            raise ValidationError({"amount": str(e)})
        return Response({"id": p.id, "status": p.status, "amount": str(p.amount)}, status=status.HTTP_201_CREATED)


class TenantSummaryView(APIView):
    """Feeds the tenant's M-Pesa Hub: what is owed, and the last payments."""

    def get(self, request):
        lease = Lease.objects.filter(tenant=request.user, status=LeaseStatus.ACTIVE).select_related("unit__property").first()
        if not lease:
            raise Http404
        open_inv = [i for i in lease.invoices.all() if i.balance() > 0]
        today = date.today()
        nxt = min((i.due_date for i in open_inv), default=None)
        hist = RentPayment.objects.filter(invoice__lease=lease).order_by("-paid_on", "-id")[:10]
        return Response({
            "unit": f"{lease.unit.property.name}, {lease.unit.label}",
            "due_in_days": (nxt - today).days if nxt else None, "due_day": lease.rent_due_day,
            "total": str(sum((i.balance() for i in open_inv), 0)),
            "invoices": [{"id": i.id, "period": i.period, "balance": str(i.balance()), "due_date": i.due_date} for i in open_inv],
            "items": [[f"Rent {i.period:%b %Y}", str(i.balance())] for i in open_inv],
            "paybill": settings.MPESA_SHORTCODE, "account": lease.unit.label, "lease": lease.id,
            "deposit_due": str(lease.deposit_amount) if (lease.deposit_amount > 0 and not lease.deposit_paid) else "0",
            "history": [{"title": "Rent payment", "ref": p.reference, "amount": str(p.amount), "note": p.get_method_display(), "date": p.paid_on} for p in hist],
        })


def _secret_ok(secret):
    return bool(settings.MPESA_CALLBACK_SECRET) and hmac.compare_digest(secret, settings.MPESA_CALLBACK_SECRET)


class B2CCallbackView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = []

    def post(self, request, secret, kind):
        if not _secret_ok(secret):
            raise Http404
        ack = Response({"ResultCode": 0, "ResultDesc": "Accepted"})
        if kind == "timeout":
            return ack
        try:
            res = request.data["Result"]
            oid, code = res["OriginatorConversationID"], int(res["ResultCode"])
        except (KeyError, TypeError, ValueError):
            return ack
        items = {i.get("Key"): i.get("Value") for i in (res.get("ResultParameters") or {}).get("ResultParameter", [])}
        services.finish_payout(oid, code == 0, str(items.get("TransactionReceipt", "")), str(res.get("ResultDesc", "")))
        return ack


class PayoutQueueView(APIView):
    permission_classes = [IsPlatformStaff]

    def get(self, request):
        qs = Payout.objects.select_related("user").filter(status=request.query_params.get("status", PayoutStatus.QUEUED))[:100]
        return Response([{"id": p.id, "user": p.user.full_name or p.user.phone, "amount": str(p.amount), "status": p.status, "requested_at": p.requested_at} for p in qs])


class RunPayoutsView(APIView):
    permission_classes = [IsPlatformStaff]

    def post(self, request):
        sent, failed = services.run_payouts(actor=request.user)
        return Response({"sent": sent, "failed": failed})
