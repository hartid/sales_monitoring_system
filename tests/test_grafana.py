import io

import pytest
from fastapi import HTTPException

from portal_api.app.routers import render


@pytest.fixture
def renderer(monkeypatch):
    for k in ("INTERNAL_GRAFANA", "SNAPSHOT_USER", "SNAPSHOT_PASSWORD"):
        monkeypatch.setenv(k, "http://grafana:3000" if k == "INTERNAL_GRAFANA" else "test")


def test_image_is_private(renderer, monkeypatch):
    png = b"\x89PNG\r\n\x1a\nIEND\xaeB" + bytes([96, 130])
    monkeypatch.setattr(render, "urlopen", lambda req, timeout: io.BytesIO(png))
    response = render.snapshot("sales-overview")
    assert response.body == png
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("data", [b"<html>login</html>", b"\x89PNG\r\n\x1a\n", b""])
def test_failed_render_releases_slot(renderer, monkeypatch, data):
    monkeypatch.setattr(render, "urlopen", lambda req, timeout: io.BytesIO(data))
    for _ in range(3):
        with pytest.raises(HTTPException) as error:
            render.snapshot("sales-sellers")
        assert error.value.status_code == 503


def test_full_render_queue(renderer, monkeypatch):
    import threading
    monkeypatch.setattr(render, "slots", threading.BoundedSemaphore(0))
    with pytest.raises(HTTPException) as error:
        render.snapshot("tech-system-health")
    assert error.value.status_code == 429
