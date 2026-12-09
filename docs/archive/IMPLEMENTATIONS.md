<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# BadWords Completed Implementations Archive

Structured, AI-readable archive of completed multi-session implementation plans whose temporary Polish working files (`docs/PLAN_*.md` / historical `docs/*_PLAN.md`) were retired from `docs/` after verification.

---

## Archive Index

| Date | Plan / Milestone | Release | Replaced Temporary File(s) |
| :--- | :--- | :--- | :--- |
| 2026-12-01..02 | ASR v2 & `4.2.0` Stabilization (`S0`-`S8`) | `4.2.0` | `docs/STABILIZATION_420_PLAN.md` |
| 2026-12-02 | Pre-`4.2.0` Critical Hotfixes (`H1`-`H3` + Critical Cut) | `4.2.0` | `docs/PRE_RELEASE_420_HOTFIX_INTAKE.md`, `docs/PRE_RELEASE_420_HOTFIX_PLAN.md` |
| 2026-12-06..07 | `4.2.1` Rollout (`E1`-`E5`), Backlog Closure & `4.2.2` Patch | `4.2.1`, `4.2.2` | `docs/BACKLOG_421.md`, `docs/RELEASE_421_PLAN.md` |
| 2026-12-08..09 | Workflow Skills, `4.2.3` UX/Proxy Fixes, UI Generator, Docs & Website Redesign (Sessions 1-8) | `4.2.3` (staged locally) | `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md` |

---

## 2026-12-01..02 - ASR v2 & `4.2.0` Stabilization (`S0`-`S8`)

- **Retired File:** `docs/STABILIZATION_420_PLAN.md`
- **Outcome:** Shipped in `4.2.0`; Section 12 in `docs/CEMENTED.md` promoted from `BETA` to `CEMENTED`; crash reports `#007`-`#016` closed in `raport/resolved/`.
- **Key PO Decisions Preserved:**
  - `1A`: `large-v3` default model across NVIDIA CUDA, Apple Silicon MLX, dedicated Vulkan GPU (`>= 6 GB` VRAM), and CPU (`faster-whisper` `int8`), protected by `LowMemoryError` pre-checks.
  - `2A`: Strict hardware-tier package cleanup (zero `nvidia-*`/PyTorch on non-NVIDIA; lightweight `faster-whisper` CPU kept on Vulkan as fallback, removed on MLX).
  - `3A`: Pre-download default `large-v3` + both ONNX aligners + Silero VAD during install/update with progress bar and "Skip (download later)".
  - `4A`: Strict discrete GPU (`>= 6 GB` VRAM) vs iGPU/legacy GPU classification across installer, updater, self-heal, and runtime (all iGPUs routed to `StandardCpu`).
  - `5A`: Opt-in Beta/Pre-release channel (OFF by default on stable; prereleases hard-blocked from syncing production website).
  - `6A`: Never call `DeleteAllRenderJobs()` in DaVinci Resolve; only delete BadWords' own job via `DeleteRenderJob(job_id)`.
  - `7A`: Intel Mac support preserved cleanly alongside Apple Silicon MLX.
- **Delivered Scope (`S0`-`S8`):**
  - `S0`: Context hygiene, rule deduplication, initial skills (`crash-reports`, `session-closeout`, `cementing`).
  - `S1A`/`S1B`/`S2B`: ASR v2 stability, UTF-8 pipes, Windows Job Object cancellation, physical-core thread detection, cross-platform quality parity (`cpu_fw` + Vulkan FP16/`q8_0` + `-nfa`/`-sow`).
  - `S2`: Fast startup, 60-144 FPS timeline/waveform rendering, cached SVGs, balanced bottom dock, soft transcript `Keep centered`.
  - `S3`/`S4`: Compare/Standalone repeat fixes, Undo isolation, `4.1.x` `.bws` compatibility, EOF silence tail & neighbor trimming, async `.ogg -> .wav` export, Stereo vs 2x Mono FCP7 XML.
  - `S5`/`S6A`/`S6B`/`S8`: Resolve 360p proxy preset lookup & Lua Bridge hardening, shared `setupfiles/asr_sync.py`, VC++ `>= 14.40`, macOS `< 14.4` `PySide6<6.10` pin, `QApplication` reuse (`#015`), 100% `utf-8` subprocess audit (`#016`), `QMediaPlayer`-anchored playback sync, Settings/Analyze freeze elimination.

---

## 2026-12-02 - Pre-`4.2.0` Critical Hotfixes (`H1`-`H3` + Critical Cut)

- **Retired Files:** `docs/PRE_RELEASE_420_HOTFIX_INTAKE.md`, `docs/PRE_RELEASE_420_HOTFIX_PLAN.md`
- **Outcome:** All critical items shipped in `4.2.0`; crash reports `#017`-`#020` closed; remaining non-blocking polish (`HF-12`, `HF-13` remainder, `HF-14`, `HF-16`, `HF-17`, `HF-19`..`HF-22`) deferred to `4.2.1` and subsequently completed in `E3`/`E5`.
- **Delivered Scope:**
  - `H1`: Resolve Lua Bridge `fu:SavePrefs()` nil handling, `QThread` close lifecycle (`#017`), `RenderAudio` split-channel FFmpeg merge, Mac App Store Resolve container support without TCC popups (`D1`).
  - `H2`: Schema-clean Mono 1ch vs Stereo 2ch FCP7 XML, Resolve per-clip Mono protection, `ffprobe` + `ffmpeg -i` fallback, legacy `.bws` duration healing, `ExportDialog` preference persistence (`D7`).
  - `H3`: 60-144 FPS adaptive PLL playhead, warm `Skip cuts`, hold-`C` playhead-to-cursor (`D4`), persistent `Keep centered`, 0-150% volume boost with WSOLA soft-limiter, merged `(...)` blocks.
  - Pre-4.2.0 Cut: Hybrid file-response Bridge channel (`#018`), opt-in Resolve proxy settings + `Assemble` lock (`2A`), multi-stream `.ogg` -> `.wav` preservation, 0-ms `model_cache_folder()`, `DL_PROGRESS:` across 4 AI downloaders, bundled `ffprobe`.

---

## 2026-12-06..07 - `4.2.1` Rollout (`E1`-`E5`), Backlog Closure & `4.2.2` Patch

- **Retired Files:** `docs/BACKLOG_421.md`, `docs/RELEASE_421_PLAN.md`
- **Outcome:** Shipped in `4.2.1` and `4.2.2` (`319/319` Python tests in `28.45s`, `41/41` Cargo tests, 11 locales at `735` keys); all open crash reports (`#022`-`#030`) and notes `#001`/`#002`/`#008`/`#009`/`#010`/`#012`/`#013`/`#015`/`#016`/`#017`/`#018`/`#019` closed.
- **Key PO Decisions Preserved:**
  - `1A`: File Mode proxy disabled by default; slim hint bar on `>1080p` videos with one-click enable & Hide; user-selectable threshold (`all` / `above_720p` / `above_1080p` / `above_1440p`).
  - `2A`: Cancelled/replaced proxy files deleted immediately; active session proxies deleted on close while protecting sibling live instances; MAS sandbox temp cleaned equally.
  - `3A`: Red (`Violet`) `Remove` auto-cut checkbox ON by default for new projects and persisted in `.bws`; legacy `< 4.2.1` `.bws` archives without `auto_cut_colors` stay unchecked.
- **Delivered Scope:**
  - `E1`: Resolve 21.1.2/21.2 sandboxed Lua Bridge (`fu:OpenFile`, chunked `<= 58 KB` reads, `SetData` flush, `Stop`/`Owner`/`Probe`), custom Windows Resolve drive discovery, `#029` probe fix, async `RenderAudio` polling.
  - `E2`: Inter-clip gap silence sync (`#012`), `shiboken6.isValid` guards (`#022`/`#024`), `PipelineUserError` filtering (`#023`/`#030`), ONNX aligner & MLX `%` progress + macOS audio hotplug (`#009`).
  - `E3`: Windows frameless resize flicker fix (`#001`/`HF-12`), smooth `CustomDropdown` opacity dimming (`#008`), default Red remove (`#015`/`3A`), instant Page-1 paint (`HF-13`), idle Settings preload (`HF-14`), macOS scale rebuild (`HF-16`), safe `.icns` runtime update (`HF-17`).
  - `E4`: Unified `0-100%` proxy progress card with Cancel/Retry (`#002`), split DaVinci vs Local Files proxy settings (`360p` default), full disk cleanup (`#013`/`2A`).
  - `E5` + Pre-4.2.1 Polish: Linux/macOS native fatal error dialogs (`HF-19`), 11th installer language `zh` + numbered launch cards (`HF-20`), Defender-resilient `pip` retry (`HF-21`), log hygiene (`HF-22`), gated pure-stdlib Python Resolve Bridge (`resolve_py_bridge.py`), `hf_progress.py` dual-bar Xet tracking, auto-closing `--terminal` child window.
  - `4.2.2` Patch: Relay migration to `frog02.frogvps.dev:41385` (`#018`), Python Bridge duplicate timeline import fix (`#017`), instant first video preview frame before Play (`#019`), smooth `_SmoothInfoIcon` opacity dimming, parallel isolated `run_tests.py` (`556s -> 28s`).
- **Carryover Long-Term Roadmap Pointers (from retired `BACKLOG_421.md` Sec. 3, tracked separately):**
  - `ROADMAP_CEMENTING.md` **Point 5**: FFmpeg discovery, audio extraction, loudness normalization, silence detection & speech islands.
  - `ROADMAP_CEMENTING.md` **Point 21**: Unified Rust updater replacing legacy `setupfiles/updater.py`.
  - **Architecture Modularization (`4.3+`)**: Gradual decomposition of large files (`main_window.py`, `settings_dialog.py`, `setup.py`, `resolve_handler.py`).

---

## 2026-12-08..09 - Workflow Skills, `4.2.3` UX/Proxy Fixes, UI Generator, Docs & Website Redesign (Sessions 1-8)

- **Retired File:** `docs/PLAN_WDROZENIA_423_UX_DOCS_WEB.md`
- **Outcome:** All 8 sessions (`#027`, `#023`, `#022`, `#021`, `#026`, `#024`) plus Windows Resolve crash `#031` implemented, visually verified, and passing (`343/343` Python tests, `41/41` Cargo tests, 11 locales at `735` keys, 12 `website/` pages audited, zero open crash reports in `raport/open/`, all 6 notes closed as `"done"`). Held locally on `main` awaiting PO green light to bump/push/tag/publish `4.2.3` (PO-approved copy staged in `.dev_workspace/release_review_decision.json` and `devlogs/2026-12-09_v4-2-3-release/`).
- **Key PO Decisions Preserved:**
  - **Two-tier planning & rules (`#027`)**: Keep always-on `.agents/rules/*.md` `< 4,000` chars; move operational procedures into skills (`implementation-planning`, `ui-visual-qa`, `vm-verification`, `release-and-website`); archive temporary Polish plans into this file upon verification.
  - **Release notes style (`#022`)**: Keep `4.2.0`-`4.2.2` notes intact in their git tags (rendered cleanly by the new dark Markdown renderer); use concise human-friendly English Markdown from `4.2.3` onward.
  - **Mockup assets (`#021`)**: Default to `.dev_workspace/mockup_assets/demo.bws` (real `.ogg` project with script, markers, and `.ogg -> .wav` export banner); keep `demo_frame.png.placeholder` untouched with a 16:9 dark-studio fallback frame; provide `raw` (clean) and `reddit` (alpha + rounded corners + soft outer shadow) output modes.
  - **Docs & installer options (`#026`)**: Keep terminal install commands in `README.md` (GitHub) and `/download` only; keep all 5 installer options (`[1]`-`[5]`) + hidden Developer `D` branch selector tip in the synced user guide (`docs/guide/` -> `website/docs/index.html`).
  - **Website hosting & release gate (`#024`)**: Frog VPS polls GitHub `main` `website/` every 15 minutes via `/usr/local/bin/badwords-website-sync.sh`; every release passes through the reusable `localhost` pre-release review dashboard before pushing/tagging; prereleases (`-beta`/`-rc`) are hard-blocked from syncing the production site.
- **Delivered Scope (Sessions 1-8 + Final Verification):**
  - **Session 1 (`#027`)**: Added 4 workflow skills, trimmed rules (`3748`/`3557` chars), retired 5 old `4.2.0`/`4.2.1` plans into this archive.
  - **Session 2 (`#023` + `#022`)**: Fixed File Mode single-video proxy auto-start (`main_window.py`, `audio_preview.py`), fixed `gui.i18n` -> `gui.utils` import bug in `video_preview.py` (`Cancel` -> `Anuluj`), built custom dark Markdown release-notes renderer, tag-fetched intermediate `release_notes.json` history, `< vX.Y.Z >` switcher, and `#2fd072` GitHub link (`update_dialog.py`, `utils.py`); added `stdin=subprocess.DEVNULL` to `run_tests.py`.
  - **Session 3 (`#021`)**: Built universal `scripts/capture_ui.py` (with `.agents/skills/reddit-devlog/scripts/capture_ui.py` wrapper) supporting `--list`, `--inspect`, real `.bws` loading, arbitrary resolutions/scales/views/elements/crops, and `raw`/`reddit` modes; added `stdin=DEVNULL` + `-nostdin` hardening in `src/engine/waveform.py`.
  - **Sessions 4-5 (`#026`)**: Refreshed `README.md`, authored 12-chapter English `docs/guide/` + `docs/technical/` + redirected `docs/USER_GUIDE.md`, built deterministic `scripts/build_website_docs.py` + `.github/workflows/sync-docs.yml` compiling `website/docs/index.html` + 21 WebP images with preserved dark theme, live search, and lightbox.
  - **Session 6 (`#024` Part 1)**: Built permanent pure-stdlib `localhost` pre-release dashboard (`scripts/release_dashboard.py`, `scripts/release_dashboard/`, `scripts/capture_website_sections.py`) with multi-channel inline editing, live formatted preview, `Before`/`After` slider + Side-by-Side view, embedded `/preview/` site server, and 3 explicit decision actions.
  - **Sessions 7-8 (`#024` Part 2 + `#031`)**: Audited & redesigned all 12 `website/` pages (added `#whats-new` with `data-bw-*` markers, fixed `privacy/index.html`, populated `site.webmanifest`, updated all 2K RAW -> lossless WebP graphics, built interactive HTML/CSS/JS `Core Modules` rough-cut simulator on `demo.bws` data, fixed `robots.txt` `/dl/`+`/raw/` SEO, upgraded `scripts/sync_website_release.py` + `.github/workflows/sync-website.yml`), fixed `#031` (`PreferencesMixin.txt()` optional `default` in `src/engine/preferences.py`), and completed two PO dashboard reviews for `4.2.3`.
  - **Final Verification Auto-Fixes**: Replaced stray em-dash on `CHANGELOG.md` line 98 with ASCII `-`, and made `scripts/build_website_docs.py --check` strictly read-only (`dry_run=True`, zero mutations to HTML/WebP/manifest on disk) with regression coverage in `tests/test_docs_sync_builder.py`.
