from types import SimpleNamespace

import pytest

import app.db as db_module


def test_init_db_runs_postgres_migrations(monkeypatch):
    called = {"count": 0}
    monkeypatch.setenv("JOBHUNT_DB_INIT_STRATEGY", "migrations")
    monkeypatch.setattr(
        db_module,
        "_run_postgres_migrations",
        lambda: called.__setitem__("count", called["count"] + 1),
    )
    db_module.init_db()
    assert called["count"] == 1


def test_get_database_url_requires_value(monkeypatch):
    monkeypatch.setattr(db_module, "settings", SimpleNamespace(database_url=""))
    with pytest.raises(RuntimeError):
        db_module.get_database_url()


def test_get_database_url_requires_postgresql_scheme(monkeypatch):
    monkeypatch.setattr(
        db_module,
        "settings",
        SimpleNamespace(database_url="mysql://u:p@127.0.0.1:3306/db"),
    )
    with pytest.raises(RuntimeError):
        db_module.get_database_url()
