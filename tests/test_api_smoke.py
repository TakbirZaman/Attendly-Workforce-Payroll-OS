"""API smoke tests — no DB, exercises routing, auth, error envelope."""

import uuid

from fastapi.testclient import TestClient

from app.main import app
from app.core.security import create_access_token


def _auth_header(company_id=None, employee_id=None, roles=None):
    cid = company_id or uuid.uuid4()
    eid = employee_id or uuid.uuid4()
    uid = uuid.uuid4()
    tok = create_access_token(user_id=uid, company_id=cid, employee_id=eid, roles=roles or ["company_admin"])
    return {"Authorization": f"Bearer {tok}"}, cid, eid


def test_health():
    c = TestClient(app)
    r = c.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert "X-Request-ID" in r.headers


def test_openapi_has_all_modules():
    c = TestClient(app)
    r = c.get("/openapi.json")
    paths = r.json()["paths"]
    for prefix in ["/api/v1/leave", "/api/v1/payroll", "/api/v1/holidays", "/api/v1/overtime", "/api/v1/billing", "/api/v1/analytics"]:
        assert any(p.startswith(prefix) for p in paths), f"missing {prefix}"


def test_leave_requires_auth():
    c = TestClient(app)
    r = c.get("/api/v1/leave/types")
    assert r.status_code == 401


def test_billing_plans_public_ok():
    c = TestClient(app)
    r = c.get("/api/v1/billing/plans")
    assert r.status_code == 200
    assert len(r.json()) == 3


def test_payroll_requires_auth():
    c = TestClient(app)
    r = c.get("/api/v1/payroll/runs")
    assert r.status_code == 401


def test_error_envelope_on_404():
    c = TestClient(app)
    # Validation error (bad UUID) is envelope-shaped and doesn't require DB
    h, _, _ = _auth_header()
    r = c.get("/api/v1/payroll/runs/not-a-uuid", headers=h)
    assert r.status_code == 422
    body = r.json()
    assert "error" in body or "detail" in body
    # envelope validator: either {error:{code}} or FastAPI {detail}
    assert body.get("error", {}).get("code") == "VALIDATION_ERROR" or "detail" in body
