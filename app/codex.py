import json
import os
import shutil
import subprocess
from pathlib import Path

from .config import get_settings


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _prepare_codex_config() -> tuple[dict[str, str], str]:
    settings = get_settings()
    if not settings.xingchi_api_key:
        raise RuntimeError("Codex is not configured: XINGCHI_API_KEY is missing.")

    codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))).expanduser()
    codex_home.mkdir(parents=True, exist_ok=True)
    base_url = "https://api.xingchiapi.com/v1"
    model = settings.codex_model
    review_model = settings.codex_review_model or model

    lines = [
        'model_provider = "OpenAI"',
        f"model = {_toml_string(model)}",
        f"review_model = {_toml_string(review_model)}",
        'web_search = "live"',
        "",
        "[sandbox_workspace_write]",
        "network_access = true",
        "",
        "[model_providers.OpenAI]",
        'name = "OpenAI"',
        f"base_url = {_toml_string(base_url)}",
        f"model_catalog_url = {_toml_string(base_url + '/models')}",
        'wire_api = "responses"',
        "supports_websockets = true",
        "requires_openai_auth = false",
        f"experimental_bearer_token = {_toml_string(settings.xingchi_api_key)}",
        'http_headers = { "x-openai-actor-authorization" = "local-image-extension" }',
        "",
        "[features]",
        "api_key_model_discovery = true",
        "image_generation = true",
        "responses_websockets_v2 = true",
        "goals = true",
        "",
    ]
    config_path = codex_home / "config.toml"
    config_path.write_text("\n".join(lines), encoding="utf-8")
    config_path.chmod(0o600)
    env = os.environ.copy()
    env["CODEX_HOME"] = str(codex_home)
    return env, str(config_path)


def ask_codex(prompt: str) -> str:
    settings = get_settings()
    executable = settings.codex_cli_path or "codex"
    if not shutil.which(executable) and not Path(executable).is_file():
        raise RuntimeError("Codex CLI is not installed on the NEXUS server.")

    env, _ = _prepare_codex_config()
    command = [
        executable,
        "exec",
        "--json",
        "--ephemeral",
        "--sandbox", "read-only",
        "--skip-git-repo-check",
        "--model", settings.codex_model,
        "-",
    ]
    try:
        result = subprocess.run(
            command,
            input=prompt,
            text=True,
            capture_output=True,
            timeout=120,
            cwd=str(Path(__file__).resolve().parent.parent),
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Codex did not respond within 120 seconds.") from exc
    except OSError as exc:
        raise RuntimeError("Could not start Codex CLI.") from exc

    answer = ""
    failure = ""
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                answer = item["text"]
        elif event.get("type") == "turn.failed":
            failure = ((event.get("error") or {}).get("message") or "Codex turn failed.")

    if result.returncode != 0:
        # Do not echo stderr: it can contain provider diagnostics or sensitive request data.
        raise RuntimeError(failure or f"Codex CLI exited with status {result.returncode}.")
    if not answer.strip():
        raise RuntimeError(failure or "Codex completed without an assistant message.")
    return answer.strip()
