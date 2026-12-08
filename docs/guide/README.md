<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# BadWords User Guide (v4.2.x)

Welcome to the official BadWords User Guide. This folder is the single source of truth for both GitHub readers and the searchable manual at [badwords.dev/docs](https://badwords.dev/docs).

Every chapter starts with practical, everyday steps in plain English and then covers every button, panel, shortcut, and setting in detail. If you are new to BadWords, start at Chapter 1 to finish your first rough cut in about three minutes.

## Chapters

1. [Quickstart Overview](01-quickstart.md) - Go from raw footage to a clean rough cut in minutes (File Mode and DaVinci Resolve).
2. [Installation & Setup Options](02-installation.md) - The 5 installer modes (`[1]`-`[5]`), security prompts, and the developer branch key (`D`).
3. [DaVinci Resolve (Free 21.1+ & Studio)](03-davinci-resolve.md) - Lua Bridge, Studio IPC, Mac App Store containers, XML vs `.drt`, and timeline proxies.
4. [Welcome Screen & Standalone Files](04-standalone-files.md) - Transcript vs Silence Detection tabs, multi-file queue, and importing `.bws` projects.
5. [AI Models & Hardware](05-ai-models-hardware.md) - Whisper models, NVIDIA CUDA, AMD/Intel Vulkan, Apple MLX, CPU fallback, and ONNX alignment.
6. [Transcript Editor & Color Marking](06-transcript-editor.md) - Color markers, LMB/RMB selection modes, inline word editing, search, and custom markers.
7. [Script Comparison & Side-by-Side](07-script-comparison.md) - Aligning takes against `.txt`/`.docx`/`.pdf` scripts, Side-by-Side view, and Standalone Analysis.
8. [Silence Tuning & Fillers](08-silence-and-fillers.md) - Auto-normalized `-42.0 dB` sliders in RAM, island absorption, and the filler dictionary.
9. [Waveform Timeline & Video Preview](09-waveform-and-preview.md) - Skip cuts, Keep centered, hold `C`, `0-150%` volume boost, word edge locks, and preview proxies.
10. [Assembly & Multi-NLE Export](10-assembly-and-export.md) - Auto-Cut rules, Cut Now scissors, FCP7 XML/FCPXML/OTIO/EDL, `.ogg` to `.wav`, and `.bws` saves.
11. [Settings & Keyboard Shortcuts](11-settings-and-shortcuts.md) - Full reference for all 9 Settings tabs, Basic vs Advanced view, UI scaling, and default shortcuts.
12. [Troubleshooting & Support](12-troubleshooting-support.md) - Fixes for Resolve Bridge, model downloads, VC++/FFmpeg/CUDA errors, and sending logs.

---

Looking for under-the-hood architecture and data-flow notes? See [Technical Documentation](../technical/README.md).
