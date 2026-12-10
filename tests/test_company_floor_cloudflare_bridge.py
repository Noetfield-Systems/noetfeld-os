from __future__ import annotations

import json

import company_floor


def test_company_floor_requires_api_key(auth_headers, monkeypatch):
    client, _headers = auth_headers
    monkeypatch.setenv("NOETFIELD_COMPANY_FLOOR_BASE_URL", "https://runtime.example")
    monkeypatch.setenv("NOETFIELD_COMPANY_FLOOR_SERVICE_TOKEN", "server-only-token")
    response = client.get("/api/internal/company-floor/snapshot?project_id=project-test")
    assert response.status_code == 401


def test_company_floor_requires_cloudflare_configuration(auth_headers, monkeypatch):
    client, headers = auth_headers
    monkeypatch.delenv("NOETFIELD_COMPANY_FLOOR_BASE_URL", raising=False)
    monkeypatch.delenv("NOETFIELD_COMPANY_FLOOR_SERVICE_TOKEN", raising=False)
    response = client.get("/api/internal/company-floor/snapshot?project_id=project-test", headers=headers)
    assert response.status_code == 503


def test_company_floor_forwards_authenticated_tenant_and_org_scope(auth_headers, monkeypatch):
    client, headers = auth_headers
    monkeypatch.setenv("NOETFIELD_COMPANY_FLOOR_BASE_URL", "https://runtime.example/")
    monkeypatch.setenv("NOETFIELD_COMPANY_FLOOR_SERVICE_TOKEN", "server-only-token")
    captured = {}

    payload = {
        "schema": "noetfield.company-floor.snapshot.v1",
        "company_id": "org-test",
        "tenant_id": "tenant-test",
        "project_id": "project-test",
        "goals": [],
        "goal_count": 0,
        "source": "cloudflare.goal-do+goal-runtime-registry",
        "generated_at": "2026-12-10T00:00:00Z",
    }

    class FakeResponse:
        status_code = 200

        def json(self):
            return payload

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            captured["timeout"] = kwargs["timeout"]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, *, params, headers):
            captured.update({"url": url, "params": params, "headers": headers})
            return FakeResponse()

    monkeypatch.setattr(company_floor.httpx, "AsyncClient", FakeAsyncClient)
    response = client.get(
        "/api/internal/company-floor/snapshot?project_id=project-test",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json() == payload
    assert captured["url"] == "https://runtime.example/v1/company-floor/snapshot"
    assert captured["params"] == {"company_id": "org-test", "project_id": "project-test"}
    assert captured["headers"]["x-tenant-id"] == "tenant-test"
    assert captured["headers"]["Authorization"] == "Bearer server-only-token"


def test_company_floor_rejects_upstream_scope_mismatch(auth_headers, monkeypatch):
    client, headers = auth_headers
    monkeypatch.setenv("NOETFIELD_COMPANY_FLOOR_BASE_URL", "https://runtime.example")
    monkeypatch.setenv("NOETFIELD_COMPANY_FLOOR_SERVICE_TOKEN", "server-only-token")

    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "schema": "noetfield.company-floor.snapshot.v1",
                "company_id": "another-org",
                "tenant_id": "tenant-test",
                "project_id": "project-test",
                "goals": [],
            }

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(company_floor.httpx, "AsyncClient", FakeAsyncClient)
    response = client.get(
        "/api/internal/company-floor/snapshot?project_id=project-test",
        headers=headers,
    )
    assert response.status_code == 502
    assert "mismatched scope" in response.json()["detail"]


def test_company_floor_reuses_existing_bff_token_and_default_cloudflare_worker(auth_headers, monkeypatch):
    client, headers = auth_headers
    monkeypatch.delenv("NOETFIELD_COMPANY_FLOOR_BASE_URL", raising=False)
    monkeypatch.delenv("NOETFIELD_COMPANY_FLOOR_SERVICE_TOKEN", raising=False)
    monkeypatch.setenv("RUNWAY_BFF_SERVICE_TOKEN", "existing-bff-token")
    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "schema": "noetfield.company-floor.snapshot.v1",
                "company_id": "org-test",
                "tenant_id": "tenant-test",
                "project_id": "project-test",
                "goals": [],
            }

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, *, params, headers):
            captured.update({"url": url, "headers": headers})
            return FakeResponse()

    monkeypatch.setattr(company_floor.httpx, "AsyncClient", FakeAsyncClient)
    response = client.get(
        "/api/internal/company-floor/snapshot?project_id=project-test",
        headers=headers,
    )
    assert response.status_code == 200
    assert captured["url"] == "https://noetfield-runway-live-staging.sina-kazemnezhad-ca.workers.dev/v1/company-floor/snapshot"
    assert captured["headers"]["Authorization"] == "Bearer existing-bff-token"
