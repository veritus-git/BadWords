# <img src="repo/banner.svg" alt="BadWords Logo" height="52" valign="middle" />&nbsp;
**Cleaner Timelines, Faster. The AI Rough Cut Studio - Built for DaVinci Resolve & Beyond.**

<br>

<p align="center">
  <img src="repo/preview.png" alt="BadWords v4 Main Editor Workspace" width="85%">
</p>

<br>

<p align="center">
  <a href="#windows"><img src="https://img.shields.io/badge/Windows-0078D6?style=for-the-badge&logo=data:image/svg%2Bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0id2hpdGUiPjxwYXRoIGQ9Ik0wIDBoMTEuMzc3djExLjM3Mkgwem0xMi42MjMgMEgyNHYxMS4zNzJIMTIuNjIzek0wIDEyLjYyM2gxMS4zNzdWMjRIMHptMTIuNjIzIDBIMjRWMjRIMTIuNjIzeiIvPjwvc3ZnPg==" alt="Windows"><img src="https://img.shields.io/badge/SUPPORTED_✅-333333?style=for-the-badge" alt="Supported"></a>
  &nbsp;&nbsp;&nbsp;&nbsp;
  <a href="#macos"><img src="https://img.shields.io/badge/macOS-000000?style=for-the-badge&logo=apple&logoColor=white" alt="macOS"><img src="https://img.shields.io/badge/SUPPORTED_✅-333333?style=for-the-badge" alt="Supported"></a>
  &nbsp;&nbsp;&nbsp;&nbsp;
  <a href="#linux-any-distro"><img src="https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux"><img src="https://img.shields.io/badge/SUPPORTED_✅-333333?style=for-the-badge" alt="Supported"></a>
</p>

<p align="center">
  <a href="#installation"><img src="https://img.shields.io/badge/INSTALLATION-333333?style=for-the-badge&logo=gnubash&logoColor=white"><img src="https://img.shields.io/badge/QUICK_SETUP-168f4d?style=for-the-badge" alt="Quick Setup"></a>
  &nbsp;&nbsp;&nbsp;&nbsp;
  <a href="docs/guide/README.md"><img src="https://img.shields.io/badge/DOCUMENTATION-333333?style=for-the-badge&logo=gitbook&logoColor=white"><img src="https://img.shields.io/badge/USER_GUIDE-168f4d?style=for-the-badge" alt="User Guide"></a>
  &nbsp;&nbsp;&nbsp;&nbsp;
  <a href="https://buymeacoffee.com/badwords" target="_blank"><img src="https://img.shields.io/badge/SUPPORT-333333?style=for-the-badge&logo=buymeacoffee&logoColor=FFFFFF"><img src="https://img.shields.io/badge/BUY_ME_A_COFFEE-168f4d?style=for-the-badge" alt="Buy Me A Coffee"></a>
</p>

<br>

> [!NOTE]
> ### BadWords v4 Status
> **BadWords v4 is now much more stable** across Windows, macOS, and Linux, though I am still actively developing it and minor bugs or rough edges can still happen.
>
> If you hit any issue, please open a [GitHub Issue](https://github.com/veritus-git/BadWords/issues), use **Settings -> Support & Feedback** inside the app, or email **[badwords.git@gmail.com](mailto:badwords.git@gmail.com)**. Real editing feedback helps me catch edge cases and keep improving BadWords.

<br>

## <img src="repo/icons/info.svg" alt="Info" width="30" height="30" valign="text-bottom"> What is it?

**BadWords** is a free, open-source **AI Rough Cut Studio** built for video editors working with dialogue-heavy footage (talking heads, tutorials, podcasts, interviews, gameplay). It integrates deeply with **DaVinci Resolve** (Free 21.1+ Lua Bridge and Studio) and also runs **100% standalone**, exporting cut timelines to **Final Cut Pro 7 XML, FCPXML, OpenTimelineIO, and EDL**.

Instead of scrubbing hours of waveforms to cut dead air, retakes, and filler words, BadWords runs local speech recognition (`faster-whisper` CUDA/CPU, `whisper.cpp` Vulkan, Apple `mlx-whisper`, plus ONNX CTC forced word alignment) on your own hardware and turns rough cutting into fast text and waveform editing. It handles roughly **80% of the repetitive cleanup**, leaving creative pacing in your hands.

## <img src="repo/icons/sparkles.svg" alt="Key Features" width="30" height="30" valign="text-bottom"> Key Features

* **True Verbatim Transcription:** Catches stutters, filler words (`um`, `uh`), and false starts with word-level timestamps, `(...)` markers for unintelligible audio, and offline **Multilingual (Experimental)** mode (NVIDIA CUDA & Apple Silicon MLX, zero extra download) alongside single-language transcription ([AI Models & Hardware](docs/guide/05-ai-models-hardware.md)).
* **Smart Script Comparison & Side-by-Side:** Paste or import `.txt`, `.docx`, or `.pdf` scripts for Compare v2.5 alignment (spoken-number matching, phonetic alignment, muted `[...]` director cues) and hotword extraction, or run language-agnostic **Standalone** retake detection ([Script Comparison](docs/guide/07-script-comparison.md)).
* **Text & Waveform Rough Cutting:** Paint words with **Red** (errors), **Blue** (retakes), **Green** (typos), **Eraser**, or custom markers using Text Selection, Marquee Box, or Brush. Non-destructively hide transcript words (keeps audio intact, with inter-word restore markers), export or copy clean kept-only `.txt`, and fine-tune word edges and padlocks smoothly even on multi-hour (1.5h-5h) edits ([Transcript Editor](docs/guide/06-transcript-editor.md)).
* **Live In-RAM Silence Tuning & Preview:** Adaptive **Auto-threshold** (P10/P85 + Silero VAD calibration down to `-78 dB`, with manual dB override) and zero-disk-write live silence sliders with island absorption, paired with real-time **Skip cuts** audio/video preview and **Fast Silence** mode ([Silence Tuning & Fillers](docs/guide/08-silence-and-fillers.md)).
* **100% Local, Private & Non-Destructive:** Zero cloud uploads or subscriptions. Every **Assemble** creates a brand-new linked timeline copy without touching source media ([Assembly & Multi-NLE Export](docs/guide/10-assembly-and-export.md)).

## <img src="repo/icons/workflow.svg" alt="How it works" width="30" height="30" valign="text-bottom"> How it works

1. **Pick a Source:** Connect to an open DaVinci Resolve timeline and choose dialogue audio tracks, or drop local video/audio files into **Standalone File Mode**.
2. **Analyze or Fast Silence:** Run local AI transcription (or strip dead air instantly with **Fast Silence**).
3. **Review & Refine:** Color-mark mistakes (`1`-`4`), compare against your script, tune silence sliders, and preview cuts on the waveform with **Skip cuts**.
4. **Assemble or Export:** Build a new linked timeline inside DaVinci Resolve or export `.xml` / `.fcpxml` / `.otio` / `.edl` for Premiere Pro, Final Cut Pro, or other NLEs.

<p align="center">
  <img src="repo/heatmap_preview.png" alt="BadWords Script Comparison and Color Markers Workspace" width="85%">
</p>

## <img src="repo/icons/circle-check.svg" alt="Documentation" width="30" height="30" valign="text-bottom"> Documentation

* **Online Documentation:** [badwords.dev/docs](https://badwords.dev/docs) - Full user guide with search on the BadWords website.
* **GitHub User Guide:** [docs/guide/README.md](docs/guide/README.md) - Step-by-step quickstart and complete reference for every panel, mode, and setting.
* **Technical Overview:** [docs/technical/README.md](docs/technical/README.md) - Architecture, 3-zone layout, ASR v2 pipeline, and DaVinci Resolve IPC notes.

---

<a id="installation"></a>
## <img src="repo/icons/wrench.svg" alt="Installation & Setup" width="30" height="30" valign="text-bottom"> Installation & Setup

BadWords uses a unified cross-platform setup wizard built in Rust that installs portable Python 3.12, FFmpeg, AI runtime dependencies, and DaVinci Resolve scripts into your user folder with **zero admin or `sudo` privileges required**.

### <img src="repo/icons/download.svg" alt="Installation Process" width="24" height="24" valign="text-bottom"> Quick Setup Steps

1. Run the terminal command for your OS below (or download the standalone installer binary from [Releases](https://github.com/veritus-git/BadWords/releases/latest)).
2. Press `Enter` past the welcome screen and select **`1` (Fresh Install / Update)**.
3. Confirm the install directory and wait for the setup to finish.

<p align="center">
  <img src="repo/gui_setup_preview.png" alt="BadWords GUI Setup Preview" width="70%">
</p>

> [!NOTE]
> The same installer also provides **Repair (`2`)**, **Move (`3`)**, **Reset (`4`)**, and **Uninstall (`5`)**. See [Installation & Setup Options](docs/guide/02-installation.md) for details on all 5 modes.

> [!NOTE]
> ### Security Notice (Windows Smart App Control, SmartScreen & macOS Gatekeeper)
> BadWords is free and open-source without an expensive commercial code-signing certificate, so security filters like **Windows 11 Smart App Control**, **Windows SmartScreen**, or **macOS Gatekeeper** may flag the compiled `.exe` binaries (`badwords-setup-windows.exe` / `BadWords.exe`).
>
> - **Windows 11 Smart App Control (On):** Right-clicking -> *Unblock* does **not** bypass Smart App Control. Use the **PowerShell command** below instead - it detects Smart App Control automatically, skips unsigned `.exe` binaries, runs the identical Terminal Setup via official signed Python 3.12, and creates Desktop/Start Menu shortcuts using signed `pythonw.exe`:
>
> <p align="center">
>   <img src="repo/sac_notice.png" alt="Security Fallback Notice" width="70%">
> </p>
>
> - **Checksum & Provenance Verification:** Release binaries are built directly on GitHub Actions from this public repository, with official **`SHA256SUMS.txt`** checksums and GitHub build provenance attestations published alongside releases.

### <img src="repo/icons/terminal.svg" alt="Terminal Setup" width="24" height="24" valign="text-bottom"> Fallback: Terminal Setup

If your system blocks the graphical window, the terminal setup offers **100% of the exact same features and tools**:

<p align="center">
  <img src="repo/cli_setup_preview.png" alt="Terminal Setup Preview" width="65%">
</p>

<a id="automated-setup-commands"></a>
### <img src="repo/icons/terminal.svg" alt="Option 1" width="24" height="24" valign="text-bottom"> Option 1: Terminal Commands (Recommended)

#### <img src="repo/icons/windows.svg" alt="Windows" width="20" height="20" valign="text-bottom"> Windows
Open **PowerShell**, paste, and press **Enter**:

```powershell
irm "https://badwords.dev/raw/windows" | iex
```

#### <img src="repo/icons/apple.svg" alt="macOS" width="20" height="20" valign="text-bottom"> macOS
Open **Terminal** (`Cmd + Space` -> Terminal), paste, and press **Enter**:

```bash
curl -fsSL "https://badwords.dev/raw/mac" | bash
```

#### <img src="repo/icons/linux.svg" alt="Linux" width="20" height="20" valign="text-bottom"> Linux (Any Distro)
Open your terminal, paste, and press **Enter**:

```bash
curl -fsSL "https://badwords.dev/raw/linux" | bash
```

### <img src="repo/icons/package.svg" alt="Option 2" width="24" height="24" valign="text-bottom"> Option 2: Direct Installer Download

Download the standalone binary from the [Releases page](https://github.com/veritus-git/BadWords/releases/latest) (or [badwords.dev/download](https://badwords.dev/download)):
* **Windows:** Run `badwords-setup-windows.exe` (if SmartScreen warns: right-click -> **Properties** -> **Unblock** -> **Apply**; if **Smart App Control** blocks it, use the PowerShell command in Option 1 above instead). You can verify binary hashes against `SHA256SUMS.txt` on the Releases page.
* **macOS:** Run `xattr -d com.apple.quarantine badwords-setup-macos && chmod +x badwords-setup-macos && ./badwords-setup-macos`.
* **Linux:** Run `chmod +x badwords-setup-linux && ./badwords-setup-linux`.

### <img src="repo/icons/shield-check.svg" alt="Safe" width="24" height="24" valign="text-bottom"> Why these terminal commands are safe
* **Zero System Interference:** Runs completely inside your user folder without `sudo` or Administrator rights.
* **Transparent Scripts:** Each command runs the plain-text bootstrap script hosted right in `setupfiles/` in this repository.

---

## <img src="repo/icons/launch.svg" alt="Launching" width="30" height="30" valign="text-bottom"> Launching & Compatibility

* **Standalone File Mode:** Open BadWords from your Desktop or Application Menu, drop local video/audio files, and export FCP7 XML, FCPXML, OTIO, or EDL ([Welcome Screen & Standalone Files](docs/guide/04-standalone-files.md)).
* **DaVinci Resolve Free 21.1+ / 22+:** Open your project, run **Workspace -> Scripts -> BadWords Bridge** once per Resolve session, then launch BadWords from your Desktop or Application Menu ([DaVinci Resolve Guide](docs/guide/03-davinci-resolve.md)).
* **DaVinci Resolve Studio:** Launch via **Workspace -> Scripts -> BadWords** inside Resolve, or from Desktop with *Preferences -> System -> General -> External scripting using: Local*.
* **FCP7 XML vs Studio `.drt`:** FCP7 XML is the default assembly pipeline so cut audio and video clips stay linked; Studio users can still switch to `.drt` in Settings when Color/Fusion node preservation is needed ([Assembly & Multi-NLE Export](docs/guide/10-assembly-and-export.md)).

---

## <img src="repo/icons/list-checks.svg" alt="Requirements" width="30" height="30" valign="text-bottom"> Requirements

* **NLE / Export:** DaVinci Resolve (Free or Studio, including Mac App Store), or standalone export to Premiere Pro, Final Cut Pro, and any XML/OTIO/EDL editor.
* **Hardware Acceleration (ASR v2 + ONNX Forced Alignment):**
  * **NVIDIA GPU:** CUDA 12 via `faster-whisper` (driver >= 525, >= 6 GB VRAM recommended for `large-v3`).
  * **AMD Radeon / Intel Arc (Discrete GPU >= 6 GB VRAM):** Vulkan GPU acceleration via `whisper.cpp` (`FP16` / `q8_0`) on Windows and Linux.
  * **CPU / Integrated GPUs:** Local CPU execution via `faster-whisper` (`int8`) with `whisper.cpp` (`q8_0` / `FP16`) fallback (8 GB RAM minimum).
  * **macOS Apple Silicon (M1-M5):** Native Metal acceleration via `mlx-whisper`.
  * **Word Alignment & VAD:** Silero VAD v6 + local ONNX CTC forced aligner (`wav2vec2` EN ~95 MB / `MMS-FA` multilingual ~317 MB).
* **Disk Space:** ~2.1-2.6 GB (CPU/Vulkan), ~3.0 GB (Apple Silicon), or ~4.9-5.5 GB (NVIDIA CUDA 12), plus ~3 GB for the default `large-v3` model and ONNX word aligner (~95-320 MB) installed during setup (and ~0.5-1.6 GB extra if you download `large-v3-turbo` or other optional models).

---

## <img src="repo/icons/user.svg" alt="About Me" width="30" height="30" valign="text-bottom"> A little about me & the project

Hi! I am Simon, the 18-year-old solo developer behind BadWords. This project started completely randomly - it wasn't planned, and it wasn't even supposed to leave my computer, yet it grew into the biggest and most advanced project I have ever built.

While working on it, I realized it could be useful not just for my own edits, but for many other creators too, so I decided to release it for everyone. BadWords is still actively developed and constantly improving. If you ever run into bugs or edge cases, feel free to open an Issue or contact me directly - simply using BadWords and sharing feedback helps me keep making it better :)

**Support the Project!**
If BadWords saved you some time on your edits, consider buying me a coffee. It helps me maintain and improve the project between school and life!

<a href="https://buymeacoffee.com/BadWords" target="_blank"><img src="https://img.buymeacoffee.com/button-api/?text=Bribe%20me%20with%20coffee&emoji=%E2%98%95&slug=BadWords&button_colour=0b8e46&font_colour=ffffff&font_family=Inter&outline_colour=ffffff&coffee_colour=FFFFFF" alt="Bribe Me With Coffee" height="50px"/></a>

---

## <img src="repo/icons/users.svg" alt="Contribute & Contact" width="30" height="30" valign="text-bottom"> Contribute & Contact

This is an open-source project. Feel free to open issues or pull requests to improve the tool!

[![YouTube](https://img.shields.io/badge/YouTube-FF0000?style=for-the-badge&logo=youtube&logoColor=white)](https://www.youtube.com/@badwordsapp)
[![TikTok](https://img.shields.io/badge/TikTok-000000?style=for-the-badge&logo=tiktok&logoColor=white)](https://www.tiktok.com/@badwords)
[![Reddit](https://img.shields.io/badge/Reddit-FF4500?style=for-the-badge&logo=reddit&logoColor=white)](https://www.reddit.com/r/badwordsapp)
[![Email](https://img.shields.io/badge/Email-D14836?style=for-the-badge&logo=gmail&logoColor=white)](mailto:badwords.git@gmail.com)

[License (MIT)](LICENSE)
*Note: This tool is not affiliated with Blackmagic Design. Use at your own risk.*
