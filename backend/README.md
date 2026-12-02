# Rental platform backend (Django + PostGIS)

Backend foundation for the Kenya rental platform: phone-OTP auth, roles, landlord verification,
properties/units with GPS, automatic county/sub-county/constituency/ward assignment, spatial search, saved
search areas (with consent), media metadata, agent invitations and audit logging.

The existing static frontend in the repo root is untouched. Wiring it to this API is the next milestone.

## Run it

```bash
cd backend
docker compose up --build          # PostGIS + API on http://localhost:8000
docker compose exec web python manage.py createsuperuser   # asks for a phone number
docker compose exec web pytest
```

Without Docker you need PostgreSQL with PostGIS plus GDAL/GEOS/PROJ installed
(Windows is painful; prefer Docker or WSL). Then `cp .env.example .env`, `pip install -r requirements.txt`,
`python manage.py migrate`, `python manage.py runserver`.

## Load Kenya boundaries

```bash
python manage.py import_boundaries wards.geojson \
    --county-field COUNTY_NAM --subcounty-field SUBCOUNTY \
    --constituency-field CONSTITUEN --ward-field WARD
```

One ward-level GeoJSON can contain all levels: sub-counties, constituencies and counties are dissolved from their ward geometries.
Check your file's property names and pass them with the `--*-field` options.
**Before production, verify the dataset's provenance, boundary accuracy and licence, and add the
required attribution.** Sub-counties and constituencies are separate levels. If the source does not
contain a genuine sub-county field, do not substitute constituency names; those wards will have a null
sub-county until a verified source is imported.

## API (all under `/api/v1/`)

| Area | Endpoints |
|---|---|
| Auth | `POST auth/otp/request/`, `POST auth/otp/verify/` (creates account for new phones), `POST auth/login/` (email or phone + password), `POST auth/refresh/`, `POST auth/password/`, `GET/PATCH me/` |
| Landlord verification | `GET/POST landlord/verification/` (upload ID docs), `GET admin/verifications/`, `POST admin/verifications/{id}/approve\|reject/`, `GET verification-documents/{id}/file/` (owner or staff only) |
| Boundaries | `GET geo/counties/`, `geo/subcounties/?county=`, `geo/constituencies/?county=`, `geo/wards/?subcounty=&constituency=&q=`, `geo/wards/{id}/` (add `?geometry=1&simplify=0.002` for map polygons) |
| Counts for the map | `GET geo/counts/?level=county\|constituency\|ward&county=\|constituency=` returns available-unit counts only, no listings or geometry |
| Search | `GET units/nearby/?lat=&lng=&radius_km=`, `units/in-area/?ward=\|constituency=\|county=\|polygon=<GeoJSON>\|bbox=`, `units/markers/?bbox=` (one pin per property), plus filters `min_rent max_rent bedrooms min_bedrooms unit_type=a,b property_type q` |
| Listings | `properties/`, `units/` (CRUD, scoped by role), `units/{id}/media/` (metadata), `media/cloudinary-signature/` |
| Landlord payment destinations | Landlords: `GET/POST/PATCH/DELETE payment-destinations/`; admin: `POST payment-destinations/{id}/verify/`. Tenants with an active lease see only verified destinations in `mpesa/summary/`. Rent/deposit payments are still made directly to the landlord; Makao does not initiate or hold them. |
| Applications and bookings | Tenants: `GET/POST applications/`, `POST applications/{id}/withdraw/`; landlords/agents: `GET applications/`, `POST applications/{id}/review/` (`under_review`, `approved`, `rejected`). Approval creates a 48-hour reservation. Tenants: `GET rental-bookings/`, `POST rental-bookings/{id}/confirm/` or `cancel/`; managers can cancel. Run `python manage.py expire_bookings` on a scheduler to release expired reservations. A confirmed reservation has a further 48-hour lease-completion window. |
| Agents | `properties/{id}/agents/` (owner invites), `agent-invites/mine/`, `agent-invites/{token}/accept/` |
| Saved areas | `saved-searches/` (radius, area or drawn polygon; alert channels need explicit consent) |

## Rules enforced (and tested)

- Only tenant/landlord/agent can self-register; admin/staff are created by an admin. A role can't be changed through the API.
- A listing is public only if the unit is active and `available` **and** the landlord is verified by an admin.
- Landlords see only their properties; agents only properties they accepted an invite for; admins everything. Agents can't create properties or invite others.
- Unit status can be set manually only to `available`/`occupied`; the other states belong to the booking workflow.
- Coordinates outside Kenya (including swapped lat/lng) are rejected. Search areas are size-limited.
- ID documents live in private storage and are served only through an authenticated view (`Cache-Control: no-store`), each view logged.
- Media URLs must be https on your Cloudinary account. Signing uses the API secret server-side only.
- OTPs are HMAC-hashed, expire in 5 min, lock after 5 wrong tries, max 3 requests per phone per 10 min.

## Decisions to revisit

- **Exact pins are public** (as requested). Only available units are public, so occupied homes disappear
  from the map, but an available listing's exact location is visible to everyone. Consider an
  "approximate until viewing confirmed" option if landlords or tenants raise privacy or scam concerns.
- Private documents use local disk; on Render attach a persistent disk (see `render.yaml`) or move to a private S3/R2 bucket.
- The Africa's Talking SMS integration is written but untested against the live API.
- `SavedSearch.matching_unit()` is correct but loops over radius searches in Python; replace with a pure-SQL
  match when alert volume grows.
- Email addresses aren't verified yet.

## Not built yet (next milestones)

Application document uploads, trusted payment-confirmation/reconciliation records, separate landlord commission invoices, notification delivery (WhatsApp, push, email, SMS, Telegram) with duplicate-event protection, WhatsApp bot, tenancy notice/inspection exit workflow, and production deployment hardening.

## Call center (`apps/callcenter`)

Support staff (existing `staff`/`admin` users with a `CallAgent` profile) take and make calls, look up the caller, log tickets and callbacks; supervisors get a live wallboard. All endpoints are under `/api/v1/callcenter/`.

| Area | Endpoints |
|---|---|
| Agent | `GET/PATCH agent/me/` (status: offline, available, break, wrap_up), `GET agents/` (supervisors) |
| Calls | `GET calls/` (agents see their own and the waiting queue; supervisors see all), `POST calls/{id}/accept/`, `POST calls/{id}/end/` (`disposition`, `summary`), `POST calls/outbound/` (`to`), `GET calls/{id}/screen-pop/` |
| Tickets | `tickets/` (list/create/update; `status=resolved` stamps `resolved_at`), `POST tickets/{id}/notes/` |
| Callbacks | `callbacks/` (missed calls create one automatically) |
| Supervisors | `GET wallboard/` (calls today, answer rate, waiting, longest wait, agents by status) |
| Provider | `POST webhook/<TELEPHONY_WEBHOOK_SECRET>/voice/` |

Setup: create a `Queue` per phone-menu option (`ivr_digit` 1, 2, 3), a `CallAgent` for each support user (assign queues), and set `TELEPHONY_WEBHOOK_SECRET` to a long random string. `TELEPHONY_BACKEND=mock` (default) records calls without dialling. The `africastalking` backend and the XML replies in `VoiceWebhookView` are **untested against a live account**: try them in Africa's Talking's sandbox before going live. Agents answer on their registered phone numbers (the caller is bridged with `<Dial>`); a browser softphone is a later step.

Privacy: the screen pop shows only name, role, active leases and overdue balance (never ID numbers or documents) and every lookup is written to the audit log. The menu tells callers the call may be recorded; confirm your recording and retention rules with a lawyer (Kenya Data Protection Act).

## Money, orders, chat and admin (added)

Everything below runs in **mock mode by default**: `MPESA_BACKEND=mock` and `PAYOUT_BACKEND=mock` move no real money.
The live Daraja code (STK push already existed; B2C payouts are new) has not been run against Safaricom. Try the sandbox first.

**Rates**: the service-order fee is configured by `SERVICE_FEE_PERCENT` (default 0 in the current settings; confirm before launch). Rent/deposit commission is not collected from the tenant or deducted from rent. It will be invoiced separately to the landlord after direct-to-landlord payment recording is implemented.

| Area | Endpoints |
|---|---|
| Rent / deposit | Legacy platform-shortcode STK endpoints return HTTP 409 (`DIRECT_LANDLORD_PAYMENT_REQUIRED`). They are intentionally blocked. Tenant summary does not expose the platform shortcode. Direct landlord destinations, proof/reconciliation and commission invoicing remain to be implemented. |
| Tenant hub | `GET mpesa/summary/` |
| Wallet and payouts | `GET wallet/`, `POST wallet/payouts/ {amount}`; staff: `GET admin/payouts/`, `POST admin/payouts/run/`; B2C results: `payments/mpesa/b2c/<secret>/result/` |
| Deposits | `POST deposits/<lease>/settle/ {outcome}` (landlord: refund, tenant: release), `POST deposits/<lease>/dispute/` |
| Service orders | customer: `POST orders/`, `GET orders/`, `GET orders/active/`, `POST orders/<id>/confirm/`, `cancel/`, `dispute/`; pro: `GET pro/dashboard/`, `POST pro/status/ {online}`, `POST orders/<id>/accept/`, `decline/`, `advance/ {to}` |
| Chat | `GET/POST conversations/`, `GET/POST conversations/<id>/messages/` (poll with `?after=<id>`), `GET chat/thread/` |
| Lease signing | `POST agreements/ {lease}` (landlord), `GET agreements/<id>/`, `POST agreements/<id>/sign/ {password}` (landlord first, then tenant) |
| Admin | `GET admin/dashboard/`, `GET admin/disputes/`, `POST admin/disputes/<id>/resolve/ {outcome, payee_amount?}`, `POST admin/providers/<id>/approve|reject/`, existing `admin/verifications/` |

**Escrow.** The legacy escrow implementation remains in the codebase, but new tenant rent/deposit collection through the platform is blocked. Do not enable platform-held rent/deposits or service escrow in production until the applicable legal and regulatory route has been reviewed and approved. Existing service-order escrow paths remain mock-mode only unless separately approved.

**Minute jobs.** `python manage.py run_order_jobs`, or `POST ops/run-jobs/<JOBS_SECRET>/` from a free scheduler such as cron-job.org. It expires unanswered offers, offers the job to the next pros, cancels and refunds orders nobody took after 10 minutes, and auto-releases delivered orders after 24 hours.

**E-signature.** A signature records the signer, time, IP and a SHA-256 of the exact wording, after a password re-check. This is an audit trail, not a certified e-signature service; have a lawyer review the agreement wording.
