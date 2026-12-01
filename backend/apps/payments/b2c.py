"""M-Pesa B2C (pay out to a customer's phone). PAYOUT_BACKEND=mock pays instantly in dev and tests.

The daraja branch follows Safaricom's B2C API but has NOT been run against Safaricom: it needs an approved B2C
shortcode, an initiator and a security credential, and should be tried on the sandbox first.
"""
import uuid

import requests
from django.conf import settings

from apps.tenant_requests.mpesa import MpesaError, _base, _token

mock_outbox = []


class B2CError(Exception):
    pass


def send(payout):
    """Returns ("paid", receipt) for the mock, or ("processing", originator_id) once Safaricom has queued it."""
    msisdn = payout.phone.lstrip("+")
    if settings.PAYOUT_BACKEND == "mock":
        mock_outbox.append({"phone": msisdn, "amount": int(payout.amount), "id": payout.originator_id})
        return "paid", "MOCK" + uuid.uuid4().hex[:8].upper()
    missing = [n for n in ("MPESA_B2C_INITIATOR", "MPESA_B2C_SECURITY_CREDENTIAL", "MPESA_B2C_SHORTCODE", "MPESA_CALLBACK_BASE_URL", "MPESA_CALLBACK_SECRET")
               if not getattr(settings, n)]
    if missing:
        raise B2CError("Payouts are not configured.")
    base = f"{settings.MPESA_CALLBACK_BASE_URL}/api/v1/payments/mpesa/b2c/{settings.MPESA_CALLBACK_SECRET}"
    body = {
        "OriginatorConversationID": payout.originator_id, "InitiatorName": settings.MPESA_B2C_INITIATOR,
        "SecurityCredential": settings.MPESA_B2C_SECURITY_CREDENTIAL, "CommandID": "BusinessPayment", "Amount": int(payout.amount),
        "PartyA": settings.MPESA_B2C_SHORTCODE, "PartyB": msisdn, "Remarks": "Makao payout", "Occasion": f"payout {payout.id}",
        "QueueTimeOutURL": f"{base}/timeout/", "ResultURL": f"{base}/result/",
    }
    try:
        r = requests.post(f"{_base()}/mpesa/b2c/v3/paymentrequest", json=body, headers={"Authorization": f"Bearer {_token()}"}, timeout=20)
        data = r.json() if r.content else {}
    except (requests.RequestException, MpesaError) as e:
        raise B2CError("Could not reach M-Pesa.") from e
    if r.status_code != 200 or str(data.get("ResponseCode")) != "0":
        raise B2CError("M-Pesa did not accept the payout.")
    return "processing", payout.originator_id
