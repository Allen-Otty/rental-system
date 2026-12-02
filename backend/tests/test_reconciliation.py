from decimal import Decimal
from apps.payments.models import Wallet
from apps.payments.services import post
from apps.payments.reconciliation import wallet_discrepancies, escrow_discrepancy


def test_wallet_reconciliation_detects_drift(landlord):
    wallet = Wallet.for_user(landlord)
    post(wallet, Decimal("1000.00"), "rent_in")
    assert list(wallet_discrepancies()) == []
    Wallet.objects.filter(pk=wallet.pk).update(balance=Decimal("999.00"))
    assert list(wallet_discrepancies()) == [
        {"wallet_id": wallet.pk, "balance": Decimal("999.00"), "ledger_total": Decimal("1000.00")}
    ]


def test_empty_escrow_reconciles(db):
    assert escrow_discrepancy() is None
