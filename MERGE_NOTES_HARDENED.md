# Attendly — Leave Module Merge & Hardening Notes
> Platform: **Attendly — Unified HRMS SaaS Platform** (Smart Attendance, Leave & Payroll for Modern Workforces) | Module: Leave

Source: uploaded `files__1_.zip` (9 files — models, repository, service, router,
exceptions, ports, tasks, an Alembic migration, and a duplicate schemas file
under a stray `mnt/user-data/outputs/...` path). This document records what
was reviewed, what was found, and exactly what changed.

**Overall assessment of the upload**: solid architecture — hexagonal ports,
typed domain exceptions, a materialized balance ledger instead of on-the-fly
computation, multi-level configurable approval chains, an idempotent accrual
job. Better structured than a first pass usually is. The gaps below are the
kind that only show up when you actually try to run the flow end to end.

## Design note: multi-tenancy model

This module uses **row-level tenancy** (`company_id` column + application-
level scoping on every query). My earlier architecture pass on this project
(01_ARCHITECTURE.md) proposed **schema-per-tenant** instead. I did not force
a reconciliation here — row-level is what's actually implemented and it's a
legitimate, common choice — but flagging it because every other Phase 2
module (Payroll, Overtime, etc.) should pick the same model for consistency.
If schema-per-tenant is still the intended direction, this module's
`company_id` columns become redundant (the schema itself is the tenant
boundary) and should be dropped in a follow-up migration rather than kept
alongside it — don't run both.

## Bugs fixed

1. **`_resolve_approver` unconditionally raised `NotImplementedError`.**
   This is the big one: every `apply_for_leave()` call with a non-empty
   approval chain — i.e. every realistic call — failed. Added
   `EmployeeDirectoryPort` (protocol) and `DefaultEmployeeDirectoryAdapter`
   (concrete, queries an assumed `employees` table — see the docstring in
   `ports.py` for the exact assumed columns and how to adjust them to the
   real Employee module schema once you can see it). Unresolvable roles now
   raise `ApproverResolutionFailed` (422, actionable) instead of a bare
   `NotImplementedError` (500, opaque).

2. **No concurrency control on leave balance.** `get_balance` was a plain
   `SELECT`, used both to *check* available balance before creating an
   application and to *debit* it on approval. Two concurrent requests could
   both read the same `available_days`, both pass validation, and both
   deduct — a double-spend. Fixed:
   - `LeaveRepository.get_balance(..., for_update=True)` now issues
     `SELECT ... FOR UPDATE` when the caller is about to read-then-write.
   - `apply_for_leave`, `_debit_balance`, and `_credit_balance_back` all
     request the lock.
   - Added `LeaveRepository.acquire_employee_leave_lock()`, a Postgres
     transaction-scoped advisory lock keyed on `employee_id`, taken at the
     top of `apply_for_leave` — this serializes the
     "check-overlap-then-insert" sequence too, which a row lock on
     `leave_balances` alone doesn't cover (there's no balance row to lock
     for the overlap check itself).

3. **Workflow silently stopped at "HR Approval"**, never reaching
   "Attendance Update" — the last step of the module's own stated workflow.
   `decide_step` debited the balance on final approval and did nothing
   else. Added `AttendanceUpdatePort` and wired
   `attendance_port.mark_leave(...)` into the final-approval branch (and
   `unmark_leave(...)` into cancellation of a previously-approved leave).

4. **Unpaid leave never reached Payroll.** The architecture (and the
   product's own stated payroll deduction list) requires unpaid leave days
   to feed the Leave Deduction calculator. Nothing in the upload did this.
   Added `PayrollLeavePort`, wired `flag_unpaid_leave(...)` /
   `unflag_unpaid_leave(...)` on approval/cancellation of any `is_paid=False`
   leave type.

5. **No notifications anywhere.** Added `NotificationPort`, wired at
   submission (notify the first-step approver), at each escalation to the
   next approver, and at final decision (notify the employee). All four new
   ports ship a `Null*Adapter` default so the module still boots and is
   testable standalone before Attendance/Payroll/Notifications exist as
   real modules — same pattern the original `HolidayCalendarPort` already
   used, just extended consistently.

6. **Half-day leave could be requested on a holiday or weekend.**
   `calculate_working_days` checked date ordering for half-day requests but
   not whether the single date was actually a working day. Fixed — raises
   the new `InvalidHalfDayRequest` if so.

7. **No cap on consecutive days per request.** The product spec calls for
   leave-type-specific limits (e.g. Casual leave usually can't be taken for
   two straight weeks). Added `LeaveType.max_consecutive_days` (nullable —
   `None` = uncapped) to the model, migration, and Pydantic schemas, checked
   in `apply_for_leave` via the new `ExceedsMaxConsecutiveDays` exception.

8. **No seed data for the five product-spec leave types.** Nothing created
   Casual/Sick/Annual/Unpaid/Maternity anywhere — a fresh tenant would have
   zero leave types until HR manually configured all five via the API.
   Added `LeaveService.seed_default_leave_types(company_id)` (idempotent —
   safe to call more than once, skips existing codes) plus a Celery task
   (`tasks.seed_defaults_for_company`) meant to be invoked once from the
   tenant-provisioning pipeline, and a manual `POST
   /leave/types/seed-defaults` endpoint for existing tenants who want to
   pull the defaults in after the fact.

9. **`GET /leave/applications/me?status=...` didn't validate the filter.**
   The raw query string was passed straight through to a
   `LeaveApplicationStatus | None`-typed repository parameter. An invalid
   value wouldn't error — it would just silently fail to filter. Fixed:
   the router now parses it into the enum explicitly and returns a 422
   with the valid options on a bad value.

10. **File layout didn't match its own imports.** The zip's 9 files were
    flat (plus one duplicate `leave.py` nested under a stray
    `mnt/user-data/outputs/...` path — clearly an artifact of how it was
    exported, not an intentional structure) but every file's imports
    already assumed a real package layout
    (`app.modules.leave.models.leave`, `.repository.leave_repository`,
    `.service.leave_service`, `.schemas.leave`, `.api.leave_router`).
    Reorganized into that structure with `__init__.py` files added so the
    package actually imports.

## What's still a stub (intentionally, not silently)

- **`escalate_overdue_approvals`** (tasks.py) still returns `0` and does
  nothing. This was already an explicit, documented stub in the original
  upload, and it genuinely depends on a Notifications/Announcements module
  that doesn't exist yet in this codebase. Left as-is rather than faked;
  the docstring now spells out exactly what to implement once that module
  lands (query pending `LeaveApprovalStep` rows past
  `auto_escalate_after_hours`, escalate or remind).
- **`DefaultEmployeeDirectoryAdapter`** queries an *assumed* Employee table
  shape (`reporting_manager_id`, `role` columns). This was necessary to
  unblock the module at all (see fix #1), but it's a guess at the real
  Phase 1 Employee module's schema. Point it at the actual columns/tables
  once you can see that module's models — everything else in Leave depends
  on the `EmployeeDirectoryPort` interface, not on this class, so that's a
  one-file change.
- **`NullAttendanceUpdateAdapter` / `NullPayrollLeaveAdapter` /
  `NullNotificationAdapter`** are the wired-in defaults until the
  Attendance, Payroll, and Notification modules expose real
  implementations of the corresponding ports. Swap them in
  `get_leave_service()` (api/leave_router.py) and in `tasks.py`.

## Testing performed

Added `tests/test_leave_service.py` — 13 logic-level tests against an
in-memory fake repository (no DB needed), covering: half-day
holiday/weekend rejection, working-day counting, the advisory-lock call on
submission, gender restriction, missing-document, notice-period,
max-consecutive-days, insufficient-balance, overlap detection, approver
resolution (success + the two failure modes), and idempotent default-type
seeding. All 13 pass. Also ran an end-to-end scripted check (submit ->
approve) confirming `AttendanceUpdatePort.mark_leave`,
`PayrollLeavePort.flag_unpaid_leave`, and `NotificationPort.notify` all
fire correctly for an unpaid leave type's full approval — this is the exact
path that silently did nothing in the original upload.

Not covered by these tests (needs a real Postgres + async fixture, which
this environment doesn't have — this is a note for your existing test
suite, not a gap I could close here): the actual `SELECT ... FOR UPDATE`
blocking behavior and `pg_advisory_xact_lock` serialization under genuine
concurrent transactions, and running the Alembic migration itself against a
real database.

## File map (uploaded -> merged)

| Uploaded (flat) | Merged path |
|---|---|
| `leave.py` | `app/modules/leave/models/leave.py` |
| `mnt/.../schemas/leave.py` | `app/modules/leave/schemas/leave.py` |
| `leave_repository.py` | `app/modules/leave/repository/leave_repository.py` |
| `leave_service.py` | `app/modules/leave/service/leave_service.py` |
| `leave_router.py` | `app/modules/leave/api/leave_router.py` |
| `exceptions.py` | `app/modules/leave/exceptions.py` |
| `ports.py` | `app/modules/leave/ports.py` |
| `tasks.py` | `app/modules/leave/tasks.py` |
| `0006_create_leave_module.py` | `alembic/versions/0006_create_leave_module.py` |
| *(new)* | `tests/test_leave_service.py` |
