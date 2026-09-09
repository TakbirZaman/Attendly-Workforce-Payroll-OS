# Attendly — Unified HRMS SaaS Platform


### Multi-Tenancy — Schema-per-Tenant (Hybrid)
- **Default:** shared DB, isolated schema per tenant (SET search_path TO tenant_acme, public)
- **Enterprise opt-in:** dedicated DB via isolation_mode (see docs/01_ARCHITECTURE.md §2)
- Prevents cross-tenant leaks at the Postgres layer — no missing WHERE tenant_id.

### Leave Module — 14 Bugs Fixed
See [MERGE_NOTES_HARDENED.md](MERGE_NOTES_HARDENED.md) and [docs/MERGE_NOTES.md](docs/MERGE_NOTES.md):
- Approver resolution (NotImplementedError ? ApproverResolutionFailed 422)
- Concurrency: FOR UPDATE + pg_advisory_xact_lock on balance
- Attendance/Payroll/Notification ports wired (was silently no-op)
- Half-day on holiday/weekend rejected, max consecutive days enforced

### Payroll Engine — Pure & Replayable
- Strategy per SalaryType (Monthly pro-rated, Hourly by hours, Contract fixed)
- Immutable runs: payroll_run_items snapshotted, never mutated post-finalize
- Celery chord: one task per employee ? fan-in summary

---

## API

Base: https://api.attendly.app/v1 — see [docs/05_REST_API_SPEC.md](docs/05_REST_API_SPEC.md)

| Group | Example Endpoints |
|-------|-------------------|
| Leave | POST /leave/requests, POST /leave/requests/{id}/approve |
| Payroll | POST /payroll/runs/{id}/calculate, /payroll/payslips/me |
| Holidays | GET /holidays?branch_id=&year= |
| Overtime | GET /overtime/records?employee_id=&month= |
| Billing | POST /billing/subscribe, POST /billing/webhooks/{gateway} |



## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Takbir Zaman.
