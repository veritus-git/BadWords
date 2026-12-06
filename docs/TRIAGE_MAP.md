# BadWords Semantic Triage Map (Read-Only AI Atlas)

Compact guide translating Product Owner (Polish/casual) UI concepts and symptoms to exact BadWords source files and symbols.

## 1. Startup, Splash Screen, Settings & Scaling
- **App startup, splash screen, preloading, singleton QApplication**: `src/main.py` (`InitThread`, `AppController._finish_startup`), `src/startup/boot_splash.py` (`BootSplash`)
- **Main window, gear button (zebatka) click, Resolve/settings dialogs, global shortcuts (`C`, `Undo`, `Export`)**: `src/gui/main_window.py` (`BadWordsGUI._get_settings_dialog`, `_preload_settings`, `_populate_timeline_track_combos`)
- **Settings dialog tabs (General, AI Engine, DaVinci Resolve, Shortcuts, Scale/Apply, macOS icon)**: `src/gui/dialogs/settings_dialog.py` (`SettingsDialog`), `src/gui/dialogs/settings_widgets.py`
- **UI scaling (`S()`, `FS_PX()`, DPI/Apply deferral)**: `src/config/app_constants.py`, `src/config/palette.py` (`build_dark_palette`, `apply_dark_app_theme`)
- **Runtime data isolation (`.dev_workspace/` vs install dir), atomic JSON writes, MAS container paths**: `src/config/runtime_data.py`

## 2. Welcome View, Source Mode, DropZone & Analysis Progress
- **Welcome screen, Resolve vs File mode switch, timeline/track pickers**: `src/gui/views/welcome_view.py` (`WelcomeBrandingWidget`, `DavinciSourceBox`, `SourceAreaWidget`)
- **Drag & drop file zone, non-blocking duration/media probe**: `src/gui/widgets/file_drop_zone.py` (`FileDropZone`)
- **Processing view & downloading/analysis progress bars (`LiquidProgressBar`)**: `src/gui/views/processing_view.py`, `src/gui/widgets/progress_bar.py`
- **Analysis workers, cancel lifecycle, Resolve timeline proxy worker**: `src/handlers/analysis_worker.py` (`AnalysisWorker`, `BackgroundProxyWorker`, `ResolveTimelineProxyWorker`)

## 3. Editor, Waveform Timeline, Playhead, Audio/Video Preview & Bottom Dock
- **Waveform timeline (zoom, playhead, `Keep centered`, hold-`C` cursor jump, `(...)` inaudible merge, padlocks, silence blocks, LMB/RMB)**: `src/gui/components/waveform_timeline.py` (`WaveformTimelineWidget`, `WaveformWorker`)
- **Bottom dock, audio playback clock sync, `Skip cuts`, 0-150% volume boost slider, speed pill (`x1.5`), Video/Timeline toggle pills**: `src/gui/components/audio_preview.py` (`AudioPreviewWidget`)
- **Video preview pane, "DaVinci Resolve Timeline" placeholder / black preview / proxy banner**: `src/gui/components/video_preview.py` (`VideoPreviewWidget`, `VideoLoadingWidget`)
- **Transcript canvas, word coloring (manual vs algo), inline word editing**: `src/gui/components/transcription_canvas.py` (`TranscriptionCanvas`)
- **Undo/Redo & `.bws` autosave/import isolation**: `src/handlers/undo_manager.py`, `src/handlers/autosave_manager.py`
- **Right/side panels & VSync refresh timers**: `src/gui/panels/` (`assembly_panel.py`, `silence_panel.py`, `script_panel.py`, `colors_panel.py`, `fillers_panel.py`), `src/gui/vsync.py`

## 4. Export, XML / DRT Assembly & Audio Tracks (Mono vs Stereo)
- **Export dialog (format, fps, resolution, `Preserve original audio tracks`, NLE `.wav` conversion, persistent user prefs)**: `src/gui/dialogs/export_dialog.py` (`ExportDialog`), `src/config/settings_defaults.py`
- **FCP7 XML / DRT / OTIO / FCPXML / EDL assembly, 1ch Mono vs 2ch Stereo track wiring, `ffprobe`/`ffmpeg` probing & `.ogg -> .wav`**: `src/assembler.py`, `src/engine/audio_engine.py` (`heal_clips_info`, `probe_media_files`)
- **Track options drawer**: `src/gui/components/track_options_drawer.py`

## 5. DaVinci Resolve Bridge, Proxy Rendering & RenderAudio
- **Resolve IPC (`Fusion.prefs` + `response_<id>.json`, MAS sandbox mailbox, timeouts/retries)**: `src/api/resolve_bridge.py` (`ResolveBridgeClient`), `setupfiles/BadWords Bridge.lua`
- **Resolve connection, 360p-1080p Proxy render, `RenderAudio` split L/R merge, XML import fallback**: `src/api/resolve_handler.py` (`ResolveHandler`)

## 6. ASR v2, Transcription, Repeat/Retake Algorithms & Model Downloads
- **Algorithms (repeat/retake detection, script compare, auto-filler, `manual_status > algo_status`)**: `src/algorithms.py`
- **ASR v2 (`whisper.cpp` Vulkan/CPU, `faster-whisper`, Silero VAD, ONNX CTC aligner, `LoopGuard`, GPU/VRAM tiering)**: `src/engine/asr_v2.py`, `src/engine/wcpp_backend.py`, `src/engine/transcription.py`
- **Startup self-heal & component/model download progress**: `src/startup/self_heal.py`, `src/startup/env_guard.py`, `src/osdoc.py`

## 7. Installer (Rust), Updater, Crash Reporting & i18n
- **Rust GUI/CLI installer, unsupported GPU CLI fallback, end-page launch instructions, macOS/Windows/Linux bundles**: `installer/src/main.rs`, `installer/src/engine.rs`, `installer/src/dialogs.rs`, `installer/src/i18n.rs`, `installer/src/os/{linux,macos,windows}.rs`
- **Python setup/updater & runtime sync**: `setupfiles/setup.py`, `setupfiles/updater.py`, `setupfiles/asr_sync.py`
- **11-language UI strings (`en`, `pl`, `de`, `es`, `fr`, `it`, `ja`, `ko`, `pt`, `uk`, `zh`)**: `src/i18n/*.json`
- **Auto crash reporting & update notifications**: `src/startup/crash_report.py`, `src/gui/dialogs/update_dialog.py`, `src/config/release_notes.json`
