# NEXUS Codex Worker

Separate service for running Codex CLI away from the small main NEXUS web instance.

## Render service

Create a separate **Web Service** from this repository and branch `codex-agent-integration`.

- Root directory: leave blank
- Dockerfile path: `codex_worker/Dockerfile`
- Health check path: `/health`
- Add a persistent disk mounted at `/data` (at least 1 GB)

Environment variables:

- `CODEX_API_KEY`: the OpenAI API key; never put it in chat or source control.
- `NEXUS_CODEX_WORKER_TOKEN`: a long random secret shared only with the main NEXUS service.
- `CODEX_REPO_URL`: optional; defaults to the public NEXUS GitHub repository.
- `CODEX_BASE_BRANCH`: optional; defaults to `codex-agent-integration`.
- `CODEX_TIMEOUT_SECONDS`: optional; defaults to 600.

The worker clones the configured branch into a per-Telegram-user workspace and runs
`codex exec --json --sandbox workspace-write`. It does not push commits or change
the deployed main branch. A single global execution slot prevents simultaneous Codex
processes on the small worker instance.

## Security notes

Keep this service private to the NEXUS integration. The internal token must be set
on both services and must never be sent to the Codex child process. The worker accepts
only numeric Telegram user IDs and prompts; it does not accept arbitrary filesystem
paths or repository URLs per request. Review generated diffs before merging or deploying.
