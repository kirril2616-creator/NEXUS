import asyncio
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexus-codex-worker")

TOKEN = os.getenv("NEXUS_CODEX_WORKER_TOKEN", "")
API_KEY = os.getenv("CODEX_API_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
REPO_URL = os.getenv("CODEX_REPO_URL", "https://github.com/kirril2616-creator/NEXUS.git")
BASE_BRANCH = os.getenv("CODEX_BASE_BRANCH", "codex-agent-integration")
DATA_DIR = Path(os.getenv("CODEX_DATA_DIR", "/data/nexus-codex"))
WORKSPACES = DATA_DIR / "workspaces"
MAX_SECONDS = int(os.getenv("CODEX_TIMEOUT_SECONDS", "600"))
MAX_PATCH_BYTES = 5_000_000

db_pool: asyncpg.Pool | None = None
locks: dict[str, asyncio.Lock] = {}
global_slots = asyncio.Semaphore(1)


class RunRequest(BaseModel):
    telegram_user_id: int = Field(gt=0)
    prompt: str = Field(min_length=1, max_length=10000)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db_pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is required to persist Codex workspaces")
    db_pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=3)
    async with db_pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_codex_workspaces (
                telegram_user_id BIGINT PRIMARY KEY,
                patch BYTEA NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
    log.info("PostgreSQL workspace snapshots connected")
    yield
    if db_pool:
        await db_pool.close()
        db_pool = None


app = FastAPI(title="NEXUS Codex Worker", version="0.2.0", lifespan=lifespan)


def require_internal_token(value: str | None) -> None:
    if not TOKEN or not value or not hmac.compare_digest(value, TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized")


async def run_command(
    args: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 120,
    input_data: bytes | None = None,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=asyncio.subprocess.PIPE if input_data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(input=input_data), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        raise HTTPException(status_code=504, detail="Command timed out")
    return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")


def safe_workspace(user_id: int) -> Path:
    return WORKSPACES / str(user_id)


async def restore_saved_patch(user_id: int, path: Path) -> None:
    if not db_pool:
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")
    patch = await db_pool.fetchval(
        "SELECT patch FROM nexus_codex_workspaces WHERE telegram_user_id = $1",
        user_id,
    )
    if patch:
        code, _, err = await run_command(
            ["git", "apply", "--binary", "--whitespace=nowarn", "-"],
            cwd=path,
            input_data=bytes(patch),
            timeout=60,
        )
        if code:
            log.error("Saved workspace patch could not be restored: %s", err[-2000:])
            raise HTTPException(status_code=409, detail="Saved Codex workspace conflicts with the configured base branch")


async def ensure_workspace(user_id: int, path: Path) -> None:
    if not (path / ".git").is_dir():
        path.parent.mkdir(parents=True, exist_ok=True)
        code, _, err = await run_command(
            ["git", "clone", "--single-branch", "--branch", BASE_BRANCH, REPO_URL, str(path)],
            timeout=180,
        )
        if code:
            log.error("git clone failed: %s", err[-2000:])
            raise HTTPException(status_code=502, detail="Could not clone the configured repository")
        await restore_saved_patch(user_id, path)
    else:
        code, _, _ = await run_command(["git", "status", "--short"], cwd=path)
        if code:
            raise HTTPException(status_code=500, detail="Workspace git status failed")


def extract_agent_text(raw: str, saved_message: str = "", stderr: str = "") -> str:
    # --output-last-message is the authoritative final response. JSONL parsing is
    # retained as a fallback for CLI versions that do not write that file.
    if saved_message.strip():
        return saved_message.strip()[-12000:]

    messages: list[str] = []
    diagnostics: list[str] = []
    parsed_events = 0

    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        parsed_events += 1
        event_type = event.get("type", "")

        if event_type in ("item.completed", "item.updated", "item.started"):
            item = event.get("item") or {}
            if not isinstance(item, dict):
                continue
            item_type = item.get("type") or item.get("item_type")
            if item_type in ("agent_message", "assistant_message"):
                value = item.get("text") or item.get("content")
                if isinstance(value, str) and value.strip():
                    messages.append(value.strip())
                elif isinstance(value, list):
                    parts = [
                        str(part.get("text", ""))
                        for part in value
                        if isinstance(part, dict) and part.get("text")
                    ]
                    if parts:
                        messages.append("\n".join(parts))
            elif item_type == "error":
                message = item.get("message") or item.get("text")
                if message:
                    diagnostics.append(str(message))
        elif event_type in ("agent_message", "assistant_message"):
            value = event.get("text") or event.get("content")
            if isinstance(value, str) and value.strip():
                messages.append(value.strip())
        elif event_type in ("turn.failed", "error"):
            error = event.get("error") or event.get("message") or event.get("content")
            if isinstance(error, dict):
                error = error.get("message") or error.get("code")
            if error:
                diagnostics.append(str(error))

    if messages:
        return "\n\n".join(messages)[-12000:]

    # Some CLI builds may emit a plain-text final response instead of JSONL.
    plain_lines = [
        line.strip() for line in raw.splitlines()
        if line.strip() and not line.lstrip().startswith("{")
    ]
    if plain_lines and parsed_events == 0:
        return "\n".join(plain_lines)[-12000:]

    detail = "\n".join(diagnostics).strip() or stderr.strip()
    if detail:
        return ("Codex не вернул текстовый ответ. Диагностика:\n" + detail)[-12000:]
    return "Codex завершил запуск, но финальный ответ не найден в выводе CLI."


@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "NEXUS Codex Worker",
        "codex_configured": bool(API_KEY),
        "database_configured": db_pool is not None,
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
    if not db_pool:
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")
    if not REPO_URL.startswith("https://github.com/"):
        raise HTTPException(status_code=500, detail="Only a configured GitHub HTTPS repository is supported")

    user_key = str(data.telegram_user_id)
    lock = locks.setdefault(user_key, asyncio.Lock())
    async with lock:
        async with global_slots:
            workspace = safe_workspace(data.telegram_user_id)
            await ensure_workspace(data.telegram_user_id, workspace)

            # The Codex child gets its own user-scoped home and API key, never the worker token.
            child_env = {
                "PATH": os.getenv("PATH", ""),
                "HOME": str(DATA_DIR / "home" / user_key),
                "CODEX_HOME": str(DATA_DIR / "codex-home" / user_key),
                "OPENAI_API_KEY": API_KEY,
                "CODEX_API_KEY": API_KEY,
                "LANG": "C.UTF-8",
                "TERM": "dumb",
            }
            Path(child_env["HOME"]).mkdir(parents=True, exist_ok=True)
            codex_home = Path(child_env["CODEX_HOME"])
            codex_home.mkdir(parents=True, exist_ok=True)

            # Route Codex through the user's configured OpenAI-compatible gateway.
            # The secret is read from CODEX_API_KEY at runtime, never written to disk.
            codex_config = """model = "gpt-6.1-sol"
model_provider = "xingchi"
review_model = "gpt-6.1-sol"
web_search = "live"

[sandbox_workspace_write]
network_access = true

[model_providers.xingchi]
name = "XingchiAPI"
base_url = "https://api.xingchiapi.com/v1"
model_catalog_url = "https://api.xingchiapi.com/v1/models"
wire_api = "responses"
env_key = "CODEX_API_KEY"
requires_openai_auth = false
http_headers = { "x-openai-actor-authorization" = "local-image-extension" }

[features]
api_key_model_discovery = true
"""
            (codex_home / "config.toml").write_text(codex_config, encoding="utf-8")
            safe_prompt = (
                "You are editing the NEXUS repository in an isolated feature workspace. "
                "Make the requested code changes and run relevant checks. Do not commit, "
                "push, change branches, or access files outside this repository.\n\n"
                "USER TASK:\n" + data.prompt.strip()
            )
            response_path = DATA_DIR / "responses" / f"{user_key}.txt"
            response_path.parent.mkdir(parents=True, exist_ok=True)
            if response_path.exists():
                response_path.unlink()

            command = [
                "codex", "exec", "--json", "--output-last-message", str(response_path),
                "--sandbox", "workspace-write", safe_prompt,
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

            saved_message = ""
            try:
                if response_path.exists():
                    saved_message = response_path.read_text(encoding="utf-8", errors="replace")
            finally:
                response_path.unlink(missing_ok=True)

            if code != 0:
                log.error("Codex CLI exited with code %s; stderr: %s", code, stderr[-3000:])

            # Intent-to-add includes new files in the patch without staging their contents.
            await run_command(["git", "add", "-N", "--", "."], cwd=workspace, timeout=30)
            _, status, _ = await run_command(
                ["git", "status", "--short"], cwd=workspace, timeout=30
            )
            _, diff_stat, _ = await run_command(
                ["git", "diff", "HEAD", "--stat"], cwd=workspace, timeout=30
            )
            _, diff, _ = await run_command(
                ["git", "diff", "--binary", "HEAD", "--"], cwd=workspace, timeout=30
            )
            patch_bytes = diff.encode()
            if len(patch_bytes) > MAX_PATCH_BYTES:
                raise HTTPException(status_code=413, detail="Codex workspace patch exceeds the 5 MB storage limit")
            await db_pool.execute(
                """
                INSERT INTO nexus_codex_workspaces (telegram_user_id, patch, updated_at)
                VALUES ($1, $2, NOW())
                ON CONFLICT (telegram_user_id)
                DO UPDATE SET patch = EXCLUDED.patch, updated_at = NOW()
                """,
                data.telegram_user_id,
                patch_bytes,
            )
            return {
                "ok": code == 0,
                "reply": extract_agent_text(stdout, saved_message, stderr),
                "exit_code": code,
                "changed_files": status.strip()[:12000],
                "diff_stat": diff_stat.strip()[:4000],
                "diff": diff[-30000:],
                "stderr": stderr[-4000:] if code else "",
                "workspace": "isolated",
                "workspace_saved": True,
            }
