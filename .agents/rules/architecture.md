---
trigger: always_on
description: Architecture zones, environment isolation, cemented index, coding rules, context map and skill triggers.
---

# BadWords Architecture & Rules

## 0. Product Owner & Workflow
- **Language & Scenarios**: Reply in plain **Polish** (`-` only); code/docs/commits in **English** (`src/i18n/*.json` for UI). User is **Product Owner**, not a coder: explain via **real user scenarios** (clicks, screen symptoms), no raw code/tracebacks unless asked.
- **Default Autonomous Delivery**: Audit read-only first, then `autonomous-delivery` (Main -> Impl -> fresh Verifier, max 3 rounds, Discord + checklist) unless PO overrides. Never silently delete workarounds; ask numbered decisions ONLY at escalation gates. Plans: `implementation-planning` (`docs/PLAN_*.md` -> `docs/archive/IMPLEMENTATIONS.md`).
- **Self-Learning**: Log PO rules in `lessons_and_standards.md` + `docs/PO_STANDARDS.md`.
- **Context Map**: Read `docs/DEV_STATE.md` first; `docs/CEMENTED.md` for touched modules; `docs/PO_STANDARDS.md` & `docs/archive/` on demand.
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
20. Canvas, search & undo
21. Settings & UI widgets
22. Workers, status & shutdown
23. Multi-hour perf & #20
24. Bottom player & sync
25. NLE waveform, proxy & silence
26. Resolve connectivity & Bridge
27. Frame math & XML/DRT
28. Standalone export & FFmpeg cut
29. .bws saves, autosave & recovery
30. Rust installer, launchers & setup
31. Unified updater & staged swap
32. Telemetry, crash reports & CI

## 4. Coding & Verification Rules
1. **No Monoliths**: Keep subpackages focused; do not bloat `main_window.py`.
2. **License Header**: New `.py`, `.rs`, `.cpp`, `.sh` start with `#Copyright (c) 2026 Szymon Wolarz` + MIT license line.
3. **GitHub CLI**: `gh` is authenticated (issues, PRs, releases).
4. **UI & Animation**: QSS/themes; **ZERO system emojis** (SVG/Qt icons only); dim disabled controls (`200-250ms`, `1.0 <-> 0.35`, `WA_TransparentForMouseEvents`).
5. **Cementing**: `# INVARIANT:` guards, tests, docs: `cementing` skill.
6. **Empirical, Resolve & Git**: Test live. Check Resolve 21.1+ limits. Never commit `.dev_workspace/`, `settings.json`, `user.json`, `*.log`, `saves/`, `temp/`, `models/`, `venv/`, `__pycache__/`, `raport/`, `devlogs/`.
7. **Closeout**: checks, PNGs, VMs, DEV_STATE, sync `BadWords FILES/`, commit, `git push all`: `session-closeout`.
