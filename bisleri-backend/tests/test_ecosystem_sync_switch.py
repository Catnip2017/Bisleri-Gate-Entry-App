# The ECOSYSTEM_SYNC_* switches decide which tables the Bisleri_01 -> bisleri_ecosystem copy touches.
import app.ecosystem_sync.incremental_sync as inc
from app.config import settings


class _Conn:
    def __init__(self):
        self.closed = False
        self.commits = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def _run(monkeypatch, doc, ins, raw):
    monkeypatch.setattr(settings, "ECOSYSTEM_SYNC_DOCUMENT_DATA", doc)
    monkeypatch.setattr(settings, "ECOSYSTEM_SYNC_INSIGHTS_DATA", ins)
    monkeypatch.setattr(settings, "ECOSYSTEM_SYNC_RAW_MATERIALS_DATA", raw)
    called, opened = [], []

    def fake_open():
        c = _Conn()
        opened.append(c)
        return c

    monkeypatch.setattr(inc, "get_source_connection", fake_open)
    monkeypatch.setattr(inc, "get_target_connection", fake_open)
    for name in ("document_data", "insights_data", "raw_materials_data"):
        monkeypatch.setattr(inc, f"sync_{name}", lambda s, t, n=name: (called.append(n), (0, 0))[1])
    inc.run_ecosystem_incremental_sync()
    return called, opened


def test_defaults_copy_everything():
    assert settings.ECOSYSTEM_SYNC_DOCUMENT_DATA is True
    assert settings.ECOSYSTEM_SYNC_INSIGHTS_DATA is True
    assert settings.ECOSYSTEM_SYNC_RAW_MATERIALS_DATA is True


def test_all_on_copies_all_three(monkeypatch):
    called, opened = _run(monkeypatch, True, True, True)
    assert called == ["document_data", "insights_data", "raw_materials_data"]
    assert len(opened) == 2 and all(c.closed for c in opened)


def test_production_setting_copies_only_document_data(monkeypatch):
    called, _ = _run(monkeypatch, True, False, False)
    assert called == ["document_data"]


def test_each_switch_is_independent(monkeypatch):
    called, _ = _run(monkeypatch, False, True, False)
    assert called == ["insights_data"]
    called, _ = _run(monkeypatch, False, False, True)
    assert called == ["raw_materials_data"]


def test_all_off_opens_no_connection(monkeypatch):
    called, opened = _run(monkeypatch, False, False, False)
    assert called == [] and opened == []
