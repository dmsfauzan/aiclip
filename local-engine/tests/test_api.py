from __future__ import annotations


def test_project_crud(client, auth_headers):
    created = client.post("/api/projects", json={"name": "Podcast Test", "description": "internal"}, headers=auth_headers)
    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Podcast Test"
    assert project["video_count"] == 0
    project_id = project["id"]

    listed = client.get("/api/projects", headers=auth_headers).json()["items"]
    assert any(p["id"] == project_id for p in listed)

    patched = client.patch(f"/api/projects/{project_id}", json={"name": "Podcast Baru"}, headers=auth_headers)
    assert patched.status_code == 200
    assert patched.json()["name"] == "Podcast Baru"

    dashboard = client.get("/api/dashboard", headers=auth_headers).json()
    assert dashboard["total_projects"] == 1
    assert dashboard["recent_projects"][0]["id"] == project_id

    deleted = client.delete(f"/api/projects/{project_id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/projects/{project_id}", headers=auth_headers).status_code == 404


def test_project_validation(client, auth_headers):
    response = client.post("/api/projects", json={"name": "   "}, headers=auth_headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_missing_project_returns_structured_error(client, auth_headers):
    response = client.get("/api/projects/does-not-exist", headers=auth_headers)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PROJECT_NOT_FOUND"


def test_ai_settings_mask_api_key(client, auth_headers):
    update = {
        "provider": "9router",
        "model": "gpt-4o-mini",
        "base_url": "http://127.0.0.1:20128/v1",
        "api_key": "sk-secret-value-1234",
        "temperature": 0.3,
        "max_tokens": 900,
    }
    saved = client.put("/api/settings/ai", json=update, headers=auth_headers)
    assert saved.status_code == 200
    body = saved.json()
    assert body["api_key_configured"] is True
    assert "sk-secret-value-1234" not in str(body)
    assert body["api_key_hint"].endswith("1234")

    fetched = client.get("/api/settings/ai", headers=auth_headers).json()
    assert fetched["provider"] == "9router"
    assert fetched["temperature"] == 0.3


def test_ai_connection_test_fails_gracefully(client, auth_headers):
    payload = {
        "provider": "ollama",
        "model": "qwen2.5:7b",
        "base_url": "http://127.0.0.1:1",
    }
    response = client.post("/api/settings/ai/test", json=payload, headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert "tidak tersedia" in body["message"].lower()


def test_preferences_roundtrip(client, auth_headers):
    saved = client.put(
        "/api/settings/preferences",
        json={"key": "theme", "value": "dark"},
        headers=auth_headers,
    )
    assert saved.status_code == 200
    assert saved.json()["items"]["theme"] == "dark"

    rejected = client.put(
        "/api/settings/preferences",
        json={"key": "bad key!", "value": 1},
        headers=auth_headers,
    )
    assert rejected.status_code == 422


def test_jobs_endpoint_empty(client, auth_headers):
    response = client.get("/api/jobs", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["items"] == []
