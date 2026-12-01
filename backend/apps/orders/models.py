from django.conf import settings
from django.db import models

from apps.services.models import ProviderProfile, ServiceCategory


class OrderStatus(models.TextChoices):
    AWAITING_PAYMENT = "awaiting_payment", "Waiting for payment"
    DISPATCHING = "dispatching", "Finding a pro"
    ACCEPTED = "accepted", "Accepted"
    PICKED_UP = "picked_up", "Picked up"
    ON_THE_WAY = "on_the_way", "On the way"
    DELIVERED = "delivered", "Delivered"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"
    DISPUTED = "disputed", "In dispute"


ACTIVE = (OrderStatus.ACCEPTED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY)
STEPS = [OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY, OrderStatus.DELIVERED]  # the order a pro moves an order through


class ServiceOrder(models.Model):
    """An on-demand job (gas refill, errand, callout). The customer's money sits in escrow until it is confirmed."""

    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="service_orders")
    category = models.ForeignKey(ServiceCategory, on_delete=models.PROTECT, related_name="orders")
    provider = models.ForeignKey(ProviderProfile, null=True, blank=True, on_delete=models.PROTECT, related_name="orders")
    description = models.CharField(max_length=400)
    pickup_text = models.CharField(max_length=200, blank=True)
    drop_text = models.CharField(max_length=200, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    tip = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=16, choices=OrderStatus.choices, default=OrderStatus.AWAITING_PAYMENT, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def total(self):
        return self.price + self.tip


class OfferStatus(models.TextChoices):
    PENDING = "pending", "Waiting"
    ACCEPTED = "accepted", "Accepted"
    DECLINED = "declined", "Declined"
    EXPIRED = "expired", "Expired or taken"


class Offer(models.Model):
    order = models.ForeignKey(ServiceOrder, on_delete=models.CASCADE, related_name="offers")
    provider = models.ForeignKey(ProviderProfile, on_delete=models.CASCADE, related_name="offers")
    status = models.CharField(max_length=9, choices=OfferStatus.choices, default=OfferStatus.PENDING, db_index=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["order", "provider"], name="one_offer_per_provider")]


class Presence(models.Model):
    """Whether a pro is taking jobs right now."""

    provider = models.OneToOneField(ProviderProfile, on_delete=models.CASCADE, related_name="presence")
    online = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
