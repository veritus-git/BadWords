<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# Architecture & Data Flow Overview

This document provides a high-level technical overview of how BadWords processes audio, runs local speech recognition, computes timeline cuts in RAM, and communicates with DaVinci Resolve.

## 1. Three-Zone Code Layout

BadWords separates system plumbing, core timeline math, and GUI presentation into three distinct layers inside `src/`:

- **System & IPC Layer (`src/osdoc.py`, `src/gui/components/mixins.py`, `src/api/resolve_bridge.py`):** Handles OS path resolution, environment isolation (`.dev_workspace/` when running from source vs install directory in production), hidden subprocess execution, frameless windowing, and DaVinci Resolve mailbox IPC.
- **Core Engine (`src/algorithms.py`, `src/engine/`, `src/assembler.py`):** Runs audio extraction, ASR v2 transcription and forced alignment, script alignment, in-RAM cut-interval math, and FCP7 XML / FCPXML / OTIO / EDL / DRT generation.
- **Presentation Layer (`src/gui/`, `src/handlers/`):** Pure PySide6 views, panels, waveform timeline, and background `QThread` workers that keep the GUI responsive.

## 2. ASR v2 Audio & Alignment Pipeline

1. **Audio Extraction (`src/engine/audio_extraction.py`):** Extracts timeline clips or local files into a normalized 16 kHz mono signal for transcription and a 48 kHz preview stream, preserving exact timeline gaps and offsets.
2. **Voice Activity Detection:** Silero VAD v6 (`silero_vad_v6.onnx`, with a NumPy energy fallback) splits audio into zero-overlap speech chunks (`8-22s`).
3. **Speech Recognition Backends:**
   - **NVIDIA CUDA (`faster-whisper`):** Runs `large-v3` or user-selected models on NVIDIA GPUs (driver >= 525).
   - **AMD / Intel Discrete GPUs (`whisper.cpp` Vulkan):** Runs `FP16` / `q8_0` via an ephemeral loopback `whisper-server` process.
   - **CPU & Integrated GPUs (`faster-whisper` `int8` / `whisper.cpp`):** Runs quantized CPU decoding with physical-core threading.
   - **Apple Silicon (`mlx-whisper`):** Native Metal execution on M1-M5 Macs.
4. **Forced Word Alignment & Guards (`src/engine/asr_v2.py`):** Local ONNX CTC alignment (`wav2vec2-base-960h` for English, `MMS-FA` for multilingual audio) refines word boundaries alongside `VADGuard`, `LoopGuard`, and zero-energy edge walking.

## 3. Data Contract & In-RAM Cut Math

- Every transcribed project stores a list of word dictionaries (`words_data`) where `words_data[0]` carries session metadata (`meta_lang`, `meta_asr_version`, `meta_audio_duration`, `meta_silence_overrides`).
- Manual word markings (`manual_status`) always take precedence over automated passes (`algo_status`).
- Silence sliders recalculate kept and cut intervals directly in RAM against pre-detected FFmpeg `silencedetect` boundaries and user overrides (`meta_silence_overrides`), preserving rational NTSC frame math (`24000/1001`, `30000/1001`, `60000/1001`).

## 4. DaVinci Resolve Integration Paths

- **DaVinci Resolve Studio (Native / External IPC):** Uses DaVinci's Python scripting API directly when host Python ABI matches the `venv` Python 3.12 runtime, or launches an isolated external process backed by `src/api/resolve_py_bridge.py` on ABI mismatches.
- **DaVinci Resolve Free 21.1+ / 22+ (Lua Bridge):** Runs `setupfiles/BadWords Bridge.lua` inside Resolve's Fusion script host and exchanges JSON/Lua request/response payloads through a sandbox-safe mailbox (`fu:OpenFile` / `Fusion.prefs` fallback).
- **Assembly:** Generates linked FCP7 XML timelines by default (or `.drt` on Studio / Free <21.1 when configured in Settings).
