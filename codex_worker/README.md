# NEXUS Xingchi Codex Worker

Internal coding-agent service used by the standalone **Codex** section inside the NEXUS Mini App. It embeds the official Codex App Server through its JSON-RPC-over-stdio protocol and connects upstream to Xingchi's OpenAI Responses API. The user-facing chat, navigation and history remain inside the main NEXUS app.

## Existing Render worker

Use the existing Docker Web Service for this repository:
- Branch: `codex-agent-integration`
- Runtime: Docker
- Dockerfile path: `codex_worker/Dockerfile`
- Health check path: `/health`
- No persistent disk is required. Per-user workspace patches are stored in the shared PostgreSQL database.

The Docker image installs Node.js 22 and Codex CLI `0.180.0`. The worker drives it with `codex app-server --listen stdio://`, using the official JSON-RPC app-server protocol rather than `codex exec`.

## Worker environment variables

Required:
- `XINGCHI_API_KEY`: Xingchi UseKey token. Keep it only on this worker service. Never add it to GitHub or the main NEXUS service.
- `NEXUS_CODEX_WORKER_TOKEN`: long random internal secret shared with the main NEXUS service.
- `DATABASE_URL`: same PostgreSQL connection string used by the main NEXUS service.

Optional:
- `CODEX_MODEL`: defaults to `gpt-6.3-astra`.
- `CODEX_REVIEW_MODEL`: defaults to `gpt-6.3-astra`.
- `CODEX_REPO_URL`: defaults to the NEXUS GitHub repository.
- `CODEX_BASE_BRANCH`: defaults to `codex-agent-integration`.
- `CODEX_TIMEOUT_SECONDS`: defaults to 600.

The worker creates a private `CODEX_HOME/config.toml` for each tenant with file permissions `0600`. Codex talks to a local streaming proxy; only the worker process holds the real Xingchi API key. The proxy forwards requests to Xingchi and injects the required authentication and actor headers. Upstream provider settings:
- Base URL: `https://api.xingchiapi.com/v1`
- Wire API: `responses`
- Streaming: HTTPS/SSE
- Responses WebSockets: disabled, matching Xingchi-compatible Codex provider configurations
- Model: `gpt-6.3-astra`

Each Telegram user receives an isolated clone of the configured repository branch and a stable, database-mapped Unix UID. The worker launches Codex through `setpriv` as that unprivileged tenant user, with a private home and temporary directory. App Server uses `approvalPolicy=never` and the `externalSandbox` policy because Render does not permit the Linux `bwrap` namespace sandbox. The OS user boundary prevents one tenant's Codex process from traversing another tenant's private workspace or home. The worker itself retains database access and the Xingchi API key; those secrets are not passed into the Codex process. A cumulative Git patch is saved to PostgreSQL after each task. It does not push commits or modify the deployed branch automatically. One global execution slot prevents overlapping Codex runs on the free worker instance.

## Main NEXUS service

Set these variables on the main NEXUS Web Service:
- `CODEX_WORKER_URL`: public HTTPS URL of the worker, without a trailing slash.
- `NEXUS_CODEX_WORKER_TOKEN`: exactly the same internal token as on the worker.

The main NEXUS service does not need the Xingchi API key. It sends authenticated prompts to the worker; the key never reaches the browser or the main service.

## Security

The worker accepts requests only from the main NEXUS service using the internal token. It accepts a numeric Telegram user ID and a prompt, not arbitrary repository URLs or filesystem paths. Each user's changes remain in their isolated workspace until reviewed and deliberately merged.
