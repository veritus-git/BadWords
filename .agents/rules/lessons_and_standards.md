---
trigger: always_on
description: Continuous PO learning protocol, mandatory quality gates before reporting, and core engineering rules.
---

# BadWords Continuous Learning & Verification Standards

Always-active PO expectations. Detail and history: `docs/PO_STANDARDS.md`. Procedures live in skills (`.agents/skills/`).

## 1. Continuous Self-Learning Protocol (Mandatory)
When the Product Owner (PO) corrects output, requests missing proof, or states a preference:
1. Fix the issue immediately in the active task.
2. Distill a concise generalized rule into `docs/PO_STANDARDS.md` (plus a brief bullet here if always-active) without being asked.
3. Keep THIS file **under 4,000 chars** (`wc -m`); state briefly in plain Polish what was learned.

## 2. Mandatory Quality Gates Before Reporting
1. **No Long Dashes**: Never use `\u2014` or `\u2013` anywhere (replies, UI strings, translations, code, comments, docs); ASCII `-` only.
2. **Real User-Side Polish**: Explain findings, bugs, workarounds, test reports, and numbered decisions in natural, human Polish via real user scenarios and concrete `%` metrics, never dry jargon or raw code unless asked.
3. **`raport/` (`open/` & `notes/`)**: On every code change (unless PO opts out) follow `crash-reports` (check `raport/open/` and `raport/notes/*/triage.md`) and include the Polish error section.
4. **Reddit Devlog & Solo-Dev Voice**: Follow `reddit-devlog` (`devlogs/YYYY-MM-DD_<slug>/post.md`; unreleased = "coming in the next update"; EN PNGs ONLY for visual changes). NEVER use "we"/"our"/"us" in public text - always "I"/"my".
5. **Proportional Cold QA & Fast Tests (`autonomous-delivery`)**: Match effort to scope: **Tier S** (small UI/1-2 file fix) runs targeted `run_tests.py --changed` + `Helium Med` Verifier (never full 53-module suite); **Tier M/L** (core/Red-Yellow/cementing) runs `Helium High`/`Neon High` Verifier + BEFORE/AFTER across diverse inputs & `.dev_workspace/golden_corpus/`. Prefer `nova_run_subagent` on `agy-nova` (Helium) to save Atlas/Neon quota. Every new test file MUST stay fast (`< 3s` target, `< 8s` cap on RPi 5; no full `BadWordsGUI()` per test or repeated `demo.bws`/2K renders). ALWAYS send `discord_notify_po` + exact 5h/weekly quota `%` & token cost summary + honest gaps + Polish manual checklist. Never degrade quality on low quota.
6. **Visual PNGs & VMs**: `ui-visual-qa` (RAW PNGs in `tests/artifacts/`, inspect every PNG with `read_file`, prune `>= 2d`); `vm-verification` on `badwords-win11`/`badwords-linux-kde` + Polish manual checklist.
7. **Planning, State, Release & Git**: `implementation-planning` (temp Polish `docs/PLAN_*.md` -> delete + English `docs/archive/IMPLEMENTATIONS.md`), `release-and-website` (localhost PO gate), `docs/DEV_STATE.md`, and `session-closeout` (commit + `git push all <branch>`, docs-only included).

## 3. Active Core Engineering Rules
- **11-Lang i18n & Zero Emojis**: All 11 `src/i18n/*.json` key-identical, English fallback on missing/empty, vector SVG icons only.
- **OS Theme Immunity**: `Fusion` style + full dark `QPalette` globally so OS Light themes never paint black text on dark UI.
- **Windows / Clean-OS Safety**: Static CRT (`+crt-static`) on Rust/C launchers, BOM-free ASCII `setupfiles/*.ps1`, zero `QGraphicsOpacityEffect` inside frameless dialogs, `user.json` privacy keys isolated from `settings.json`, `Apply`-deferred scaling.
- **Tooltips & NLE Timeline UX**: Never native `QToolTip` (always `IDETooltip` / `shared_tooltip`); timeline drags/zooms vectorized & disk-free (60-144 FPS), padlocks above waveform, never hijack viewport when `Keep centered` is OFF; LMB = selection, RMB = context menu.
- **Language-Agnostic Detection**: Never hardcode language/phrase/slate/swear word lists into core detection engines; use corpus statistics (IDF), Unicode structure, and streaming acoustics.
