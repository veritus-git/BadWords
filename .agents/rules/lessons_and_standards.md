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
3. **`raport/` (`open/` & `notes/`)**: On every code change (unless PO opts out) follow `crash-reports` skill (check both crash reports in `raport/open/` and open PO note threads in `raport/notes/*/triage.md`) and ALWAYS include the dedicated Polish error section (symptoms, cause, fix).
4. **Reddit Devlog & Public Voice**: After every change (unless PO opts out) follow `reddit-devlog` skill: short English non-technical post in `devlogs/YYYY-MM-DD_<slug>/post.md`; unreleased = "coming in the next update"; EN UI PNGs ONLY when visuals changed. **Solo-dev voice**: NEVER use "we"/"our"/"us" for the author in releases, issues, devlogs, or public text - always "I"/"my".
5. **Empirical Verification**: Real Qt widgets (`QT_QPA_PLATFORM=offscreen`), real file/subprocess roundtrips, Resolve 21.1+ limits (`davinci-resolve-current` skill).
6. **Visual PNG Inspection (`ui-visual-qa` skill)**: Render GUI changes RAW into `tests/artifacts/`, inspect **every PNG** with `read_file`, prune artifacts `>= 2 days` old.
7. **KVM VMs (`vm-verification` skill)**: Verify Win11/installer/clean-Linux changes on `badwords-win11` / `badwords-linux-kde` first, then give the PO a short Polish manual checklist.
8. **Planning, State & Release Discipline**: Follow `implementation-planning` (temp Polish `docs/PLAN_*.md` with GitHub ToC + Final Prompt -> delete + English `docs/archive/IMPLEMENTATIONS.md`) and `release-and-website` (localhost PO approval gate before tagging). Read/update `docs/DEV_STATE.md`.
9. **Commit & Push**: Every finished task ends with `session-closeout` (commit + `git push all <branch>`), docs-only included.

## 3. Active Core Engineering Rules
- **11-Lang i18n & Zero Emojis**: All 11 `src/i18n/*.json` key-identical, English fallback on missing/empty, vector SVG icons only.
- **OS Theme Immunity**: `Fusion` style + full dark `QPalette` globally so OS Light themes never paint black text on dark UI.
- **Windows / Clean-OS Safety**: Static CRT (`+crt-static`) on Rust/C launchers, BOM-free ASCII `setupfiles/*.ps1`, zero `QGraphicsOpacityEffect` inside frameless dialogs, `user.json` privacy keys isolated from `settings.json`, `Apply`-deferred scaling.
- **Tooltips & NLE Timeline UX**: Never native `QToolTip` (always `IDETooltip` / `shared_tooltip`); timeline drags/zooms vectorized & disk-free (60-144 FPS), padlocks above waveform, never hijack viewport when `Keep centered` is OFF; LMB = selection, RMB = context menu.
- **Language-Agnostic Detection**: Never hardcode language/phrase/slate/swear word lists into core detection engines; use corpus statistics (IDF), Unicode structure, and streaming acoustics.
