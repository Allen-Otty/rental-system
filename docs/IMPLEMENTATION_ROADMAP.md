# Roadmap

Status key: done, partial, open, blocked.

| Phase | Scope | Status |
|---|---|---|
| 1 | Audit and architecture report | **done** |
| 2 | Backend foundation, schema and data integrity | partial: add SubCounty correctly, soft deletion/retention policy and remaining schema gaps |
| 3 | Auth, roles, user management and privacy | mostly done; admin user management, consent ledger, export and deletion workflows open |
| 4 | Property management and locations | partial: verified Vihiga/Kisumu ward boundaries and SubCounty level open |
| 5 | Discovery and tenant workflows | partial: favourites, comparison and robust filters open |
| 6 | Viewings, applications, booking, tenancy and exit | partial: viewings, application submission/review, 48-hour reservations and lease conversion implemented; application documents, reminders, notice and inspection workflow open |
| 7 | M-Pesa and finance | **blocked for live rent/deposit**: current platform-wallet flow conflicts with the resolved direct-to-landlord model. Replace it before enabling live payments; credentials alone do not unblock this |
| 8 | Chat, notifications and service providers | partial: chat and service orders exist; notification preferences, delivery logs, retries, reviews and channel integrations open |
| 9 | Admin portal and analytics | partial: complete moderation, property verification, complaints, audit and county-level reporting |
| 10 | Claymorphism redesign | open: redesign all roles consistently while preserving accessibility and existing workflows |
| 11 | Flutter Android app | open: start after API contracts and core workflows are stable |
| 12 | Security, tests, CI/CD, monitoring, backups and deployment | partial: add CI test pipeline, upload validation, CSP, monitoring, restore-tested backups and production runbooks |

## Implementation order

1. Resolve the payment conflict before any live money integration (D1 in ARCHITECTURE.md).
2. Finish location hierarchy and import a licensed, provenance-documented boundary dataset for Vihiga and Kisumu.
3. Complete applications/bookings with secure document uploads and state notifications; implement tenancy notice, inspection and deposit reconciliation.
4. Add favourites, reviews, notifications and communication delivery logs.
5. Finish admin moderation, complaints, reporting and Kenya Data Protection Act workflows.
6. Integrate the existing React/Vite web app with the real API; remove demo mode from production builds.
7. Apply the approved claymorphism design system across tenant, landlord, agent, provider, call-centre and admin experiences.
8. Stabilise APIs, then build the Flutter Android client.
9. Complete security, CI, observability, backup/restore and deployment checks.

A feature is complete only when its UI, API, database persistence, permissions, validation, error states, tests and end-to-end workflow all work. Mock/demo paths must be visibly labelled and must never be mistaken for production integrations.