from datetime import date

from django.db.models import Count, Q, Sum
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.payments import services as pay
from apps.payments.models import LedgerEntry, MpesaTransaction, TxnPurpose, Wallet
from apps.services.models import ProviderProfile, ProviderStatus, ServiceCategory
from apps.tenant_requests.mpesa import MpesaError

from . import services
from .models import ACTIVE, Offer, OfferStatus, OrderStatus, Presence, ServiceOrder

STEP_INDEX = {OrderStatus.ACCEPTED: 0, OrderStatus.PICKED_UP: 1, OrderStatus.ON_THE_WAY: 2, OrderStatus.DELIVERED: 3}


def order_json(o, viewer=None):
    p = o.provider
    return {
        "id": o.id, "category": o.category.slug, "title": o.category.name_en, "description": o.description, "pickup": o.pickup_text, "drop_off": o.drop_text,
        "price": str(o.price), "tip": str(o.tip), "total": str(o.total), "status": o.status, "created_at": o.created_at,
        "provider": {"id": p.id, "name": p.business_name, "phone": p.phone} if p else None,
        "step": STEP_INDEX.get(o.status),
    }


def provider_of(user):
    p = getattr(user, "provider_profile", None)
    if not p or p.status != ProviderStatus.APPROVED:
        raise PermissionDenied("Only approved service providers can do this.")
    return p


class OrderListCreateView(APIView):
    throttle_scope = "pay"

    def get(self, request):
        qs = ServiceOrder.objects.select_related("category", "provider")
        if request.query_params.get("as") == "pro":
            qs = qs.filter(provider=provider_of(request.user))
        else:
            qs = qs.filter(customer=request.user)
        return Response([order_json(o) for o in qs[:50]])

    def post(self, request):
        d = request.data
        try:
            cat = ServiceCategory.objects.get(slug=d.get("category"), is_active=True)
        except ServiceCategory.DoesNotExist:
            raise ValidationError({"category": "Pick a service."})
        try:
            price, tip = pay.money(d.get("price") or 0), pay.money(d.get("tip") or 0)
        except Exception:
            raise ValidationError({"price": "Enter an amount."})
        if not (50 <= price <= 200000) or not (0 <= tip <= 50000):
            raise ValidationError({"price": "The price must be between KES 50 and KES 200,000."})
        if (price + tip) != (price + tip).to_integral_value():
            raise ValidationError({"price": "Use whole shillings."})
        desc = str(d.get("description") or "").strip()
        if not desc:
            raise ValidationError({"description": "Say what you need."})
        order = ServiceOrder.objects.create(customer=request.user, category=cat, description=desc[:400], pickup_text=str(d.get("pickup") or "")[:200],
                                            drop_text=str(d.get("drop_off") or "")[:200], price=price, tip=tip)
        try:
            txn = pay.start_stk(request.user, TxnPurpose.ORDER, order.id, order.total, d.get("phone") or None, "Makao order")
        except MpesaError as e:
            order.status = OrderStatus.CANCELLED
            order.save(update_fields=["status"])
            return Response({"detail": str(e)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({**order_json(order), "transaction": txn.id}, status=status.HTTP_201_CREATED)


class OrderDetailView(APIView):
    def get(self, request, pk):
        o = ServiceOrder.objects.select_related("category", "provider").filter(pk=pk).filter(Q(customer=request.user) | Q(provider__user=request.user)).first()
        if not o:
            raise Http404
        return Response(order_json(o))


class ActiveOrderView(APIView):
    """The customer's live tracker card."""

    def get(self, request):
        o = ServiceOrder.objects.select_related("category", "provider").filter(customer=request.user, status__in=[*ACTIVE, OrderStatus.DELIVERED]).first()
        if not o:
            raise Http404
        trips = ServiceOrder.objects.filter(provider=o.provider, status=OrderStatus.COMPLETED).count()
        return Response({"id": o.id, "title": o.category.name_en, "eta": "", "step": STEP_INDEX[o.status], "status": o.status,
                         "rider": {"name": o.provider.business_name, "plate": "", "rating": None, "trips": trips}})


class _CustomerAction(APIView):
    def order(self, request, pk):
        o = ServiceOrder.objects.filter(pk=pk, customer=request.user).first()
        if not o:
            raise Http404
        return o


class ConfirmView(_CustomerAction):
    def post(self, request, pk):
        o = self.order(request, pk)
        try:
            o = services.complete(o.id, actor=request.user)
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response(order_json(o))


class CancelView(_CustomerAction):
    def post(self, request, pk):
        o = self.order(request, pk)
        try:
            o = services.cancel(o.id, actor=request.user)
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response(order_json(o))


class DisputeOrderView(APIView):
    def post(self, request, pk):
        from apps.adminops import services as ops

        o = ServiceOrder.objects.filter(pk=pk).filter(Q(customer=request.user) | Q(provider__user=request.user)).first()
        if not o:
            raise Http404
        try:
            d = ops.open_dispute("order", o.id, request.user, str(request.data.get("claim") or "")[:200], str(request.data.get("note") or "")[:600])
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response({"id": d.id, "status": d.status}, status=status.HTTP_201_CREATED)


class ProDashboardView(APIView):
    def get(self, request):
        p = provider_of(request.user)
        online = getattr(getattr(p, "presence", None), "online", False)
        now = timezone.now()
        today = date.today()
        earned = LedgerEntry.objects.filter(wallet__user=request.user, kind="escrow_release", created_at__date=today).aggregate(t=Sum("amount"))["t"] or 0
        trips = ServiceOrder.objects.filter(provider=p, completed_at__date=today).count()
        offer = (Offer.objects.select_related("order__category").filter(provider=p, status=OfferStatus.PENDING, expires_at__gt=now,
                                                                         order__status=OrderStatus.DISPATCHING).order_by("expires_at").first())
        req = None
        if offer:
            o = offer.order
            req = {"order": o.id, "title": o.category.name_en, "payout": str(o.total), "base": str(o.price), "tip": str(o.tip),
                   "seconds": max(0, int((offer.expires_at - now).total_seconds())),
                   "pickup": {"place": o.pickup_text, "detail": o.description, "km": None}, "drop": {"place": o.drop_text, "detail": "", "km": None}}
        tasks = ServiceOrder.objects.select_related("category").filter(provider=p, status__in=ACTIVE)
        return Response({
            "hub": ", ".join(c.name for c in p.counties.all()[:2]), "surge": "", "status": "Accepting orders" if online else "Offline", "online": online,
            "today_total": str(earned), "trips": trips, "request": req,
            "wallet": {"balance": str(Wallet.for_user(request.user).balance), "till": p.phone},
            "tasks": [{"id": t.id, "time": t.accepted_at, "title": t.category.name_en, "amount": str(t.total), "place": t.pickup_text or t.drop_text, "status": t.status} for t in tasks],
            "hubs": [],
        })


class ProStatusView(APIView):
    def post(self, request):
        p = provider_of(request.user)
        pr, _ = Presence.objects.get_or_create(provider=p)
        pr.online = bool(request.data.get("online"))
        pr.save()
        return Response({"online": pr.online})


class _ProAction(APIView):
    def provider(self, request):
        return provider_of(request.user)


class AcceptView(_ProAction):
    def post(self, request, pk):
        try:
            o = services.accept(pk, self.provider(request))
        except ServiceOrder.DoesNotExist:
            raise Http404
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_409_CONFLICT)
        return Response(order_json(o))


class DeclineView(_ProAction):
    def post(self, request, pk):
        n = Offer.objects.filter(order_id=pk, provider=self.provider(request), status=OfferStatus.PENDING).update(status=OfferStatus.DECLINED)
        if not n:
            raise Http404
        return Response({"status": "declined"})


class AdvanceView(_ProAction):
    def post(self, request, pk):
        try:
            o = services.advance(pk, self.provider(request), request.data.get("to"))
        except ServiceOrder.DoesNotExist:
            raise Http404
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response(order_json(o))
