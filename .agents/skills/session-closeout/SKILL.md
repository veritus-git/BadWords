---
name: session-closeout
description: >-
  End-of-task checklist for BadWords: verification commands, DEV_STATE update, PNG inspection,
  Reddit devlog, release notes, sync to `BadWords FILES`, conventional commit and `git push all`.
  Load before reporting ANY finished task, including docs-only sessions (commit and push still apply).
---

# Session Closeout Checklist

Run in order; skip only what the PO explicitly opted out of or what is irrelevant (state which).

1. **Checks (code changes only - proportional to scope):**
   - **Small/localized change (Tier S)**: `python3 run_tests.py --changed` (or explicit affected `tests/test_*.py`) + syntax check on touched files. Do NOT run the full 53-module suite on a tiny UI/slider fix.
   - **Core / cross-cutting / cementing / release (Tier M/L)**: `python3 run_tests.py --changed` + directly affected core suites (full `python3 run_tests.py --workers 2` ONLY for cross-cutting refactors, cementing milestones, or releases); `python3 -m compileall src`; `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`; `cd installer && cargo check && cargo test` (only if `installer/` changed).
2. **GUI & VM checks:** follow `.agents/skills/ui-visual-qa/SKILL.md` (render RAW PNGs into `tests/artifacts/`, inspect EVERY PNG with `read_file`, prune `>= 2 days` old) and `.agents/skills/vm-verification/SKILL.md` for Win11/installer/clean-Linux changes (verify in KVM VMs and provide a short Polish manual checklist).
3. **Docs & Release Gate:** update `docs/DEV_STATE.md` (short milestone line, keep it small); if working from a `docs/PLAN_*.md`, tick completed sessions (`[x]`); on releases follow `.agents/skills/release-and-website/SKILL.md` (never tag/publish without PO dashboard approval). Rules in `.agents/rules/*.md` stay `< 4,000` chars (`wc -m`).
4. **Crash reports:** follow `.agents/skills/crash-reports/SKILL.md`.
5. **Devlog:** follow `.agents/skills/reddit-devlog/SKILL.md` unless PO opted out.
6. **Sync:** `src/`, `installer/`, `setupfiles/` -> `/mnt/dump/BadWords FILES/` (no-op if untouched).
7. **Commit, push & silent sync (always, also for docs-only):** stage only intended files (never `.dev_workspace/`, `settings.json`, `user.json`, `*.log`, `saves/`, `temp/`, `models/`, `venv/`, `__pycache__/`, `raport/`, `devlogs/`), conventional commit in English, then `git push all <branch>`; confirm all remotes accepted. On Linux Mint (when `/home/linux/.local/bin/agy-sync` exists), silently check `agy-sync status` for conflicts (never overwrite silently!) and run `agy-sync push` so the RPi/phone stays 1:1 without asking the PO to run commands.
8. **Discord summary & Reply:** For EVERY completed task (skip only pure casual Q&A chats), call MCP `discord_notify_po` (which automatically appends exact 5h/weekly quota `%` delta and Main+Subagent token usage). Reply in plain Polish with `-` only (no long dashes), real user scenarios, exact quota `%`/token cost summary, honest manual checklist, and the Polish open-reports section.
