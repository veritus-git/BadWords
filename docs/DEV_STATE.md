# BadWords Development State & Task Tracking

> **Status**: Active - Stabilization `4.2.0-beta` -> `4.2.0`
> **Last Updated**: 2026-12-02
> **Active Environment**: Development Workspace (`.dev_workspace/`)
> **History**: full milestone record (items 1-22), old detailed Sec. 0 bullets and the full per-module test matrix are archived in [`docs/archive/DEV_STATE_HISTORY_v4_1.md`](archive/DEV_STATE_HISTORY_v4_1.md).

---

## 0. Current Focus & Roadmap Position

- **Release Track**: `4.2.0-beta` -> stable `4.2.0` via `docs/STABILIZATION_420_PLAN.md` (sessions `S0` -> `S1A` -> `S1B` -> `S2` -> `S2B` -> `S3` -> `S4` -> `S5` -> `S6A` -> `S6B` -> `S8`).
- **Stabilization Position**: `S5` (DaVinci Resolve Proxy 360p + Lua Bridge stability `#008`/`#009`/`#013`) DONE 2026-12-02 -> next: **`S6A`** (ASR v2 migration across all 4 paths, VC++ `>= 14.40`, `PySide6` macOS `< 14.4`, `2A`/`3A`, model status). Open crash reports `#007`-`#014` in `raport/open/` stay open until `S8`.
- **Cementing Roadmap (`ROADMAP_CEMENTING.md`)**: Stage 1 (v4.1) COMPLETED 4/4 (Points 1-4, see `docs/CEMENTED.md` Sec. 2, 4, 6, 7, 8, 9, 10, 11). Next pending: **Point 5** (FFmpeg discovery, audio extraction, loudness normalization, silence detection & speech islands); updater replacement tracked in **Point 21**.
- **Independent Productionized Work (`main`, 2026-11-29, `docs/CEMENTED.md` Sec. 12 - now BETA until `S8`)**:
  - ASR v2 (`src/engine/asr_v2.py`, `src/engine/wcpp_backend.py`): backends `cuda_fw` / `wcpp_vulkan` / `wcpp_cpu` / `mlx` (+ `cpu_fw` if preinstalled), Silero VAD v6, hybrid ONNX CTC alignment, `VADGuard`, `Internal-Silence Guard`, `LoopGuard`, `meta_asr_version=2`; installer/updater/self-heal wired for Vulkan whisper.cpp.
  - Interactive waveform word boundaries, locks, inline word editing, DaVinci-style NLE timeline/dock, cut-edge & silence block editing (1A/2A), Catch-Playhead `Keep centered`.
  - Pre-4.2.0 fixes: non-blocking Analyze, auto-filler persistence, Resolve Bridge/stereo XML/proxy codec failover, File Mode isolation, per-edge word seams, audio hotplug, Eraser/Compare/Standalone Undo, `.ogg` NLE conversion, 11 locales at 694 keys.
- **Process Notes**: rules in `.agents/rules/*.md` stay `< 4,000` chars (since 2026-11-26: mandatory `raport/open/` check + Polish error section, Reddit devlogs in gitignored `devlogs/`); KVM VMs `badwords-win11` + `badwords-linux-kde` for clean-OS verification; DaVinci skill at `.agents/skills/davinci-resolve-current/SKILL.md`.

---

## 1. Architectural Zones Status

| Zone | Path | Responsibility | Status |
| :--- | :--- | :--- | :--- |
| **Red Zone** | `src/osdoc.py`, `src/gui/components/mixins.py`, `src/api/resolve_bridge.py` | System plumbing, OS paths, stream buffering, DaVinci IPC | **Locked & Protected** |
| **Yellow Zone** | `src/algorithms.py`, `src/engine/audio_engine.py`, `src/assembler.py` | Repeat/retake detection, cut calculations, FCP7 XML assembly | **Tested & Validated** |
| **Green Zone** | `src/gui/` (`views/`, `panels/`, `widgets/`, `components/`, `dialogs/`) | PySide6 presentation layer | **Decoupled & Non-blocking** |

## 2. Environment Isolation

- **Development Mode** (`.git` in workspace root or `BADWORDS_DEV=1`): `settings.json`, `user.json`, `saves/`, `temp/`, `badwords_debug.log` live in `.dev_workspace/`; running from source never pollutes `src/`.
- **Installed Mode**: runtime files stay inside the installation directory (`BadWords FILES/`).

---

## 3. Automated Test Suite (`python3 run_tests.py`)

**230 Python tests** across 26 modules (`unittest`) + **26 Cargo tests** (`installer/`). Last known baseline: 228/230 Python PASS (2 pre-existing unrelated failures outside S1A-S5 in `test_macos_bridge_search_fixes.py` version parity and `test_pre420_resolve_and_ui_fixes.py` host Resolve mailbox) + 26/26 Cargo PASS. Per-module detail: archive Sec. 3.

| Area | Test Modules | Status |
| :--- | :--- | :--- |
| 4.2.0 playback/timeline/UI/i18n (694 keys) | `test_release420_fixes.py` | **PASS** |
| Resolve XML/DRT/proxy/Bridge, Export dialog, video preview | `test_pre420_resolve_and_ui_fixes.py` | **PASS** |
| v4.1.1 windowing, Win32, crash filtering, HF symlinks | `test_v4_1_1_fixes.py` | **PASS** |
| Playback end-stop, proxy audio mux, updater whitelist | `test_playback_and_release.py` | **PASS** |
| i18n parity, Fusion/QPalette immunity, Settings I/O | `test_point4_i18n_theme_dialogs.py`, `test_settings_and_version.py` | **PASS** |
| UI scaling, titlebar/VSync, runtime isolation | `test_ui_scaling.py`, `test_window_titlebar_vsync.py`, `test_runtime_data_and_isolation.py` | **PASS** |
| Startup guard, host env, progress bar visual | `test_startup_guard.py`, `test_host_env_fixes.py`, `test_visual_progress_bar.py` | **PASS** |
| Core algorithms, timeline cuts, XML, data contracts | `test_timeline_cuts.py`, `test_algorithms.py`, `test_assembler_xml.py`, `test_data_contracts.py` | **PASS** |

(`tests/test_s5_resolve_proxy_and_bridge.py`, `tests/test_s4_silence_tail_and_export.py`, `tests/test_s3_editor_undo_bws_isolation.py`, `tests/test_s2b_asr_parity_and_gpu_routing.py`, `tests/test_s1b_perf_fallback_and_extremes.py`, `tests/test_s1a_asr_stability.py`, `tests/test_asr_v2_pipeline.py`, and `tests/test_waveform_word_editing.py` cover Sec. 12 ASR v2 / S1A-S5 / waveform editing.)

---

## 4. Milestone Record (Short Index)

Items 1-22 (repo cleanup -> `4.1.0` / `4.1.1` / `4.1.2` releases, Points 1-4 cementing, KVM VMs, crash reporting, installer fixes, website + SEO) are archived verbatim in `docs/archive/DEV_STATE_HISTORY_v4_1.md`. Add NEW milestones below, newest last; once more than ~10 accumulate, archive them again.

- `2026-12-01` **S0**: agent context hygiene (DEV_STATE archived, PO_STANDARDS condensed with verbatim detail in `docs/archive/PO_STANDARDS_DETAIL_2026-11.md`, `docs/CEMENTED.md` Sec. 12 status -> BETA). Documentation only, no code or test changes.
- `2026-12-01` **S0 follow-up**: `.agents` optimized: rules deduplicated (6.3 KB always-on, was 7.6 KB) with a context map; new skills `crash-reports`, `session-closeout` (commit + push always), `cementing`.
- `2026-12-01` **S1A**: Fixed ASR v2 download/startup crashes (`utf-8` pipe decoding + no `FakeTTY`, `.lock` child cleanup, `self.ffmpeg_cmd`), `WhisperCppServer` >16 KB `stdout` drain + non-ASCII `cwd` + `-m` filename, Whisper language -> ISO-639-1 normalization, `certifi` HTTPS fallback + `.part` cleanup, cached ONNX Runtime health probe (fallback to energy VAD + `+133 ms`), `decode_audio` `ImportError` guard, `AnalysisWorker` real cancel + Windows Job Object/watchdog + `closeEvent` worker teardown; verified in `tests/test_s1a_asr_stability.py` and `badwords-win11` VM.
- `2026-12-01` **S1B**: Added psutil-free physical CPU core detection (Win32 `GetLogicalProcessorInformationEx`, Linux sysfs `core_id`, macOS `sysctl`) with full thread pool for single-worker `whisper-server` (e.g. `-t 4` on 4c/4t i5-6500); added `-nlp` / Auto-mode language lock in `wcpp_backend.py`/`asr_v2.py`; implemented Decision 4A legacy iGPU blacklist (Intel HD 400-630, old GCN) + cached Vulkan probe + runner-level `wcpp_vulkan`/`mlx` -> `wcpp_cpu` retry (`use_dtw_flag` preserved, no ONNX pool on iGPU, no `nvidia-smi` outside `cuda_fw`); implemented Decision 1A default model helper (`large-v3` on GPU > 8 GB RAM vs `large-v3-turbo` on CPU/legacy iGPU/`<= 8 GB` RAM) + `LowMemoryError` pre-check; batched `SileroVadOnnx.speech_probs`, returned empty chunks on 100% silence, and replaced `O(N^2)` streaming chunking with incremental tail chunking; verified in `tests/test_s1b_perf_fallback_and_extremes.py` (190/192 suite PASS).
- `2026-12-01` **S2**: Sped up startup (skipped `nvidia-smi` in `self_heal.py` when healthy, guarded `ResolveHandler` Bridge ping with `is_process_running` + skipped duplicate boot refresh, used `defaultAudioOutput()` in `"auto"` mode + cached device list, dirty-checked `save_all_prefs`, deferred `SettingsDialog` tab building, cached `get_ffmpeg_cmd()`, replaced missing `"Monospace"` CSS family); lifted timeline/playback to 60-144 FPS (binary-sliced `_collect_word_handles` `< 2 ms` on 4500 words, LRU SVG pixmap cache at target `config.S(size)`, cached cut intervals + binary-search highlight + diff-checked clocks, skipped hidden `QVideoSink.toImage()`, removed duplicate `_rebuild_segments_and_refresh_editor` / hidden `resizeEvent` / `eventFilter` imports, session-cached `_bws_preview.flac` + `AutoSaveManager` lock, atomic `.tmp`+`os.replace` `.npz` with corrupt self-heal, single `WaveformWorker`); balanced bottom dock (moved `Video`/`Timeline` toggles to right, centered Play/seekbar across `75%-200%` & `1280px`, scale-independent dock/track heights, `config.S(44)`, scoped `assembly_panel.py` CSS, macOS `Cmd`/`Option` labels) and implemented soft transcript `Keep centered` (wheel/bar immediate pause, zero double-scroll, Catch-Playhead soft resume); verified in `tests/test_s2_responsiveness_and_dock.py` (200/202 suite PASS), 5 dock PNGs (`tests/artifacts/s2_dock_*.png`), and `badwords-linux-kde` VM.
- `2026-12-02` **S2B**: Achieved cross-platform ASR v2 quality parity: unified strict discrete GPU (`>= 6 GB` VRAM) vs iGPU/legacy/4 GB/unknown-VRAM classification across `wcpp_backend.py` (`vkGetPhysicalDeviceMemoryProperties`), `installer/src/engine.rs` (64-bit `qwMemorySize`, Linux `vulkaninfo`/DRM/`lspci`), `setupfiles/setup.py`, `setupfiles/updater.py`, and `src/startup/self_heal.py` (all iGPUs including Vega/780M/Arc iGPU routed to `StandardCpu`); 4-tier package installation (`faster-whisper` + `av<19` on `NvidiaCuda`, `VulkanGpu` Option 1, and `StandardCpu` with ZERO `nvidia-*`/CUDA/PyTorch on non-NVIDIA; `whisper-server` Vulkan ONLY on `VulkanGpu`); preferred `cpu_fw` (`workers=1`, `phys-1` threads) + lazy `wcpp_vulkan` -> `cpu_fw` fallback with offline `wcpp_cpu` safety; switched `WCPP_MODEL_FILES` to `ggml-large-v3.bin` FP16 + `q8_0` (zero `q5_*`), kept 1:1 parity decoding flags, added cached `--help`-probed `-nfa`/`-sow`; made `large-v3` default everywhere with per-backend `LowMemoryError` (`1.2 / 2.2 / 3.5 GB`); matched ONNX aligner threads to physical cores and calibrated multi-word `LoopGuard` (`5x <= 0.45 s/tok`, `>= 6x` hard); added localized 11-lang CPU-only warning banner in `Settings -> AI Engine` (697 keys); verified in `tests/test_s2b_asr_parity_and_gpu_routing.py` (210/212 Python PASS, 26/26 Cargo PASS), `s2b_settings_ai_*.png`, empirical `test_pl.ogg` `cpu_fw` `large-v3` `int8` run (6/6 tech terms, `recovered=0`, `mms_fa_onnx_int8`), and `badwords-win11` VM.
- `2026-12-02` **S3**: Fixed `Analyze (Compare)` clearing red/blue/green highlights (`algo_status == 'bad'` in `_calculate_visual_layer`, `is_auto=True` in `_phase_f_retake_detection`, `overlay_suppressed` reset) and `Analyze (Standalone)` repeat re-runs (clearing stale `algo_status='repeat'`, re-marking post-Eraser `'normal'` words while preserving manual colors); isolated global shortcuts (`sc_undo`/`sc_redo`/`sc_export`) during inline word edit/script/search/Settings, blocked `N` outside editor page, and removed conflicting hardcoded `waveform_timeline.keyPressEvent` keys; added `UndoManager.clear()` on new analysis, Fast Silence, `.bws` import, and chapter switch plus `prev_w` timing Undo when dragging left across >45 ms gaps; hardened `4.1.x` `.bws` & `words_data[0]` contracts (`clips_info`/`proxy_video_path`/`_is_hallucination` preservation, `manual_edited_start=True` on Word 0 delete, raw `orig_start`/`orig_end` reset without `+133 ms` clamp, `meta_asr_version` check with leading silence); isolated `.bws` import & Fast Silence sessions (`_reset_session_media_state`, validation before `go_to_page(1)` spinner, full `reset_view_for_new_session` cleanup); verified in `tests/test_s3_editor_undo_bws_isolation.py` (216/218 Python PASS).
- `2026-12-02` **S4**: Eliminated untouchable EOF timeline tail (`meta_audio_duration` saved in `_build_data_structure`/streaming/Fast Silence, `audio_duration_s` passed from `WaveformTimelineWidget` with `audio_end_cap_s` respected, `999999.0` clamped in `_build_data_structure`/`_SilenceDetectWorker`/Fast Silence, trailing post-word silence within `pad_s + keep_s` (~0.15 s) snapped to `audio_end_f`, sub-frame normal sliver avoided); added silence-cut neighbor edge trimming (`silence_cut` only, pulls auto-cut block start left to adjacent unlocked `silence_cut` end across dead non-speech tail while preserving `[Word1.end .. sil.start]` buffer and `manual_locked_start`/`manual_edited_start`/locked silence overrides); moved `ExportDialog` `.ogg -> .wav` FFmpeg conversion + timeline serialization into non-blocking `_ExportWorker(QThread)` with missing `QApplication` import, `try/finally` button recovery, `CustomMsgBox` error dialog, and scoped `#w_nle_conv` QSS; fixed `"Preserve original audio tracks"` Stereo -> 2x Mono FCP7 XML (removed `currentExplodedTrackIndex`/`totalExplodedTrackCount` from `premiereTrackType="Mono"` tracks, emitted separate 1-channel `<file><media><audio>` source definitions, avoided A1<->A2 `<link>` cross-linking on audio-only clips, recorded `audio_streams` in `probe_media_files()`) while keeping 2.0 Stereo (`preserve_audio_tracks=False`) and Resolve XML intact; verified in `tests/test_s4_silence_tail_and_export.py` (221/223 Python PASS) and `s4_export_dialog_ogg_warning.png`.
- `2026-12-02` **S5**: Fixed DaVinci Resolve 360p Proxy rendering in `resolve_handler.py` & `BadWords Bridge.lua` (replaced non-existent `LoadRenderPreset("Custom")` with `GetRenderPresetList()` real video preset lookup `"Custom Export"` / `"H.264 Master"` / `"H.265 Master"` / `"ProRes"`, set `SetCurrentRenderMode(1)` + `SetRenderSettings({"ExportVideo": True, "ExportAudio": False})` before `SetCurrentRenderFormatAndCodec`, verified `SetRenderSettings` return & `GetCurrentRenderFormatAndCodec()` to reject audio formats `wav`/`mp3`/`aac`/`flac`, aligned Native Studio runtime codec retry loop with Bridge, and enforced Decision 6A `DeleteRenderJob(job_id)` instead of `DeleteAllRenderJobs()` for both proxy & audio); hardened Lua Bridge for macOS & Windows (`#008`/`#009`/`#013`: `math.randomseed` before `bridge_instance_id`, `fu:SavePrefs()` boolean retry in `bridge_ack`/`bridge_respond`/`bridge_write`/startup, up to 3 `loadfile()`/`pcall()` retries with `bmd.wait(0.02)` before removing `request.lua`, `ResolveBridgeClient._extract_pref_value` scoped to `BadWordsBridge = { ... }`, single clean retry in `call()` with `RLock` when `request.lua` vanishes without `Ack`, and `_TimelineWorker` reusing `rh.bridge_timelines`/`rh.bridge_timeline_name` from `refresh_context()`); fixed `audio_engine.export_source_drt()` (`is_free_21_1_or_newer()` first + `backend == 'bridge'` + `project is None` guard closing `NoneType.GetTimelineCount` from `#013`), isolated `_on_export_project` in File Mode from querying open Resolve, replaced dead `os_doc.get_resolve_edition_info()` -> `get_resolve_installation_info()` in `settings_dialog.py`, and unlocked XML linking on Free 21.1+ in `track_options_drawer.py`; verified in `tests/test_s5_resolve_proxy_and_bridge.py` (228/230 Python PASS, `compileall`, offscreen GUI import).

---

## 5. Next Steps for Incoming Reviewer / Developer

1. **Stabilization**: take the next open `[ ]` session in `docs/STABILIZATION_420_PLAN.md` (now `S6A`) and paste its micro-prompt into a fresh conversation.
2. **Baseline Verification Commands**:
   - `python3 run_tests.py` (218 tests)
   - `python3 -m compileall src`
   - `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`
   - `cd installer && cargo check && cargo test` (26 tests)
3. **Rule Size Check**: keep `.agents/rules/architecture.md` and `.agents/rules/lessons_and_standards.md` strictly `< 4,000` chars (S0 target `< 3,900`).
4. **Release Sync**: keep `src/`, `installer/`, and `setupfiles/` synchronized with `/mnt/dump/BadWords FILES/` on code changes.
