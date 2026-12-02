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
from apps.tenancy.models import LandlordPaymentDestination, Lease, LeaseStatus, RentInvoice, RentPayment
from apps.tenant_requests.mpesa import MpesaError

from . import services
from .models import EscrowHold, LedgerEntry, MpesaTransaction, Payout, PayoutStatus, TxnPurpose, Wallet

log = logging.getLogger(__name__)


def _txn_json(txn):
    return {"id": txn.id, "status": txn.status, "amount": str(txn.amount), "purpose": txn.purpose,
            "receipt": txn.mpesa_receipt, "detail": txn.result_desc}


class PaymentThrottle:
    throttle_scope = "pay"


class _StkView(PaymentThrottle, APIView):
    def _start(self, request, purpose, ref_id, amount, label):
        return Response({
            "code": "DIRECT_LANDLORD_PAYMENT_REQUIRED",
            "detail": "Rent and deposits must be paid directly to the landlord. Platform collection is disabled.",
            "purpose": purpose,
        }, status=status.HTTP_409_CONFLICT)


class PayRentView(_StkView):
    """Legacy platform-shortcode rent STK is intentionally disabled."""

    def post(self, request):
        try:
            invoice = RentInvoice.objects.select_related("lease").get(pk=request.data.get("invoice"))
        except (RentInvoice.DoesNotExist, ValueError, TypeError):
            raise Http404
        if invoice.lease.tenant_id != request.user.id:
            raise Http404
        return self._start(request, TxnPurpose.RENT, invoice.id, None, "Rent")


class PayDepositView(_StkView):
    """Legacy platform-shortcode deposit STK is intentionally disabled."""

    def post(self, request):
        try:
            lease = Lease.objects.get(pk=request.data.get("lease"), tenant=request.user)
        except (Lease.DoesNotExist, ValueError, TypeError):
            raise Http404
        return self._start(request, TxnPurpose.DEPOSIT, lease.id, None, "Deposit")


def _minutes_ago(minutes):
    from datetime import timedelta
    from django.utils import timezone
    return timezone.now() - timedelta(minutes=minutes)


class TransactionView(APIView):
    def get(self, request, pk):
        try:
            txn = MpesaTransaction.objects.get(pk=pk, payer=request.user)
        except MpesaTransaction.DoesNotExist:
            raise Http404
        return Response(_txn_json(txn))


class WalletView(APIView):
    def get(self, request):
        wallet = Wallet.for_user(request.user)
        return Response({
            "balance": str(wallet.balance),
            "entries": [{"id": entry.id, "amount": str(entry.amount), "kind": entry.kind,
                         "memo": entry.memo, "created_at": entry.created_at} for entry in wallet.entries.all()[:25]],
            "payouts": [{"id": payout.id, "amount": str(payout.amount), "status": payout.status,
                         "requested_at": payout.requested_at} for payout in request.user.payouts.all()[:10]],
            "held_for_you": str(sum((hold.amount for hold in EscrowHold.objects.filter(
                payee=request.user, status__in=["held", "frozen"])), 0)),
        })


class PayoutRequestView(PaymentThrottle, APIView):
    def post(self, request):
        try:
            payout = services.request_payout(request.user, request.data.get("amount") or 0,
                                             request.data.get("phone") or None)
        except services.InsufficientFunds:
            raise ValidationError({"amount": "That is more than your wallet balance."})
        except ValueError as exc:
            raise ValidationError({"amount": str(exc)})
        return Response({"id": payout.id, "status": payout.status, "amount": str(payout.amount)},
                        status=status.HTTP_201_CREATED)


class TenantSummaryView(APIView):
    """Tenant hub summary. Rent/deposit payment destinations are not exposed until direct pay is implemented."""

    def get(self, request):
        lease = Lease.objects.filter(tenant=request.user, status=LeaseStatus.ACTIVE).select_related("unit__property").first()
        if not lease:
            raise Http404
        open_invoices = [invoice for invoice in lease.invoices.all() if invoice.balance() > 0]
        today = date.today()
        next_due = min((invoice.due_date for invoice in open_invoices), default=None)
        history = RentPayment.objects.filter(invoice__lease=lease).order_by("-paid_on", "-id")[:10]
        destinations = list(
            LandlordPaymentDestination.objects.filter(
                landlord=lease.unit.property.landlord, is_active=True, is_verified=True
            ).order_by("-is_primary", "label").values(
                "id", "method", "label", "account_name", "account_reference", "paybill_account",
                "bank_name", "phone_number", "instructions", "is_primary"
            )
        )
        return Response({
            "unit": f"{lease.unit.property.name}, {lease.unit.label}",
            "due_in_days": (next_due - today).days if next_due else None,
            "due_day": lease.rent_due_day,
            "total": str(sum((invoice.balance() for invoice in open_invoices), 0)),
            "invoices": [{"id": invoice.id, "period": invoice.period, "balance": str(invoice.balance()),
                          "due_date": invoice.due_date} for invoice in open_invoices],
            "items": [[f"Rent {invoice.period:%b %Y}", str(invoice.balance())] for invoice in open_invoices],
            "payment_mode": "direct_to_landlord" if destinations else "direct_to_landlord_setup_required",
            "payment_instructions": "Pay the landlord directly using one of the verified destinations below." if destinations else None,
            "payment_destinations": destinations,
            "paybill": None,
            "account": None,
            "lease": lease.id,
            "deposit_due": str(lease.deposit_amount) if (lease.deposit_amount > 0 and not lease.deposit_paid) else "0",
            "history": [{"title": "Rent payment", "ref": payment.reference, "amount": str(payment.amount),
                         "note": payment.get_method_display(), "date": payment.paid_on} for payment in history],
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
        accepted = Response({"ResultCode": 0, "ResultDesc": "Accepted"})
        if kind == "timeout":
            return accepted
        try:
            result = request.data["Result"]
            originator_id, code = result["OriginatorConversationID"], int(result["ResultCode"])
        except (KeyError, TypeError, ValueError):
            return accepted
        items = {item.get("Key"): item.get("Value") for item in
                 (result.get("ResultParameters") or {}).get("ResultParameter", [])}
        services.finish_payout(originator_id, code == 0, str(items.get("TransactionReceipt", "")),
                               str(result.get("ResultDesc", "")))
        return accepted


class PayoutQueueView(APIView):
    permission_classes = [IsPlatformStaff]

    def get(self, request):
        queryset = Payout.objects.select_related("user").filter(
            status=request.query_params.get("status", PayoutStatus.QUEUED))[:100]
        return Response([{"id": payout.id, "user": payout.user.full_name or payout.user.phone,
                          "amount": str(payout.amount), "status": payout.status,
                          "requested_at": payout.requested_at} for payout in queryset])


class RunPayoutsView(APIView):
    permission_classes = [IsPlatformStaff]

    def post(self, request):
        sent, failed = services.run_payouts(actor=request.user)
        return Response({"sent": sent, "failed": failed})
