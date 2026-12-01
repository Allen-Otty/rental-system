from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import LandlordVerification, VerificationStatus
from apps.accounts.permissions import IsPlatformStaff
from apps.geo.models import County
from apps.audit.utils import log_action
from apps.orders.models import Presence
from apps.payments import services as pay
from apps.payments.models import EscrowHold, LedgerEntry, MpesaTransaction, Payout, Wallet, WalletKind
from apps.properties.models import Unit, UnitStatus
from apps.services.models import ProviderProfile, ProviderStatus
from apps.tenancy.models import Lease, LeaseStatus

from . import services
from .models import Dispute, DisputeStatus, Evidence


def dispute_json(d):
    return {"id": d.id, "ref": f"DSP-{d.id}", "kind": d.kind, "ref_id": d.ref_id, "title": d.claim or d.get_kind_display(), "unit": f"{d.get_kind_display()} #{d.ref_id}",
            "amount": str(d.amount), "claim": d.claim, "note": d.note, "status": d.status, "resolution": d.resolution,
            "opened_by": d.opened_by.full_name or d.opened_by.phone, "against": (d.against.full_name or d.against.phone) if d.against_id else "",
            "evidence": [{"text": e.text, "url": e.url, "by": e.added_by_id} for e in d.evidence.all()]}


class DashboardView(APIView):
    permission_classes = [IsPlatformStaff]

    def get(self, request):
        escrow, plat = Wallet.system(WalletKind.ESCROW), Wallet.system(WalletKind.PLATFORM)
        first = date.today().replace(day=1)
        prev = (first - timedelta(days=1)).replace(day=1)
        fees = LedgerEntry.objects.filter(wallet=plat, kind="platform_fee")
        this = fees.filter(created_at__date__gte=first).aggregate(t=Sum("amount"))["t"] or Decimal("0")
        last = fees.filter(created_at__date__gte=prev, created_at__date__lt=first).aggregate(t=Sum("amount"))["t"] or Decimal("0")
        growth = f"{'+' if this >= last else '-'}{abs((this - last) / last * 100):.1f}%" if last else ""
        done = MpesaTransaction.objects.exclude(status="pending")
        rate = f"{done.filter(status='success').count() / done.count() * 100:.1f}%" if done.exists() else "n/a"
        units = Unit.objects.count()
        occupied = Unit.objects.filter(status=UnitStatus.OCCUPIED).count()
        kyc = [{"id": v.id, "name": v.landlord.full_name or v.landlord.phone, "role": "Landlord", "doc": f"{v.documents.count()} document(s) uploaded", "kind": "landlord"}
               for v in LandlordVerification.objects.filter(status=VerificationStatus.PENDING).select_related("landlord")[:20]]
        kyc += [{"id": p.id, "name": p.business_name, "role": "Service provider", "doc": f"KRA PIN {p.kra_pin}", "kind": "provider"}
                for p in ProviderProfile.objects.filter(status=ProviderStatus.PENDING)[:20]]
        return Response({
            "counties": ["All", *County.objects.filter(properties__isnull=False).distinct().values_list("name", flat=True)[:8]],
            "vault": {"held": str(escrow.balance), "cut": str(plat.balance), "growth": growth, "queue": Payout.objects.filter(status="queued").count()},
            "disputes": [dispute_json(d) for d in Dispute.objects.filter(status=DisputeStatus.OPEN).select_related("opened_by", "against")[:20]],
            "kyc": kyc,
            "health": [[str(Lease.objects.filter(status=LeaseStatus.ACTIVE, tenant__isnull=False).count()), "Active tenants", ""],
                       [str(units), "Listed units", f"{round(occupied / units * 100)}% occupied" if units else ""],
                       [str(Presence.objects.filter(online=True).count()), "Pros online", ""], [rate, "M-Pesa success rate", "STK push"]],
        })


class DisputeListView(APIView):
    permission_classes = [IsPlatformStaff]

    def get(self, request):
        qs = Dispute.objects.filter(status=request.query_params.get("status", "open")).select_related("opened_by", "against")
        return Response([dispute_json(d) for d in qs[:100]])


class ResolveView(APIView):
    permission_classes = [IsPlatformStaff]

    def post(self, request, pk):
        try:
            d = services.resolve_dispute(pk, request.data.get("outcome"), request.user, request.data.get("payee_amount"))
        except Dispute.DoesNotExist:
            raise Http404
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response(dispute_json(d))


class EvidenceView(APIView):
    """Either side adds a note or a link (photo, video, receipt). Staff see it all."""

    def post(self, request, pk):
        d = Dispute.objects.filter(pk=pk, status=DisputeStatus.OPEN).filter(Q(opened_by=request.user) | Q(against=request.user)).first()
        if not d:
            raise Http404
        text, url = str(request.data.get("text") or "")[:600], str(request.data.get("url") or "")[:200]
        if not (text or url):
            raise ValidationError({"detail": "Add a note or a link."})
        Evidence.objects.create(dispute=d, added_by=request.user, text=text, url=url)
        return Response(dispute_json(d), status=status.HTTP_201_CREATED)


class ProviderDecisionView(APIView):
    permission_classes = [IsPlatformStaff]

    def post(self, request, pk, decision):
        p = ProviderProfile.objects.filter(pk=pk).first()
        if not p or decision not in ("approve", "reject"):
            raise Http404
        if decision == "reject" and not str(request.data.get("reason") or "").strip():
            raise ValidationError({"detail": "A reason is required."})
        p.status = ProviderStatus.APPROVED if decision == "approve" else ProviderStatus.REJECTED
        p.rejection_reason = "" if decision == "approve" else str(request.data["reason"])[:200]
        p.reviewed_by, p.reviewed_at = request.user, timezone.now()
        p.save()
        log_action(request.user, f"provider.{decision}", p)
        return Response({"id": p.id, "status": p.status})


class DepositSettleView(APIView):
    """Landlord gives the deposit back, or the tenant agrees to release it. Anything contested goes to a dispute."""

    def post(self, request, lease_id):
        lease = Lease.objects.select_related("unit__property").filter(pk=lease_id).first()
        hold = EscrowHold.objects.filter(kind="deposit", ref_id=lease_id).first()
        if not lease or not hold:
            raise Http404
        if hold.status != "held":
            raise ValidationError({"detail": "This deposit is in dispute or already settled. Staff will decide."})
        outcome, u = request.data.get("outcome"), request.user
        is_landlord, is_tenant = lease.unit.property.landlord_id == u.id, lease.tenant_id == u.id
        if not ((outcome == "refund" and is_landlord) or (outcome == "release" and is_tenant)):
            raise ValidationError({"detail": "The landlord can refund the deposit, and the tenant can agree to release it."})
        try:
            pay.settle_hold(hold.id, outcome, actor=u)
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response({"status": outcome})


class DepositDisputeView(APIView):
    def post(self, request, lease_id):
        try:
            d = services.open_dispute("deposit", lease_id, request.user, str(request.data.get("claim") or "")[:200], str(request.data.get("note") or "")[:600])
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response(dispute_json(d), status=status.HTTP_201_CREATED)


class RunJobsView(APIView):
    """Hit this once a minute from any scheduler (e.g. cron-job.org). The secret in the URL is the only credential."""

    permission_classes = []
    authentication_classes = []
    throttle_classes = []

    def post(self, request, secret):
        import hmac

        from django.conf import settings

        from apps.orders.services import run_jobs

        if not settings.JOBS_SECRET or not hmac.compare_digest(secret, settings.JOBS_SECRET):
            raise Http404
        return Response(run_jobs())
