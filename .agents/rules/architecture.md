---
trigger: always_on
description: Architecture zones, environment isolation, cemented index, coding rules, context map and skill triggers.
---

# BadWords Architecture & Rules

## 0. Product Owner & Workflow
- **Language & Scenarios**: Reply in plain **Polish** using `-` only; code/docs/commits in **English** (`src/i18n/*.json` for UI). User is **Product Owner**, not a coder: explain via **real user scenarios** (clicks, screen symptoms), no code or tracebacks unless asked.
- **Default Autonomous Delivery & Audit-First**: Audit **read-only** first. Run the 3-agent `autonomous-delivery` loop (Main Architect -> clean Implementer -> fresh skeptical Verifier, max 3 rounds, Discord report + manual checklist) unless PO overrides. Never silently delete workarounds; ask numbered decisions ONLY at escalation gates. Multi-session roadmaps use `implementation-planning` (`docs/PLAN_*.md` -> delete + `docs/archive/IMPLEMENTATIONS.md`).
- **Self-Learning**: Capture PO expectations in `lessons_and_standards.md` + `docs/PO_STANDARDS.md`.
- **Context Map**: Always read `docs/DEV_STATE.md` first. Read `docs/CEMENTED.md` only for the module you touch, `docs/PO_STANDARDS.md` for UI/verification detail, `docs/archive/` (`IMPLEMENTATIONS.md`, history) only on demand.
- **Skills**: `autonomous-delivery` (DEFAULT for all code/bug/UI tasks), `implementation-planning` (multi-session plans), `crash-reports` (every code change), `ui-visual-qa` (GUI/QSS), `vm-verification` (Win/installer/Linux VM), `release-and-website`, `session-closeout` (ALWAYS before finishing), `cementing`, `reddit-devlog`, `davinci-resolve-current`.

## 1. 3-Zone Architecture
- **Red (LOCKED)**: `src/osdoc.py`, `src/gui/components/mixins.py`, `src/api/resolve_bridge.py` - OS paths, stream buffering, hidden subprocesses, Resolve IPC.
- **Yellow (STRICT)**: `src/algorithms.py`, `src/engine/audio_engine.py`, `src/assembler.py` - `words_data[0]` metadata; `manual_status` > `algo_status`; exact frames (`24000/1001`, `30000/1001`).
- **Green (DECOUPLED)**: `src/gui/`, `src/handlers/` - Pure PySide6; never block GUI >15ms (`QThread`).

## 2. Environment Isolation
- **Dev (`.git` or `BADWORDS_DEV=1`)**: Route `settings.json`, `user.json`, `saves/`, `temp/`, `*.log` to `.dev_workspace/`.
- **Installed**: Runtime data stays in install dir.

## 3. Cemented Modules Index (Details: `docs/CEMENTED.md`)
1. Startup & runtime guard
2. Resolve stream proxy
3. CUDA/CPU isolation
4. Frameless windows & VSync
5. Global filter debounce
6. Auto crash reporting
7. Runtime data & isolation
8. Unified UI scaling
9. i18n, vector UI & theme
10. macOS UX, Bridge & search
11. ASR v2 & word edits
12. FFmpeg & silence P10/P85
13. AI hardware & CPU fallback
14. Model downloads & ASR runner
15. Repeats, fillers & manual locks
16. Script import, compare & SBS
17. Editor stats, legend & export
18. Sidebars, pages & shortcuts
19. Welcome, dropzone & drawer
20. Transcript canvas, search & undo
21. Settings & custom UI widgets
22. Workers, status & shutdown

## 4. Coding & Verification Rules
1. **No Monoliths**: Keep subpackages focused; do not bloat `main_window.py`.
2. **License Header**: New `.py`, `.rs`, `.cpp`, `.sh` start with `#Copyright (c) 2026 Szymon Wolarz` + MIT license line.
3. **GitHub CLI**: `gh` is authenticated (issues, PRs, releases).
4. **UI & Animation**: QSS/themes; **ZERO system emojis** (SVG/Qt icons only); dim disabled controls (`200-250ms`, `1.0 <-> 0.35`, `Qt.WA_TransparentForMouseEvents`).
5. **Cementing**: new `# INVARIANT:` guards, tests, docs: see `cementing` skill.
6. **Empirical, Resolve & Git**: Test live. Check Resolve 21.1+ limits. Never commit `.dev_workspace/`, `settings.json`, `user.json`, `*.log`, `saves/`, `temp/`, `models/`, `venv/`, `__pycache__/`, `raport/`, `devlogs/`.
7. **Closeout (always, also docs-only)**: checks, PNGs, VMs, DEV_STATE, sync to `/mnt/dump/BadWords FILES/`, conventional commit, `git push all <branch>`: see `session-closeout` skill.
