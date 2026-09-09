# Attendly — Unified HRMS SaaS Platform


### Multi-Tenancy — Schema-per-Tenant (Hybrid)
- **Default:** shared DB, isolated schema per tenant (SET search_path TO tenant_acme, public)
- **Enterprise opt-in:** dedicated DB via isolation_mode (see docs/01_ARCHITECTURE.md §2)
- Prevents cross-tenant leaks at the Postgres layer — no missing WHERE tenant_id.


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
