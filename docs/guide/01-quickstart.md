<!--
doc-meta:
  title: Quickstart Overview
  nav_title: 1. Quickstart Overview
  slug: quickstart
  keywords: start overview workflow rough cut how it works beginner
  order: 1
-->

# 1. Quickstart Overview

BadWords automates roughly 80% of repetitive dialogue rough cutting locally on your own computer. Instead of scrubbing hours of audio waveforms by hand, you edit dialogue like a text document in four clean stages:

1. **Pick a Source:** Drop local video or audio files in [Standalone File Mode](04-standalone-files.md), or connect to an open [DaVinci Resolve](03-davinci-resolve.md) timeline and select your dialogue audio tracks.
2. **Transcribe or Fast Silence:** Click **Analyze** to run local AI transcription (CUDA, Vulkan, Apple MLX, or CPU), or switch to the **Silence Detection** tab to strip dead air in seconds without speech recognition.
3. **Review & Tune:** Mark mistakes or retakes by selecting words (`1`-`4`), optionally align against a reference script (`.txt`, `.docx`, or `.pdf`), and tune [silence sliders](08-silence-and-fillers.md) live in RAM while previewing cuts on the [waveform timeline](09-waveform-and-preview.md).
4. **Assemble or Export:** Build a brand-new DaVinci Resolve timeline with linked clips, or export FCP7 XML, Apple FCPXML, OpenTimelineIO (`.otio`), or CMX 3600 EDL for Adobe Premiere Pro, Final Cut Pro, and other NLEs.

> [!NOTE]
> **Non-destructive by design:** BadWords never overwrites your source media or your original DaVinci Resolve timeline. Every **Assemble** action creates a fresh timeline copy.

![BadWords Main Editor Workspace](../../repo/preview.png)
