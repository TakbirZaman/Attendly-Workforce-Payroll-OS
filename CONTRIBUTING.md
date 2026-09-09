# Contributing to Attendly

## Branching Model
- main — production, protected, tagged releases
- develop — integration branch for features
- eature/* — new modules / enhancements
- docs/* — documentation only
- ix/* — bugfixes

## Workflow
1. Branch from develop: git checkout -b feature/my-feature develop
2. Commit with conventional commits: eat:, ix:, docs:, efactor:
3. Push and open PR against develop
4. CI must pass (pytest + flake), 1 review required
5. Squash-merge to develop, then develop -> main via PR

## Local Setup
```bash
pip install -r requirements.txt
python -m alembic upgrade head
uvicorn app.main:app --reload --port 8000
pytest -v
```

## Code Style
- Python 3.11+, PEP8, type hints required
- Modules never import another module's ORM models directly — use ports/adapters (see docs/01_ARCHITECTURE.md §1)
- All money uses Decimal + ROUND_HALF_UP (see docs/engines/03_PAYROLL_ENGINE.py)
