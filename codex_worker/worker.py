import asyncio
import hmac
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexus-codex-worker")

TOKEN = os.getenv("NEXUS_CODEX_WORKER_TOKEN", "")
API_KEY = os.getenv("CODEX_API_KEY", "")
REPO_URL = os.getenv("CODEX_REPO_URL", "https://github.com/kirril2616-creator/NEXUS.git")
BASE_BRANCH = os.getenv("CODEX_BASE_BRANCH", "codex-agent-integration")
DATA_DIR = Path(os.getenv("CODEX_DATA_DIR", "/data"))
WORKSPACES = DATA_DIR / "workspaces"
MAX_SECONDS = int(os.getenv("CODEX_TIMEOUT_SECONDS", "600"))

app = FastAPI(title="NEXUS Codex Worker", version="0.1.0")
locks: dict[str, asyncio.Lock] = {}
global_slots = asyncio.Semaphore(1)


class RunRequest(BaseModel):
    telegram_user_id: int = Field(gt=0)
    prompt: str = Field(min_length=1, max_length=10000)


def require_internal_token(value: str | None) -> None:
    if not TOKEN or not value or not hmac.compare_digest(value, TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized")


async def run_command(
    args: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 120,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        raise HTTPException(status_code=504, detail="Command timed out")
    return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")


def safe_workspace(user_id: int) -> Path:
    # The directory name comes only from a validated numeric Telegram ID.
    return WORKSPACES / str(user_id)


async def ensure_workspace(path: Path) -> None:
    if not (path / ".git").is_dir():
        path.parent.mkdir(parents=True, exist_ok=True)
        code, out, err = await run_command(
            ["git", "clone", "--single-branch", "--branch", BASE_BRANCH, REPO_URL, str(path)],
            timeout=180,
        )
        if code:
            log.error("git clone failed: %s", err[-2000:])
            raise HTTPException(status_code=502, detail="Could not clone the configured repository")
    else:
        # Keep prior Codex edits in this user's isolated workspace; do not reset or overwrite them.
        code, out, err = await run_command(["git", "status", "--short"], cwd=path)
        if code:
            raise HTTPException(status_code=500, detail="Workspace git status failed")


def extract_agent_text(raw: str) -> str:
    messages: list[str] = []
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message" and item.get("text"):
                messages.append(str(item["text"]))
    if messages:
        return "\n\n".join(messages)[-12000:]
    return raw[-12000:].strip() or "Codex завершил запуск, но не вернул текстовый ответ."


@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "NEXUS Codex Worker",
        "codex_configured": bool(API_KEY),
        "repository_configured": bool(REPO_URL),
    }


@app.post("/run")
async def run_codex(
    data: RunRequest,
    x_nexus_worker_token: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    if not API_KEY:
        raise HTTPException(status_code=503, detail="Codex API key is not configured")
    if not REPO_URL.startswith("https://github.com/"):
        raise HTTPException(status_code=500, detail="Only a configured GitHub HTTPS repository is supported")

    user_key = str(data.telegram_user_id)
    lock = locks.setdefault(user_key, asyncio.Lock())
    async with lock:
        async with global_slots:
            workspace = safe_workspace(data.telegram_user_id)
            await ensure_workspace(workspace)

            # The Codex child gets only its API key and basic runtime paths, never the worker token.
            child_env = {
                "PATH": os.getenv("PATH", ""),
                "HOME": str(DATA_DIR / "home" / user_key),
                "CODEX_HOME": str(DATA_DIR / "codex-home" / user_key),
                "OPENAI_API_KEY": API_KEY,
                "LANG": "C.UTF-8",
                "TERM": "dumb",
            }
            Path(child_env["HOME"]).mkdir(parents=True, exist_ok=True)
            Path(child_env["CODEX_HOME"]).mkdir(parents=True, exist_ok=True)
            command = [
                "codex", "exec", "--json", "--sandbox", "workspace-write",
                data.prompt.strip(),
            ]
            try:
                code, stdout, stderr = await run_command(
                    command, cwd=workspace, env=child_env, timeout=MAX_SECONDS
                )
            except HTTPException:
                raise
            except Exception:
                log.exception("Codex execution failed")
                raise HTTPException(status_code=502, detail="Codex execution failed")

            # Include newly created files in the returned diff without staging their contents.
            await run_command(["git", "add", "-N", "--", "."], cwd=workspace, timeout=30)
            _, status, status_err = await run_command(
                ["git", "status", "--short"], cwd=workspace, timeout=30
            )
            _, diff_stat, _ = await run_command(
                ["git", "diff", "HEAD", "--stat"], cwd=workspace, timeout=30
            )
            _, diff, _ = await run_command(
                ["git", "diff", "HEAD", "--"], cwd=workspace, timeout=30
            )
            response = {
                "ok": code == 0,
                "reply": extract_agent_text(stdout),
                "exit_code": code,
                "changed_files": status.strip()[:12000],
                "diff_stat": diff_stat.strip()[:4000],
                "diff": diff[-30000:],
                "stderr": stderr[-4000:] if code else "",
                "workspace": "isolated",
            }
            return response
