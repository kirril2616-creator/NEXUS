# NEXUS Chat-first Workspace Design

Date: 2026-12-24
Branch: `codex-agent-integration`

## Intent
Replace the rejected Flow landing/dashboard-first layout with a direct-to-chat workspace. On launch, the user lands in the conversation immediately. The interface should feel like a focused AI tool, not a marketing site or generic SaaS dashboard.

## Goals
- Open directly into the assistant chat; remove the home/overview screen entirely.
- Keep the existing monochrome black/white palette.
- Make the conversation the dominant, full-height surface.
- Keep model switching, voice mode, image attachments, web search, history and send actions available.
- Put secondary workspaces (Image Studio, Calendar, Tasks, Notes, Settings) behind a compact tools drawer/menu.
- Preserve all existing backend APIs, provider logic, local persistence and feature behaviour.
- Make mobile/Telegram Mini App the primary layout, with desktop using the same focused composition and a narrow tool rail/drawer.

## Non-goals
- No backend/API/provider changes.
- No new authentication, storage, analytics, or dependencies.
- No home screen, welcome dashboard, tile grid, marketing hero, or permanently visible bottom navigation.
- No decorative gradients, colorful accents, or large rounded card stacks.

## Anti-goals / quality bar
- No square, oversized controls or cramped mobile header.
- No page-level scrolling while the user is chatting; only the message list scrolls.
- No keyboard auto-open on app launch.
- Do not remove or silently disable any existing feature.

## Constraints
- Existing front-end is plain HTML/CSS/JS served by FastAPI.
- Existing chat markup and IDs are wired to `web/app.js`; preserve IDs and feature sections unless intentionally changing navigation.
- `web/flow.css` currently imports legacy CSS and overrides it; new visual rules should be isolated in a dedicated stylesheet to avoid rewriting unrelated legacy styles.
- Current app launches on `view-home`; navigation and chat-back behaviour must be changed together.
- Render deploys from `codex-agent-integration`; no deployment is considered complete until Render reports it live.

## Approaches considered
1. **Chat-first Workspace (selected):** chat is the only launch surface; a compact header exposes the model and core actions; a small tools drawer opens the secondary workspaces. Best match for the request and keeps the mobile chat uncluttered.
2. **Immersive Chat:** remove all persistent navigation and expose every tool only through a command palette. Cleaner, but harder to discover and less practical for the existing calendar/tasks/image sections.
3. **Split Workspace:** permanent navigation rail beside the conversation. Useful on wide screens but consumes too much space on phones and Telegram Mini App.

## Selected design
- Remove the home section and global marketing-style topbar.
- Make `view-assistant` active on first render.
- Use the existing chat header as the compact app header: NEXUS identity, model picker, voice, clear, and a menu trigger.
- Reuse the existing navigation buttons as a hidden tools drawer; opening a secondary view closes the drawer.
- Replace the old back-to-home action with a tools-drawer toggle.
- Chat occupies the viewport; message list remains the only scrolling chat region. Composer remains pinned to the bottom and respects safe-area insets.
- Secondary views retain their existing markup and logic, receiving the new monochrome shell styles.

## Implementation calls left to the builder
- Add a dedicated `web/chat-first.css` and load it after the current stylesheet.
- Update `web/index.html` and the small navigation/bootstrap section of `web/app.js`; preserve all existing feature IDs and event handlers.
- Add a small static regression test for launch/navigation markup and run available repository checks.
- Keep animations subtle and disable them under `prefers-reduced-motion`.
