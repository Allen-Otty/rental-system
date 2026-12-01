# Architecture and decisions

## Current
Django REST API (PostGIS) + React/Vite PWA (GitHub Pages, demo data). Render free-tier blueprint exists but is not deployed.

## Target (from the master brief)
Django + DRF + PostgreSQL/PostGIS, Redis, Celery, Channels; Next.js + TypeScript + Tailwind web; Flutter Android app; Docker, Nginx, VPS, CI/CD.

## Decisions

| # | Decision | Status |
|---|---|---|
| D1 | **Money model.** Direct landlord payment with recorded transactions and a separately invoiced commission, versus the current platform-held wallet and escrow | **Open. Needs the owner's choice** (see AUDIT_REPORT section 6) |
| D2 | **Web framework.** Keep React/Vite and finish the product, versus migrate to Next.js. The existing app has 74 tests, i18n and accessibility work worth keeping. Next.js adds server rendering and SEO for listings | **Open** |
| D3 | **Locations.** Add `SubCounty` between County and Ward; keep `Constituency` as an optional parallel level. Load Vihiga and Kisumu only from a documented, licensed source (candidates: IEBC and KNBS publications, geoBoundaries for counties). No ward data is to be typed in by hand | Proposed |
| D4 | **Background work.** Introduce Redis and Celery for reminders, notification delivery and the order jobs; Channels for chat | Proposed (phase 8) |
| D5 | **Notifications.** One `Notification` model with per-channel delivery logs and user preferences; channels: in-app, email, SMS, WhatsApp (Business API needs an approved account), push | Proposed |
| D6 | **Flutter.** A separate app against the same API, after the API contract is stable | Proposed (phase 11) |
| D7 | **Git.** All work on `dev/vihiga-homes-full-platform`, merged by pull request after tests pass | Adopted |
| D8 | **Data protection.** Consent log, data export, account deletion with retention rules, privacy notice, no ID documents or payment details in API responses | Proposed (phase 12) |

## Modularity
Locations, counties and fee rates are data, not code. Adding a county means loading its boundaries; no schema change.
