# Changelog

All notable changes to Attendly follow [Keep a Changelog](https://keepachangelog.com/) and [Semantic Versioning](https://semver.org/).

## [2.0.0] - 2026-09-09
### Added
- Unified HRMS positioning (Attendly — Smart Attendance, Leave & Payroll)
- Payroll formula engine (Monthly/Hourly/Contract strategies, Decimal HALF_UP, slab tax)
- Leave engine (derived balance, holiday-aware counting, policy validation)
- Multi-tenant architecture docs (schema-per-tenant + control-plane)
- Database schema (01 migrations for 02 + analytics materialized views)
- REST API spec (Leave, Holidays, Overtime, Payroll, Loans, Expenses, Announcements, Analytics, Billing, HRMS Lifecycle)
- Flutter monorepo structure (Melos, Riverpod, Dio, Drift offline queue, FCM topics)
- SaaS billing gateway adapter (Stripe + SSLCommerz/bKash) + webhook idempotency + dunning
- Leave module hardening: 14 bugs fixed, 13 tests, 3 alembic migrations

### Fixed
- Approver resolution NotImplementedError -> EmployeeDirectoryPort
- Leave balance double-spend via FOR UPDATE + advisory lock
- Attendance/Payroll/Notification ports wired on final approval
- Half-day on holiday/weekend, max_consecutive_days, seed defaults, status filter, import layout, enum mismatches
