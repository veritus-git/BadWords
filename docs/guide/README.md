<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# BadWords User Guide (v4.2.x)

Welcome to the official BadWords User Guide. This folder is the single source of truth for both GitHub readers and the searchable manual at [badwords.dev/docs](https://badwords.dev/docs).

Whether you are cutting your first talking-head video in three minutes or configuring custom DaVinci Resolve XML rules, start at Chapter 1 and follow the workflow below.

## Chapters

1. [Quickstart Overview](01-quickstart.md) - Go from raw footage to a cut timeline in four simple stages.
2. [Installation & Setup Options](02-installation.md) - Understand the 5 installer modes (Install/Update, Repair, Move, Reset, Uninstall) and branch tip (`D`).
3. [DaVinci Resolve (Free 21.1+ & Studio)](03-davinci-resolve.md) - Connect via Lua Bridge, native IPC, Mac App Store containers, and XML vs `.drt` assembly.
4. [Welcome Screen & Standalone Files](04-standalone-files.md) - Use Transcript vs Fast Silence workspaces and drag-and-drop File Mode.
5. [AI Models & Hardware](05-ai-models-hardware.md) - Whisper models, NVIDIA CUDA, AMD/Intel Vulkan, Apple MLX, CPU fallback, and ONNX word alignment.
6. [Transcript Editor & Color Marking](06-transcript-editor.md) - Paint mistakes with Red/Blue/Green/Eraser, inline edit words, search, and manage custom markers.
7. [Script Comparison & Side-by-Side](07-script-comparison.md) - Align recordings against `.txt`/`.docx`/`.pdf` scripts or auto-detect unscripted retakes.
8. [Silence Tuning & Fillers](08-silence-and-fillers.md) - Tune `-42.0 dB` auto-normalized silence sliders in RAM and customize the filler dictionary.
9. [Waveform Timeline & Video Preview](09-waveform-and-preview.md) - Scrub at 60-144 FPS, preview cut skipping, lock edges, boost volume, and configure proxies.
10. [Assembly & Multi-NLE Export](10-assembly-and-export.md) - Configure per-color Auto-Cut, export FCP7 XML/FCPXML/OTIO/EDL, `.ogg` to `.wav` conversion, and `.bws` saves.
11. [Settings & Keyboard Shortcuts](11-settings-and-shortcuts.md) - Reference for all 9 Settings tabs, scaling (`75%-200%`), and default hotkeys.
12. [Troubleshooting & Support](12-troubleshooting-support.md) - Fix common Bridge, model download, GPU, or proxy issues and reach support.

---

Looking for under-the-hood architecture and data-flow notes? See [Technical Documentation](../technical/README.md).
