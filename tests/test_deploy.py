import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from py_vapid import Vapid

from backend import config, pipeline
from backend.api import main
from backend.api.limits import DailyLimit


@pytest.fixture
def site(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "service-worker.js").write_text("// sw")
    (dist / "assets" / "index-abc.js").write_text("// js")
    (tmp_path / "secret.txt").write_text("secret")
    monkeypatch.setattr(main, "FRONTEND_DIST", dist)
    return TestClient(main.app)


def test_react_pages_get_index_html(site):
    for path in ("/", "/dashboard", "/login?error=denied"):
        response = site.get(path)
        assert response.text == "<html>app</html>" and response.headers["cache-control"] == "no-cache"


def test_files_are_served_with_the_right_caching(site):
    assert "immutable" in site.get("/assets/index-abc.js").headers["cache-control"]
    worker = site.get("/service-worker.js")
    assert worker.headers["cache-control"] == "no-cache" and "javascript" in worker.headers["content-type"]
    assert site.get("/assets/old-file.js").status_code == 404   # not index.html pretending to be a script


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/..%5c..%5csecret.txt"])
def test_files_outside_the_site_are_not_served(site, path):
    assert "secret" not in site.get(path).text


def test_website_does_not_hide_the_api(site):
    assert site.get("/me").status_code == 401
    assert site.get("/healthz").json() == {"status": "ok"}


def test_daily_limit_is_per_user_and_expires(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("backend.api.limits.time.monotonic", lambda: now[0])
    limit = DailyLimit(2, seconds=100)
    assert [limit.allow(1), limit.allow(1), limit.allow(1), limit.allow(2)] == [True, True, False, True]
    now[0] = 101
    assert limit.allow(1)


def test_google_config_can_come_from_a_variable(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_CONFIG", json.dumps({"web": {"client_id": "x"}}))
    assert config.google_client_config()["web"]["client_id"] == "x"


def test_vapid_key_from_a_variable_with_escaped_line_breaks(monkeypatch):
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    monkeypatch.setenv("VAPID_PRIVATE_KEY", pem.replace("\n", "\\n"))
    headers = Vapid.from_pem(config.vapid_private_key_pem()).sign({"sub": "https://app.example.com", "aud": "https://push.example.com"})
    assert headers["Authorization"]


def test_pipeline_does_nothing_while_another_run_holds_the_lock(monkeypatch):
    from contextlib import nullcontext
    monkeypatch.setattr(pipeline, "create_db_and_tables", lambda: None)
    monkeypatch.setattr(pipeline, "pipeline_lock", lambda: nullcontext(False))
    monkeypatch.setattr(pipeline, "process_all_users", lambda: pytest.fail("must not run"))
    assert pipeline.run_pipeline() == 0


def test_logs_never_contain_addresses_or_error_details(session, user, engine, monkeypatch, capsys):
    monkeypatch.setattr(pipeline, "engine", engine)

    def fail(session, user):
        raise ValueError(f"No token found for {user.email}")

    monkeypatch.setattr(pipeline, "process_user", fail)
    assert pipeline.process_all_users() == 1
    output = capsys.readouterr().out
    assert user.email not in output and "ValueError" in output


def test_stray_line_breaks_in_settings_are_removed(monkeypatch):
    import importlib
    import os

    import backend
    monkeypatch.setenv("GROQ_API_KEY", " key\n")
    monkeypatch.setenv("PUBLIC_URL", " https://app.example.com ")
    importlib.reload(backend)
    assert (os.environ["GROQ_API_KEY"], os.environ["PUBLIC_URL"]) == ("key", "https://app.example.com")
