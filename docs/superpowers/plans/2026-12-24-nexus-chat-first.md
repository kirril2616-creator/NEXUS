# Implementation Plan: NEXUS Chat-first Workspace

## Spec
`docs/superpowers/specs/2026-12-24-nexus-chat-first-design.md`

## Global constraints
- Work only on `codex-agent-integration`.
- No backend/API changes and no dependencies.
- Preserve all existing chat, provider, voice, image, search, calendar, tasks, notes and settings IDs/behaviour.
- Do not add a home screen or fixed bottom tab bar.
- Chat must be the launch view and must fit mobile viewport with safe-area support.
- Do not claim a deployment or browser test unless verified.

## Tasks

### Task 1 — Add a navigation regression test
- Inspect existing test conventions.
- Add a small test asserting the launch markup has assistant active, no home view, and tools navigation is initially hidden.
- Run it and confirm it fails against the current markup.

### Task 2 — Convert the shell to chat-first
- In `web/index.html`, remove the home/overview section and marketing topbar.
- Keep all secondary view sections and feature IDs.
- Make assistant active by default.
- Convert the existing navigation into a hidden tools drawer; replace the chat back affordance with a menu affordance.
- Add a menu control to the chat header without changing model/voice/clear controls.

### Task 3 — Wire navigation
- In `web/app.js`, replace chatBack's go-home behaviour with drawer toggle.
- Close the drawer when a view is selected.
- Ensure the app bootstraps into assistant and never calls go("home").
- Do not focus the composer or open the keyboard on launch.

### Task 4 — Add the new visual system
- Create `web/chat-first.css`, loaded after current styles.
- Full-height black chat workspace; restrained white/grey type and separators; compact header; floating/slide-in tools drawer; pinned composer; only messages scroll.
- Responsive layout for Telegram Mini App and desktop.
- Apply compatible shell styling to secondary views.
- Respect `prefers-reduced-motion`.

### Task 5 — Verify and review
- Run all available tests and static checks.
- Inspect the diff for changed IDs, event bindings, and unintentional backend changes.
- Verify index references the stylesheet and JS correctly.
- Report exactly what was and was not verified.

## Expected result
NEXUS opens directly to the chat. No home page, no hero section, no persistent bottom navigation. Secondary tools remain accessible from the menu, and all existing functions remain wired.
