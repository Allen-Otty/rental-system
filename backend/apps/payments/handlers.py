"""What a successful M-Pesa payment does for each purpose that lives in the tenancy apps."""
from datetime import date

from django.conf import settings

from apps.tenancy.models import Lease, PaymentMethod, RentInvoice, RentPayment

from .models import HoldKind, TxnPurpose, Wallet, WalletKind
from .services import HandlerRefused, fee_split, hold_funds, post, register


@register(TxnPurpose.RENT)
def rent_paid(txn):
    inv = RentInvoice.objects.select_for_update().select_related("lease__unit__property").get(pk=txn.ref_id)
    if inv.lease.tenant_id != txn.payer_id or txn.amount <= 0 or txn.amount > inv.balance():
        raise HandlerRefused("Rent payment no longer matches the invoice; reconciliation required.")
    RentPayment.objects.create(invoice=inv, amount=txn.amount, method=PaymentMethod.MPESA, reference=txn.mpesa_receipt,
                               paid_on=date.today(), recorded_by=None, note="Paid in the app")
    landlord = inv.lease.unit.property.landlord
    fee, net = fee_split(txn.amount, settings.PLATFORM_FEE_PERCENT)
    post(Wallet.for_user(landlord), net, "rent_in", ref_type="invoice", ref_id=inv.id, memo=f"Rent {inv.period:%b %Y}")
    if fee:
        post(Wallet.system(WalletKind.PLATFORM), fee, "platform_fee", ref_type="invoice", ref_id=inv.id)


@register(TxnPurpose.DEPOSIT)
def deposit_paid(txn):
    lease = Lease.objects.select_for_update().select_related("unit__property").get(pk=txn.ref_id)
    if lease.deposit_paid:
        raise HandlerRefused("The deposit was already paid.")
    hold_funds(kind=HoldKind.DEPOSIT, ref_id=lease.id, payer=txn.payer, payee=lease.unit.property.landlord, amount=txn.amount,
               fee_percent=settings.PLATFORM_FEE_PERCENT, memo="Tenancy deposit")
    lease.deposit_paid = True
    lease.save(update_fields=["deposit_paid"])
