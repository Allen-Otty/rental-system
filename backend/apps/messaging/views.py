from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.properties.models import Unit
from apps.tenancy.models import Lease

from . import services
from .models import Conversation, LeaseAgreement, Message


def convo_json(c, user):
    last = c.messages.last()
    o = c.other(user)
    return {"id": c.id, "with": {"id": o.id, "name": o.full_name or o.phone, "role": o.role}, "unit": c.unit_id,
            "unit_label": f"{c.unit.property.name}, {c.unit.label}" if c.unit_id else "",
            "last": {"body": last.body, "at": last.created_at, "mine": last.sender_id == user.id} if last else None,
            "unread": c.messages.filter(read_at__isnull=True).exclude(sender=user).count()}


def msg_json(m, user):
    return {"id": m.id, "from": "me" if m.sender_id == user.id else "them", "text": m.body, "time": m.created_at.strftime("%H:%M"), "at": m.created_at}


def agreement_json(a):
    sigs = {s.role: s for s in a.signatures.all()}
    return {"id": a.id, "lease": a.lease_id, "status": a.status, "terms": a.terms, "document_hash": a.document_hash,
            "signed": {r: s.signed_at for r, s in sigs.items()}}


def mine(user):
    return Conversation.objects.filter(Q(tenant=user) | Q(landlord=user)).select_related("unit__property")


class ConversationListView(APIView):
    def get(self, request):
        return Response([convo_json(c, request.user) for c in mine(request.user)[:50]])

    def post(self, request):
        """A tenant starts a thread about a unit, or a landlord starts one with the tenant of a lease."""
        u = request.user
        if request.data.get("lease"):
            lease = Lease.objects.select_related("unit__property").filter(pk=request.data["lease"], unit__property__landlord=u).first()
            if not lease or not lease.tenant_id:
                raise Http404
            c, _ = Conversation.objects.get_or_create(tenant_id=lease.tenant_id, landlord=u, unit=lease.unit)
        else:
            unit = Unit.objects.select_related("property__landlord").filter(pk=request.data.get("unit")).first()
            if not unit:
                raise Http404
            if unit.property.landlord_id == u.id:
                raise ValidationError({"detail": "This is your own listing."})
            c, _ = Conversation.objects.get_or_create(tenant=u, landlord=unit.property.landlord, unit=unit)
        return Response(convo_json(c, u), status=status.HTTP_201_CREATED)


class MessageView(APIView):
    throttle_scope = "chat"

    def _convo(self, request, pk):
        c = Conversation.objects.filter(pk=pk).first()
        if not c or not c.includes(request.user):
            raise Http404
        return c

    def get(self, request, pk):
        c = self._convo(request, pk)
        qs = c.messages.all()
        after = request.query_params.get("after")
        if after and after.isdigit():
            qs = qs.filter(id__gt=int(after))
        msgs = list(qs[:200])
        c.messages.filter(read_at__isnull=True).exclude(sender=request.user).update(read_at=timezone.now())
        return Response([msg_json(m, request.user) for m in msgs])

    def post(self, request, pk):
        c = self._convo(request, pk)
        body = str(request.data.get("body") or "").strip()
        if not body:
            raise ValidationError({"body": "Write a message."})
        m = Message.objects.create(conversation=c, sender=request.user, body=body[:2000])
        Conversation.objects.filter(pk=c.pk).update(last_message_at=m.created_at)
        return Response(msg_json(m, request.user), status=status.HTTP_201_CREATED)


class ThreadView(APIView):
    """One call for the chat screen: the other person, the agreement, and the messages."""

    def get(self, request):
        qs = mine(request.user)
        cid = request.query_params.get("conversation")
        c = qs.filter(pk=cid).first() if cid else qs.first()
        if not c:
            raise Http404
        o = c.other(request.user)
        lease = (Lease.objects.filter(unit=c.unit, tenant_id=c.tenant_id).order_by("-id").first()) if c.unit_id else None
        ag = lease.agreements.first() if lease else None
        c.messages.filter(read_at__isnull=True).exclude(sender=request.user).update(read_at=timezone.now())
        return Response({
            "conversation": c.id,
            "with": {"name": o.full_name or o.phone, "unit": f"{c.unit.property.name}, {c.unit.label}" if c.unit_id else "", "verified": bool(getattr(o, "landlord_verified", False))},
            "agreement": agreement_json(ag) if ag else None,
            "lease": ({"id": lease.id, "unit": lease.unit.label, "term": f"{lease.start_date} to {lease.end_date}", "rent": str(lease.rent_amount), "escrow": str(lease.deposit_amount),
                       "signed_by": ""} if lease else None),
            "messages": [msg_json(m, request.user) for m in c.messages.all()[:200]], "checklist": 0,
        })


class AgreementCreateView(APIView):
    def post(self, request):
        lease = Lease.objects.select_related("unit__property__landlord").filter(pk=request.data.get("lease")).first()
        if not lease or lease.unit.property.landlord_id != request.user.id:
            raise Http404
        if lease.agreements.exists():
            raise ValidationError({"detail": "This lease already has an agreement."})
        return Response(agreement_json(services.create_agreement(lease, request.user)), status=status.HTTP_201_CREATED)


class AgreementDetailView(APIView):
    def get(self, request, pk):
        a = LeaseAgreement.objects.select_related("lease__unit__property").filter(pk=pk).first()
        if not a or request.user.id not in (a.lease.tenant_id, a.lease.unit.property.landlord_id):
            raise Http404
        return Response(agreement_json(a))


class AgreementSignView(APIView):
    throttle_scope = "login"  # password re-entry: same limit as signing in

    def post(self, request, pk):
        ip = (request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR")) or None
        try:
            a = services.sign(pk, request.user, request.data.get("password"), ip, request.META.get("HTTP_USER_AGENT", ""))
        except LeaseAgreement.DoesNotExist:
            raise Http404
        except PermissionError:
            raise Http404
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response(agreement_json(a))
