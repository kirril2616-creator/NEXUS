import asyncio
import hmac
import json
import logging
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexus-codex-worker")

TOKEN = os.getenv("NEXUS_CODEX_WORKER_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
REPO_URL = os.getenv("CODEX_REPO_URL", "https://github.com/kirril2616-creator/NEXUS.git")
BASE_BRANCH = os.getenv("CODEX_BASE_BRANCH", "codex-agent-integration")
DATA_DIR = Path(os.getenv("CODEX_DATA_DIR", "/data/nexus-codex"))
WORKSPACES = DATA_DIR / "workspaces"
CODEX_HOME = DATA_DIR / "codex-home"
XINGCHI_API_KEY = os.getenv("XINGCHI_API_KEY", "").strip()
CODEX_MODEL = os.getenv("CODEX_MODEL", "gpt-6.3-astra")
CODEX_REVIEW_MODEL = os.getenv("CODEX_REVIEW_MODEL", CODEX_MODEL)
CODEX_TIMEOUT_SECONDS = int(os.getenv("CODEX_TIMEOUT_SECONDS", "600"))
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
    CODEX_HOME.mkdir(parents=True, exist_ok=True)
    log.info("Codex workspace database connected")
    log.info("Codex CLI check: installed=%s path=%s", bool(shutil.which("codex")), shutil.which("codex") or "missing")
    yield
    if db_pool:
        await db_pool.close()
        db_pool = None


app = FastAPI(title="NEXUS Xingchi Codex Worker", version="2.0.0", lifespan=lifespan)


def require_internal_token(value: str | None) -> None:
    if not TOKEN or not value or not hmac.compare_digest(value, TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized")


def toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def prepare_codex_config() -> dict[str, str]:
    if not XINGCHI_API_KEY:
        raise HTTPException(status_code=503, detail="Xingchi API key is not configured on the Codex worker")
    CODEX_HOME.mkdir(parents=True, exist_ok=True)
    config = [
        'model_provider = "OpenAI"',
        f"model = {toml_string(CODEX_MODEL)}",
        f"review_model = {toml_string(CODEX_REVIEW_MODEL)}",
        'web_search = "live"',
        'approval_policy = "never"',
        "",
        "[sandbox_workspace_write]",
        "network_access = true",
        "",
        "[model_providers.OpenAI]",
        'name = "OpenAI"',
        'base_url = "https://api.xingchiapi.com/v1"',
        'model_catalog_url = "https://api.xingchiapi.com/v1/models"',
        'wire_api = "responses"',
        "supports_websockets = false",
        "requires_openai_auth = false",
        f"experimental_bearer_token = {toml_string(XINGCHI_API_KEY)}",
        'http_headers = { "x-openai-actor-authorization" = "local-image-extension" }',
        "",
        "[features]",
        "api_key_model_discovery = true",
        "image_generation = true",
        "goals = true",
        "",
    ]
    config_path = CODEX_HOME / "config.toml"
    config_path.write_text("\n".join(config), encoding="utf-8")
    config_path.chmod(0o600)
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"XINGCHI_API_KEY", "NEXUS_CODEX_WORKER_TOKEN", "DATABASE_URL"}
    }
    env["CODEX_HOME"] = str(CODEX_HOME)
    env["CI"] = "1"
    return env


async def run_command(args: list[str], cwd: Path, timeout: int = 120) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd),
        env={**os.environ, "CI": "1"},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        return 124, "", "Command timed out."
    return proc.returncode or 0, stdout.decode(errors="replace")[-12000:], stderr.decode(errors="replace")[-12000:]


def workspace_path(user_id: int) -> Path:
    return WORKSPACES / str(user_id)


async def restore_saved_patch(user_id: int, path: Path) -> list[str]:
    if not db_pool:
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")
    patch = await db_pool.fetchval(
        "SELECT patch FROM nexus_codex_workspaces WHERE telegram_user_id = $1", user_id
    )
    if patch:
        # The base branch may have advanced since this user's patch was saved.
        # A three-way apply lets Git merge non-overlapping changes instead of
        # rejecting a patch merely because a path now exists in the base branch.
        proc = await asyncio.create_subprocess_exec(
            "git", "apply", "--3way", "--binary", "--whitespace=nowarn", "-",
            cwd=str(path), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, error = await proc.communicate(input=bytes(patch))
        if proc.returncode:
            detail = error.decode(errors="replace")[-1500:]
            code, conflicts, conflict_error = await run_command(
                ["git", "diff", "--name-only", "--diff-filter=U"], path, timeout=30
            )
            conflict_paths = [line.strip() for line in conflicts.splitlines() if line.strip()] if code == 0 else []
            if conflict_paths:
                log.warning(
                    "Saved workspace patch has merge conflicts in %s; handing resolution to Codex",
                    ", ".join(conflict_paths),
                )
                return conflict_paths
            log.error("Saved workspace patch could not be applied: %s %s", detail, conflict_error[-500:])
            raise HTTPException(
                status_code=409,
                detail="Saved Codex changes could not be restored. The saved changes are preserved; inspect worker logs.",
            )
    return []


async def ensure_workspace(user_id: int, path: Path) -> list[str]:
    if not (path / ".git").is_dir():
        path.parent.mkdir(parents=True, exist_ok=True)
        code, out, err = await run_command(
            ["git", "clone", "--single-branch", "--branch", BASE_BRANCH, REPO_URL, str(path)],
            path.parent, timeout=180,
        )
        if code:
            log.error("git clone failed: %s %s", out[-500:], err[-500:])
            raise HTTPException(status_code=502, detail="Не удалось клонировать рабочую копию NEXUS.")
        await restore_saved_patch(user_id, path)

    # A previous request may have left an unresolved merge in the persistent
    # workspace. Detect it on every request, not only immediately after clone.
    code, conflicts, err = await run_command(
        ["git", "diff", "--name-only", "--diff-filter=U"], path, timeout=30
    )
    if code:
        log.error("Could not inspect workspace merge state: %s", err[-500:])
        raise HTTPException(status_code=500, detail="Не удалось проверить состояние рабочей копии Codex.")
    return [line.strip() for line in conflicts.splitlines() if line.strip()]


async def run_codex(root: Path, prompt: str) -> str:
    """Run Codex through its official bidirectional App Server JSON-RPC protocol."""
    if not shutil.which("codex"):
        raise HTTPException(status_code=503, detail="Codex CLI is not installed on the worker")

    env = prepare_codex_config()
    command = ["codex", "app-server", "--listen", "stdio://"]
    stderr_tail = bytearray()
    process = None
    stderr_task = None
    deadline = asyncio.get_running_loop().time() + CODEX_TIMEOUT_SECONDS

    async def drain_stderr(stream) -> None:
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                return
            stderr_tail.extend(chunk)
            if len(stderr_tail) > 12000:
                del stderr_tail[:-12000]

    async def send_message(message: dict) -> None:
        if process is None or process.stdin is None:
            raise RuntimeError("Codex App Server stdin is unavailable")
        process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        await process.stdin.drain()

    async def read_message() -> dict:
        if process is None or process.stdout is None:
            raise RuntimeError("Codex App Server stdout is unavailable")
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise asyncio.TimeoutError
        line = await asyncio.wait_for(process.stdout.readline(), timeout=remaining)
        if not line:
            detail = stderr_tail.decode(errors="replace")[-3000:]
            raise RuntimeError("Codex App Server closed its output before completing the request. " + detail)
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Codex App Server returned invalid JSONL: " + line[:500].decode(errors="replace")) from exc
        if not isinstance(message, dict):
            raise RuntimeError("Codex App Server returned a non-object JSON message")
        return message

    async def wait_for_response(request_id: int, pending_events: list[dict] | None = None) -> dict:
        while True:
            message = await read_message()
            if "id" in message and "method" in message:
                # The worker deliberately has no interactive approval UI. The
                # turn uses approvalPolicy=never and workspace-write sandboxing.
                await send_message({
                    "id": message["id"],
                    "error": {
                        "code": -32601,
                        "message": "NEXUS worker does not support server-initiated interactive requests",
                    },
                })
                continue
            if message.get("id") == request_id:
                if message.get("error"):
                    error = message["error"]
                    raise RuntimeError(
                        f"Codex App Server {request_id} error: "
                        f"{error.get('message') or json.dumps(error, ensure_ascii=False)}"
                    )
                return message.get("result") or {}
            if pending_events is not None and "method" in message:
                pending_events.append(message)

    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(root),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024,
        )
        stderr_task = asyncio.create_task(drain_stderr(process.stderr))

        await send_message({
            "method": "initialize",
            "id": 0,
            "params": {
                "clientInfo": {
                    "name": "nexus_codex",
                    "title": "NEXUS Codex",
                    "version": "1.0.0",
                }
            },
        })
        initialize_result = await wait_for_response(0)
        upstream_user_agent = str(initialize_result.get("userAgent") or "")
        if upstream_user_agent:
            log.info("Codex App Server initialized; upstream client identity: %s", upstream_user_agent)
        else:
            log.warning("Codex App Server initialize response did not include its upstream user agent")

        await send_message({"method": "initialized", "params": {}})
        await send_message({
            "method": "thread/start",
            "id": 1,
            "params": {
                "model": CODEX_MODEL,
                "cwd": str(root),
                "approvalPolicy": "never",
                "sandbox": "workspace-write",
            },
        })
        thread_result = await wait_for_response(1)
        thread_id = ((thread_result.get("thread") or {}).get("id"))
        if not thread_id:
            raise RuntimeError("Codex App Server did not return a thread ID")

        pending_events: list[dict] = []
        await send_message({
            "method": "turn/start",
            "id": 2,
            "params": {
                "threadId": thread_id,
                "input": [{"type": "text", "text": prompt}],
                "cwd": str(root),
                "model": CODEX_MODEL,
                "approvalPolicy": "never",
                "sandboxPolicy": {
                    "type": "workspaceWrite",
                    "writableRoots": [str(root)],
                    "networkAccess": True,
                },
            },
        })
        turn_result = await wait_for_response(2, pending_events)
        turn_id = ((turn_result.get("turn") or {}).get("id"))
        if not turn_id:
            raise RuntimeError("Codex App Server did not return a turn ID")

        answer = ""
        completed = False
        events = iter(pending_events)
        while not completed:
            try:
                message = next(events)
            except StopIteration:
                message = await read_message()

            if "id" in message and "method" in message:
                await send_message({
                    "id": message["id"],
                    "error": {
                        "code": -32601,
                        "message": "NEXUS worker does not support server-initiated interactive requests",
                    },
                })
                continue

            method = message.get("method")
            params = message.get("params") or {}
            if method == "item/completed":
                item = params.get("item") or {}
                if (
                    params.get("threadId") == thread_id
                    and params.get("turnId") == turn_id
                    and item.get("type") == "agentMessage"
                    and isinstance(item.get("text"), str)
                ):
                    answer = item["text"]
            elif method == "turn/completed":
                turn = params.get("turn") or {}
                if params.get("threadId") != thread_id or turn.get("id") != turn_id:
                    continue
                if turn.get("status") != "completed":
                    error = turn.get("error") or {}
                    raise RuntimeError(
                        error.get("message")
                        or f"Codex App Server turn ended with status {turn.get('status', 'unknown')}"
                    )
                completed = True

        if not answer.strip():
            raise RuntimeError("Codex App Server completed the turn without returning an agent message")

        process.stdin.close()
        await asyncio.wait_for(process.wait(), timeout=10)
        if process.returncode != 0:
            detail = stderr_tail.decode(errors="replace")[-3000:]
            raise RuntimeError(f"Codex App Server exited with status {process.returncode}: {detail}")
        return answer.strip()

    except asyncio.TimeoutError as exc:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        raise HTTPException(status_code=504, detail="Codex превысил лимит времени.") from exc
    except HTTPException:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        raise
    except OSError as exc:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        raise HTTPException(status_code=502, detail="Не удалось запустить Codex App Server.") from exc
    except Exception as exc:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        detail = str(exc)
        for secret in (XINGCHI_API_KEY, TOKEN, DATABASE_URL):
            if secret:
                detail = detail.replace(secret, "[REDACTED]")
        log.error("Codex App Server failed: %s", detail[-4000:])
        raise HTTPException(status_code=502, detail=detail[:1500] or "Codex App Server завершился с ошибкой.")
    finally:
        if stderr_task:
            stderr_task.cancel()
            try:
                await stderr_task
            except asyncio.CancelledError:
                pass

@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "NEXUS Xingchi Codex Worker",
        "codex_cli_installed": bool(shutil.which("codex")),
        "codex_cli_path": shutil.which("codex"),
        "xingchi_configured": bool(XINGCHI_API_KEY),
        "model": CODEX_MODEL,
        "database_configured": db_pool is not None,
        "repository_configured": bool(REPO_URL),
    }


@app.post("/run")
async def run_agent_endpoint(
    data: RunRequest,
    x_nexus_worker_token: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    if not XINGCHI_API_KEY:
        log.error("Codex preflight failed: Xingchi API key is missing")
        raise HTTPException(status_code=503, detail="Xingchi API key is not configured on the Codex worker")
    if not shutil.which("codex"):
        log.error("Codex preflight failed: Codex CLI executable is missing from PATH")
        raise HTTPException(status_code=503, detail="Codex CLI is not installed or is missing from PATH on the worker")
    if not db_pool:
        log.error("Codex preflight failed: workspace database pool is unavailable")
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")
    if not REPO_URL.startswith("https://github.com/"):
        raise HTTPException(status_code=500, detail="Only a configured GitHub HTTPS repository is supported")

    user_key = str(data.telegram_user_id)
    lock = locks.setdefault(user_key, asyncio.Lock())
    async with lock:
        async with global_slots:
            workspace = workspace_path(data.telegram_user_id)
            restore_conflicts = await ensure_workspace(data.telegram_user_id, workspace)
            prompt = data.prompt.strip()
            if restore_conflicts:
                conflict_list = "\n".join(f"- {name}" for name in restore_conflicts)
                prompt = (
                    "FIRST, safely reconcile the restored user's saved workspace changes with the newer "
                    "base-branch changes. Git left unresolved three-way merge conflicts in these files:\n"
                    f"{conflict_list}\n\n"
                    "Inspect each conflicted file and its conflict markers. Preserve the intended functionality "
                    "from BOTH the saved workspace and the newer base branch; do not simply choose ours or theirs. "
                    "Resolve every conflict marker, keep the resulting implementation coherent, and stage each "
                    "resolved file with git add so the index no longer contains unmerged entries. Do not commit. "
                    "After all conflicts are resolved, continue with the user's actual request below.\n\n"
                    f"USER REQUEST:\n{prompt}"
                )
            reply = await run_codex(workspace, prompt)

            await run_command(["git", "add", "-N", "--", "."], workspace, timeout=30)
            _, status, _ = await run_command(["git", "status", "--short"], workspace, timeout=30)
            _, diff_stat, _ = await run_command(["git", "diff", "HEAD", "--stat"], workspace, timeout=30)
            _, diff, _ = await run_command(["git", "diff", "--binary", "HEAD", "--"], workspace, timeout=30)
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
                data.telegram_user_id, patch_bytes,
            )
            return {
                "ok": True,
                "reply": reply,
                "changed_files": status.strip()[:12000],
                "diff_stat": diff_stat.strip()[:4000],
                "diff": diff[-30000:],
                "workspace": "isolated",
                "workspace_saved": True,
                "model": CODEX_MODEL,
            }
