<!--
doc-meta:
  title: Welcome Screen & Standalone Files
  nav_title: 4. Welcome Screen & Standalone Files
  slug: welcome-workspaces
  keywords: welcome screen standalone file mode drop zone queue fast silence bws import more accurate script
  order: 4
-->

# 4. Welcome Screen & Standalone Files

When you launch BadWords, the **Welcome Screen** gives you two top workspace tabs (**Transcript** and **Silence Detection**) and lets you switch smoothly between **File** mode and **DaVinci Resolve** mode.

![BadWords Welcome Screen in Standalone File Mode](images/01_welcome_file_mode.png)

## Top Workspace Tabs

### 1. Transcript Workspace (Full AI Rough Cutting)

Use this tab for dialogue videos, tutorials, interviews, and scripted takes where you want verbatim speech-to-text, filler detection, script matching, and word-level cutting:

- **Source:** Choose **File** to edit local video/audio files without opening any NLE, or **DaVinci Resolve** to pull directly from an open Resolve project. Hover or click the `(i)` icon next to **Source** to inspect detected Resolve edition status (Free / Studio / Mac App Store).
- **Language:** Pick the spoken language of your recording from the searchable dropdown (supports 60+ languages with verbatim prompts that preserve filler sounds and stutters). On **NVIDIA CUDA** and **Apple Silicon (MLX)** GPUs, an offline **Multilingual (Experimental)** mode is also available (zero extra download; pick the less frequent language as **Fallback language**). For single-language audio, selecting that language directly is strongly recommended.
- **More accurate transcription:** Toggle this ON to expand a script box right on the Welcome screen. Paste text or click **Import Script** (`.txt`, `.docx`, or `.pdf`) before clicking **Analyze**. BadWords extracts unique technical terms, names, and paths as Whisper hotwords and automatically runs [Script Comparison](07-script-comparison.md) as soon as transcription finishes.
- **Import Project:** Load an existing `.bws` project archive to resume editing, adjust silence sliders, or export again without re-transcribing.
- **Analyze:** Starts audio extraction, local AI transcription, and initial silence detection, then opens the main editor.

### 2. Silence Detection (Fast Silence Mode)

Click **Silence Detection** in the top switcher when you only want to strip dead air with zero speech recognition (ideal for podcasts, gaming clips, music-heavy edits, or long multi-hour recordings).

![Welcome Screen in Fast Silence Mode](images/01b_welcome_fast_silence.png)

- **Auto-threshold:** ON by default. Calibrates the silence threshold automatically from your recording's noise floor and speech level down to `-78 dB`, dimming the manual dB input. Turn it OFF to set a manual threshold such as `-42.0 dB`.
- **Silence threshold (dB):** Manual volume floor used when **Auto-threshold** is OFF (default `-42.0`). Click the reset icon `↺` to restore default.
- **Padding (s):** Safety margin kept around speech edges so word starts and trailing consonants are never clipped (default `0.1`).
- **Min silence duration (s):** Minimum pause length required before a gap is marked as silence (default `0.2`).
- **In DaVinci Resolve mode:** Choose between **Cut silence directly** (ripple-deletes pauses on a brand-new timeline) or **Mark silence with color** (keeps clips intact and tags quiet gaps with **Tan** clip color in Resolve). Clicking **Run Detection** builds `<Timeline-Name> BadWords Edit 1` immediately.
- **In Standalone File mode:** Clicking **Run Detection** opens the full interactive [Waveform Timeline & Video Preview](09-waveform-and-preview.md) editor in seconds (without transcription) so you can tune silence sliders live in RAM, lock or keep individual pauses, preview with **Skip cuts**, and export cleanly.

## Standalone File Mode Queue

When **Source** is set to **File**, the drop zone lets you work completely independently of DaVinci Resolve:

- **Supported Formats:** `MP4`, `MOV`, `MKV`, `AVI`, `WEBM`, `M4V`, `WAV`, `MP3`, `FLAC`, `M4A`, `AAC`, `OGG`, `OPUS`, and `WMA`.
- **Single or Multi-File Queue:** Drag and drop one file or multiple clips into the box (or click **or click to browse disk**). When files are queued, you can click **Add** to append more clips sequentially, remove individual items with the `×` button, or click **Clear** to start over.
- **Mixed Frame Rates & Resolutions:** BadWords probes every queued clip and preserves source frame rates and audio track layouts when exporting your final timeline via the [Export Dialog](10-assembly-and-export.md).
- **Non-Destructive:** Your source files on disk are never modified or overwritten. Temporary preview proxies (if enabled) are cleaned up automatically when the session closes.

At the bottom-left corner of the Welcome Screen, click the **Settings** gear icon (or press <kbd>Escape</kbd>) anytime to configure scaling, AI models, shortcuts, and proxy thresholds. Next to it at the bottom-center, once at least one session has been completed, sits a discreet **Local Usage Stats** pill showing total audio processed, sessions, and estimated tokens stored locally in `user.json` (click it to open **Settings -> About & Privacy**).
