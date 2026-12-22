# NEXUS Codex Worker

Separate service for running Codex CLI away from the small main NEXUS web instance.

## Render service

Create a separate **Web Service** from this repository and branch `codex-agent-integration`.

- Runtime: Docker
- Root directory: leave blank
- Dockerfile path: `codex_worker/Dockerfile`
- Health check path: `/health`
- No persistent disk is required. Workspace patches are saved in the existing PostgreSQL database.

Environment variables:

- `CODEX_API_KEY`: OpenAI API key; never put it in chat or source control.
- `NEXUS_CODEX_WORKER_TOKEN`: long random secret shared only with the main NEXUS service.
- `DATABASE_URL`: same PostgreSQL connection string used by the main NEXUS service. The worker creates a separate `nexus_codex_workspaces` table automatically.
- `CODEX_REPO_URL`: optional; defaults to the public NEXUS GitHub repository.
- `CODEX_BASE_BRANCH`: optional; defaults to `codex-agent-integration`.
- `CODEX_TIMEOUT_SECONDS`: optional; defaults to 600.

The worker clones the configured branch into a per-Telegram-user workspace and runs
`codex exec --json --sandbox workspace-write`. It stores a cumulative Git patch in PostgreSQL
after each run, so work survives free Render instances spinning down or restarting. It does
not push commits or change the deployed main branch. One global execution slot prevents
simultaneous Codex processes on the small worker instance.

## Main NEXUS service

Add these environment variables to the existing NEXUS web service:

- `CODEX_WORKER_URL`: the public HTTPS URL of the Codex Worker, without a trailing slash.
- `NEXUS_CODEX_WORKER_TOKEN`: exactly the same secret as on the worker.

Keep `CODEX_API_KEY` only on the worker. The main NEXUS service does not need the Codex API key.

## Security notes

Keep this service dedicated to NEXUS. The internal token is never passed to the Codex child
process. The worker accepts only numeric Telegram user IDs and prompts; it does not accept
arbitrary filesystem paths or repository URLs per request. Codex is restricted to the cloned
workspace. Review returned diffs before merging or deploying.
