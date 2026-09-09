# REST API Specification — Phase 2 Modules

Base path: `https://api.attendly.app/v1`
Auth: `Authorization: Bearer <JWT>` (existing Auth module). Tenant resolved from subdomain or
`X-Tenant-Domain` header (see 01_ARCHITECTURE.md §2). All list endpoints support
`?page=&page_size=&sort=` and return `{ "data": [...], "meta": { "total": n, "page": n } }`.
All mutating endpoints are idempotent-safe via optional `Idempotency-Key` header.

---

## Leave Management

| Method | Path | Description | Role |
|---|---|---|---|
| GET | `/leave/types` | List configured leave types | Any |
| POST | `/leave/types` | Create/configure a leave type | HR Admin |
| GET | `/leave/balances/me` | Current employee's balances for the year | Employee |
| GET | `/leave/balances/{employee_id}` | Balances for a given employee | HR/Manager |
| POST | `/leave/requests` | Submit a leave request `{leave_type_id, start_date, end_date, is_half_day, reason, document_url}` | Employee |
| GET | `/leave/requests/me` | My leave requests (filter by status) | Employee |
| GET | `/leave/requests` | All requests, filterable by branch/department/status | HR/Manager |
| POST | `/leave/requests/{id}/approve` | Approve a step `{comment}` | Approver (per chain) |
| POST | `/leave/requests/{id}/reject` | Reject `{comment}` | Approver |
| POST | `/leave/requests/{id}/cancel` | Cancel own pending/future-approved request | Employee |

## Holiday Management

| Method | Path | Description | Role |
|---|---|---|---|
| GET | `/holidays?branch_id=&year=` | Effective calendar (public+company+branch resolved) | Any |
| POST | `/holidays` | Create holiday `{scope, branch_id?, date, name, is_paid, recurring_yearly}` | HR Admin |
| DELETE | `/holidays/{id}` | Remove a holiday | HR Admin |

## Overtime Engine

| Method | Path | Description | Role |
|---|---|---|---|
| GET | `/overtime/rules` | List OT rules | HR Admin |
| PUT | `/overtime/rules/{id}` | Update multiplier/thresholds/caps | HR Admin |
| POST | `/overtime/requests` | Pre-approve OT `{date, planned_hours, reason}` | Employee |
| POST | `/overtime/requests/{id}/approve` | Approve pre-request | Manager |
| GET | `/overtime/records?employee_id=&month=` | Computed OT records | HR/Employee(self) |

## Payroll Engine

| Method | Path | Description | Role |
|---|---|---|---|
| POST | `/payroll/salary-structures` | Assign/update an employee's salary structure (versioned, `effective_from`) | HR Admin |
| GET | `/payroll/salary-structures/{employee_id}` | Current + historical structures | HR Admin |
| POST | `/payroll/bonuses` | Record ad-hoc/festival bonus | HR/Finance |
| POST | `/payroll/runs` | Initiate a payroll run `{period_start, period_end, branch_id?}` → status `draft` | Payroll Admin |
| POST | `/payroll/runs/{id}/calculate` | Trigger calculation (dispatches Celery chord) | Payroll Admin |
| GET | `/payroll/runs/{id}` | Run status + summary totals | Payroll Admin/Finance |
| GET | `/payroll/runs/{id}/items` | Per-employee line items (paginated) | Payroll Admin/Finance |
| POST | `/payroll/runs/{id}/approve` | Approve (maker-checker: approver ≠ initiator, enforced server-side) | Finance Manager |
| POST | `/payroll/runs/{id}/finalize` | Freeze line items, generate payslip PDFs | Payroll Admin |
| POST | `/payroll/runs/{id}/mark-paid` | Record disbursement confirmation | Finance |
| GET | `/payroll/payslips/me?period=` | Employee's own payslip (signed PDF URL) | Employee |
| GET | `/payroll/payslips/{employee_id}?period=` | Any employee's payslip | HR/Finance |
| GET | `/payroll/reports/export?run_id=&format=xlsx\|csv` | Streamed payroll report | Finance |

## Loan Management

| Method | Path | Description | Role |
|---|---|---|---|
| POST | `/loans` | Request/create a loan `{employee_id, principal_amount, interest_rate_pct, tenure_months}` | Employee/HR |
| POST | `/loans/{id}/approve` | Approve, generates EMI schedule | HR/Finance |
| GET | `/loans/{id}/installments` | Amortization schedule + payment status | HR/Employee(self) |
| POST | `/loans/{id}/settle` | Early settlement/foreclosure | Finance |
| GET | `/loans/me` | Employee's own loans | Employee |

## Expense Management

| Method | Path | Description | Role |
|---|---|---|---|
| GET | `/expenses/categories` | List expense categories | Any |
| POST | `/expenses/claims` | Submit a claim `{category_id, amount, date_incurred, description, receipt_url}` | Employee |
| GET | `/expenses/claims/me` | My claims | Employee |
| GET | `/expenses/claims` | All claims, filterable | Manager/Finance |
| POST | `/expenses/claims/{id}/approve` | Approve a step | Manager/Finance |
| POST | `/expenses/claims/{id}/reject` | Reject `{comment}` | Manager/Finance |
| POST | `/expenses/claims/{id}/reimburse` | Mark reimbursed (or auto via next payroll run) | Finance |

## Announcement System

| Method | Path | Description | Role |
|---|---|---|---|
| POST | `/announcements` | Create `{title, body, target_type, target_id?, publish_at, expires_at, attachments}` | HR Admin |
| GET | `/announcements` | List, filtered by target scope of requester | Any |
| POST | `/announcements/{id}/mark-read` | Mark read receipt | Employee |
| GET | `/announcements/{id}/receipts` | Delivery/read stats | HR Admin |

## Analytics Dashboard

| Method | Path | Description | Role |
|---|---|---|---|
| GET | `/analytics/attendance-trends?branch_id=&from=&to=` | Daily present/absent/late series | HR/Manager |
| GET | `/analytics/payroll-cost-trends?from=&to=` | Monthly cost breakdown series | Finance/HR |
| GET | `/analytics/department-analysis` | Headcount & cost per department | HR |
| GET | `/analytics/performance-metrics?cycle=` | Aggregated performance scores | HR |

## HRMS Lifecycle

| Method | Path | Description | Role |
|---|---|---|---|
| POST | `/hrms/lifecycle-events` | Record hire/confirm/transfer/resign/etc. | HR Admin |
| GET | `/hrms/employees/{id}/timeline` | Full lifecycle + promotion + increment history | HR/Employee(self) |
| POST | `/hrms/promotions` | Record a promotion | HR Admin |
| POST | `/hrms/increments` | Record a salary increment (writes `increment_history`, updates active salary structure) | HR Admin |
| POST | `/hrms/performance-reviews` | Create/submit a review `{employee_id, cycle, ratings, overall_score, goals_next_cycle}` | Manager |
| GET | `/hrms/performance-reviews/{employee_id}` | Review history | HR/Employee(self) |

## Subscription Billing (control-plane, tenant-admin scoped)

| Method | Path | Description | Role |
|---|---|---|---|
| GET | `/billing/plans` | List available plans | Public |
| POST | `/billing/subscribe` | Start checkout `{plan_code, billing_cycle}` → gateway checkout URL | Tenant Admin |
| GET | `/billing/subscription` | Current subscription status | Tenant Admin |
| POST | `/billing/subscription/cancel` | Cancel at period end | Tenant Admin |
| GET | `/billing/invoices` | Invoice history | Tenant Admin |
| GET | `/billing/invoices/{id}/pdf` | Signed invoice PDF URL | Tenant Admin |
| POST | `/billing/webhooks/{gateway}` | Gateway webhook receiver (Stripe/SSLCommerz/bKash) | Gateway (signature-verified) |

## Multi-Tenant Admin (super-admin, cross-tenant control plane)

| Method | Path | Description | Role |
|---|---|---|---|
| POST | `/admin/tenants` | Provision a new tenant | Super Admin |
| GET | `/admin/tenants/{id}` | Tenant detail + subscription + usage | Super Admin |
| POST | `/admin/tenants/{id}/suspend` | Suspend tenant | Super Admin |
| PUT | `/admin/tenants/{id}/settings` | Update tenant-level config (payroll cycle, tax profile, module flags) | Super Admin/Tenant Admin |

---

### Standard error envelope
```json
{
  "error": {
    "code": "INSUFFICIENT_LEAVE_BALANCE",
    "message": "Requested 5 days, 2 available",
    "details": {}
  }
}
```
Use specific machine-readable `code` values (not just HTTP status) so both the Next.js web app and
Flutter apps can branch on error type without string-matching messages.
