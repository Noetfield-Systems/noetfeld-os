from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

GITHUB_API = "https://api.github.com"
app = FastAPI(title="Noetfield Company Agent Runner", version="1.0.0")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def configured_repository() -> str:
    value = os.environ.get("TRUSTED_REPOSITORY", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
        raise HTTPException(503, "trusted repository is not configured")
    return value


def config_path() -> str:
    value = os.environ.get("COMPANY_WORKFORCE_CONFIG_PATH", "").strip()
    if not value or value.startswith("/") or ".." in Path(value).parts:
        raise HTTPException(503, "company workforce config path is not configured")
    return value


def path_is_allowed(path: str, allowlist: list[str]) -> bool:
    if not path or path.startswith("/") or "\\" in path or ".." in Path(path).parts:
        return False
    for rule in allowlist:
        prefix = rule[:-3] if rule.endswith("/**") else rule
        if rule.endswith("/**") and path.startswith(prefix + "/"):
            return True
        if path == prefix:
            return True
    return False


def headers(token: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Noetfield-Company-Agent-Runner",
    }


async def github(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    token: str,
    **kwargs: Any,
) -> Any:
    response = await client.request(method, path, headers=headers(token), **kwargs)
    if response.status_code >= 400:
        detail = response.text[:300].replace(token, "[redacted]")
        raise HTTPException(502, "GitHub API " + str(response.status_code) + ": " + detail)
    return response.json() if response.content else {}


def decode_content(value: str) -> str:
    return base64.b64decode(value.replace("\n", "")).decode("utf-8", errors="strict")


async def load_workforce_contract(
    client: httpx.AsyncClient,
    token: str,
    repository: str,
) -> dict[str, Any]:
    item = await github(
        client,
        "GET",
        "/repos/" + repository + "/contents/" + config_path(),
        token,
        params={"ref": "main"},
    )
    if item.get("encoding") != "base64":
        raise HTTPException(502, "workforce contract is not a base64 GitHub file")
    try:
        contract = json.loads(decode_content(item.get("content", "")))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(502, "workforce contract could not be parsed") from exc
    if not isinstance(contract.get("agents"), list) or not isinstance(contract.get("issue_bindings"), list):
        raise HTTPException(502, "workforce contract schema is incomplete")
    return contract


def resolve_agent(contract: dict[str, Any], issue_number: int, agent_id: str) -> dict[str, Any]:
    binding = next(
        (row for row in contract["issue_bindings"] if int(row.get("issue", 0)) == issue_number),
        None,
    )
    if not binding or binding.get("agent_id") != agent_id:
        raise HTTPException(403, "issue is not assigned to the requested specialist")
    agent = next((row for row in contract["agents"] if row.get("agent_id") == agent_id), None)
    if not agent or not isinstance(agent.get("allowed_paths"), list):
        raise HTTPException(403, "specialist contract is missing")
    return agent


def validate_file_changes(agent: dict[str, Any], file_changes: Any) -> list[tuple[str, str]]:
    if not isinstance(file_changes, list) or not file_changes:
        raise HTTPException(422, "no bounded file changes supplied")
    if len(file_changes) > 8:
        raise HTTPException(422, "maximum 8 files per task")
    total = 0
    seen: set[str] = set()
    output: list[tuple[str, str]] = []
    for item in file_changes:
        path = str(item.get("path") or "")
        content = item.get("content")
        if not isinstance(content, str) or not path_is_allowed(path, agent["allowed_paths"]):
            raise HTTPException(422, "file path or content is outside specialist scope: " + path)
        if path in seen:
            raise HTTPException(422, "duplicate path in work packet: " + path)
        seen.add(path)
        size = len(content.encode("utf-8"))
        if size > 40_000:
            raise HTTPException(422, "maximum 40 KB per file")
        total += size
        if total > 180_000:
            raise HTTPException(422, "maximum 180 KB per work packet")
        output.append((path, content))
    return output


async def create_draft_pr(
    client: httpx.AsyncClient,
    token: str,
    repository: str,
    issue: dict[str, Any],
    agent: dict[str, Any],
    packet: dict[str, Any],
    changes: list[tuple[str, str]],
) -> dict[str, Any]:
    owner, _name = repository.split("/", 1)
    task_id = str(packet["task_id"])
    safe_task = re.sub(r"[^a-z0-9-]+", "-", task_id.lower())[:56].strip("-") or "task"
    safe_agent = re.sub(r"[^a-z0-9-]+", "-", str(agent["agent_id"]).lower())
    branch = "agents/" + safe_agent + "/" + safe_task

    existing = await github(
        client,
        "GET",
        "/repos/" + repository + "/pulls",
        token,
        params={"state": "open", "head": owner + ":" + branch},
    )
    if existing:
        pr = existing[0]
        return {
            "status": "needs_review",
            "pull_request_number": pr["number"],
            "pull_request_url": pr["html_url"],
            "branch": branch,
            "changed_paths": [path for path, _ in changes],
            "duplicate": True,
        }

    ref = await github(client, "GET", "/repos/" + repository + "/git/ref/heads/main", token)
    branch_ref = await client.get(
        GITHUB_API + "/repos/" + repository + "/git/ref/heads/" + branch,
        headers=headers(token),
    )
    if branch_ref.status_code == 404:
        await github(
            client,
            "POST",
            "/repos/" + repository + "/git/refs",
            token,
            json={"ref": "refs/heads/" + branch, "sha": ref["object"]["sha"]},
        )
    elif branch_ref.status_code >= 400:
        raise HTTPException(502, "could not inspect agent branch")

    for path, content in changes:
        current = await client.get(
            GITHUB_API + "/repos/" + repository + "/contents/" + path,
            params={"ref": branch},
            headers=headers(token),
        )
        payload: dict[str, Any] = {
            "message": str(agent["agent_id"]) + ": update " + path,
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
            "branch": branch,
        }
        if current.status_code == 200:
            payload["sha"] = current.json()["sha"]
        elif current.status_code != 404:
            raise HTTPException(502, "could not inspect target file " + path)
        await github(client, "PUT", "/repos/" + repository + "/contents/" + path, token, json=payload)

    title = str(packet.get("title") or "[" + str(agent["agent_id"]) + "] " + issue["title"])[:240]
    summary = str(packet.get("summary") or "")[:8000]
    body = (
        "## Company Agent work packet\n\n"
        "Agent: " + str(agent["agent_id"]) + "\n"
        "Issue: #" + str(issue["number"]) + "\n"
        "Task: " + task_id + "\n\n"
        "## Summary\n" + summary + "\n\n"
        "## Verification\nGitHub CI and independent verification are pending. "
        "This draft PR is not authorization to merge or deploy."
    )
    pr = await github(
        client,
        "POST",
        "/repos/" + repository + "/pulls",
        token,
        json={"title": title, "head": branch, "base": "main", "draft": True, "body": body},
    )
    return {
        "status": "needs_review",
        "pull_request_number": pr["number"],
        "pull_request_url": pr["html_url"],
        "branch": branch,
        "changed_paths": [path for path, _ in changes],
        "duplicate": False,
    }


@app.exception_handler(HTTPException)
async def company_agent_http_error(request, exc: HTTPException):
    # Log only bounded, token-redacted error details; never log request headers.
    print(json.dumps({
        "event": "company_agent_runner_http_error",
        "path": request.url.path,
        "status": exc.status_code,
        "detail": str(exc.detail)[:1200],
        "at": now_iso(),
    }), flush=True)
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.get("/")
async def root() -> dict[str, Any]:
    return await health()


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "company-agent-runner",
        "version": "1.0.0",
        "repository_scope": configured_repository(),
        "time": now_iso(),
    }


@app.post("/v1/dispatch")
async def dispatch(
    packet: dict[str, Any],
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "short-lived GitHub Actions token required")
    token = authorization[7:].strip()
    repository = str(packet.get("repository") or "")
    if repository != configured_repository():
        raise HTTPException(403, "repository is outside this Render service scope")

    issue_number = int(packet.get("issue_number") or 0)
    agent_id = str(packet.get("agent_id") or "")
    task_id = str(packet.get("task_id") or "")
    if not task_id or len(task_id) > 180 or issue_number <= 0 or not agent_id:
        raise HTTPException(422, "task_id, issue_number and agent_id are required")
    if not packet.get("mandate_id") or not packet.get("lease_id"):
        raise HTTPException(422, "mandate_id and lease_id are required")

    expires_at = str(packet.get("expires_at") or "")
    try:
        if datetime.fromisoformat(expires_at.replace("Z", "+00:00")) <= datetime.now(timezone.utc):
            raise HTTPException(410, "work mandate has expired")
    except ValueError as exc:
        raise HTTPException(422, "expires_at must be ISO-8601") from exc

    async with httpx.AsyncClient(base_url=GITHUB_API, timeout=45) as client:
        issue = await github(client, "GET", "/repos/" + repository + "/issues/" + str(issue_number), token)
        if issue.get("state") != "open" or issue.get("pull_request"):
            raise HTTPException(409, "assigned work item is not an open issue")
        contract = await load_workforce_contract(client, token, repository)
        agent = resolve_agent(contract, issue_number, agent_id)
        changes = validate_file_changes(agent, packet.get("file_changes"))
        result = await create_draft_pr(client, token, repository, issue, agent, packet, changes)

    return {
        "schema": "company-agent-runner-receipt-v1",
        "task_id": task_id,
        "repository": repository,
        "issue_number": issue_number,
        "agent_id": agent_id,
        "mandate_id": packet.get("mandate_id"),
        "lease_id": packet.get("lease_id"),
        "started_at": packet.get("started_at"),
        "finished_at": now_iso(),
        "status": result["status"],
        "result": result,
        "artifact_refs": [result["pull_request_url"]] if result.get("pull_request_url") else [],
        "verified": False,
    }
