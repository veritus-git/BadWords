<!--
doc-meta:
  title: Installation & Setup Options
  nav_title: 2. Installation & Setup Options
  slug: installation
  keywords: install setup repair move reset uninstall branch developer windows macos linux
  order: 2
-->

# 2. Installation & Setup Options

Visit the [Download page](https://badwords.dev/download), choose **Windows**, **macOS**, or **Linux**, and either paste the one-line terminal command or download the standalone installer binary. No Administrator or `sudo` permissions are required.

![BadWords Setup Wizard Options 1 through 5](../../repo/gui_setup_preview.png)

## The 5 Setup Options

Running the BadWords Setup wizard (or re-running the same installer later) gives you five maintenance and installation modes (`[1]`-`[5]`):

- **[1] Fresh Install / Update:** Deploys BadWords, isolated Python 3.12, portable FFmpeg, AI runtime dependencies (CUDA, Vulkan, Apple MLX, or CPU + ONNX aligner), and DaVinci Resolve integration scripts. When updating an existing folder, your saves, settings, and downloaded AI models stay intact.
- **[2] Repair Installation:** Re-verifies core application files, checks Python ABI packages (`PySide6`, `faster_whisper`, `av<19`, `pypdf`, `certifi`), repairs VC++ / Resolve links, and restores shortcuts without wiping your models or `.bws` saves.
- **[3] Move Installation:** Safely relocates your BadWords folder and isolated virtual environment to another directory or drive while updating shortcuts and Resolve script links.
- **[4] Reset Application:** Wipes the existing installation and caches and performs a clean reinstall into the target folder.
- **[5] Uninstall BadWords:** Cleanly removes application files, the isolated `venv`, desktop/menu shortcuts, and DaVinci Resolve script integrations (with an optional prompt for downloaded standalone Python).

> [!TIP]
> **Developer tip (Install a specific branch):** On the 5-option setup menu screen (`[1]`-`[5]`), press **`D`** on your keyboard to open the branch selector and fetch/install a specific branch directly from the GitHub repository.
