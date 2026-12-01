from django.db import transaction
from django.utils import timezone

from apps.audit.utils import log_action
from apps.tenancy.models import Lease

from .models import AgreementStatus, Conversation, LeaseAgreement, Signature


def standard_terms(lease: Lease) -> dict:
    """The agreement is generated from the lease so both sides see the same figures. Have a lawyer review the wording."""
    prop = lease.unit.property
    return {
        "landlord": prop.landlord.full_name or prop.landlord.phone, "tenant": lease.tenant_name, "premises": f"{prop.name}, unit {lease.unit.label}",
        "start_date": lease.start_date.isoformat(), "end_date": lease.end_date.isoformat(), "rent_amount": str(lease.rent_amount),
        "rent_due_day": lease.rent_due_day, "deposit_amount": str(lease.deposit_amount),
        "clauses": [
            "The tenant pays the rent on or before the due day each month.",
            "The deposit is held in escrow and returned after the tenancy, less any proven damage beyond fair wear and tear.",
            "Either party gives written notice before ending the tenancy, as the lease says.",
            "Disagreements about the deposit can be sent to Makao for review.",
        ],
    }


@transaction.atomic
def create_agreement(lease: Lease, landlord) -> LeaseAgreement:
    """The landlord issues it, signs it, and then the tenant signs."""
    if lease.unit.property.landlord_id != landlord.id:
        raise PermissionError
    terms = standard_terms(lease)
    ag = LeaseAgreement.objects.create(lease=lease, terms=terms, document_hash=LeaseAgreement.hash_terms(terms))
    return ag


@transaction.atomic
def sign(agreement_id, user, password, ip=None, user_agent=""):
    """Signing = a logged-in person re-confirms with their password. The signature records who, when, from where, and the document hash."""
    ag = LeaseAgreement.objects.select_for_update().select_related("lease__unit__property").get(pk=agreement_id)
    lease = ag.lease
    if user.id == lease.unit.property.landlord_id:
        role = "landlord"
    elif lease.tenant_id == user.id:
        role = "tenant"
    else:
        raise PermissionError
    if not user.check_password(password or ""):
        raise ValueError("That password is not right.")
    if ag.document_hash != LeaseAgreement.hash_terms(ag.terms):
        raise ValueError("The agreement has been altered. Ask for a new one.")
    if role == "tenant" and not ag.signatures.filter(role="landlord").exists():
        raise ValueError("The landlord has not signed yet.")
    if ag.signatures.filter(role=role).exists():
        raise ValueError("You have already signed this.")
    Signature.objects.create(agreement=ag, user=user, role=role, document_hash=ag.document_hash, ip=ip, user_agent=user_agent[:200])
    ag.status = AgreementStatus.SIGNED if ag.signatures.count() >= 2 else AgreementStatus.LANDLORD_SIGNED
    ag.save(update_fields=["status"])
    log_action(user, "agreement.signed", ag, role=role, hash=ag.document_hash)
    return ag
