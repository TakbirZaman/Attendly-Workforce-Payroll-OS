# Attendly — Title Decision

## Chosen Title
**Attendly — Unified HRMS SaaS Platform: Smart Attendance, Leave & Payroll for Modern Workforces**

- **Full:** Attendly — Unified HRMS SaaS Platform: Smart Attendance, Leave & Payroll for Modern Workforces
- **Short:** Attendly HRMS
- **Domain:** `*.attendly.app`
- **Tagline:** *Attendance that works. Payroll that pays. Leave that flows.*
- **API Title:** `Attendly — Unified HRMS SaaS Platform` (see `app/main.py:3`)
- **Docs Header:** `01_ARCHITECTURE.md:1` updated to v2.0

## Why this is best
1. **Brand continuity** — keeps Attendly (already in `01_ARCHITECTURE.md` tenant routing, `acme.attendly.app`)
2. **Platform signal** — "Unified HRMS SaaS Platform" > "Leave Service" (covers Attendance+Leave+Payroll+future modules without rename)
3. **SEO triple** — hits "attendance payroll saas", "leave management", "hrms saas" in one title
4. **Modular** — subtitle can grow to "+ Overtime, Loans, Analytics" without changing main title

## Alternatives Considered
- RosterFlow — generic, loses domain equity
- WorkHive — strong but requires rebrand
- Attendly Pro — good for Enterprise tier, not base platform

## Files Updated
- `README.md:1` — main title + rationale
- `app/main.py:3` — FastAPI title/description
- `01_ARCHITECTURE.md:1` — architecture doc header v2.0
- `MERGE_NOTES.md:1` — notes header
- This file — decision record
