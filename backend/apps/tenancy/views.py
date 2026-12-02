from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.utils import timezone
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Role
from apps.accounts.permissions import IsPropertyManagerRole
from apps.audit.utils import log_action
from apps.properties.models import Unit, UnitStatus

from . import services
from .models import (LandlordSettings, Lease, LeaseStatus, MaintenanceRequest, MaintenanceUpdate, RentInvoice, RepairStatus,
                     LandlordPaymentDestination, RentalApplication, RentalApplicationStatus, RentalBooking, RentalBookingStatus,
                     Vendor, ViewingRequest, ViewingStatus)
from .serializers import (InvoiceSerializer, LandlordSettingsSerializer, LeaseSerializer, MaintenanceSerializer, PaymentSerializer,
                          LandlordPaymentDestinationSerializer, RentalApplicationSerializer, RentalBookingSerializer, VendorSerializer, ViewingSerializer)


def managed_units(user):
    return Unit.objects.managed_by(user)


class ManagerRequired(permissions.BasePermission):
    """Landlords, agents and staff."""

    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (u.role in (Role.LANDLORD, Role.AGENT) or u.is_platform_staff))


class LandlordSettingsView(APIView):
    permission_classes = [permissions.IsAuthenticated, ManagerRequired]

    def _obj(self, request):
        return LandlordSettings.objects.get_or_create(landlord=request.user)[0]

    def get(self, request):
        return Response(LandlordSettingsSerializer(self._obj(request)).data)

    def patch(self, request):
        s = LandlordSettingsSerializer(self._obj(request), data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)


class VendorViewSet(viewsets.ModelViewSet):
    serializer_class = VendorSerializer
    permission_classes = [permissions.IsAuthenticated, ManagerRequired]

    def get_queryset(self):
        return Vendor.objects.filter(landlord=self.request.user)

    def perform_create(self, serializer):
        serializer.save(landlord=self.request.user)


class LeaseViewSet(viewsets.ModelViewSet):
    serializer_class = LeaseSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        u = self.request.user
        qs = Lease.objects.select_related("unit", "unit__property")
        if u.is_platform_staff or u.role in (Role.LANDLORD, Role.AGENT):
            return qs.filter(unit__in=managed_units(u))
        return qs.filter(tenant=u)  # tenants only ever see their own lease

    def _managers_only(self):
        if not (self.request.user.is_platform_staff or self.request.user.role in (Role.LANDLORD, Role.AGENT)):
            raise PermissionDenied("Only landlords and agents can do this.")

    def create(self, request, *args, **kwargs):
        self._managers_only()
        return super().create(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        self._managers_only()
        return super().partial_update(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def end(self, request, pk=None):
        self._managers_only()
        lease = self.get_object()
        lease.status = LeaseStatus.ENDED
        lease.save(update_fields=["status"])
        lease.sync_unit_status()
        log_action(request.user, "lease.ended", lease)
        return Response(self.get_serializer(lease).data)

    @action(detail=True, methods=["post"], url_path="id-document", parser_classes=[MultiPartParser, FormParser])
    def id_document(self, request, pk=None):
        self._managers_only()
        lease = self.get_object()
        cfg = LandlordSettings.objects.filter(landlord=lease.unit.property.landlord).first()
        if not (cfg and cfg.collect_tenant_id_photo):
            raise ValidationError("This landlord's settings do not collect ID photos.")
        f = request.data.get("file")
        if not f or f.size > 5 * 1024 * 1024 or not str(f.name).lower().endswith((".jpg", ".jpeg", ".png", ".pdf")):
            raise ValidationError({"file": "Upload a JPG, PNG or PDF up to 5 MB."})
        lease.id_document = f
        lease.save(update_fields=["id_document"])
        log_action(request.user, "lease.id_document_added", lease)
        return Response({"detail": "Saved."}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="id-document/file")
    def id_document_file(self, request, pk=None):
        self._managers_only()
        lease = self.get_object()
        if not lease.id_document:
            raise Http404
        resp = FileResponse(lease.id_document.open("rb"))
        resp["Cache-Control"] = "private, no-store"
        return resp


class InvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = InvoiceSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        u = self.request.user
        qs = RentInvoice.objects.select_related("lease", "lease__unit").prefetch_related("payments")
        qs = qs.filter(lease__unit__in=managed_units(u)) if (u.is_platform_staff or u.role in (Role.LANDLORD, Role.AGENT)) else qs.filter(lease__tenant=u)
        p = self.request.query_params
        if p.get("lease"):
            qs = qs.filter(lease_id=p["lease"])
        if p.get("period"):
            qs = qs.filter(period=p["period"][:7] + "-01")
        if p.get("status") == "overdue":
            qs = services.overdue_invoices(qs)
        return qs

    def _managers_only(self):
        if not (self.request.user.is_platform_staff or self.request.user.role in (Role.LANDLORD, Role.AGENT)):
            raise PermissionDenied("Only landlords and agents can do this.")

    @action(detail=False, methods=["post"])
    def generate(self, request):
        self._managers_only()
        raw = request.data.get("month") or date.today().strftime("%Y-%m")
        try:
            month = date.fromisoformat(str(raw)[:7] + "-01")
        except ValueError:
            raise ValidationError({"month": "Use YYYY-MM."})
        leases = Lease.objects.filter(unit__in=managed_units(request.user))
        return Response({"created": services.generate_invoices(leases, month)})

    @action(detail=True, methods=["post"])
    def payments(self, request, pk=None):
        self._managers_only()
        inv = self.get_object()
        s = PaymentSerializer(data=request.data, context={"invoice": inv})
        s.is_valid(raise_exception=True)
        pay = s.save(invoice=inv, recorded_by=request.user)
        log_action(request.user, "rent.payment_recorded", pay, invoice=inv.pk, amount=str(pay.amount))
        return Response(InvoiceSerializer(inv).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"], url_path="remind-overdue")
    def remind_overdue(self, request):
        self._managers_only()
        invs = RentInvoice.objects.filter(lease__unit__in=managed_units(request.user))
        sent, skipped = services.send_overdue_reminders(invs, request.user)
        log_action(request.user, "rent.reminders_sent", None, sent=sent)
        return Response({"sent": sent, "skipped": skipped})


class MaintenanceViewSet(viewsets.ModelViewSet):
    serializer_class = MaintenanceSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def _is_manager(self, u):
        return u.is_platform_staff or u.role in (Role.LANDLORD, Role.AGENT)

    def get_queryset(self):
        u = self.request.user
        qs = MaintenanceRequest.objects.select_related("unit", "unit__property", "vendor", "reported_by").prefetch_related("updates")
        if self._is_manager(u):
            qs = qs.filter(unit__in=managed_units(u))
        else:
            qs = qs.filter(unit__leases__tenant=u, unit__leases__status=LeaseStatus.ACTIVE).distinct()
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        return qs

    def perform_create(self, serializer):
        u = self.request.user
        unit = serializer.validated_data["unit"]
        if self._is_manager(u):
            if not managed_units(u).filter(pk=unit.pk).exists():
                raise PermissionDenied("You do not manage this unit.")
        elif not Lease.objects.filter(unit=unit, tenant=u, status=LeaseStatus.ACTIVE).exists():
            raise PermissionDenied("You can only report problems in the unit you rent.")
        if not self._is_manager(u):  # tenants report problems; they don't pick vendors or statuses
            for k in ("vendor", "status", "visit_at"):
                serializer.validated_data.pop(k, None)
        elif serializer.validated_data.get("vendor") and serializer.validated_data["vendor"].landlord_id != unit.property.landlord_id:
            raise ValidationError({"vendor": "Choose one of the landlord's own vendors."})
        obj = serializer.save(reported_by=u)
        MaintenanceUpdate.objects.create(request=obj, author=u, text="Request created")
        log_action(u, "repair.created", obj)

    def perform_update(self, serializer):
        u = self.request.user
        if not self._is_manager(u):
            raise PermissionDenied("Only the landlord or agent can update a repair.")
        inst = serializer.instance
        new = serializer.validated_data
        vendor = new.get("vendor")
        if vendor and vendor.landlord_id != inst.unit.property.landlord_id:
            raise ValidationError({"vendor": "Choose one of the landlord's own vendors."})
        notes = []
        if vendor and vendor.pk != inst.vendor_id:
            notes.append(f"Vendor assigned: {vendor.name}")
        if "visit_at" in new and new["visit_at"] and new["visit_at"] != inst.visit_at:
            notes.append(f"Visit scheduled: {timezone.localtime(new['visit_at']):%b %d, %H:%M}")
        if "status" in new and new["status"] != inst.status:
            notes.append(f"Status: {dict(RepairStatus.choices)[new['status']]}")
        obj = serializer.save()
        for t in notes:
            MaintenanceUpdate.objects.create(request=obj, author=u, text=t)


class ViewingViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = ViewingSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        u = self.request.user
        qs = ViewingRequest.objects.select_related("unit", "unit__property", "requester")
        return qs.filter(Q(requester=u) | Q(unit__in=managed_units(u))).distinct()

    def perform_create(self, serializer):
        u = self.request.user
        unit = serializer.validated_data["unit"]
        if not Unit.objects.public().filter(pk=unit.pk).exists():
            raise ValidationError({"unit": "This home is not open for viewings."})
        if serializer.validated_data["preferred_at"] <= timezone.now():
            raise ValidationError({"preferred_at": "Pick a time in the future."})
        if ViewingRequest.objects.filter(unit=unit, requester=u, status__in=[ViewingStatus.REQUESTED, ViewingStatus.CONFIRMED]).exists():
            raise ValidationError("You already have a viewing booked for this home.")
        obj = serializer.save(requester=u)
        log_action(u, "viewing.requested", obj)

    def perform_update(self, serializer):
        u = self.request.user
        inst = serializer.instance
        new_status = self.request.data.get("status")
        if set(self.request.data.keys()) - {"status"}:
            raise ValidationError("Only the status can be changed.")
        is_manager = managed_units(u).filter(pk=inst.unit_id).exists()
        allowed = {ViewingStatus.CONFIRMED, ViewingStatus.DECLINED, ViewingStatus.COMPLETED} if is_manager else {ViewingStatus.CANCELLED} if inst.requester_id == u.id else set()
        if new_status not in allowed:
            raise PermissionDenied("You cannot set that status.")
        serializer.instance.status = new_status
        serializer.instance.save(update_fields=["status"])
        log_action(u, f"viewing.{new_status}", inst)


class LandlordPaymentDestinationViewSet(viewsets.ModelViewSet):
    serializer_class = LandlordPaymentDestinationSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        if user.is_platform_staff:
            return LandlordPaymentDestination.objects.select_related("landlord", "verified_by")
        if user.role == Role.LANDLORD:
            return LandlordPaymentDestination.objects.filter(landlord=user).select_related("landlord", "verified_by")
        return LandlordPaymentDestination.objects.none()

    def perform_create(self, serializer):
        user = self.request.user
        if user.role != Role.LANDLORD:
            raise PermissionDenied("Only landlords can register their own payment destinations.")
        with transaction.atomic():
            if serializer.validated_data.get("is_primary"):
                LandlordPaymentDestination.objects.filter(landlord=user, is_primary=True).update(is_primary=False)
            serializer.save(landlord=user, is_verified=False)

    def perform_update(self, serializer):
        destination = serializer.instance
        if not self.request.user.is_platform_staff and destination.landlord_id != self.request.user.id:
            raise PermissionDenied("You cannot edit another landlord's payment destination.")
        with transaction.atomic():
            if serializer.validated_data.get("is_primary"):
                LandlordPaymentDestination.objects.filter(
                    landlord=destination.landlord, is_primary=True
                ).exclude(pk=destination.pk).update(is_primary=False)
            serializer.save(is_verified=False, verified_by=None, verified_at=None)

    def perform_destroy(self, instance):
        if not self.request.user.is_platform_staff and instance.landlord_id != self.request.user.id:
            raise PermissionDenied("You cannot deactivate another landlord's payment destination.")
        instance.is_active = False
        instance.is_primary = False
        instance.save(update_fields=["is_active", "is_primary", "updated_at"])

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        if not request.user.is_platform_staff:
            raise PermissionDenied("Only platform administrators can verify payment destinations.")
        destination = self.get_object()
        destination.is_verified = True
        destination.verified_by = request.user
        destination.verified_at = timezone.now()
        destination.save(update_fields=["is_verified", "verified_by", "verified_at", "updated_at"])
        log_action(request.user, "payment_destination.verified", destination, landlord=destination.landlord_id)
        return Response(self.get_serializer(destination).data)



class RentalApplicationViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin,
                               viewsets.GenericViewSet):
    serializer_class = RentalApplicationSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        queryset = RentalApplication.objects.select_related(
            "unit", "unit__property", "applicant", "reviewed_by"
        ).prefetch_related("booking")
        if user.is_platform_staff:
            return queryset
        if user.role in (Role.LANDLORD, Role.AGENT):
            return queryset.filter(unit__in=managed_units(user))
        return queryset.filter(applicant=user)

    def perform_create(self, serializer):
        user = self.request.user
        if user.role != Role.TENANT:
            raise PermissionDenied("Only tenant accounts can submit rental applications.")
        unit = serializer.validated_data["unit"]
        if not Unit.objects.public().filter(pk=unit.pk).exists():
            raise ValidationError({"unit": "This home is not currently available for applications."})
        if RentalApplication.objects.filter(
            unit=unit, applicant=user,
            status__in=[RentalApplicationStatus.SUBMITTED, RentalApplicationStatus.UNDER_REVIEW,
                        RentalApplicationStatus.APPROVED],
        ).exists():
            raise ValidationError({"unit": "You already have an active application for this home."})
        application = serializer.save(applicant=user)
        log_action(user, "rental_application.submitted", application, unit=unit.pk)

    @action(detail=True, methods=["post"], url_path="review")
    def review(self, request, pk=None):
        application = self.get_object()
        user = request.user
        if not managed_units(user).filter(pk=application.unit_id).exists() and not user.is_platform_staff:
            raise PermissionDenied("Only the landlord or assigned agent can review this application.")
        if set(request.data.keys()) - {"status", "landlord_note"}:
            raise ValidationError("Only status and landlord_note can be changed during review.")
        new_status = request.data.get("status")
        allowed = [RentalApplicationStatus.UNDER_REVIEW, RentalApplicationStatus.APPROVED,
                   RentalApplicationStatus.REJECTED]
        if new_status not in allowed:
            raise ValidationError({"status": "Choose under_review, approved or rejected."})
        if application.status not in [RentalApplicationStatus.SUBMITTED, RentalApplicationStatus.UNDER_REVIEW]:
            raise ValidationError({"status": "This application is no longer awaiting review."})

        if new_status == RentalApplicationStatus.APPROVED:
            with transaction.atomic():
                unit = Unit.objects.select_for_update().select_related("property").get(pk=application.unit_id)
                if unit.status != UnitStatus.AVAILABLE:
                    raise ValidationError({"unit": "This unit is no longer available."}, code="conflict")
                if Lease.objects.filter(unit=unit, status=LeaseStatus.ACTIVE).exists():
                    raise ValidationError({"unit": "This unit already has an active tenancy."}, code="conflict")
                if RentalBooking.objects.filter(
                    unit=unit, status__in=[RentalBookingStatus.RESERVED, RentalBookingStatus.CONFIRMED]
                ).exists():
                    raise ValidationError({"unit": "This unit already has an active reservation."}, code="conflict")
                application.status = RentalApplicationStatus.APPROVED
                application.reviewed_by = user
                application.reviewed_at = timezone.now()
                application.landlord_note = str(request.data.get("landlord_note", ""))[:1500]
                application.save(update_fields=["status", "reviewed_by", "reviewed_at", "landlord_note", "updated_at"])
                booking = RentalBooking.objects.create(
                    application=application, unit=unit, tenant=application.applicant,
                    landlord=unit.property.landlord, agreed_rent=unit.rent_amount,
                    deposit_amount=unit.deposit_amount or 0,
                )
                Unit.objects.filter(pk=unit.pk).update(status=UnitStatus.RESERVED)
            log_action(user, "rental_application.approved", application, booking=booking.pk)
            return Response({
                "application": RentalApplicationSerializer(application, context={"request": request}).data,
                "booking": RentalBookingSerializer(booking, context={"request": request}).data,
            })
        application.status = new_status
        application.reviewed_by = user
        application.reviewed_at = timezone.now()
        application.landlord_note = str(request.data.get("landlord_note", ""))[:1500]
        application.save(update_fields=["status", "reviewed_by", "reviewed_at", "landlord_note", "updated_at"])
        log_action(user, f"rental_application.{new_status}", application)
        return Response(RentalApplicationSerializer(application, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="withdraw")
    def withdraw(self, request, pk=None):
        application = self.get_object()
        if application.applicant_id != request.user.id:
            raise PermissionDenied("Only the applicant can withdraw this application.")
        if application.status not in [RentalApplicationStatus.SUBMITTED, RentalApplicationStatus.UNDER_REVIEW]:
            raise ValidationError({"status": "This application can no longer be withdrawn."})
        application.status = RentalApplicationStatus.WITHDRAWN
        application.save(update_fields=["status", "updated_at"])
        log_action(request.user, "rental_application.withdrawn", application)
        return Response(RentalApplicationSerializer(application, context={"request": request}).data)


class RentalBookingViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = RentalBookingSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        queryset = RentalBooking.objects.select_related("application", "unit", "unit__property", "tenant", "landlord")
        if user.is_platform_staff:
            return queryset
        if user.role in (Role.LANDLORD, Role.AGENT):
            return queryset.filter(unit__in=managed_units(user))
        return queryset.filter(tenant=user)

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        booking = self.get_object()
        if booking.tenant_id != request.user.id:
            raise PermissionDenied("Only the tenant can confirm this reservation.")
        if booking.status != RentalBookingStatus.RESERVED:
            raise ValidationError({"status": "This reservation is not awaiting tenant confirmation."})
        if booking.expires_at <= timezone.now():
            self._release(booking, RentalBookingStatus.EXPIRED,
                          application_status=RentalApplicationStatus.REJECTED)
            raise ValidationError({"status": "This reservation has expired."}, code="conflict")
        booking.status = RentalBookingStatus.CONFIRMED
        booking.confirmed_at = timezone.now()
        booking.expires_at = timezone.now() + timedelta(hours=48)
        booking.save(update_fields=["status", "confirmed_at", "expires_at", "updated_at"])
        log_action(request.user, "rental_booking.confirmed", booking)
        return Response(self.get_serializer(booking).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        booking = self.get_object()
        is_tenant = booking.tenant_id == request.user.id
        is_manager = managed_units(request.user).filter(pk=booking.unit_id).exists() or request.user.is_platform_staff
        if not (is_tenant or is_manager):
            raise PermissionDenied("You cannot cancel this reservation.")
        if booking.status not in [RentalBookingStatus.RESERVED, RentalBookingStatus.CONFIRMED]:
            raise ValidationError({"status": "This reservation is already closed."})
        target = RentalApplicationStatus.WITHDRAWN if is_tenant else RentalApplicationStatus.REJECTED
        self._release(booking, RentalBookingStatus.CANCELLED, application_status=target)
        booking.refresh_from_db()
        log_action(request.user, "rental_booking.cancelled", booking)
        return Response(self.get_serializer(booking).data)

    @staticmethod
    @transaction.atomic
    def _release(booking, status_value, application_status=None):
        locked = RentalBooking.objects.select_for_update().select_related("unit").get(pk=booking.pk)
        if locked.status not in [RentalBookingStatus.RESERVED, RentalBookingStatus.CONFIRMED]:
            return locked
        locked.status = status_value
        locked.save(update_fields=["status", "updated_at"])
        if application_status:
            RentalApplication.objects.filter(pk=locked.application_id).update(status=application_status)
        has_lease = Lease.objects.filter(unit=locked.unit, status=LeaseStatus.ACTIVE).exists()
        has_booking = RentalBooking.objects.filter(
            unit=locked.unit, status__in=[RentalBookingStatus.RESERVED, RentalBookingStatus.CONFIRMED]
        ).exclude(pk=locked.pk).exists()
        if not has_lease and not has_booking:
            Unit.objects.filter(pk=locked.unit_id, status=UnitStatus.RESERVED).update(status=UnitStatus.AVAILABLE)
        return locked



class LandlordDashboardView(APIView):
    permission_classes = [permissions.IsAuthenticated, ManagerRequired]

    def get(self, request):
        return Response(services.landlord_dashboard(request.user))
