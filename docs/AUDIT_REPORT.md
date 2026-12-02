# Audit report: Makao / Vihiga Homes & Services

Audited 1 December 2026 on `main` at commit `827e0ad`. Everything below was measured, not assumed.

## 1. Repository state

| Item | Finding |
|---|---|
| Branches | `main`, `backend-foundation` (PR #3 still open), `feature/callcenter` (merged, PR #4), `frontend-repair` (merged, PR #2), `Allen-Otty-patch-1` (merged, PR #1), `gh-pages` |
| Commits | 12 on `main`. Real development started 3 Nov 2026; the October 2025 commits are file uploads of the legacy site |
| Layout | `backend/` Django API, `web/` React + Vite PWA, and a **legacy static site in the repo root** (`index.html`, 11 JS files, `supabase-schema.sql`) |
| Duplicate | `Allen-Otty/Mjakez` holds the same code (synced 12 Nov). Two copies will drift; pick one |
| Process note | Commits from 26 Nov to 1 Dec were pushed straight to `main`. This audit and all later work use the branch `dev/vihiga-homes-full-platform` |

## 2. What exists and works (evidence)

**Backend:** Django 5 + DRF, PostGIS, 13 apps, 53 models, 84 route registrations. 160 automated tests pass against a real PostGIS database.

| Area | Status |
|---|---|
| Accounts | Phone/email signup, OTP, JWT, roles (tenant, landlord, agent, provider, admin, staff), landlord verification with private document storage and staff approval |
| Geo | County, Constituency, Ward with PostGIS geometry and a boundary import command |
| Properties | Property, Unit, media, amenities, agents and invites, saved searches, geo and distance search |
| Land | Land listings and documents |
| Tenancy | Leases, rent invoices, recorded payments, reminders, maintenance, vendors, viewing requests (model and endpoint) |
| Services | Categories, provider profiles and documents, quote requests, quotes, bookings |
| Requests | Tenant property request (KES 200 fee) paid by STK push |
| Call centre | Queues, agents, calls, IVR webhook, tickets, callbacks |
| Money (added 1 Dec) | Wallets, ledger, escrow, rent and deposit STK payments, payouts, service orders with dispatch, disputes |
| Chat and signing (added 1 Dec) | Conversations, messages, lease agreements with hashed signatures |
| Audit | Append-only audit log |

**Frontend:** React 18 + TypeScript + Vite PWA, 38 source files, 74 tests (including axe accessibility checks), English and Kiswahili, light and dark themes. Deployed to GitHub Pages **in demo mode**.

## 3. Demo-only, mocked or unfinished

1. **The live web app runs on sample data.** `VITE_DEMO=1` swaps the API for an in-memory mock (`web/src/lib/demo.ts`). No production API is deployed, so no real user can sign up on the live site.
2. Backend money flows (rent STK, deposits, payouts, service orders, escrow) run only with `MPESA_BACKEND=mock` / `PAYOUT_BACKEND=mock`. **No call to Safaricom has ever been made.** The B2C payout code is untested against Daraja.
3. SMS uses the console backend by default; Africa's Talking is configured but unproven.
4. Cloudinary media upload is wired in the frontend but depends on credentials that are not set.
5. Frontend demo-only screens: landlord "viewing requests and applications" queue, admin verification actions in demo, account toggles (not saved), utilities tiles ("coming soon").
6. The legacy root site (Supabase, Google Maps) is dead code superseded by `web/`. It contains no committed secrets (the Google key is the placeholder `YOUR_GOOGLE_MAPS_API_KEY`).

## 4. Gaps against the master brief

| Required | Status |
|---|---|
| Sub-county level | **Missing.** The model has `Constituency`, which is not the same as a sub-county. Needs a `SubCounty` level and a re-import |
| Verified ward data for Vihiga and Kisumu | **Not loaded.** `import_boundaries` warns that provenance and licence must be verified. No dataset or source is documented |
| Rental applications with documents | **Missing** (no model or endpoint) |
| Booking with terms | **Missing** (units flip to occupied when a lease is created) |
| Favourites, comparison | Saved searches only; no favourites or comparison |
| Ratings and reviews | **Missing** |
| Notifications (in-app, email, WhatsApp, push), preferences, delivery logs | **Missing** (SMS only) |
| Complaints | Money disputes exist; general complaints do not |
| Property verification and moderation | Only landlord verification |
| Commission ledger | Service bookings store a commission; rent has none. See section 6 |
| Exit workflow (notice, inspection, deposit reconciliation) | Deposit settlement exists; notice and inspection do not |
| Soft deletion | None |
| Kenya Data Protection Act workflows (consent log, access, deletion, retention) | Consent flag on users only |
| Fraud indicators, county analytics, exports | Basic landlord dashboard and admin counts only |
| Redis, Celery, Channels | **None.** Background work is a management command; chat is polling |
| Next.js, Flutter | **None** (React/Vite only; no mobile app) |
| CI/CD | One workflow (GitHub Pages). No test pipeline |
| Monitoring and backups | None |
| Nginx, VPS deployment | Dockerfile and Render blueprint only |

## 5. Security and dependencies

* **Python:** `pip-audit` reports no known vulnerabilities in `requirements.txt`.
* **npm runtime:** 2 moderate (`react-router` 6.0 to 7.17). **Dev tooling:** 1 high and 3 critical (`cross-spawn`, `tinypool`, via the test toolchain; they do not ship to users). Fix with `npm audit fix`, then re-run tests.
* No secrets committed. `SECRET_KEY` is required when `DEBUG` is off. Callback URLs are protected by a secret path segment.
* Rate limiting exists for OTP, login, signup and payments. Object-level checks are in the views and covered by tests (data isolation tests exist for properties, tenancy and the new apps).
* Not yet reviewed: file-type validation on all uploads, CSP headers, Sentry, a data-retention policy.

## 6. Conflict to resolve: how money moves

The brief says tenants pay landlords **directly**, the platform **records** the payment and **invoices its commission**, and nothing is silently deducted or redirected.

The payments app built on 1 Dec does the opposite: rent STK pushes pay the **platform's** shortcode, the platform credits the landlord's wallet minus a 3% fee, and landlords withdraw by payout. That makes the platform a holder of customer funds, which usually needs regulatory approval (Central Bank of Kenya payment-service rules) and a lawyer's sign-off, and it contradicts the stated policy.

Recommendation: rent and deposits are paid straight to the landlord's own Till or Paybill, the platform records them (via C2B confirmation or landlord confirmation), and commission is a separate, visible invoice to the landlord. Keep escrow only if a legal route is confirmed for services and deposits. See ARCHITECTURE.md, decision D1.

## 7. Architecture inconsistencies

* Two frontends and two map stacks (legacy Google Maps and the new Leaflet).
* `tenant_requests.MpesaPayment` and `payments.MpesaTransaction` both model STK pushes. One callback URL serves both; they should be merged.
* Two commission mechanisms (`User.commission_percent` and `SERVICE_FEE_PERCENT`).
* Polling chat and an HTTP-triggered job runner stand in for Channels and Celery.
