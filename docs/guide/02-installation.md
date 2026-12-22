<!--
doc-meta:
  title: Installation & Setup Options
  nav_title: 2. Installation & Setup Options
  slug: installation
  keywords: install setup update repair move reset uninstall branch developer windows macos linux smartscreen gatekeeper
  order: 2
-->

# 2. Installation & Setup Options

BadWords uses a unified, cross-platform setup wizard for **Windows**, **macOS**, and **Linux** that installs an isolated Python 3.12 runtime, portable FFmpeg, local AI dependencies, and DaVinci Resolve integration scripts inside your user folder. No Administrator or `sudo` permissions are required.

To download the installer or copy the setup command for your operating system, visit the [Download page](https://badwords.dev/download).

![BadWords Setup Wizard Options 1 through 5](images/gui_setup_preview.png)

## The 5 Setup Options

Whether you are installing BadWords for the first time or re-running the setup tool later for maintenance, the setup screen offers five numbered choices (`[1]`-`[5]`):

- **[1] Fresh Install / Update:** Installs BadWords into your chosen folder (or updates an existing installation in place). Sets up the isolated Python 3.12 virtual environment, FFmpeg, hardware-matched AI runtime (NVIDIA CUDA, AMD/Intel Vulkan, Apple MLX, or CPU + ONNX aligner), desktop/menu shortcuts, DaVinci Resolve scripts, and pre-downloads the default `large-v3` model and aligners. Your existing settings, `.bws` projects, and cached models are preserved during updates.
- **[2] Repair Installation:** Re-verifies core application files, checks Python ABI packages (`PySide6`, `faster_whisper`, `av<19`, `pypdf`, `certifi`), checks Windows Visual C++ Redistributable (`msvcp140.dll`), repairs DaVinci Resolve script links, and restores shortcuts without wiping your downloaded models or `.bws` saves.
- **[3] Move Installation:** Safely relocates your BadWords folder and isolated virtual environment to a different directory or drive while automatically updating desktop shortcuts and DaVinci Resolve script paths.
- **[4] Reset Application:** Wipes the existing installation and local caches and performs a clean reinstall into the target folder.
- **[5] Uninstall BadWords:** Cleanly removes application files, the isolated `venv`, desktop/menu shortcuts, and DaVinci Resolve script integrations (with an optional prompt for the standalone Python runtime if you no longer need it).

> [!TIP]
> **Developer tip (Install a specific branch):** On the 5-option setup menu screen (`[1]`-`[5]`), press **`D`** on your keyboard to open the branch selector and download/install a specific branch directly from the GitHub repository.

## Graphical vs Terminal Setup & Security Prompts

Because BadWords is free and open-source without a paid commercial code-signing certificate, operating system filters can occasionally flag the compiled `.exe` binaries (`badwords-setup-windows.exe` and `BadWords.exe`):

- **Windows 11 Smart App Control (On):** Smart App Control blocks unsigned `.exe` binaries even if you click *Unblock* in File Properties. Use the **PowerShell setup option** on the [Download page](https://badwords.dev/download) instead - the bootstrapper detects Smart App Control automatically, skips unsigned `.exe` files, runs the identical terminal wizard (`[1]`-`[5]`) inside official signed Python 3.12, and configures Desktop and Start Menu shortcuts via signed `pythonw.exe`.
- **Windows SmartScreen:** If you downloaded `badwords-setup-windows.exe` manually and SmartScreen warns you, right-click the file -> **Properties** -> check **Unblock** -> **Apply** (or click **More info -> Run anyway**).
- **Checksum & Provenance Verification:** Official release binaries are built automatically on GitHub Actions from the public repository. Verify file hashes against `SHA256SUMS.txt` and GitHub build provenance attestations on the [Releases page](https://github.com/veritus-git/BadWords/releases/latest).
- **macOS Gatekeeper:** When launching a manually downloaded binary, clear the quarantine attribute first in Terminal (`xattr -d com.apple.quarantine badwords-setup-macos && chmod +x badwords-setup-macos && ./badwords-setup-macos`).
- **Pre-downloading Models:** Near the end of installation, the wizard pre-downloads the default `large-v3` model and ONNX word aligner (~3.2 GB). You can click **Skip (download later)** if you are on a limited connection and let BadWords download them on your first analysis instead.
