<!--
doc-meta:
  title: AI Models & Hardware (CUDA / Vulkan / MLX / CPU)
  nav_title: 5. AI Models & Hardware (CUDA/MLX)
  slug: ai-models
  keywords: whisper faster-whisper whisper.cpp vulkan mlx cuda gpu cpu nvidia amd intel apple silicon offline models large-v3 turbo medium onnx aligner fp16 q8_0 int8
  order: 5
-->

# 5. AI Models & Hardware (CUDA/MLX)

AI models are cached locally and run 100% offline forever (the default `large-v3` model and ONNX word aligner are pre-downloaded during setup). Configure hardware and decoding options under **Settings -> AI Engine**.

## Supported Models

- **Large v3 (Default, Highest Accuracy):** Recommended for crisp word-level timestamps, technical terminology, and tight pause borders across ~100 languages.
- **Large v3 Turbo:** Faster decoding with slightly softer precision on very rapid or quiet speech (automatically recommended on CPU-only setups or systems with <= 8 GB RAM when appropriate).
- **Medium / Small / Base / Tiny:** Lighter models that reduce RAM and disk usage; models below **Medium** are not recommended for production rough cutting because word errors affect cut precision.

## Hardware Acceleration Backends (ASR v2)

- **NVIDIA CUDA 12 (`faster-whisper`):** Automatic GPU acceleration on NVIDIA cards (driver >= 525, discrete GPUs with >= 6 GB VRAM recommended for `large-v3`).
- **AMD Radeon & Intel Arc Discrete GPUs (Vulkan):** Accelerated via `whisper.cpp` (`FP16` / `q8_0`) on Windows and Linux for discrete Vulkan GPUs (>= 6 GB VRAM).
- **CPU & Integrated GPUs:** Runs reliably offline via `faster-whisper` (`int8`) with automatic `whisper.cpp` (`q8_0` / `FP16`) fallback so integrated GPUs and laptops stay fast and stable.
- **Apple Silicon (M1-M5):** Native Metal acceleration via `mlx-whisper`.
- **ONNX Forced Word Alignment & VAD:** Pairs Silero VAD v6 smart chunking with local ONNX CTC word alignment (`wav2vec2-base-960h` ~95 MB for English; `MMS-FA` ~317 MB for multilingual audio).

## Disk Space Summary

- **CPU / Vulkan (Windows & Linux):** ~2.1-2.6 GB for app + ONNX runtime
- **Apple Silicon (macOS):** ~3.0 GB for app + MLX runtime
- **NVIDIA CUDA 12:** ~4.9-5.5 GB for app + cuBLAS/cuDNN runtime
- **Default AI & Alignment Models:** ~3.1 GB for `large-v3` plus ONNX word aligner (~95 MB EN / ~317 MB multilingual) installed during setup
- **Optional Additional Models:** ~480 MB (`small`) to ~1.6 GB (`large-v3-turbo`) if you choose to download extra models later
