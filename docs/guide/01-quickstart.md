<!--
doc-meta:
  title: Quickstart Overview
  nav_title: 1. Quickstart Overview
  slug: quickstart
  keywords: start overview workflow rough cut how it works beginner file resolve analyze assemble export
  order: 1
-->

# 1. Quickstart Overview

BadWords automates roughly 80% of repetitive dialogue rough cutting locally on your computer. Instead of scrubbing through hours of audio waves by hand to slice out pauses, stumbles, and repeated takes, you review and mark your recording just like editing a text document.

Nothing is uploaded to the cloud, and your original media files or source timelines are never modified.

## Your First Rough Cut in 3 Minutes

Whether you edit inside **DaVinci Resolve** or drop local video/audio files directly into **Standalone File Mode**, the workflow follows the same four steps:

### Step 1: Pick Your Source

- **Working with local files (no editor open):** Launch BadWords, keep **Source** set to **File**, and drag your video or audio file into the drop zone.
- **Working with DaVinci Resolve (Free 21.1+ / 22+):** Open your project in DaVinci Resolve, run **Workspace -> Scripts -> BadWords Bridge** once, then open BadWords from your Desktop or Application Menu and set **Source** to **DaVinci Resolve**.
- **Working with DaVinci Resolve Studio:** Launch BadWords from **Workspace -> Scripts -> BadWords** inside Resolve (or launch BadWords directly with *External scripting using: Local* enabled in Resolve Preferences). Confirm your **Timeline Selection** and check the dialogue audio tracks (for example `A1`).

### Step 2: Analyze (or Strip Silence Only)

1. Choose the **Language** spoken in your recording (or leave the default detection prompt).
2. Optional: if you read from a written script, toggle **More accurate transcription** ON and paste or import your script (`.txt`, `.docx`, or `.pdf`) so BadWords can extract technical terms and match takes automatically.
3. Click the green **Analyze** button.
   - *Only want dead air removed from a podcast or gameplay video?* Switch to the **Silence Detection** tab at the top of the Welcome screen and click **Run Detection** to skip speech recognition completely.

> [!NOTE]
> The default **Large v3** AI model and word aligner are pre-downloaded during installation. If you choose a different model later in Settings, BadWords downloads it once into your local `models/` folder and runs completely offline from then on.

### Step 3: Review, Paint Mistakes & Tune Pauses

Once analysis finishes, your speech appears in the center transcript canvas synchronized with the interactive waveform dock at the bottom:

![BadWords Main Editor Workspace](images/03_editor_workspace.png)

1. **Filler words** (`um`, `uh`, `mhm`, and similar hesitations) are already highlighted in **1 - Red** when automatic filler marking is enabled. By default on new projects, **Red** has **Auto-Cut** enabled, so those words show a strikethrough preview and will be cut automatically.
2. **Mark mistakes and retakes:** Click or drag across bad sentences or repeated takes in the transcript:
   - Press `1` for **Red (Errors)** - mistakes, stumbles, coughs, filler words.
   - Press `2` for **Blue (Retakes)** - repeated attempts or alternate takes.
   - Press `3` for **Green (Typos)** - minor phrasing differences.
   - Press `4` for **Eraser (Clear)** - remove any highlight so the word stays in the cut.
3. **Preview the final flow:** Press <kbd>Space</kbd> to listen. With **Skip cuts** enabled in the bottom toolbar, playback jumps straight over red cuts and removed silence so you hear the final rhythm immediately.
4. **Jump anywhere instantly:** Hold <kbd>Ctrl</kbd> + Left Click on any word to jump both BadWords and the DaVinci Resolve playhead to that exact frame.
5. **Trim pauses live:** Open **Silence Detection** on the left sidebar and toggle **Detect and cut silence**. Move the sliders (`Silence threshold (dB)`, `Keep pause (s)`, `Pauses to remove (%)`) and watch the dark cut regions update in real time on the waveform.

### Step 4: Assemble or Export

- **In DaVinci Resolve mode:** Click the green **Assemble** button at the bottom of the right sidebar. BadWords builds a brand-new timeline named `<Timeline-Name> BadWords Edit 1` with frame-accurate cuts and color-coded clips, leaving your original timeline 100% untouched.
- **In Standalone File Mode:** Click the green **Export** button to save a **Final Cut Pro 7 XML (`.xml`)**, **OpenTimelineIO (`.otio`)**, **Apple FCPXML (`.fcpxml`)**, or **CMX 3600 EDL (`.edl`)** timeline for DaVinci Resolve, Premiere Pro, Final Cut Pro, or any other compatible editor.
