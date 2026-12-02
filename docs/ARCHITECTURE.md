# Architecture and decisions

## Current
Django REST API (PostGIS) + React/Vite PWA (GitHub Pages, demo data). Render free-tier blueprint exists but is not deployed.

## Target
Django + DRF + PostgreSQL/PostGIS, Redis, Celery, Channels; retain React/Vite for the current production path until API integration is complete. Defer Next.js migration until SEO and migration costs are assessed. Build Flutter Android later against the same stable API. Docker, Nginx, VPS, CI/CD.

## Decisions

| # | Decision | Status |
|---|---|---|
| D1 | **Money model.** Tenant pays landlord directly to landlord's own Till/Paybill/bank account. Platform records verified transactions and invoices a transparent commission separately to the landlord. Platform must not collect, hold, pool, or silently deduct rent/deposits. | **Resolved — direct landlord payment** |
| D2 | **Web framework.** Keep React/Vite and finish the existing tested product first. Reconsider Next.js only after API integration, SEO needs and migration cost are assessed. | **Resolved — retain React/Vite for now** |
| D3 | **Locations.** Add a genuine SubCounty level between County and Ward; keep Constituency as a separate optional electoral/geographic level. Load Vihiga and Kisumu only from a documented, licensed source. No ward data is to be typed in by hand. | Proposed |
| D4 | **Background work.** Introduce Redis and Celery for reminders, notification delivery and order jobs; Channels for real-time chat. | Proposed |
| D5 | **Notifications.** One Notification model with per-channel delivery logs and user preferences; channels: in-app, email, SMS, WhatsApp (approved Business API account required), and push. | Proposed |
| D6 | **Flutter.** A separate Android app against the same API, after the API contract is stable. | Proposed |
| D7 | **Git.** All work on dev/vihiga-homes-full-platform, merged by pull request after tests pass. | Adopted |
| D8 | **Data protection.** Consent log, data export, account deletion with lawful retention rules, privacy notice, and no ID documents or payment details in API responses. | Proposed |

## Critical payment implementation guardrail

The current rent/deposit payment implementation routes STK payments to the platform shortcode and credits an internal landlord wallet. That conflicts with D1. **Do not enable live rent/deposit STK or wallet payouts in production.** Keep these paths disabled/mock until replaced by landlord-owned payment destinations and independently verified payment records.

Required direct-payment workflow:
1. Landlord registers and verifies their own Till/Paybill/payment destination. Keep account details private and access-controlled.
2. Tenant receives the landlord's payment instructions and a unique reference for the rent/deposit obligation.
3. Tenant pays the landlord directly. The platform does not receive or hold the rent/deposit.
4. Record payment only after a trusted provider callback/reconciliation or documented landlord confirmation. A tenant screenshot alone is not proof.
5. Prevent duplicate recording with provider transaction IDs and idempotency constraints; preserve an immutable transaction audit trail.
6. Create a separate commission invoice to the landlord. Do not subtract it from tenant rent or deposit.
7. Provide dispute/reconciliation process and clear statuses: initiated, pending, confirmed, failed, reversed, disputed.

Any escrow or platform-held funds for service orders must be treated as a separate product and remain disabled until the legal and regulatory route is reviewed and approved.

## Modularity
Locations, counties and fee rates are data, not code. Adding a county means loading its verified boundaries; no schema change. All clients (web, Android, WhatsApp) must use the same authenticated API and permission rules.