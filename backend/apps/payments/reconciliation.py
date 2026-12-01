"""Read-only internal wallet reconciliation. Provider settlement is a separate control."""
from decimal import Decimal
from django.db.models import Sum
from .models import Wallet, EscrowHold, HoldStatus, WalletKind


def wallet_discrepancies():
    """Compare materialized wallet balances with the sum of their postings."""
    for wallet in Wallet.objects.annotate(posted=Sum("entries__amount")).iterator():
        expected = wallet.posted or Decimal("0.00")
        if wallet.balance != expected:
            yield {"wallet_id": wallet.pk, "balance": wallet.balance, "ledger_total": expected}


def escrow_discrepancy():
    expected = EscrowHold.objects.filter(status__in=[HoldStatus.HELD, HoldStatus.FROZEN]).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    actual = Wallet.objects.filter(kind=WalletKind.ESCROW).values_list("balance", flat=True).first() or Decimal("0.00")
    return None if actual == expected else {"balance": actual, "held_total": expected}
