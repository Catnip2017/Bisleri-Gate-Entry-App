# tests/test_frontend_api_routes.py - every API call written in the web app must
# hit a route the backend really has (added 7 Dec 2026). Catches a renamed or
# removed endpoint before a screen breaks in production.
#
# It reads the front-end source (gate-entry-app) and finds calls such as
# api.get('/inventory/entries') or api.put(`/modify-user/${username}`), then
# matches each against the routes registered in app.main.
import pathlib
import re

import pytest
from fastapi.routing import APIRoute

from app.main import app

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "gate-entry-app"
SOURCE_DIRS = ["services", "app", "components", "utils", "contexts", "hooks"]
CALL = re.compile(r"""\.(get|post|put|patch|delete)\(\s*(['"`])(/[^'"`]*)\2""")

# Calls that point at no route today. Each one is dead code nobody calls; keep
# this list short and remove entries when the code is cleaned up.
KNOWN_UNMATCHED = {
    "POST /gate-entry",   # services/api.js gateAPI.createGateEntry - never used by any screen
}


def _frontend_calls():
    calls = set()
    for d in SOURCE_DIRS:
        base = FRONTEND / d
        if not base.exists():
            continue
        for f in base.rglob("*"):
            if f.suffix not in {".js", ".jsx", ".ts", ".tsx"} or "node_modules" in f.parts:
                continue
            for m in CALL.finditer(f.read_text(encoding="utf-8", errors="ignore")):
                url = re.sub(r"\$\{[^}]+\}", "X", m.group(3)).split("?")[0]
                calls.add((m.group(1).upper(), url, f.relative_to(FRONTEND).as_posix()))
    return calls


def _route_patterns():
    out = []
    for r in app.routes:
        if not isinstance(r, APIRoute):
            continue
        p = re.sub(r"\{[^}]+:path\}", ".+", r.path)
        p = re.sub(r"\{[^}]+\}", "[^/]+", p)
        out.append((r.methods, re.compile(f"^{p}$")))
    return out


@pytest.mark.skipif(not FRONTEND.exists(), reason="gate-entry-app folder not next to bisleri-backend")
def test_every_frontend_call_has_a_backend_route():
    calls = _frontend_calls()
    assert len(calls) > 50, "front-end call scan found too few calls - has the source layout changed?"
    routes = _route_patterns()
    missing = sorted(f"{m} {u}  ({where})" for m, u, where in calls
                     if not any(m in methods and rx.match(u) for methods, rx in routes)
                     and f"{m} {u}" not in KNOWN_UNMATCHED)
    assert missing == [], "front-end calls with no backend route:\n" + "\n".join(missing)
