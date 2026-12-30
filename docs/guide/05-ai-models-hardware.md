<!--
doc-meta:
  title: AI Models & Hardware (CUDA / Vulkan / MLX / CPU)
  nav_title: 5. AI Models & Hardware (CUDA/MLX)
  slug: ai-models
  keywords: whisper faster-whisper whisper.cpp vulkan mlx cuda gpu cpu nvidia amd intel apple silicon offline models large-v3 turbo medium onnx aligner fp16 q8_0 int8 vram ram
  order: 5
-->

# 5. AI Models & Hardware (CUDA/MLX)

BadWords runs 100% locally on your own hardware using the **ASR v2** pipeline: Silero VAD v6 smart voice-activity chunking, local Whisper transcription, and local ONNX forced word alignment. Once downloaded, models live permanently in your local `models/` folder and work completely offline forever.

Configure your model, device, and decoding parameters under **Settings -> AI Engine** (note: **AI Engine** is unlocked when **Advanced View** is active at the top of Settings, though **Whisper Model** and **Device** are also easy to adjust there).

![Settings AI Engine Tab](images/13_settings_ai_engine.png)

## Supported Whisper Models

| Model | Memory (RAM / VRAM) | Disk Space | Accuracy & Speed | Recommended Use |
| :--- | :---: | :---: | :--- | :--- |
| **Large v3** *(Default)* | ~3.5 GB | ~3.1 GB | Maximum precision | **Recommended.** Best word-edge timestamps, stutters, accents, and technical vocabulary. |
| **Large v3 Turbo** | ~2.2 GB | ~1.6 GB | Very fast & accurate | Great speed boost while keeping strong verbatim quality on mid-range GPUs or CPUs. |
| **Medium** | ~2.2 GB | ~1.5 GB | Balanced | Good fallback for slower CPU-only setups or tight RAM. |
| **Small** | ~1.2 GB | ~480 MB | Fast CPU | Lighter option when speed matters more than rare-word spelling. |
| **Base** | ~0.5 GB | ~140 MB | Draft only | *Not recommended* for rough cutting; misses pauses and stutters. |
| **Tiny** | ~0.3 GB | ~75 MB | Test only | *Not recommended* for production editing. |

> [!CAUTION]
> Because BadWords calculates frame-accurate cuts directly from recognized words, using models below **Medium** (`Small`, `Base`, `Tiny`) increases word errors and missed hesitation sounds. Stick to **Large v3** or **Large v3 Turbo** whenever your hardware allows.

## Model Availability & Low-RAM Protection

- **Pre-downloaded During Setup:** The installer pre-downloads **Large v3** plus the ONNX word aligners (`wav2vec2-base-960h` ~95 MB for English; `MMS-FA` ~317 MB for multilingual audio) and Silero VAD v6.
- **Local Status Indicator:** Under **Settings -> AI Engine**, BadWords checks your `models/` folder with zero lag and displays either `Downloaded locally` (green check) or `Requires internet connection to download on next analysis (~X GB)`.
- **Low-RAM Safety Guard:** Before loading heavy weights, BadWords checks available free RAM (`1.2 / 2.2 / 3.5 GB` depending on backend) and warns you clearly if other heavy apps need to be closed or if a lighter model should be selected.
- **Streaming Low-RAM Decoding & Long-Audio Safety:** Audio is decoded in streaming chunks to keep memory usage low, with `>4 GB` long-audio WAV safety for multi-hour projects.

## Multilingual (Experimental) Mode

- **Zero Extra Download & 100% Offline:** Reuses the already-loaded Whisper encoder (`0 MB` extra download) to detect the spoken language per speech block and split mid-block language switches on **NVIDIA CUDA** and **Apple Silicon (MLX)** GPUs.
- **Experimental & Slower:** Noticeably slower than single-language mode, and rapid back-and-forth language switching can fail. For single-language recordings, choosing that language directly is strongly recommended.
- **Fallback Language Tip:** Set **Fallback language** to the language spoken less often in the recording, as it is harder to auto-detect.
- **Hardware Availability:** Not available on Vulkan or CPU-only backends (greyed out in the language picker with an explanatory tooltip).

## Hardware Acceleration Backends (ASR v2)

When **Device** is set to **Auto**, BadWords picks the fastest reliable backend on your machine automatically:

- **NVIDIA CUDA 12 (`faster-whisper`):** Automatic GPU acceleration on NVIDIA graphics cards (driver `>= 525`, discrete GPUs with `>= 6 GB` VRAM recommended for `large-v3`).
- **AMD Radeon & Intel Arc Discrete GPUs (Vulkan):** Accelerated via `whisper.cpp` (`FP16` / `q8_0`) on Windows and Linux for discrete Vulkan GPUs with `>= 6 GB` VRAM.
- **CPU & Integrated GPUs:** Integrated GPUs (Intel UHD/Iris/Arc iGPU, AMD Vega/Radeon 780M, and older GPUs) and CPU-only systems run reliably offline via `faster-whisper` (`int8`) using your physical CPU core count, with automatic `whisper.cpp` (`q8_0` / `FP16`) fallback. Settings displays an amber notice in CPU mode reminding you that `Large v3` keeps full accuracy at slower CPU speeds and that `Medium` or `Small` can be chosen for long recordings.
- **Apple Silicon (M1-M5):** Native Metal GPU acceleration on macOS via `mlx-whisper`.

## Disk Space Summary

- **CPU / Vulkan runtime (Windows & Linux):** ~2.1-2.6 GB (app + isolated Python + FFmpeg + ONNX)
- **Apple Silicon runtime (macOS):** ~3.0 GB (app + MLX runtime)
- **NVIDIA CUDA 12 runtime:** ~4.9-5.5 GB (includes cuBLAS / cuDNN libraries)
- **Default models:** ~3.1 GB (`large-v3`) + ~95 MB (English aligner) / ~317 MB (multilingual aligner)
