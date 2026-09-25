# Fastlane / Codemagic — placeholder

Lanes:
- `melos run analyze && melos run test` on every PR
- On `release/*` → `flutter build apk/appbundle` + upload to TestFlight / Play Internal Track
- Version via `melos version` (independent per app, core pinned)
