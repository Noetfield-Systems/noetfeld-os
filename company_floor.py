"""Read-only Company Floor bridge to the canonical Cloudflare runtime."""

from __future__ import annotations

import os

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from auth import AuthenticatedClient, require_scope

router = APIRouter(tags=["company-floor"])


@router.get("/api/internal/company-floor/snapshot")
async def get_company_floor_snapshot(
    project_id: str = Query(..., min_length=1, max_length=160),
    client: AuthenticatedClient = Depends(require_scope("company:read")),
) -> JSONResponse:
    """Return a tenant-bound read-only projection; never mutate runtime state."""
    base_url = (
        os.environ.get("NOETFIELD_COMPANY_FLOOR_BASE_URL", "").strip().rstrip("/")
        or "https://noetfield-runway-live-staging.sina-kazemnezhad-ca.workers.dev"
    )
    service_token = (
        os.environ.get("NOETFIELD_COMPANY_FLOOR_SERVICE_TOKEN", "").strip()
        or os.environ.get("RUNWAY_BFF_SERVICE_TOKEN", "").strip()
    )
    if not service_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Company Floor Cloudflare bridge is not configured",
        )

    url = f"{base_url}/v1/company-floor/snapshot"
    headers = {
        "Authorization": f"Bearer {service_token}",
        "x-tenant-id": client.tenant_id,
        "Accept": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0)) as upstream:
            response = await upstream.get(
                url,
                params={
                    "company_id": client.org_id,
                    "project_id": project_id,
                },
                headers=headers,
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Company Floor runtime timed out",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Company Floor runtime is unreachable",
        ) from exc

    if response.status_code >= 400:
        detail = "Company Floor runtime rejected the scoped request"
        try:
            upstream_error = response.json()
            if isinstance(upstream_error, dict):
                detail = str(upstream_error.get("error") or detail)
        except ValueError:
            pass
        raise HTTPException(status_code=response.status_code, detail=detail)

    try:
        payload = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Company Floor runtime returned invalid JSON",
        ) from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="Company Floor snapshot must be an object")
    if (
        payload.get("schema") != "noetfield.company-floor.snapshot.v1"
        or payload.get("company_id") != client.org_id
        or payload.get("tenant_id") != client.tenant_id
        or payload.get("project_id") != project_id
        or not isinstance(payload.get("goals"), list)
    ):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Company Floor runtime returned a mismatched scope or schema",
        )

    return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})


__all__ = ["router"]
