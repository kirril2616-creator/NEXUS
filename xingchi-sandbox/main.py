import json
import os
import secrets
import time
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

BASE_URL = os.getenv("XINGCHI_BASE_URL", "https://api.xingchiapi.com/v1").rstrip("/")
API_KEY = os.getenv("XINGCHI_API_KEY", "").strip()
SANDBOX_ACCESS_KEY = os.getenv("SANDBOX_ACCESS_KEY", "").strip()
DEFAULT_MODEL = os.getenv("XINGCHI_MODEL", "gpt-6.1-sol").strip()
CLIENT_UA = "NEXUS-Xingchi-Sandbox/0.1"

app = FastAPI(title="Xingchi Sandbox", docs_url=None, redoc_url=None)


class TestRequest(BaseModel):
    model: str = Field(min_length=1, max_length=160)
    prompt: str = Field(min_length=1, max_length=12000)


def check_access(access_key: str | None) -> None:
    if not SANDBOX_ACCESS_KEY:
        raise HTTPException(
            status_code=503,
            detail="Сначала задай SANDBOX_ACCESS_KEY в переменных окружения Render."
        )
    if not access_key or not secrets.compare_digest(access_key, SANDBOX_ACCESS_KEY):
        raise HTTPException(status_code=401, detail="Неверный ключ доступа к тестовой панели.")


def auth_headers() -> dict[str, str]:
    if not API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Не задан XINGCHI_API_KEY в переменных окружения Render."
        )
    return {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": CLIENT_UA,
    }


@app.get("/")
async def home():
    return FileResponse("index.html")


@app.get("/healthz")
async def health():
    return {"ok": True, "service": "xingchi-sandbox"}


@app.get("/api/config")
async def config():
    return {
        "configured": bool(API_KEY),
        "access_configured": bool(SANDBOX_ACCESS_KEY),
        "base_url": BASE_URL,
        "default_model": DEFAULT_MODEL,
        "client": CLIENT_UA,
    }


@app.get("/api/models")
async def models(x_sandbox_key: str | None = Header(default=None, alias="X-Sandbox-Key")):
    check_access(x_sandbox_key)
    headers = auth_headers()
    try:
        async with httpx.AsyncClient(timeout=35) as client:
            response = await client.get(f"{BASE_URL}/models", headers=headers)
        if response.status_code >= 400:
            return JSONResponse(
                status_code=200,
                content={
                    "ok": False,
                    "upstream_status": response.status_code,
                    "error": response.text[:4000],
                },
            )
        data = response.json()
        return {"ok": True, "models": data}
    except httpx.RequestError as exc:
        return {"ok": False, "error": f"Сетевая ошибка: {type(exc).__name__}: {exc}"}
    except ValueError:
        return {"ok": False, "error": "Xingchi вернул невалидный JSON."}


@app.post("/api/test")
async def test(
    request: TestRequest,
    x_sandbox_key: str | None = Header(default=None, alias="X-Sandbox-Key"),
):
    check_access(x_sandbox_key)
    headers = auth_headers()
    headers["Accept"] = "text/event-stream"
    payload = {
        "model": request.model,
        "input": request.prompt,
        "stream": True,
    }

    started = time.perf_counter()
    text_parts: list[str] = []
    event_types: list[str] = []
    response_id = None
    raw_error = None

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0)) as client:
            async with client.stream(
                "POST",
                f"{BASE_URL}/responses",
                headers=headers,
                json=payload,
            ) as response:
                upstream_status = response.status_code
                if upstream_status >= 400:
                    raw_error = (await response.aread()).decode("utf-8", errors="replace")
                    return {
                        "ok": False,
                        "upstream_status": upstream_status,
                        "error": raw_error[:6000],
                        "elapsed_seconds": round(time.perf_counter() - started, 2),
                        "client": CLIENT_UA,
                    }

                content_type = response.headers.get("content-type", "")
                if "text/event-stream" not in content_type:
                    raw = await response.aread()
                    try:
                        data = json.loads(raw.decode("utf-8", errors="replace"))
                    except ValueError:
                        data = {"raw": raw.decode("utf-8", errors="replace")[:6000]}
                    return {
                        "ok": True,
                        "upstream_status": upstream_status,
                        "content_type": content_type,
                        "result": data,
                        "text": extract_text(data),
                        "elapsed_seconds": round(time.perf_counter() - started, 2),
                        "client": CLIENT_UA,
                    }

                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw_data = line[5:].strip()
                    if not raw_data or raw_data == "[DONE]":
                        continue
                    try:
                        event = json.loads(raw_data)
                    except ValueError:
                        continue
                    event_type = event.get("type", "unknown")
                    if event_type not in event_types:
                        event_types.append(event_type)
                    if event_type == "response.output_text.delta":
                        delta = event.get("delta")
                        if isinstance(delta, str):
                            text_parts.append(delta)
                    elif event_type == "response.completed":
                        completed = event.get("response") or {}
                        response_id = completed.get("id") or response_id
                        if not text_parts:
                            final_text = extract_text(completed)
                            if final_text:
                                text_parts.append(final_text)
                    elif event_type in ("error", "response.failed"):
                        raw_error = json.dumps(event, ensure_ascii=False)

        result_text = "".join(text_parts)
        return {
            "ok": bool(result_text) and not raw_error,
            "upstream_status": 200,
            "response_id": response_id,
            "text": result_text,
            "error": raw_error,
            "event_types": event_types,
            "elapsed_seconds": round(time.perf_counter() - started, 2),
            "client": CLIENT_UA,
        }
    except httpx.TimeoutException:
        return {
            "ok": False,
            "error": "Тайм-аут ожидания ответа Xingchi.",
            "elapsed_seconds": round(time.perf_counter() - started, 2),
        }
    except httpx.RequestError as exc:
        return {
            "ok": False,
            "error": f"Сетевая ошибка: {type(exc).__name__}: {exc}",
            "elapsed_seconds": round(time.perf_counter() - started, 2),
        }


def extract_text(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    if isinstance(data.get("output_text"), str):
        return data["output_text"]
    parts: list[str] = []
    for item in data.get("output", []) if isinstance(data.get("output"), list) else []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []) if isinstance(item.get("content"), list) else []:
            if isinstance(content, dict) and content.get("type") in ("output_text", "text"):
                value = content.get("text")
                if isinstance(value, str):
                    parts.append(value)
    return "".join(parts)
