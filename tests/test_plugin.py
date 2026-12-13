import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from creditdesk.plugin import PLUGIN, Plugin, Setting

ROOT = Path(__file__).resolve().parents[1]


def test_plugin_contract():
    assert isinstance(PLUGIN, Plugin) and PLUGIN.key == "creditdesk"
    assert all(t.startswith("creditdesk_") for t in PLUGIN.metadata.tables)
    for t in PLUGIN.metadata.tables.values():
        assert "workspace_id" in t.c, t.name
    assert all(p.startswith("/") for _, p in PLUGIN.nav)
    names = {s.name for s in PLUGIN.settings}
    assert {"storage_key", "ghl_api_token", "ghl_location_id", "webhook_token"} <= names
    assert all(isinstance(s, Setting) for s in PLUGIN.settings)
    assert next(s for s in PLUGIN.settings if s.name == "storage_key").secret
    assert callable(PLUGIN.create_public_router) and PLUGIN.periodic and PLUGIN.seed_demo


def test_entry_point_and_metadata():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert data["project"]["entry-points"]["tooldesk.plugins"]["creditdesk"] == "creditdesk.plugin:PLUGIN"
    assert data["project"]["authors"] == [{"name": "juman101"}]


def test_package_does_not_import_tooldesk():
    for p in (ROOT / "src" / "creditdesk").rglob("*.py"):
        assert "import tooldesk" not in p.read_text() and "from tooldesk" not in p.read_text(), p


def test_templates_extend_layout():
    for p in (ROOT / "src" / "creditdesk" / "templates" / "creditdesk").glob("*.html"):
        if p.name.startswith("_"):
            continue
        assert p.read_text().startswith('{% extends "layout.html" %}'), p


def test_periodic_runs(make_ctx):
    PLUGIN.periodic[0](make_ctx(role="system", user="system"))


def test_standalone_app_seeds_and_serves(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDITDESK_VAR_DIR", str(tmp_path))
    from creditdesk.app import create_app

    app = create_app(database_url=f"sqlite:///{tmp_path / 'x.db'}")
    c = TestClient(app)
    assert c.get("/").status_code == 200
    assert len(c.get("/api/clients").json()) == 3
    assert c.get("/static/ui.css").headers["content-type"].startswith("text/css")
    assert (tmp_path / ".creditdesk-dev-key").exists()
    # re-creating does not seed twice
    app2 = create_app(database_url=f"sqlite:///{tmp_path / 'x.db'}")
    assert len(TestClient(app2).get("/api/clients").json()) == 3


def test_host_layout_wins(make_ctx):
    import jinja2
    from fastapi import FastAPI
    from creditdesk import context as cd_context

    app = FastAPI()
    app.include_router(PLUGIN.create_router(jinja2.DictLoader(
        {"layout.html": "<html>HOST-LAYOUT {% block content %}{% endblock %}</html>"})))
    ctx = make_ctx()
    app.dependency_overrides[cd_context.get_context] = lambda: ctx
    r = TestClient(app).get("/")
    assert "HOST-LAYOUT" in r.text and "Response deadlines" in r.text
