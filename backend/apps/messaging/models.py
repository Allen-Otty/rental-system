import hashlib
import json

from django.conf import settings
from django.db import models


class Conversation(models.Model):
    """A private thread between a tenant and a landlord about a unit."""

    tenant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversations_as_tenant")
    landlord = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversations_as_landlord")
    unit = models.ForeignKey("properties.Unit", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    last_message_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-last_message_at"]
        constraints = [models.UniqueConstraint(fields=["tenant", "landlord", "unit"], name="one_thread_per_pair_and_unit")]

    def includes(self, user):
        return user.id in (self.tenant_id, self.landlord_id)

    def other(self, user):
        return self.landlord if user.id == self.tenant_id else self.tenant


class Message(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    body = models.CharField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]


class AgreementStatus(models.TextChoices):
    DRAFT = "draft", "Waiting for the landlord to sign"
    LANDLORD_SIGNED = "landlord_signed", "Waiting for the tenant"
    SIGNED = "signed", "Signed by both"


class LeaseAgreement(models.Model):
    """The wording is frozen when it is created. A signature is tied to a hash of that exact wording."""

    lease = models.ForeignKey("tenancy.Lease", on_delete=models.PROTECT, related_name="agreements")
    terms = models.JSONField()
    document_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=AgreementStatus.choices, default=AgreementStatus.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    @staticmethod
    def hash_terms(terms) -> str:
        return hashlib.sha256(json.dumps(terms, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


class Signature(models.Model):
    agreement = models.ForeignKey(LeaseAgreement, on_delete=models.PROTECT, related_name="signatures")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    role = models.CharField(max_length=8)  # landlord / tenant
    document_hash = models.CharField(max_length=64)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True)
    signed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["agreement", "role"], name="one_signature_per_role")]
