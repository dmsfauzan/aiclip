from __future__ import annotations

from app.core.config import APP_VERSION


def test_health_is_public(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == APP_VERSION


def test_status_requires_token(client):
    response = client.get("/api/status")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "INVALID_TOKEN"


def test_status_with_token(client, auth_headers):
    response = client.get("/api/status", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["engine"]["status"] == "ok"
    assert body["engine"]["db"]["status"] == "ok"
    assert body["engine"]["db"]["missing_tables"] == []
    assert body["features"]["transcription"]["phase"] == 3


def test_host_header_rejected(client):
    response = client.get("/api/health", headers={"Host": "evil.example.com"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "HOST_NOT_ALLOWED"


def test_origin_rejected(client):
    response = client.get("/api/status", headers={"X-Engine-Token": "test-session-token-0123456789abcdef0123456789abcdef", "Origin": "http://evil.example.com"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ORIGIN_NOT_ALLOWED"


def test_allowed_origin_ok(client, auth_headers):
    response = client.get("/api/status", headers=auth_headers)
    assert response.status_code == 200


def test_browser_cross_site_fetch_from_allowed_origin_is_accepted(client, auth_headers):
    # localhost:3000 -> 127.0.0.1:8787 dianggap browser sebagai "cross-site";
    # request sah tetap diterima selama Origin ada di whitelist dan token valid.
    headers = {**auth_headers, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"}
    response = client.get("/api/status", headers=headers)
    assert response.status_code == 200
    evil = {**headers, "Origin": "http://evil.example.com"}
    assert client.get("/api/status", headers=evil).status_code == 403
    assert client.get("/api/status", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_websocket_requires_token(client):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/ws?token=wrong-token") as ws:
            ws.receive_json()
