---
name: session-closeout
description: >-
  End-of-task checklist for BadWords: verification commands, DEV_STATE update, PNG inspection,
  Reddit devlog, release notes, sync to `BadWords FILES`, conventional commit and `git push all`.
  Load before reporting ANY finished task, including docs-only sessions (commit and push still apply).
---

# Session Closeout Checklist

Run in order; skip only what the PO explicitly opted out of or what is irrelevant (state which).

1. **Checks (code changes only):** `python3 run_tests.py`; `python3 -m compileall src`; `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`; `cd installer && cargo check && cargo test`.
2. **GUI changes:** render PNGs into `tests/artifacts/`, inspect EVERY PNG with `read_file`, prune artifacts `>= 2 days` old. Win11/installer/clean-Linux changes: verify in KVM VMs (`badwords-win11`, `badwords-linux-kde`) and give the PO a short Polish manual checklist.
3. **Docs:** update `docs/DEV_STATE.md` (short milestone line, keep it small); on releases also `src/config/release_notes.json`. Rules in `.agents/rules/*.md` stay `< 4,000` chars (`wc -m`).
4. **Crash reports:** follow `.agents/skills/crash-reports/SKILL.md`.
5. **Devlog:** follow `.agents/skills/reddit-devlog/SKILL.md` unless PO opted out.
6. **Sync:** `src/`, `installer/`, `setupfiles/` -> `/mnt/dump/BadWords FILES/` (no-op if untouched).
7. **Commit & push (always, also for docs-only):** stage only intended files (never `.dev_workspace/`, `settings.json`, `user.json`, `*.log`, `saves/`, `temp/`, `models/`, `venv/`, `__pycache__/`, `raport/`, `devlogs/`), conventional commit in English, then `git push all <branch>`; confirm all remotes accepted.
8. **Reply:** plain Polish with `-` only (no long dashes), real user scenarios, numbered decisions, the Polish open-reports section.
