<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# Architecture & Data Flow Overview

This document provides a concise technical overview of how BadWords isolates OS integration, runs local ASR v2 speech recognition and alignment, computes cuts in RAM, and bridges DaVinci Resolve across editions.

## 1. Three-Zone Code Layout

BadWords separates system plumbing, core timeline math, and GUI presentation into three distinct layers inside `src/`:

- **Red Zone (`src/osdoc.py`, `src/gui/components/mixins.py`, `src/api/resolve_bridge.py`):** Locked OS plumbing. Handles platform path resolution, environment isolation (`.dev_workspace/` when running from source vs install directory in production), `user.json` privacy storage vs `settings.json` preferences, hidden subprocess kwargs, frameless VSync windowing, and DaVinci Resolve mailbox IPC.
- **Yellow Zone (`src/algorithms.py`, `src/engine/`, `src/assembler.py`):** Core audio, ASR, alignment, and NLE assembly logic. Owns `words_data[0]` metadata contracts, `manual_status > algo_status` precedence, in-RAM silence cut calculation, and rational NTSC frame math (`24000/1001`, `30000/1001`, `60000/1001`).
- **Green Zone (`src/gui/`, `src/handlers/`):** Decoupled PySide6 presentation layer (`views/`, `panels/`, `widgets/`, `components/`, `dialogs/`, `controllers/`, `canvas/`, `waveform/`, `player/`, `settings_tabs/`) backed by `QThread` workers so the GUI thread never blocks for more than ~15 ms.

## 2. ASR v2 Audio & Forced Alignment Pipeline

1. **Audio Extraction (`src/engine/audio_extraction.py`):** Extracts timeline clips or local files via FFmpeg using streaming low-RAM audio decoding and `>4 GB` RF64 WAV safety into a normalized 16 kHz mono WAV stream for ASR and a 48 kHz preview stream, inserting exact silent `anullsrc` gaps where timelines have leading offsets or inter-clip gaps.
2. **Voice Activity Detection:** Silero VAD v6 (`silero_vad_v6.onnx`, with a NumPy energy fallback) splits audio into zero-overlap speech chunks (`8-22s`) and skips pure-silence files immediately.
3. **Speech Recognition Backends (`src/engine/transcription.py`, `src/engine/wcpp_backend.py`):**
   - **NVIDIA CUDA (`faster-whisper`):** Runs `large-v3` or user-selected models on NVIDIA GPUs (driver `>= 525`, discrete VRAM `>= 6 GB` recommended).
   - **AMD / Intel Discrete GPUs (`whisper.cpp` Vulkan):** Runs `FP16` / `q8_0` via an ephemeral loopback `whisper-server` process (`vkGetPhysicalDeviceMemoryProperties` discrete GPU `>= 6 GB` gate).
   - **CPU & Integrated GPUs (`faster-whisper` `int8` / `whisper.cpp`):** Runs quantized CPU decoding sized to physical CPU cores (bypassing SMT/hyperthreading bloat).
   - **Apple Silicon (`mlx-whisper`):** Native Metal execution on M1-M5 Macs.
   - **Shared-Encoder Multilingual Mode (`src/engine/language_id.py`):** On CUDA and MLX GPUs (zero extra download), runs `encode()` once -> `detect_language()` -> `B_zeros` intra-chunk switch splitting with an active-language prior.
4. **Forced Word Alignment & Guards (`src/engine/asr_v2.py`):** Local ONNX CTC alignment (`wav2vec2-base-960h` for English, `MMS-FA` for multilingual audio) refines word boundaries alongside `VADGuard`, `Internal-Silence Guard`, `LoopGuard`, and zero-energy edge walking.

## 3. Data Contract & In-RAM Cut Math

- Every transcribed session stores a list of word dictionaries (`words_data`) where `words_data[0]` carries session metadata (`meta_lang`, `meta_asr_version`, `meta_audio_duration`, `meta_silence_overrides`, `meta_hidden_words`, `clips_info`).
- `meta_hidden_words` stores non-destructively hidden transcript words separately from audio timing so editors can restore them anytime.
- Manual markings (`manual_status`) always override automated passes (`algo_status`).
- Silence sliders recalculate kept and cut intervals directly in RAM using `P10/P85` adaptive silence auto-threshold and linear `O(M+S)` multi-hour cut calculation against pre-detected FFmpeg `silencedetect` boundaries and manual timeline locks/overrides (`meta_silence_overrides`), while 256 px Y-bucket spatial canvas indexing and tiled waveform hatching keep rendering smooth in under 5 ms.

## 4. DaVinci Resolve Integration & Assembly Paths

- **DaVinci Resolve Studio (Native / External Python Bridge):** Uses Resolve's Python scripting API directly when host Python matches the `venv` Python 3.12 ABI, or automatically spawns an isolated external process communicating via `src/api/resolve_py_bridge.py` (`ResolvePythonBridge`) on ABI mismatches.
- **DaVinci Resolve Free 21.1+ / 22+ (Lua Bridge):** Runs `setupfiles/BadWords Bridge.lua` inside Resolve's Fusion script host and exchanges JSON/Lua payloads via sandbox-safe `fu:OpenFile` / `Fusion.prefs` (`Stop`/`Owner`/`Probe` handshake) without idle `SavePrefs` disk churn.
- **Mac App Store & Custom Drives:** Automatically locates custom Windows Resolve installs via process paths and Registry, and routes MAS sandbox Bridge/temp exchange inside Resolve's container without duplicate menu entries.
- **Assembly (`src/assembler.py`, `src/api/resolve_handler.py`):** Generates linked FCP7 XML sequences by default (preserving 1-channel Mono vs 2.0 Stereo track layouts), or exports `.otio`, `.fcpxml`, `.edl`, and Studio `.drt` timelines.
