# Flutter Mobile Architecture & Folder Structure

Two apps (Employee, HR), one shared core package, managed as a Melos monorepo.

## Monorepo layout

```
mobile/
├── melos.yaml
├── packages/
│   └── core/
│       ├── pubspec.yaml
│       └── lib/
│           ├── core.dart                     -- barrel export
│           ├── api/
│           │   ├── api_client.dart           -- Dio instance, base config
│           │   ├── interceptors/
│           │   │   ├── auth_interceptor.dart      -- attaches JWT, refreshes on 401
│           │   │   ├── tenant_interceptor.dart     -- injects X-Tenant-Domain header
│           │   │   └── retry_interceptor.dart       -- exponential backoff on network errors
│           │   └── endpoints/
│           │       ├── auth_api.dart
│           │       ├── attendance_api.dart
│           │       ├── leave_api.dart
│           │       ├── payroll_api.dart
│           │       ├── announcement_api.dart
│           │       └── approvals_api.dart
│           ├── models/                        -- freezed + json_serializable data classes
│           │   ├── employee.dart
│           │   ├── attendance_record.dart
│           │   ├── leave_request.dart
│           │   ├── payslip.dart
│           │   ├── announcement.dart
│           │   └── approval_request.dart
│           ├── storage/
│           │   ├── secure_storage.dart        -- flutter_secure_storage wrapper (JWT, tenant)
│           │   └── local_db.dart              -- Drift/SQLite for offline attendance queue
│           ├── auth/
│           │   ├── auth_repository.dart
│           │   └── session_provider.dart      -- Riverpod provider, app-wide auth state
│           ├── sync/
│           │   ├── offline_queue.dart         -- pending attendance events, retried on connectivity
│           │   └── sync_worker.dart           -- WorkManager/BGTaskScheduler background sync
│           ├── notifications/
│           │   ├── push_service.dart          -- FCM init, topic subscribe per tenant/branch
│           │   └── notification_handler.dart
│           └── theme/
│               ├── app_theme.dart             -- shared design tokens, per-tenant brand override
│               └── app_colors.dart
│
├── apps/
│   ├── employee_app/
│   │   ├── pubspec.yaml                       -- depends on packages/core
│   │   ├── android/  ios/                     -- platform runners
│   │   └── lib/
│   │       ├── main.dart
│   │       ├── app.dart                       -- MaterialApp, routing (go_router)
│   │       ├── features/
│   │       │   ├── attendance/
│   │       │   │   ├── presentation/
│   │       │   │   │   ├── check_in_screen.dart      -- camera capture + geo-fence check
│   │       │   │   │   └── attendance_history_screen.dart
│   │       │   │   ├── application/
│   │       │   │   │   └── attendance_controller.dart -- Riverpod StateNotifier
│   │       │   │   └── data/
│   │       │   │       └── attendance_repository.dart
│   │       │   ├── salary_slip/
│   │       │   │   ├── presentation/
│   │       │   │   │   ├── payslip_list_screen.dart
│   │       │   │   │   └── payslip_viewer_screen.dart -- syncfusion_flutter_pdfviewer
│   │       │   │   └── data/payslip_repository.dart
│   │       │   ├── leave/
│   │       │   │   ├── presentation/
│   │       │   │   │   ├── leave_request_form_screen.dart
│   │       │   │   │   └── leave_balance_screen.dart
│   │       │   │   ├── application/leave_controller.dart
│   │       │   │   └── data/leave_repository.dart
│   │       │   └── notifications/
│   │       │       └── presentation/notifications_screen.dart
│   │       └── router/app_router.dart
│   │
│   └── hr_app/
│       ├── pubspec.yaml
│       ├── android/  ios/
│       └── lib/
│           ├── main.dart
│           ├── app.dart
│           ├── features/
│           │   ├── approvals/
│           │   │   ├── presentation/
│           │   │   │   ├── approvals_inbox_screen.dart   -- leave/expense/loan unified inbox
│           │   │   │   └── approval_detail_screen.dart
│           │   │   ├── application/approvals_controller.dart
│           │   │   └── data/approvals_repository.dart
│           │   ├── monitoring/
│           │   │   ├── presentation/
│           │   │   │   ├── live_attendance_dashboard.dart
│           │   │   │   └── employee_directory_screen.dart
│           │   │   └── data/monitoring_repository.dart
│           │   └── reports/
│           │       ├── presentation/
│           │       │   ├── analytics_dashboard_screen.dart  -- fl_chart / syncfusion_charts
│           │       │   └── payroll_report_screen.dart
│           │       └── data/reports_repository.dart
│           └── router/app_router.dart
│
└── tools/
    └── ci/                                    -- fastlane / codemagic configs for both apps
```

## Key architectural decisions

| Concern | Decision | Rationale |
|---|---|---|
| State management | Riverpod | Compile-safe DI, testable without a widget tree, works identically in `core` and both apps |
| Networking | Dio + interceptor chain | Central place for JWT refresh, tenant header, retry/backoff — no per-call boilerplate |
| Offline attendance | Drift (SQLite) local queue + WorkManager sync | Field/factory staff often have poor connectivity; check-in must never be lost |
| Face capture | On-device (existing Phase 1 SDK), only the resulting embedding/photo uploads | Minimizes payload, keeps recognition logic where it already lives |
| Payslip viewing | Signed S3 URL + native PDF viewer widget | Avoids caching signed URLs in a system WebView/browser history |
| Push | FCM, topic `tenant_{id}_branch_{id}` for announcements, direct token for personal (approval decided, payslip ready) | One publish reaches a branch; personal events stay 1:1 |
| Routing | go_router, per-app route table | Deep-linking support (e.g. push notification → specific approval screen) |
| Code sharing | `packages/core` only — UI stays app-specific | Employee and HR apps have very different UX; sharing UI widgets would force compromises on both |
| Theming | Tenant brand colors/logo fetched at login, applied via `ThemeExtension` | White-label requirement for Enterprise tenants |

## CI/CD
- Melos scripts run `flutter analyze` + `flutter test` across both apps and `core` on every PR.
- Fastlane lanes build & upload to TestFlight / Play Internal Track on merge to `release/*`.
- Version bump enforced via `melos version` (independent versioning per app, shared `core` version pinned).
