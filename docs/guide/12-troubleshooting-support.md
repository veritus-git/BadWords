<!--
doc-meta:
  title: Troubleshooting & Support
  nav_title: 12. Troubleshooting & Support
  slug: troubleshooting
  keywords: troubleshooting bug support reddit buy me a coffee contact email issues cuda cublas bridge crash vcpp ffmpeg wayland edl
  order: 12
-->

# 12. Troubleshooting & Support

Quick solutions for the most common setup, DaVinci Resolve, hardware, and playback issues in BadWords v4.2.x.

## DaVinci Resolve Connection & Export Issues

- **DaVinci Resolve Free 21.1+ shows "DaVinci Resolve not connected":**
  Open your project in DaVinci Resolve first, then run **Workspace -> Scripts -> BadWords Bridge** once per Resolve session. Leave Resolve open and switch **Source** in BadWords to **DaVinci Resolve** (or click the **Reconnect** refresh arrow).
- **DaVinci Resolve Studio desktop launch won't connect:**
  In Resolve, check **Preferences -> System -> General -> External scripting using** is set to **Local**, then restart DaVinci Resolve. You can also launch directly inside Resolve via **Workspace -> Scripts -> BadWords**.
- **Clips show Offline or fail to import when exporting `.ogg`, `.opus`, or `.wma` audio:**
  DaVinci Resolve and Premiere Pro do not natively accept `.ogg` / `.opus` / `.wma` inside imported XML/OTIO timelines. Make sure **Convert unsupported audio to `.wav` for NLE** is turned ON in the [Export Timeline](10-assembly-and-export.md) dialog.
- **Audio-only `.edl` rejected by DaVinci Resolve:**
  CMX 3600 EDL requires a video track in DaVinci Resolve. Use **Final Cut Pro 7 XML (`.xml`)** or **OpenTimelineIO (`.otio`)** for audio-only projects.

## Setup, AI Models & Hardware Issues

- **Model download fails or stalls:**
  Verify you are online, ensure firewall or antivirus software is not blocking BadWords or Hugging Face, and confirm at least ~5 GB of free disk space in your install folder. You can also re-run the BadWords Setup wizard and choose **[2] Repair Installation** (see [Installation & Setup Options](02-installation.md)).
- **Windows startup fails with missing Visual C++ (`msvcp140.dll` / `vcruntime140_1.dll`):**
  On a fresh Windows installation, install or repair **Microsoft Visual C++ 2015-2022 Redistributable (x64)** (or run Setup option **[2] Repair Installation**).
- **Linux error about missing or broken `ffmpeg`:**
  Install FFmpeg through your distribution package manager (for example `sudo apt install ffmpeg`, `sudo dnf install ffmpeg`, or `sudo pacman -S ffmpeg`) or run **[2] Repair Installation**.
- **NVIDIA CUDA not active:**
  Ensure your NVIDIA driver is version `525` or newer. On systems without a supported discrete NVIDIA/Vulkan/Apple GPU, BadWords falls back cleanly to CPU mode (`faster-whisper` `int8`) without losing features.
- **"Not enough free RAM" warning (`LowMemoryError`):**
  Close heavy background apps (browsers, unused timelines) or pick a lighter model such as **Large v3 Turbo**, **Medium**, or **Small** under **Settings -> AI Engine**.

## Preview & Window Behavior

- **Stuttering 4K/8K preview in Standalone File Mode:**
  Open **Settings -> General -> Local Files Preview Proxy**, turn **Render Local File Proxy** ON, and keep **Generate Proxy For** at `Above 1080p` (or lower it to `Above 720p` / `All videos` with `360p` proxy resolution).
- **"Always on top" ignored on Linux Wayland:**
  Wayland compositors often block apps from forcing top-most status. Right-click the BadWords titlebar or taskbar button and enable **Keep Above Others**.

## Reporting a Bug & Supporting BadWords

> [!NOTE]
> **Direct Support & Community:**
> - **In-app Bug Report:** Open **Settings -> Support & Feedback** to send scrubbed diagnostic logs (personal paths, usernames, and filenames removed automatically) and up to 5 screenshots straight to me.
> - **GitHub Issues:** [github.com/veritus-git/BadWords/issues](https://github.com/veritus-git/BadWords/issues)
> - **Community:** [r/badwordsapp](https://www.reddit.com/r/badwordsapp)
> - **Email:** [badwords.git@gmail.com](mailto:badwords.git@gmail.com)
> - **Support Development:** [Buy Me a Coffee](https://buymeacoffee.com/badwords)
