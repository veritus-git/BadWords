<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# BadWords `4.2.1` Backlog & Deferred Polish Plan (`BACKLOG_421.md`)

> **Purpose:** Complete, ready-to-execute record of every item intentionally deferred from `4.2.0` to `4.2.1` so work can resume cleanly with zero lost context once quota resets.
> **Origin:** Split from `docs/PRE_RELEASE_420_HOTFIX_PLAN.md` (`H4`, `H5`, `H6`) after `4.2.0` focused on critical stability (Resolve XML assembly, Bridge reliability across OS/editions/MAS, configurable 720p Resolve Proxy toggle + preview link + Assemble lock, multi-track OGG->WAV conversion, 0-150% volume boost fix, `HF-13`, `HF-15`, `ffprobe` bundling, and CLI menu/OS fallback fixes).

---

## 1. Completed in `4.2.0` (Already Shipped / Ready to Tag)

- `H1`: DaVinci Resolve Bridge (`#017`, `#018` + hybrid instant file-response channel + `Instance` pre-read check + safe `retry_grace`), `RenderAudio` split-channel FFmpeg merge, Mac App Store Resolve support (`D1-A` in app + installer + `setup.py` + `updater.py`), Resolve Proxy render fixes.
- `H2`: Clean File Mode & Resolve XML Mono 1ch vs Stereo 2ch separation, exploded-stereo guard + `<sequence><name>` patch + multi-option `ImportTimelineFromFile` fallback (`importSourceClips=True -> False -> name-only -> bare`), `email1` empty export fix + `.bws` healing, `ExportDialog` persistence (`D7-A`), multi-stream `.ogg`/`.opus`/`.wma` -> `.wav` track preservation.
- `H3`: 60-144 FPS adaptive PLL playhead, warm `Skip cuts`, hold-`C` cursor-following (`D4-A`), default `Keep centered`, 0-150% volume boost (fixed play-from-stopped silence on `>100%`), bottom dock layout, merged `(...)` blocks.
- **Resolve Proxy UX (`1B` + `2A`)**: Default OFF (`resolve_render_timeline_proxy = False`), default `720p` (`360p`/`480p`/`720p`/`1080p`), user-selectable codec (`Auto` default + H.264/H.265/DNxHR LB/ProRes Proxy/MJPEG/CineForm), Video Preview info banner with BadWords-green direct link to `Settings -> DaVinci Resolve`, and `Assemble` lock while Resolve renders proxy.
- **Cherry-picked criticals from `H4`/`H5`/`H6`**:
  - `HF-13` (partial): 0-ms static `model_cache_folder()` (eliminated GUI-thread `faster_whisper` import stall on `Analyze`).
  - `HF-15`: Accurate `%` AI model download progress (`DL_PROGRESS:`) across all 4 backends (`faster-whisper`, `mlx-whisper`, `whisper.cpp` GGML, ONNX aligners + Silero VAD).
  - `HF-05` (installer): Companion `ffprobe` / `ffprobe.exe` copied alongside `ffmpeg` in `installer/src/engine.rs`.
  - `HF-19` (minimum): OS-specific fallback terminal command in `installer/src/main.rs` + `setupfiles/setup.py` `--version` no longer skips interactive menu.
  - `HF-23`: Right-click (RMB) transcript & timeline actions documented in `release_notes.json`, `CHANGELOG.md`, and Reddit devlog.

---

## 2. Deferred to `4.2.1` (Grouped into 2 Clean Micro-Sessions)

### Session `421-A`: UI & macOS Polish (`HF-12`, `HF-13` remainder, `HF-14`, `HF-16`, `HF-17`)

1. **`HF-12` - Eliminate Windows resize flicker (Red Zone `src/gui/components/mixins.py`)**:
   - Remove full-client GDI `FillRect` in `WM_ERASEBKGND` (return `(True, 1)` while keeping dark `GCLP_HBRBACKGROUND`).
   - Mask `_WindowBorderOverlay` to a 1 px perimeter region (`QRegion(outer).subtracted(QRegion(inner))`) so resizing does not invalidate 100% of child widgets per pixel.
   - Ensure `WS_CLIPCHILDREN`, clear `CS_HREDRAW | CS_VREDRAW`, call `SetWindowRgn(hwnd, None, False)`, debounce `_record_normal_geometry()` to `WM_EXITSIZEMOVE`, and slim down per-pixel `resizeEvent` in `titlebar.py` / `settings_dialog.py` / `main_window.py`.
   - **Mandatory check:** Verify live in `badwords-win11` VM (zero flicker, zero white flash, zero micro-window on startup, 1 px `#101010` border preserved).
2. **`HF-13` (remainder) - Instant page-1 paint on `Analyze` & `Fast Silence`**:
   - In `main_window.py` (`_on_start_analysis` and `_on_fast_silence`), paint `go_to_page(1)` + `repaint()` before deferring `_reset_session_media_state()`, `save_preferences()`, and Resolve RPCs via `QTimer.singleShot(0, ...)`.
   - Replace blocking `self._worker.wait(250)` in `waveform_timeline.py` with non-blocking retirement.
3. **`HF-14` - Silent idle background pre-load of `SettingsDialog` (Decision `D3-A`)**:
   - Construct hidden `SettingsDialog` ~1 s after main window appears (never during `BootSplash`, zero `winId()`/`show()`, pause during active AI analysis, guard `UpdateCheckThread` until `showEvent`, stop tasks in `closeEvent`).
4. **`HF-16` - Immediate macOS UI scale rebuild outside Fullscreen Space**:
   - Defer `MainWindow` scale rebuild (`_pending_scale_rebuild`) ONLY when `isFullScreen()` is True; fix nested `setUpdatesEnabled(True)` in `SettingsDialog._build_ui()` and force `layout().activate()` + `repaint()` on inactive background `MainWindow` on macOS.
5. **`HF-17` - Live `BadWords.app` bundle icon update on macOS (Decision `D5-A`)**:
   - Call `set_macos_runtime_icon()` strictly on Qt main thread; copy `.icns` atomically in background (`<= 5 s` timeouts, silent `try/except`), re-sign ad-hoc ONLY if `Signature=adhoc` or unsigned (NEVER overwrite Apple Developer ID!), run `lsregister -f` + `noteFileSystemChanged` (never `killall Dock`). Keep Windows `RESTART_REQUIRED_KEYS` invariant untouched.

### Session `421-B`: Installer Polish, `pip` Hardening & Log Hygiene (`HF-19` remainder, `HF-20`, `HF-21`, `HF-22`)

1. **`HF-19` (remainder) - Native Linux/macOS GPU fatal error dialogs & CLI menu**:
   - Expand `installer/src/os/mod.rs::show_fatal_error_box()` for Linux (`kdialog` -> `zenity` -> `xmessage`) and macOS (`osascript`), plus `std::panic::set_hook` (suppressed when `BADWORDS_BOOTSTRAP=1`).
   - Export `BADWORDS_BOOTSTRAP=1` in `setupfiles/linux-setup.sh` and `setupfiles/mac-setup.sh`.
   - Make bare `--cli` (without action flags) open the interactive `[1-5, 0]` CLI menu in Rust while keeping `--cli --install/--repair/--uninstall` and `--headless` 100% non-interactive for CI.
2. **`HF-20` - Installer completion launch guide & 11th language `zh` (Decision `D6-A`)**:
   - Add a clean "How to launch BadWords" card (Desktop / DaVinci Resolve / BadWords Bridge) on `Screen::Complete` (fitting `392x415` px in DE/PL/RU/UK/ZH) and in `setup.py` summary.
   - Add `zh` to `installer/src/i18n.rs` with runtime system CJK font loading (`msyh.ttc` / `PingFang.ttc` / `NotoSansCJK`, fallback to EN if missing) + fix PT typo on `btn_skip_predownload`.
3. **`HF-21` - Harden Windows `pip` / `onnxruntime` against Defender lock**:
   - Deduplicate `onnxruntime` installs in `installer/src/engine.rs` (`skip_pip = true` in `asr_sync.py` after legacy cleanup), use an isolated short `TMP`/`TEMP` dir per `pip` call + 1 automatic retry (1.5 s backoff) on transient `FileNotFoundError`/`WinError 32`/`PermissionError`, and use `[venv_py, "-m", "pip", ...]` in `setupfiles/updater.py`.
4. **`HF-22` - Diagnostic log polish**:
   - Deduplicate `PATH` entries in `src/osdoc.py::setup_cuda_dll_paths()`.
   - Add `load=X.Xs, infer=Y.Ys, align=Z.Zs` breakdown to final `[ASRv2] Finished ...` log line.

---

## 3. Long-Term Roadmap (Post `4.2.1`)

- **Cementing Roadmap Point 5** (`ROADMAP_CEMENTING.md`): FFmpeg discovery, audio extraction, loudness normalization, silence detection & speech islands.
- **Cementing Roadmap Point 21**: Unified Rust updater replacing legacy `setupfiles/updater.py`.
- **Architecture Modularization (`4.3+`)**: Gradual decomposition of large files (`main_window.py`, `settings_dialog.py`, `setup.py`, `resolve_handler.py`).
