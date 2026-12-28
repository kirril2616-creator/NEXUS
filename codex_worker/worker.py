import asyncio
import difflib
import errno
import grp
import hmac
import io
import json
import mimetypes
import logging
import os
import pwd
import re
import secrets
import shutil
import signal
import uuid
import zipfile
from urllib.parse import quote
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexus-codex-worker")

TOKEN = os.getenv("NEXUS_CODEX_WORKER_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
DATA_DIR = Path(os.getenv("CODEX_DATA_DIR", "/data/nexus-codex"))
WORKSPACES = DATA_DIR / "workspaces"
TENANT_HOME_ROOT = DATA_DIR / "tenants"
XINGCHI_API_KEY = os.getenv("XINGCHI_API_KEY", "").strip()
CODEX_MODEL = os.getenv("CODEX_MODEL", "gpt-6.3-astra")
CODEX_REVIEW_MODEL = os.getenv("CODEX_REVIEW_MODEL", CODEX_MODEL)
CODEX_TIMEOUT_SECONDS = int(os.getenv("CODEX_TIMEOUT_SECONDS", "600"))
MAX_PATCH_BYTES = 5_000_000

db_pool: asyncpg.Pool | None = None
locks: dict[str, asyncio.Lock] = {}
global_slots = asyncio.Semaphore(1)
proxy_tokens: dict[str, int] = {}
active_jobs: dict[str, asyncio.Task] = {}


class RunRequest(BaseModel):
    telegram_user_id: int = Field(gt=0)
    prompt: str = Field(min_length=1, max_length=10000)
    request_id: uuid.UUID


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
        await conn.execute("CREATE SEQUENCE IF NOT EXISTS nexus_codex_uid_seq START WITH 20000")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_codex_identities (
                telegram_user_id BIGINT PRIMARY KEY,
                unix_uid INTEGER NOT NULL UNIQUE
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_codex_jobs (
                id UUID PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed')),
                result JSONB,
                error TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            UPDATE nexus_codex_jobs
            SET status = 'failed',
                error = 'Codex Worker перезапустился до завершения задачи. Отправь запрос повторно.',
                updated_at = NOW()
            WHERE status IN ('queued', 'running')
        """)
    WORKSPACES.mkdir(parents=True, exist_ok=True)
    os.chmod(WORKSPACES, 0o711)
    TENANT_HOME_ROOT.mkdir(parents=True, exist_ok=True)
    os.chmod(TENANT_HOME_ROOT, 0o711)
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


def describe_xingchi_error(status: int, headers, body: bytes) -> str:
    """Return bounded, redacted diagnostics for an upstream error response."""
    useful_headers = {}
    for key, value in headers.items():
        lowered = key.lower()
        if lowered in {
            "request-id", "x-request-id", "retry-after", "cf-ray",
            "x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset",
        }:
            useful_headers[lowered] = str(value)[:200]

    try:
        payload = json.loads(body.decode("utf-8", errors="replace"))
    except (TypeError, ValueError):
        payload = None

    if isinstance(payload, dict):
        error = payload.get("error", payload)
        if isinstance(error, dict):
            fields = {
                key: error[key]
                for key in ("type", "code", "message")
                if isinstance(error.get(key), (str, int, float))
            }
            detail = json.dumps(fields or {"response": payload}, ensure_ascii=False)
        else:
            detail = json.dumps({"error": str(error)}, ensure_ascii=False)
    else:
        detail = body.decode("utf-8", errors="replace")

    for secret in (XINGCHI_API_KEY, TOKEN, DATABASE_URL):
        if secret:
            detail = detail.replace(secret, "[REDACTED]")
    detail = re.sub(r"(?i)bearer\s+\S+", "Bearer [REDACTED]", detail)
    detail = detail[:2000]
    return f"status={status} headers={json.dumps(useful_headers, ensure_ascii=False)} body={detail}"


async def ensure_codex_identity(user_id: int, root: Path):
    """Give each tenant a stable Unix UID and a private filesystem home."""
    if not db_pool:
        raise RuntimeError("Workspace database is unavailable")
    async with db_pool.acquire() as conn:
        async with conn.transaction():
            uid = await conn.fetchval(
                "SELECT unix_uid FROM nexus_codex_identities WHERE telegram_user_id = $1",
                user_id,
            )
            if uid is None:
                uid = await conn.fetchval("SELECT nextval('nexus_codex_uid_seq')")
                await conn.execute(
                    "INSERT INTO nexus_codex_identities (telegram_user_id, unix_uid) VALUES ($1, $2)",
                    user_id, uid,
                )

    uid = int(uid)
    username = f"nexus-codex-{user_id}"
    try:
        account = pwd.getpwnam(username)
        if account.pw_uid != uid or account.pw_gid != uid:
            raise RuntimeError("Existing Codex Unix account does not match its persistent tenant UID")
    except KeyError:
        try:
            existing_uid = pwd.getpwuid(uid)
        except KeyError:
            existing_uid = None
        if existing_uid is not None and existing_uid.pw_name != username:
            raise RuntimeError("Persistent Codex tenant UID is already assigned to another system account")

        try:
            existing_group = grp.getgrgid(uid)
        except KeyError:
            existing_group = None
        if existing_group is None:
            proc = await asyncio.create_subprocess_exec(
                "groupadd", "--gid", str(uid), username,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, error = await proc.communicate()
            if proc.returncode:
                try:
                    existing_group = grp.getgrgid(uid)
                except KeyError as exc:
                    raise RuntimeError(
                        "Could not create isolated Codex group: " + error.decode(errors="replace")[-1000:]
                    ) from exc
        elif existing_group.gr_name != username:
            raise RuntimeError("Persistent Codex tenant GID is already assigned to another system group")

        proc = await asyncio.create_subprocess_exec(
            "useradd", "--no-create-home", "--uid", str(uid), "--gid", str(uid),
            "--shell", "/usr/sbin/nologin", username,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, error = await proc.communicate()
        if proc.returncode:
            try:
                account = pwd.getpwnam(username)
            except KeyError as exc:
                raise RuntimeError(
                    "Could not create isolated Codex user: " + error.decode(errors="replace")[-1000:]
                ) from exc
        else:
            account = pwd.getpwnam(username)
        if account.pw_uid != uid or account.pw_gid != uid:
            raise RuntimeError("Created Codex Unix account does not match its persistent tenant UID")

    tenant_home = TENANT_HOME_ROOT / str(user_id)
    tenant_home.mkdir(parents=True, exist_ok=True)
    # The worker remains root for database and Git bookkeeping. Codex itself
    # runs under a stable tenant-only UID and cannot traverse another tenant's 0700 dir.
    for base, dirs, files in os.walk(root, followlinks=False):
        os.chown(base, account.pw_uid, account.pw_gid)
        for name in dirs:
            os.chown(os.path.join(base, name), account.pw_uid, account.pw_gid, follow_symlinks=False)
        for name in files:
            os.chown(os.path.join(base, name), account.pw_uid, account.pw_gid, follow_symlinks=False)
    os.chown(root, account.pw_uid, account.pw_gid)
    os.chmod(root, 0o700)
    os.chown(tenant_home, account.pw_uid, account.pw_gid)
    os.chmod(tenant_home, 0o700)
    return account, tenant_home


def ensure_private_directory(path: Path, uid: int, gid: int) -> Path:
    """Open or create a tenant directory without ever following a symlink."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    for _ in range(5):
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            try:
                os.mkdir(path, 0o700)
            except FileExistsError:
                continue
            continue
        except OSError as exc:
            if exc.errno not in {errno.ELOOP, errno.ENOTDIR}:
                raise
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            continue
        try:
            os.fchown(fd, uid, gid)
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
        return path
    raise RuntimeError(f"Could not safely prepare private directory: {path.name}")


def write_private_config(path: Path, content: str, uid: int, gid: int) -> None:
    """Atomically replace a tenant config without following a planted symlink."""
    temporary = path.parent / f".{path.name}.{secrets.token_hex(16)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temporary, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fchown(stream.fileno(), uid, gid)
            os.fchmod(stream.fileno(), 0o600)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def prepare_codex_config(tenant_home: Path, user_id: int, account) -> tuple[dict[str, str], str]:
    if not XINGCHI_API_KEY:
        raise HTTPException(status_code=503, detail="Xingchi API key is not configured on the Codex worker")
    tenant_home.mkdir(parents=True, exist_ok=True)
    proxy_token = secrets.token_urlsafe(32)
    proxy_tokens[proxy_token] = user_id
    proxy_base = f"http://127.0.0.1:{os.getenv('PORT', '10000')}/xingchi"
    config = [
        'model_provider = "OpenAI"',
        f"model = {toml_string(CODEX_MODEL)}",
        f"review_model = {toml_string(CODEX_REVIEW_MODEL)}",
        'web_search = "disabled"',
        'approval_policy = "never"',
        "",
        "[sandbox_workspace_write]",
        "network_access = false",
        "",
        "[model_providers.OpenAI]",
        'name = "OpenAI"',
        f"base_url = {toml_string(proxy_base)}",
        f"model_catalog_url = {toml_string(proxy_base + '/v1/models')}",
        'wire_api = "responses"',
        "supports_websockets = false",
        "requires_openai_auth = false",
        f"experimental_bearer_token = {toml_string(proxy_token)}",
        'http_headers = { "x-openai-actor-authorization" = "local-image-extension" }',
        "",
        "[features]",
        "api_key_model_discovery = true",
        "image_generation = true",
        "goals = true",
        "",
    ]
    config_path = tenant_home / "config.toml"
    write_private_config(config_path, "\n".join(config), account.pw_uid, account.pw_gid)
    private_tmp = ensure_private_directory(
        tenant_home / "tmp", account.pw_uid, account.pw_gid
    )
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(tenant_home),
        "CODEX_HOME": str(tenant_home),
        "CI": "1",
        "TMPDIR": str(private_tmp),
        "LANG": "C.UTF-8",
    }
    return env, proxy_token

async def run_command(
    args: list[str],
    cwd: Path,
    timeout: int = 120,
    *,
    input_data: bytes | None = None,
    max_output_chars: int = 12000,
) -> tuple[int, str, str]:
    # Git bookkeeping must never inherit Render secrets. A workspace is writable
    # by its tenant, so run Git as that tenant whenever the directory is tenant-owned.
    command = list(args)
    try:
        owner = cwd.stat()
    except OSError:
        owner = None
    if owner and os.geteuid() == 0 and owner.st_uid >= 20000:
        command = [
            "setpriv",
            f"--reuid={owner.st_uid}",
            f"--regid={owner.st_gid}",
            "--clear-groups",
            "--no-new-privs",
            "--",
            *command,
        ]

    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": "/tmp",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "CI": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_COUNT": "3",
        "GIT_CONFIG_KEY_0": "safe.directory",
        "GIT_CONFIG_VALUE_0": str(cwd),
        "GIT_CONFIG_KEY_1": "core.hooksPath",
        "GIT_CONFIG_VALUE_1": "/dev/null",
        "GIT_CONFIG_KEY_2": "core.fsmonitor",
        "GIT_CONFIG_VALUE_2": "false",
    }
    proc = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(cwd),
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
        return 124, "", "Command timed out."
    return (
        proc.returncode or 0,
        stdout.decode(errors="replace")[-max_output_chars:],
        stderr.decode(errors="replace")[-12000:],
    )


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
        code, _, error = await run_command(
            ["git", "apply", "--3way", "--binary", "--whitespace=nowarn", "-"],
            path,
            timeout=120,
            input_data=bytes(patch),
        )
        if code:
            detail = error[-1500:]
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


async def find_conflict_marker_files(path: Path) -> list[str]:
    """Find literal merge-conflict markers in the current working tree."""
    code, output, error = await run_command(
        ["git", "grep", "-l", "-I", "-E", "^(<<<<<<<|=======|>>>>>>>)", "--", "."],
        path,
        timeout=30,
    )
    if code == 1:
        return []
    if code != 0:
        log.error("git grep conflict-marker scan failed: %s", error[-500:])
        raise HTTPException(status_code=500, detail="Не удалось проверить файлы на маркеры конфликта Git.")
    return sorted({line.strip() for line in output.splitlines() if line.strip()})


async def resolve_workspace_conflicts(root: Path, conflict_paths: list[str], user_id: int) -> None:
    """Resolve conflicts in a dedicated turn and enforce postconditions before user work."""
    paths = sorted(set(conflict_paths))
    if not paths:
        return
    path_list = "\n".join(f"- {name}" for name in paths)
    resolution_prompt = (
        "This is a dedicated repository repair task. Do not answer the user or perform any unrelated task. "
        "Resolve all Git merge conflicts in the listed files. Read the complete current file and inspect the "
        "Git index/base versions when useful. Preserve valid behavior from both sides, then produce one coherent "
        "implementation. NEVER write conflict marker strings such as <<<<<<<, =======, or >>>>>>> into source files. "
        "Do not leave any conflict markers or unmerged index entries. Run relevant syntax checks if practical. "
        "Stage each resolved file with git add. Do not commit, push, or modify unrelated files.\n\n"
        "Files requiring repair:\n"
        f"{path_list}"
    )
    await run_codex(root, resolution_prompt, user_id)

    remaining_index = await run_command(
        ["git", "diff", "--name-only", "--diff-filter=U"], root, timeout=30
    )
    if remaining_index[0] != 0:
        raise HTTPException(status_code=500, detail="Не удалось проверить индекс Git после разрешения конфликтов.")
    unresolved = [line.strip() for line in remaining_index[1].splitlines() if line.strip()]
    remaining_markers = await find_conflict_marker_files(root)
    if unresolved or remaining_markers:
        details = sorted(set(unresolved + remaining_markers))
        log.error("Codex conflict repair failed validation for: %s", ", ".join(details))
        raise HTTPException(
            status_code=409,
            detail=(
                "Codex пока не смог безопасно разрешить конфликт. Сохранённые изменения не перезаписаны. "
                "Проблемные файлы: " + ", ".join(details[:20])
            ),
        )

    for name in paths:
        code, _, error = await run_command(["git", "add", "--", name], root, timeout=30)
        if code:
            raise HTTPException(
                status_code=409,
                detail=f"Не удалось зафиксировать разрешение конфликта для {name}: {error[-500:]}",
            )
    check = await run_command(["git", "diff", "--name-only", "--diff-filter=U"], root, timeout=30)
    if check[0] != 0 or check[1].strip():
        raise HTTPException(status_code=409, detail="В индексе Git всё ещё остались неразрешённые конфликты.")



async def workspace_snapshot(
    root: Path,
    extra_paths: set[str] | None = None,
) -> dict[str, tuple[int, bytes] | None]:
    """Capture changed paths plus prior paths that may have become clean."""
    code, output, error = await run_command(
        ["git", "status", "--porcelain=v1", "-z"], root, timeout=30
    )
    if code:
        raise HTTPException(status_code=500, detail="Не удалось сохранить исходное состояние рабочей копии: " + error[-500:])

    names: set[str] = set()
    entries = output.split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if not entry or len(entry) < 4:
            continue
        status = entry[:2]
        names.add(entry[3:])
        if "R" in status or "C" in status:
            if index < len(entries) and entries[index]:
                names.add(entries[index])
                index += 1

    names.update(extra_paths or set())
    snapshot: dict[str, tuple[int, bytes] | None] = {}
    for name in names:
        target = root / name
        try:
            stat = target.lstat()
            mode = stat.st_mode & 0o7777
            if target.is_symlink():
                content = b"\0SYMLINK\0" + os.readlink(target).encode("utf-8", "surrogateescape")
            elif target.is_file():
                content = target.read_bytes()
            else:
                content = b"\0NON_REGULAR_PATH\0"
            snapshot[name] = (mode, content)
        except FileNotFoundError:
            snapshot[name] = None
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Не удалось прочитать изменённый файл {name}: {exc}") from exc
    return snapshot


def build_request_diff(
    before: dict[str, tuple[int, bytes] | None],
    after: dict[str, tuple[int, bytes] | None],
) -> tuple[list[str], str, str]:
    """Build a per-request delta, not the cumulative diff against the base branch."""
    changed = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
    if not changed:
        return [], "", ""

    diff_lines: list[str] = []
    additions = 0
    deletions = 0
    for name in changed:
        old_entry = before.get(name)
        new_entry = after.get(name)
        old_bytes = old_entry[1] if old_entry else b""
        new_bytes = new_entry[1] if new_entry else b""
        old_mode = old_entry[0] if old_entry else None
        new_mode = new_entry[0] if new_entry else None

        if old_mode != new_mode and old_mode is not None and new_mode is not None:
            diff_lines.append(f"File mode changed: {name} ({oct(old_mode)} -> {oct(new_mode)})\n")

        if b"\0" in old_bytes or b"\0" in new_bytes:
            diff_lines.append(f"Binary or non-text file changed: {name}\n")
            continue

        try:
            old_text = old_bytes.decode("utf-8")
            new_text = new_bytes.decode("utf-8")
        except UnicodeDecodeError:
            diff_lines.append(f"Binary file changed: {name}\n")
            continue

        file_diff = list(difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{name}",
            tofile=f"b/{name}",
        ))
        diff_lines.extend(file_diff)
        additions += sum(1 for line in file_diff if line.startswith("+") and not line.startswith("+++"))
        deletions += sum(1 for line in file_diff if line.startswith("-") and not line.startswith("---"))

    count = len(changed)
    file_label = "file" if count == 1 else "files"
    stat = f"{count} {file_label} changed, {additions} insertions(+), {deletions} deletions(-)"
    return changed, "".join(diff_lines), stat

async def ensure_workspace(user_id: int, path: Path) -> list[str]:
    """Create a clean scratch Git repository; never clone or mount the NEXUS project."""
    marker = path / ".git" / "config"
    is_scratch = False
    if marker.is_file():
        mode_code, mode, _ = await run_command(
            ["git", "config", "--local", "--get", "nexus.workspace"], path, timeout=15
        )
        is_scratch = mode_code == 0 and mode.strip() == "scratch"

    if not is_scratch:
        if path.exists():
            archive_root = DATA_DIR / "retired-nexus-workspaces"
            archive_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(archive_root, 0o700)
            archived = archive_root / f"{user_id}-{uuid.uuid4().hex[:8]}"
            shutil.move(str(path), str(archived))
        path.mkdir(parents=True, exist_ok=True)
        code, out, err = await run_command(
            ["git", "init", "--initial-branch=main"], path, timeout=30
        )
        if code:
            log.error("scratch git init failed: %s %s", out[-500:], err[-500:])
            raise HTTPException(status_code=500, detail="Не удалось создать изолированное рабочее пространство Codex.")
        setup = [
            (["git", "config", "--local", "nexus.workspace", "scratch"], "workspace marker"),
            (["git", "config", "--local", "user.name", "Codex Scratch Workspace"], "git author"),
            (["git", "config", "--local", "user.email", "codex-scratch@localhost"], "git email"),
        ]
        for command, label in setup:
            code, out, err = await run_command(command, path, timeout=15)
            if code:
                raise HTTPException(status_code=500, detail=f"Не удалось настроить scratch workspace ({label}): " + err[-500:])
        (path / "README.md").write_text(
            "# Codex Scratch Workspace\n\n"
            "Пустая изолированная рабочая среда. Репозитории NEXUS, GitHub и Render сюда не подключены.\n",
            encoding="utf-8",
        )
        code, out, err = await run_command(["git", "add", "README.md"], path, timeout=20)
        if code:
            raise HTTPException(status_code=500, detail="Не удалось подготовить scratch workspace: " + err[-500:])
        code, out, err = await run_command(
            ["git", "commit", "-m", "Initialize isolated scratch workspace"], path, timeout=30
        )
        if code:
            raise HTTPException(status_code=500, detail="Не удалось инициализировать scratch workspace: " + err[-500:])
        if db_pool:
            await db_pool.execute(
                "DELETE FROM nexus_codex_workspaces WHERE telegram_user_id = $1", user_id
            )
    else:
        await restore_saved_patch(user_id, path)

    code, conflicts, err = await run_command(
        ["git", "diff", "--name-only", "--diff-filter=U"], path, timeout=30
    )
    if code:
        log.error("Could not inspect workspace merge state: %s", err[-500:])
        raise HTTPException(status_code=500, detail="Не удалось проверить состояние рабочей копии Codex.")
    return [line.strip() for line in conflicts.splitlines() if line.strip()]


async def run_codex(root: Path, prompt: str, user_id: int) -> str:
    """Run Codex through its official bidirectional App Server JSON-RPC protocol."""
    if not shutil.which("codex"):
        raise HTTPException(status_code=503, detail="Codex CLI is not installed on the worker")

    account, tenant_home = await ensure_codex_identity(user_id, root)

    # Verify the tenant can write to the workspace before starting Codex.
    # This separates ordinary Unix ownership errors from sandbox/App Server errors.
    probe_code, _, probe_error = await run_command(
        [
            "python3", "-c",
            "import tempfile; f=tempfile.NamedTemporaryFile(dir='.', delete=True); "
            "f.write(b'nexus-codex-write-probe'); f.flush(); f.close()",
        ],
        root,
        timeout=15,
    )
    if probe_code:
        detail = probe_error[-800:] or "write probe exited without stderr"
        log.error(
            "Codex workspace write preflight failed: uid=%s gid=%s workspace=%s error=%s",
            account.pw_uid, account.pw_gid, root, detail,
        )
        raise HTTPException(
            status_code=500,
            detail="Изолированный пользователь Codex не может записывать в рабочую папку. "
                   "Проверка прав доступа завершилась ошибкой: " + detail,
        )
    log.info(
        "Codex workspace write preflight passed: uid=%s gid=%s workspace=%s",
        account.pw_uid, account.pw_gid, root,
    )

    # Validate the actual Linux sandbox before asking the model to edit files.
    # A plain tempfile probe only tests Unix ownership; Codex file edits run
    # inside bubblewrap and can fail independently when namespaces are blocked.
    sandbox_probe = (
        "probe=.nexus-bwrap-preflight-" + secrets.token_hex(8) +
        "; printf nexus-codex-sandbox-probe > \"$probe\" && rm -f \"$probe\""
    )
    sandbox_code, sandbox_out, sandbox_error = await run_command(
        [
            "bwrap", "--unshare-net", "--ro-bind", "/", "/",
            "--bind", str(root), str(root),
            "--chdir", str(root),
            "--", "/bin/sh", "-c", sandbox_probe,
        ],
        root,
        timeout=20,
    )
    if sandbox_code:
        detail = (sandbox_error or sandbox_out or "bubblewrap exited without diagnostic output")[-1200:]
        log.error(
            "Codex bubblewrap preflight failed: uid=%s workspace=%s exit=%s error=%s",
            account.pw_uid, root, sandbox_code, detail,
        )
        raise HTTPException(
            status_code=503,
            detail="Песочница Codex недоступна в текущем контейнере Render. "
                   "Проверка Bubblewrap завершилась ошибкой: " + detail,
        )
    log.info("Codex bubblewrap workspace-write preflight passed: workspace=%s", root)

    env, proxy_token = prepare_codex_config(tenant_home, user_id, account)
    command = [
        "setpriv",
        f"--reuid={account.pw_uid}",
        f"--regid={account.pw_gid}",
        "--clear-groups",
        "--no-new-privs",
        "--",
        "codex", "app-server", "--listen", "stdio://",
    ]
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

    async def stop_process() -> None:
        """Terminate the complete Codex process group without hiding the original error."""
        if process is None:
            return
        try:
            if process.stdin and not process.stdin.is_closing():
                process.stdin.close()
        except Exception:
            pass
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError as exc:
            log.warning("Could not terminate Codex process group: %s", exc)
        try:
            if process.returncode is None:
                await asyncio.wait_for(process.wait(), timeout=3)
            else:
                await asyncio.sleep(0.2)
        except asyncio.TimeoutError:
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            log.warning("Could not force-stop Codex process group: %s", exc)
        if process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), timeout=3)
            except (asyncio.TimeoutError, PermissionError) as exc:
                log.warning("Codex App Server did not exit during cleanup: %s", exc)

    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=str(root),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024,
            start_new_session=True,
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
                    "networkAccess": False,
                    "excludeTmpdirEnvVar": False,
                    "excludeSlashTmp": False,
                },
                "effort": "low",
                "summary": "concise",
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
                elif params.get("threadId") == thread_id and params.get("turnId") == turn_id:
                    # Keep diagnostics useful without logging source code, prompts, or command output.
                    item_type = str(item.get("type") or "unknown")[:80]
                    exit_code = item.get("exitCode")
                    item_status = str(item.get("status") or "")[:80]
                    if exit_code not in (None, 0) or item_status.lower() in {"failed", "error"}:
                        log.warning(
                            "Codex tool item failed: type=%s exit_code=%s status=%s",
                            item_type, exit_code, item_status,
                        )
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
        await stop_process()
        raise HTTPException(status_code=504, detail="Codex превысил лимит времени.") from exc
    except HTTPException:
        await stop_process()
        raise
    except OSError as exc:
        await stop_process()
        raise HTTPException(status_code=502, detail="Не удалось запустить Codex App Server.") from exc
    except Exception as exc:
        await stop_process()
        detail = str(exc)
        for secret in (XINGCHI_API_KEY, TOKEN, DATABASE_URL):
            if secret:
                detail = detail.replace(secret, "[REDACTED]")
        log.error("Codex App Server failed: %s", detail[-4000:])
        raise HTTPException(status_code=502, detail=detail[:1500] or "Codex App Server завершился с ошибкой.")
    finally:
        proxy_tokens.pop(proxy_token, None) if "proxy_token" in locals() else None
        if stderr_task:
            stderr_task.cancel()
            try:
                await stderr_task
            except asyncio.CancelledError:
                pass


@app.api_route(
    "/xingchi/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
async def xingchi_proxy(path: str, request: Request):
    """Local credential-injecting proxy; the Codex process never receives Xingchi's real key."""
    auth = request.headers.get("authorization", "")
    supplied = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not supplied or supplied not in proxy_tokens:
        raise HTTPException(status_code=401, detail="Unauthorized")
    if not XINGCHI_API_KEY:
        raise HTTPException(status_code=503, detail="Xingchi is not configured")

    upstream_url = f"https://api.xingchiapi.com/{path}"
    if request.url.query:
        upstream_url += "?" + request.url.query
    excluded = {
        "host", "authorization", "content-length", "connection",
        "transfer-encoding", "accept-encoding",
    }
    headers = {
        key: value for key, value in request.headers.items()
        if key.lower() not in excluded
    }
    headers["authorization"] = f"Bearer {XINGCHI_API_KEY}"
    headers["x-openai-actor-authorization"] = "local-image-extension"

    client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=20.0, read=None, write=60.0, pool=20.0),
        follow_redirects=False,
    )
    try:
        upstream_request = client.build_request(
            request.method,
            upstream_url,
            headers=headers,
            content=await request.body(),
        )
        upstream = await client.send(upstream_request, stream=True)
    except Exception:
        await client.aclose()
        log.exception("Xingchi proxy request failed")
        raise HTTPException(status_code=502, detail="Could not reach Xingchi")

    response_headers = {
        key: value for key, value in upstream.headers.items()
        if key.lower() not in {"connection", "transfer-encoding", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "upgrade"}
    }

    async def close_upstream():
        await upstream.aclose()
        await client.aclose()

    if upstream.status_code >= 400:
        # Preserve the raw error body for Codex while recording only bounded,
        # allowlisted, secret-redacted diagnostics. Never log request payloads.
        error_body = b"".join([chunk async for chunk in upstream.aiter_raw()])
        log.error(
            "Xingchi upstream returned an error: %s",
            describe_xingchi_error(upstream.status_code, upstream.headers, error_body),
        )
        await close_upstream()
        error_headers = {
            key: value for key, value in response_headers.items()
            if key.lower() not in {"content-length", "content-encoding"}
        }
        return Response(
            content=error_body,
            status_code=upstream.status_code,
            headers=error_headers,
        )

    return StreamingResponse(
        upstream.aiter_raw(),
        status_code=upstream.status_code,
        headers=response_headers,
        background=BackgroundTask(close_upstream),
    )

@app.api_route("/", methods=["GET", "HEAD"])
async def root():
    return {"status": "online", "service": "NEXUS Xingchi Codex Worker"}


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
        "repository_configured": True,
        "workspace_mode": "isolated-empty-scratch",
    }


async def execute_codex_request(data: RunRequest):
    if not XINGCHI_API_KEY:
        log.error("Codex preflight failed: Xingchi API key is missing")
        raise HTTPException(status_code=503, detail="Xingchi API key is not configured on the Codex worker")
    if not shutil.which("codex"):
        log.error("Codex preflight failed: Codex CLI executable is missing from PATH")
        raise HTTPException(status_code=503, detail="Codex CLI is not installed or is missing from PATH on the worker")
    if not db_pool:
        log.error("Codex preflight failed: workspace database pool is unavailable")
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")

    user_key = str(data.telegram_user_id)
    lock = locks.setdefault(user_key, asyncio.Lock())
    async with lock:
        async with global_slots:
            workspace = workspace_path(data.telegram_user_id)
            restore_conflicts = await ensure_workspace(data.telegram_user_id, workspace)
            # Detect both genuine unmerged Git index entries and literal conflict
            # markers accidentally written into a file by an earlier agent turn.
            marker_conflicts = await find_conflict_marker_files(workspace)
            conflicts_to_resolve = sorted(set(restore_conflicts + marker_conflicts))
            if conflicts_to_resolve:
                log.warning(
                    "Running dedicated conflict repair before user task: %s",
                    ", ".join(conflicts_to_resolve),
                )
                await resolve_workspace_conflicts(workspace, conflicts_to_resolve, data.telegram_user_id)

            # The conflict-repair turn is deliberately excluded from this snapshot:
            # users should see only edits caused by their current request.
            head_code, base_head, head_error = await run_command(
                ["git", "rev-parse", "HEAD"], workspace, timeout=30
            )
            if head_code:
                raise HTTPException(status_code=500, detail="Не удалось определить базовый коммит рабочей копии: " + head_error[-500:])
            base_head = base_head.strip()
            before_request = await workspace_snapshot(workspace)
            prompt = data.prompt.strip()
            reply = await run_codex(
                workspace,
                (
                    "You are an isolated coding agent in a blank scratch workspace with no connected project repository. Never access or attempt to retrieve NEXUS source code, GitHub repositories, Render services, deployment data, environment variables, or credentials. Only modify workspace files when the user's "
                    "request actually requires code or file changes. For greetings, explanations, questions, "
                    "and other conversational requests, answer normally without changing any files. "
                    "Never create or leave Git conflict markers in files. "
                    "Do not commit, push, reset, clean, switch branches, add Git remotes, or rewrite Git history. "
                    "Keep all changes as uncommitted workspace edits and never discard pre-existing user changes. "
                    "When presenting code in your final answer, always use fenced Markdown code blocks with the correct language. "
                    "When the user asks for a working project or file, create the actual files in the workspace instead of only printing code. "
                    "Briefly list every created or modified file in your final answer.\n\n"
                    f"USER REQUEST:\n{prompt}"
                ),
                data.telegram_user_id,
            )
            current_head_code, current_head, current_head_error = await run_command(
                ["git", "rev-parse", "HEAD"], workspace, timeout=30
            )
            if current_head_code:
                raise HTTPException(status_code=500, detail="Не удалось проверить HEAD после запроса Codex: " + current_head_error[-500:])
            if current_head.strip() != base_head:
                reset_code, _, reset_error = await run_command(
                    ["git", "reset", "--mixed", base_head], workspace, timeout=30
                )
                if reset_code:
                    raise HTTPException(
                        status_code=409,
                        detail="Codex изменил историю Git, и NEXUS не смог безопасно вернуть изменения в рабочую копию: " + reset_error[-700:],
                    )
                reply += "\n\nЛокальный коммит преобразован в обычные изменения рабочей копии. NEXUS не создаёт коммиты и не отправляет их в GitHub автоматически."

            after_request = await workspace_snapshot(workspace, set(before_request))
            request_files, request_diff, request_diff_stat = build_request_diff(before_request, after_request)

            # Stage untracked paths for the cumulative persistence patch. This patch
            # is separate from the per-request diff shown in the chat.
            stage_code, _, stage_error = await run_command(
                ["git", "add", "-N", "--", "."], workspace, timeout=60
            )
            if stage_code:
                raise HTTPException(status_code=500, detail="Не удалось подготовить новые файлы к сохранению: " + stage_error[-700:])

            status_code, status, status_error = await run_command(
                ["git", "status", "--short"], workspace, timeout=30
            )
            stat_code, cumulative_stat, stat_error = await run_command(
                ["git", "diff", "HEAD", "--stat"], workspace, timeout=30
            )
            diff_code, cumulative_diff, diff_error = await run_command(
                ["git", "diff", "--binary", "HEAD", "--"],
                workspace,
                timeout=60,
                max_output_chars=MAX_PATCH_BYTES * 2,
            )
            if status_code or stat_code or diff_code:
                detail = "; ".join(x for x in (status_error, stat_error, diff_error) if x)
                raise HTTPException(status_code=500, detail="Не удалось сформировать полный патч рабочей копии: " + detail[-1000:])

            patch_bytes = cumulative_diff.encode("utf-8")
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
                "changed_files": "\n".join(request_files),
                "files": [
                    {"path": name, "size": len(after_request[name][1]), "content_type": mimetypes.guess_type(name)[0] or "application/octet-stream"}
                    for name in request_files
                    if after_request.get(name) is not None
                    and after_request[name][1] is not None
                    and bytes([0]) not in after_request[name][1]
                ],
                "diff_stat": request_diff_stat,
                "diff": request_diff[:30000],
                "workspace_status": status.strip()[:12000],
                "workspace_diff_stat": cumulative_stat.strip()[:4000],
                "workspace": "isolated",
                "workspace_saved": True,
                "model": CODEX_MODEL,
            }

async def run_agent_job(job_id: uuid.UUID, data: RunRequest) -> None:
    try:
        await db_pool.execute(
            "UPDATE nexus_codex_jobs SET status = 'running', updated_at = NOW() WHERE id = $1",
            job_id,
        )
        result = await execute_codex_request(data)
        await db_pool.execute(
            """
            UPDATE nexus_codex_jobs
            SET status = 'completed', result = $2::jsonb, error = NULL, updated_at = NOW()
            WHERE id = $1
            """,
            job_id,
            json.dumps(result, ensure_ascii=False),
        )
        log.info("Codex job completed: %s", job_id)
    except HTTPException as exc:
        await db_pool.execute(
            "UPDATE nexus_codex_jobs SET status = 'failed', error = $2, updated_at = NOW() WHERE id = $1",
            job_id,
            str(exc.detail)[:2000],
        )
        log.error("Codex job failed (%s): HTTP %s: %s", job_id, exc.status_code, str(exc.detail)[:1000])
    except Exception as exc:
        log.exception("Unexpected Codex job failure: %s", job_id)
        await db_pool.execute(
            "UPDATE nexus_codex_jobs SET status = 'failed', error = $2, updated_at = NOW() WHERE id = $1",
            job_id,
            f"Внутренняя ошибка Codex Worker: {type(exc).__name__}"[:500],
        )
    finally:
        active_jobs.pop(str(job_id), None)


@app.post("/run", status_code=202)
async def run_agent_endpoint(
    data: RunRequest,
    x_nexus_worker_token: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    if not XINGCHI_API_KEY:
        raise HTTPException(status_code=503, detail="Xingchi API key is not configured on the Codex worker")
    if not shutil.which("codex"):
        raise HTTPException(status_code=503, detail="Codex CLI is not installed or is missing from PATH on the worker")
    if not db_pool:
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")

    job_id = data.request_id
    existing = await db_pool.fetchrow(
        "SELECT telegram_user_id, status FROM nexus_codex_jobs WHERE id = $1",
        job_id,
    )
    if existing:
        if int(existing["telegram_user_id"]) != data.telegram_user_id:
            raise HTTPException(status_code=404, detail="Codex job not found")
        return {"job_id": str(job_id), "status": existing["status"]}

    inserted = await db_pool.fetchval(
        """
        INSERT INTO nexus_codex_jobs (id, telegram_user_id, status)
        VALUES ($1, $2, 'queued')
        ON CONFLICT (id) DO NOTHING
        RETURNING id
        """,
        job_id,
        data.telegram_user_id,
    )
    if inserted is None:
        existing = await db_pool.fetchrow(
            "SELECT telegram_user_id, status FROM nexus_codex_jobs WHERE id = $1",
            job_id,
        )
        if not existing or int(existing["telegram_user_id"]) != data.telegram_user_id:
            raise HTTPException(status_code=404, detail="Codex job not found")
        return {"job_id": str(job_id), "status": existing["status"]}

    active_jobs[str(job_id)] = asyncio.create_task(run_agent_job(job_id, data))
    log.info("Codex job queued: %s", job_id)
    return {"job_id": str(job_id), "status": "queued"}


@app.get("/jobs/{job_id}")
async def get_agent_job(
    job_id: uuid.UUID,
    telegram_user_id: int,
    x_nexus_worker_token: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    if not db_pool:
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")
    row = await db_pool.fetchrow(
        "SELECT telegram_user_id, status, result, error FROM nexus_codex_jobs WHERE id = $1",
        job_id,
    )
    if not row or int(row["telegram_user_id"]) != telegram_user_id:
        raise HTTPException(status_code=404, detail="Codex job not found")
    result = row["result"]
    if isinstance(result, str):
        result = json.loads(result)
    return {
        "job_id": str(job_id),
        "status": row["status"],
        "result": result,
        "error": row["error"],
    }

EXPORT_MAX_FILES = 100
EXPORT_MAX_FILE_BYTES = 10 * 1024 * 1024
EXPORT_MAX_TOTAL_BYTES = 25 * 1024 * 1024
EXPORT_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache"}
EXPORT_SKIP_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}


def exportable_name(name: str) -> bool:
    lowered = name.lower()
    if lowered == ".env" or (lowered.startswith(".env.") and lowered != ".env.example"):
        return False
    if lowered in {"credentials.json", "secrets.json", "id_rsa", "id_ed25519"}:
        return False
    if lowered.endswith(tuple(EXPORT_SKIP_SUFFIXES)):
        return False
    if "secret" in lowered or "credential" in lowered:
        return False
    return True


def list_workspace_export_files(root: Path) -> list[dict]:
    files = []
    total = 0
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [
            name for name in dirs
            if name not in EXPORT_SKIP_DIRS
            and not (Path(current) / name).is_symlink()
        ]
        for name in sorted(names):
            if name == ".git" or not exportable_name(name):
                continue
            target = Path(current) / name
            try:
                if target.is_symlink() or not target.is_file():
                    continue
                size = target.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            if size > EXPORT_MAX_FILE_BYTES or total + size > EXPORT_MAX_TOTAL_BYTES:
                continue
            relative = target.relative_to(root).as_posix()
            files.append({
                "path": relative,
                "size": size,
                "content_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
            })
            total += size
            if len(files) >= EXPORT_MAX_FILES:
                return files
    return files


async def restore_workspace_for_export(user_id: int, root: Path) -> None:
    marker = root / ".git" / "config"
    is_scratch = False
    if marker.is_file():
        mode_code, mode, _ = await run_command(
            ["git", "config", "--local", "--get", "nexus.workspace"], root, timeout=15
        )
        is_scratch = mode_code == 0 and mode.strip() == "scratch"

    if is_scratch:
        code, output, error = await run_command(
            ["git", "diff", "--name-only", "--diff-filter=U"], root, timeout=30
        )
        if code:
            raise HTTPException(status_code=500, detail="Не удалось проверить рабочую область Codex: " + error[-500:])
        conflicts = [line.strip() for line in output.splitlines() if line.strip()]
    else:
        conflicts = await ensure_workspace(user_id, root)

    markers = await find_conflict_marker_files(root)
    unresolved = sorted(set(conflicts + markers))
    if unresolved:
        async with global_slots:
            await resolve_workspace_conflicts(root, unresolved, user_id)


def resolve_export_file(root: Path, relative_path: str) -> Path:
    if not relative_path or len(relative_path) > 500:
        raise HTTPException(status_code=400, detail="Некорректный путь к файлу.")
    candidate = Path(relative_path)
    if candidate.is_absolute() or any(part in {"", ".", ".."} for part in candidate.parts):
        raise HTTPException(status_code=400, detail="Некорректный путь к файлу.")
    current = root
    for part in candidate.parts:
        current = current / part
        if current.is_symlink():
            raise HTTPException(status_code=404, detail="Файл не найден.")
    try:
        resolved = current.resolve(strict=True)
        resolved.relative_to(root.resolve(strict=True))
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="Файл не найден.")
    if not resolved.is_file() or not exportable_name(resolved.name):
        raise HTTPException(status_code=404, detail="Файл не найден.")
    if resolved.stat().st_size > EXPORT_MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Файл превышает лимит скачивания 10 МБ.")
    return resolved


@app.get("/workspace/files")
async def list_agent_workspace_files(
    telegram_user_id: int,
    x_nexus_worker_token: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    root = workspace_path(telegram_user_id)
    lock = locks.setdefault(str(telegram_user_id), asyncio.Lock())
    async with lock:
        await restore_workspace_for_export(telegram_user_id, root)
        return {"files": list_workspace_export_files(root)}


@app.get("/workspace/file")
async def download_agent_workspace_file(
    telegram_user_id: int,
    path: str,
    x_nexus_worker_token: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    root = workspace_path(telegram_user_id)
    lock = locks.setdefault(str(telegram_user_id), asyncio.Lock())
    async with lock:
        await restore_workspace_for_export(telegram_user_id, root)
        target = resolve_export_file(root, path)
        content = target.read_bytes()
    filename = quote(target.name)
    return Response(
        content=content,
        media_type=mimetypes.guess_type(target.name)[0] or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@app.get("/workspace/archive")
async def download_agent_workspace_archive(
    telegram_user_id: int,
    x_nexus_worker_token: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    root = workspace_path(telegram_user_id)
    lock = locks.setdefault(str(telegram_user_id), asyncio.Lock())
    async with lock:
        await restore_workspace_for_export(telegram_user_id, root)
        files = list_workspace_export_files(root)
        if not files:
            raise HTTPException(status_code=404, detail="В рабочем пространстве пока нет файлов для архива.")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for item in files:
                target = resolve_export_file(root, item["path"])
                archive.write(target, arcname=item["path"])
        archive_bytes = buffer.getvalue()
    if len(archive_bytes) > EXPORT_MAX_TOTAL_BYTES:
        raise HTTPException(status_code=413, detail="ZIP-архив превышает лимит 25 МБ.")
    return Response(
        content=archive_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="codex-project.zip"'},
    )




