import asyncio
import base64
import binascii
import hmac
import json
import logging
import os
import shlex
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Header, HTTPException
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexus-agent-worker")

TOKEN = os.getenv("NEXUS_CODEX_WORKER_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
REPO_URL = os.getenv("CODEX_REPO_URL", "https://github.com/kirril2616-creator/NEXUS.git")
BASE_BRANCH = os.getenv("CODEX_BASE_BRANCH", "codex-agent-integration")
DATA_DIR = Path(os.getenv("CODEX_DATA_DIR", "/data/nexus-codex"))
WORKSPACES = DATA_DIR / "workspaces"
MAX_SECONDS = int(os.getenv("AGENT_TIMEOUT_SECONDS", "300"))
MAX_PATCH_BYTES = 5_000_000
MAX_TOOL_CALLS = 16
MAX_FILE_BYTES = 200_000

db_pool: asyncpg.Pool | None = None
locks: dict[str, asyncio.Lock] = {}
global_slots = asyncio.Semaphore(1)


class ImageAttachment(BaseModel):
    mime_type: str
    data: str = Field(min_length=1, max_length=7_000_000)

class RunRequest(BaseModel):
    telegram_user_id: int = Field(gt=0)
    prompt: str = Field(min_length=1, max_length=10000)
    model: str = Field(default="gemini-2.5-flash", max_length=100)
    images: list[ImageAttachment] = Field(default_factory=list, max_length=3)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db_pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is required to persist agent workspaces")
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


app = FastAPI(title="NEXUS Coding Agent Worker", version="1.0.0", lifespan=lifespan)


def require_internal_token(value: str | None) -> None:
    if not TOKEN or not value or not hmac.compare_digest(value, TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized")


async def run_command(args: list[str], cwd: Path, timeout: int = 120) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=str(cwd), env={**os.environ, "CI": "1"},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        return 124, "", "Проверка превысила лимит времени."
    return proc.returncode or 0, stdout.decode(errors="replace")[-12000:], stderr.decode(errors="replace")[-12000:]


def workspace_path(user_id: int) -> Path:
    return WORKSPACES / str(user_id)


def safe_file_path(root: Path, relative: str) -> Path:
    if not relative or len(relative) > 400 or "\x00" in relative:
        raise ValueError("Некорректный путь.")
    candidate = (root / relative).resolve()
    base = root.resolve()
    if candidate == base or base not in candidate.parents:
        raise ValueError("Путь должен находиться внутри репозитория.")
    blocked = {".git", ".env", ".venv", "venv", "__pycache__", "node_modules"}
    if any(part in blocked or part.startswith(".env.") for part in Path(relative).parts):
        raise ValueError("Доступ к этому пути запрещён.")
    return candidate


async def restore_saved_patch(user_id: int, path: Path) -> None:
    if not db_pool:
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")
    patch = await db_pool.fetchval(
        "SELECT patch FROM nexus_codex_workspaces WHERE telegram_user_id = $1", user_id
    )
    if patch:
        proc = await asyncio.create_subprocess_exec(
            "git", "apply", "--binary", "--whitespace=nowarn", "-",
            cwd=str(path), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, error = await proc.communicate(input=bytes(patch))
        if proc.returncode:
            log.error("Saved workspace patch could not be restored: %s", error.decode(errors="replace")[-2000:])
            raise HTTPException(status_code=409, detail="Saved agent workspace conflicts with the configured base branch")


async def ensure_workspace(user_id: int, path: Path) -> None:
    if not (path / ".git").is_dir():
        path.parent.mkdir(parents=True, exist_ok=True)
        code, out, err = await run_command(
            ["git", "clone", "--single-branch", "--branch", BASE_BRANCH, REPO_URL, str(path)],
            path.parent, timeout=180,
        )
        if code:
            log.error("git clone failed: %s %s", out[-1000:], err[-1000:])
            raise HTTPException(status_code=502, detail="Не удалось клонировать репозиторий.")
        await restore_saved_patch(user_id, path)


def list_files(root: Path, subdir: str = ".") -> dict:
    base = root if subdir == "." else safe_file_path(root, subdir)
    if not base.exists() or not base.is_dir():
        return {"error": "Папка не найдена."}
    items = []
    for item in sorted(base.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if item.name in {".git", ".venv", "venv", "__pycache__", "node_modules"} or item.name.startswith(".env"):
            continue
        items.append({"name": item.name, "type": "directory" if item.is_dir() else "file"})
        if len(items) >= 150:
            break
    return {"path": subdir, "items": items}


def read_file(root: Path, path: str) -> dict:
    target = safe_file_path(root, path)
    if not target.is_file():
        return {"error": "Файл не найден."}
    if target.stat().st_size > MAX_FILE_BYTES:
        return {"error": "Файл слишком большой для чтения через агента."}
    try:
        return {"path": path, "content": target.read_text(encoding="utf-8")}
    except UnicodeDecodeError:
        return {"error": "Файл не является UTF-8 текстом."}


def write_file(root: Path, path: str, content: str) -> dict:
    target = safe_file_path(root, path)
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        return {"error": "Файл превышает лимит 200 КБ."}
    if target.exists() and target.is_symlink():
        return {"error": "Запись через символические ссылки запрещена."}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": path, "bytes": len(content.encode("utf-8"))}


async def run_check(root: Path, check: str) -> dict:
    commands = {
        "python_compile": ["python", "-m", "compileall", "-q", "app", "codex_worker"],
        "pytest": ["python", "-m", "pytest", "-q"],
        "npm_test": ["npm", "test", "--", "--run"],
        "npm_build": ["npm", "run", "build"],
    }
    if check not in commands:
        return {"error": "Проверка не входит в разрешённый список."}
    code, out, err = await run_command(commands[check], root, timeout=120)
    return {"check": check, "exit_code": code, "stdout": out, "stderr": err}


FUNCTIONS = [
    {
        "name": "list_files",
        "description": "Показать файлы и папки репозитория. Не показывает секреты и служебные каталоги.",
        "parameters": {"type": "OBJECT", "properties": {"directory": {"type": "STRING", "description": "Относительная папка, например app или ."}}, "required": ["directory"]},
    },
    {
        "name": "read_file",
        "description": "Прочитать текстовый файл репозитория, кроме секретов и служебных файлов.",
        "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}}, "required": ["path"]},
    },
    {
        "name": "write_file",
        "description": "Создать или полностью перезаписать текстовый файл внутри репозитория. Перед изменением прочитай существующий файл.",
        "parameters": {"type": "OBJECT", "properties": {"path": {"type": "STRING"}, "content": {"type": "STRING"}}, "required": ["path", "content"]},
    },
    {
        "name": "run_check",
        "description": "Запустить одну безопасную проверку проекта из разрешённого списка.",
        "parameters": {"type": "OBJECT", "properties": {"check": {"type": "STRING", "enum": ["python_compile", "pytest", "npm_test", "npm_build"]}}, "required": ["check"]},
    },
]


async def execute_tool(root: Path, name: str, args: dict) -> dict:
    try:
        if name == "list_files":
            return list_files(root, str(args.get("directory", ".")))
        if name == "read_file":
            return read_file(root, str(args.get("path", "")))
        if name == "write_file":
            return write_file(root, str(args.get("path", "")), str(args.get("content", "")))
        if name == "run_check":
            return await run_check(root, str(args.get("check", "")))
        return {"error": "Неизвестный инструмент."}
    except (ValueError, OSError) as exc:
        return {"error": str(exc)[:500]}


async def run_agent(root: Path, prompt: str, api_key: str, model: str, images: list[tuple[str, bytes]] | None = None) -> str:
    client = genai.Client(api_key=api_key)
    tool = types.Tool(function_declarations=[
        types.FunctionDeclaration(
            name=item["name"], description=item["description"],
            parameters=item["parameters"],
        ) for item in FUNCTIONS
    ])
    config = types.GenerateContentConfig(
        system_instruction=(
            "Ты NEXUS Coding Agent. Ты работаешь только с файлами репозитория, "
            "используя инструменты list_files, read_file, write_file и run_check. "
            "Сначала изучи структуру и нужные файлы. Затем внеси минимальные изменения "
            "и запусти подходящие проверки. Не утверждай, что проверка прошла, если "
            "инструмент этого не подтвердил. Не пытайся читать секреты, .env, .git, "
            "файлы вне репозитория или выполнять команды вне разрешённого списка. "
            "Не делай commit или push. В конце кратко перечисли изменения и результаты."
        ),
        tools=[tool],
        temperature=0.2,
        max_output_tokens=6000,
    )
    user_parts = [types.Part(text=prompt)]
    for mime_type, image_bytes in (images or []):
        user_parts.append(types.Part.from_bytes(data=image_bytes, mime_type=mime_type))
    contents = [types.Content(role="user", parts=user_parts)]
    for _ in range(MAX_TOOL_CALLS):
        response = await asyncio.to_thread(
            client.models.generate_content, model=model, contents=contents, config=config
        )
        candidate = response.candidates[0].content if response.candidates else None
        if candidate is None:
            return response.text or "Gemini не вернул ответ."
        calls = [part.function_call for part in candidate.parts if part.function_call]
        if not calls:
            return response.text or "Задача обработана, но текстовый ответ не получен."
        contents.append(candidate)
        result_parts = []
        for call in calls:
            args = dict(call.args or {})
            result = await execute_tool(root, call.name, args)
            result_parts.append(types.Part.from_function_response(
                name=call.name, response=result
            ))
        contents.append(types.Content(role="user", parts=result_parts))
    return "Достигнут лимит шагов агента. Изменения сохранены; отправь следующую задачу для продолжения."


@app.get("/health")
async def health():
    return {
        "status": "online", "service": "NEXUS Coding Agent Worker",
        "gemini_configured_per_request": True,
        "database_configured": db_pool is not None,
        "repository_configured": bool(REPO_URL),
    }


@app.post("/run")
async def run_agent_endpoint(
    data: RunRequest,
    x_nexus_worker_token: str | None = Header(default=None),
    x_nexus_gemini_key: str | None = Header(default=None),
):
    require_internal_token(x_nexus_worker_token)
    if not x_nexus_gemini_key:
        raise HTTPException(status_code=503, detail="Gemini API key was not provided by NEXUS")
    if not db_pool:
        raise HTTPException(status_code=503, detail="Workspace database is unavailable")
    if not REPO_URL.startswith("https://github.com/"):
        raise HTTPException(status_code=500, detail="Only a configured GitHub HTTPS repository is supported")

    images = []
    for image in data.images:
        if image.mime_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise HTTPException(status_code=415, detail="Поддерживаются только JPG, PNG и WebP.")
        try:
            raw = base64.b64decode(image.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректные данные изображения.") from exc
        if not raw or len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Размер одного изображения не должен превышать 5 МБ.")
        images.append((image.mime_type, raw))

    user_key = str(data.telegram_user_id)
    lock = locks.setdefault(user_key, asyncio.Lock())
    async with lock:
        async with global_slots:
            workspace = workspace_path(data.telegram_user_id)
            await ensure_workspace(data.telegram_user_id, workspace)
            try:
                reply = await asyncio.wait_for(
                    run_agent(workspace, data.prompt.strip(), x_nexus_gemini_key, data.model, images=images),
                    timeout=MAX_SECONDS,
                )
            except asyncio.TimeoutError:
                raise HTTPException(status_code=504, detail="Coding Agent превысил лимит времени.")
            except HTTPException:
                raise
            except Exception as exc:
                log.exception("Gemini coding agent failed")
                raise HTTPException(status_code=502, detail=f"Gemini Agent error: {type(exc).__name__}") from exc

            await run_command(["git", "add", "-N", "--", "."], workspace, timeout=30)
            _, status, _ = await run_command(["git", "status", "--short"], workspace, timeout=30)
            _, diff_stat, _ = await run_command(["git", "diff", "HEAD", "--stat"], workspace, timeout=30)
            _, diff, _ = await run_command(["git", "diff", "--binary", "HEAD", "--"], workspace, timeout=30)
            patch_bytes = diff.encode()
            if len(patch_bytes) > MAX_PATCH_BYTES:
                raise HTTPException(status_code=413, detail="Agent workspace patch exceeds the 5 MB storage limit")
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
                "ok": True, "reply": reply,
                "changed_files": status.strip()[:12000],
                "diff_stat": diff_stat.strip()[:4000],
                "diff": diff[-30000:],
                "workspace": "isolated", "workspace_saved": True,
            }
