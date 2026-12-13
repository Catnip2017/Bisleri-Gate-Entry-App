# tests/test_cors.py - CORS comes from CORS_ORIGINS (10 Dec 2026).
import pytest
from fastapi.testclient import TestClient

from app.config import parse_cors_origins


def test_parse_origins():
    assert parse_cors_origins("https://opshub.bisleri.com:19000/, http://localhost:9001 ,,") == [
        "https://opshub.bisleri.com:19000", "http://localhost:9001"]
    assert parse_cors_origins("") == []
    assert parse_cors_origins("http://a.com,http://a.com") == ["http://a.com"]


@pytest.mark.parametrize("bad", ["*", "https://*.bisleri.com", "opshub.bisleri.com", "ftp://x.com", "https://x.com/path"])
def test_parse_origins_refuses_bad_entries(bad):
    with pytest.raises(ValueError):
        parse_cors_origins(bad)


def test_default_list_is_localhost_only():
    from app.config import Settings
    default = Settings.model_fields["CORS_ORIGINS"].default
    origins = parse_cors_origins(default)
    assert origins and all("localhost" in o or "127.0.0.1" in o for o in origins)


def test_live_cors_behaviour():
    from app.main import app
    from app.config import settings
    allowed = settings.cors_origin_list[0]
    c = TestClient(app)
    ok = c.options("/lookups-does-not-matter", headers={
        "Origin": allowed, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type,x-audit-reason"})
    assert ok.headers.get("access-control-allow-origin") == allowed
    assert "DELETE" in ok.headers.get("access-control-allow-methods", "")
    bad = c.options("/lookups-does-not-matter", headers={
        "Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in bad.headers
    odd = c.options("/lookups-does-not-matter", headers={
        "Origin": allowed, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-something-else"})
    assert odd.status_code == 400
