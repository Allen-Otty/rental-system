from decimal import Decimal

from django.conf import settings
from django.db import models, transaction


class WalletKind(models.TextChoices):
    USER = "user", "User"
    PLATFORM = "platform", "Platform fees"
    ESCROW = "escrow", "Escrow (held for others)"


class Wallet(models.Model):
    """A balance in KES. The platform and escrow wallets are singletons; every user gets one on demand."""

    kind = models.CharField(max_length=8, choices=WalletKind.choices, default=WalletKind.USER)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="wallet")
    balance = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind"], condition=~models.Q(kind="user"), name="one_system_wallet_per_kind")]

    @classmethod
    def for_user(cls, user):
        w, _ = cls.objects.get_or_create(user=user, defaults={"kind": WalletKind.USER})
        return w

    @classmethod
    def system(cls, kind):
        w, _ = cls.objects.get_or_create(kind=kind, user=None)
        return w


class LedgerEntry(models.Model):
    """Append-only. Every balance change has one; balance_after lets anyone audit a wallet."""

    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, related_name="entries")
    amount = models.DecimalField(max_digits=14, decimal_places=2)  # signed
    balance_after = models.DecimalField(max_digits=14, decimal_places=2)
    kind = models.CharField(max_length=24, db_index=True)
    ref_type = models.CharField(max_length=24, blank=True)
    ref_id = models.PositiveIntegerField(null=True, blank=True)
    memo = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class TxnPurpose(models.TextChoices):
    RENT = "rent", "Rent"
    DEPOSIT = "deposit", "Deposit"
    ORDER = "order", "Service order"


class TxnStatus(models.TextChoices):
    PENDING = "pending", "Waiting for the customer"
    SUCCESS = "success", "Paid"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled by customer"
    MISMATCH = "mismatch", "Amount did not match (needs review)"


class MpesaTransaction(models.Model):
    """One STK push. `purpose` + `ref_id` say what it pays for; a handler registered for the purpose does the work."""

    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="mpesa_transactions")
    purpose = models.CharField(max_length=8, choices=TxnPurpose.choices)
    ref_id = models.PositiveIntegerField()
    phone = models.CharField(max_length=16)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    merchant_request_id = models.CharField(max_length=64, blank=True)
    checkout_request_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    status = models.CharField(max_length=10, choices=TxnStatus.choices, default=TxnStatus.PENDING, db_index=True)
    mpesa_receipt = models.CharField(max_length=32, blank=True)
    result_code = models.IntegerField(null=True, blank=True)
    result_desc = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["mpesa_receipt"], condition=~models.Q(mpesa_receipt=""), name="unique_mpesa_receipt")]


class HoldKind(models.TextChoices):
    DEPOSIT = "deposit", "Tenancy deposit"
    ORDER = "order", "Service order"


class HoldStatus(models.TextChoices):
    HELD = "held", "Held in escrow"
    RELEASED = "released", "Released"
    REFUNDED = "refunded", "Refunded"
    SPLIT = "split", "Split by an admin"
    FROZEN = "frozen", "Frozen (dispute)"


class EscrowHold(models.Model):
    """Money paid in and not yet earned. Released, refunded or split exactly once."""

    kind = models.CharField(max_length=8, choices=HoldKind.choices)
    ref_id = models.PositiveIntegerField()
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    payee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    fee_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    fee_fixed = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Overrides fee_percent: the fee on a full release")
    status = models.CharField(max_length=10, choices=HoldStatus.choices, default=HoldStatus.HELD, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind", "ref_id"], name="one_hold_per_subject")]


class PayoutStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    PROCESSING = "processing", "Sent to M-Pesa"
    PAID = "paid", "Paid"
    FAILED = "failed", "Failed (returned to wallet)"


class Payout(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payouts")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    phone = models.CharField(max_length=16)
    status = models.CharField(max_length=10, choices=PayoutStatus.choices, default=PayoutStatus.QUEUED, db_index=True)
    originator_id = models.CharField(max_length=64, blank=True, db_index=True)
    mpesa_receipt = models.CharField(max_length=32, blank=True)
    result_desc = models.CharField(max_length=255, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-requested_at"]


def atomic(fn):
    def wrapper(*a, **k):
        with transaction.atomic():
            return fn(*a, **k)
    wrapper.__name__ = fn.__name__
    return wrapper
