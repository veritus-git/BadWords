<!--
doc-meta:
  title: Assembly & Multi-NLE Export
  nav_title: 10. Assembly & Multi-NLE Export
  slug: assembly-export
  keywords: assemble export xml fcp7 fcpxml otio edl bws save autosave ogg wav mono stereo cut now auto-cut tracks
  order: 10
-->

# 10. Assembly & Multi-NLE Export

Once your transcript and silence cuts look right, use the **Assembly** panel, the **Assemble / Export** action button, and the top **Project / Version** menus to deliver your final timeline.

## Assembly Options Panel (Right Sidebar)

![Assembly Options Sidebar Panel](images/05b_panel_assembly.png)

### Global Display & Inaudible Rules

- **Show inaudible fragments:**
  - *OFF:* Hides `(...)` tokens in the editor so surrounding words and cuts absorb their duration smoothly.
  - *ON:* Displays `(...)` tokens inline in the transcript and waveform so you can inspect or transcribe them manually.
- **Mark inaudible fragments:** Tags `(...)` regions with the **Chocolate** clip color when assembled in DaVinci Resolve.
- **Show detected typos:** Toggles **Green** highlights produced by [Script Comparison](07-script-comparison.md) without affecting manual markings.

### Per-Color Cut Rules (`A`, Scissors & Star `★`)

- **Auto-Cut (`A`):** Click the circle `A` button next to any color (Red, Blue, Green, or custom markers) to toggle automatic removal. When green/active, every segment painted with that color is **ripple-deleted** when you click **Assemble** or **Export**. (**Red** has Auto-Cut enabled by default on new projects.) When `A` is OFF, marked segments stay on the timeline as color-coded DaVinci Resolve clips (**Timeline Heatmap**) for visual review.
- **Cut Now (Scissors, DaVinci Resolve mode):** Available when connected to DaVinci Resolve. Immediately cuts all clips of that color from either the **Current Timeline** or a **New Timeline** (great if you first assembled with colors intact to verify them inside Resolve and now want to strip a color in one click).
- **Pin to Favorites (`★`):** Pins any toggle or color Auto-Cut row directly into the **Workspace & Markers** tab under **Pinned Favorites**.

## Assembling in DaVinci Resolve

Click the green **Assemble** button at the bottom of the **Workspace & Markers** panel to create `<Timeline-Name> BadWords Edit 1` non-destructively.

Click the small arrow on the **Assemble** button to customize which tracks are copied into the new timeline:

- **Audio Tracks:** `All tracks` (default), `Only transcription tracks`, or `Custom selection`.
- **Video Tracks:** `All tracks` (default), `No tracks` (audio-only), or `Custom selection`.

## Standalone Multi-NLE Export (`Export Timeline`)

In Standalone File Mode, clicking **Export** opens the **Export Timeline** dialog:

![Export Timeline Dialog with OGG to WAV Auto-Conversion](images/10_export_dialog_ogg.png)

- **Export format:**
  - **Final Cut Pro 7 XML (`.xml`)** *(Recommended)*: Universal timeline interchange for DaVinci Resolve, Adobe Premiere Pro, and compatible editors. Supports full A/V clip linking, multi-track expansion, mixed media, and exact rational NTSC frame rates (`24000/1001`, `30000/1001`, `60000/1001`).
  - **OpenTimelineIO (`.otio`)**: Modern open timeline format supporting all tracks and media (note: OTIO v1.0 does not define native cross-track clip linking).
  - **Apple FCPXML (`.fcpxml`)**: Dedicated format for Final Cut Pro (when importing standalone `.wav` clips into DaVinci Resolve via FCPXML, pre-import the audio into the Media Pool if needed).
  - **CMX 3600 EDL (`.edl`)**: Legacy linear tape format (limited to 1 video track and stereo audio; not supported by Resolve for audio-only projects).
- **Sequence name, frame rate & resolution:** Defaults automatically from your source video clips (or lets you override to `1920x1080`, `3840x2160`, `Vertical / Shorts 9:16`, `2560x1440`, or `1280x720`).
- **Preserve original audio tracks (A1, A2...):** When ON, preserves discrete 1-channel Mono tracks (`A1`, `A2`, `A3`...) separately. When OFF, mixes audio channels down into a clean 2.0 Stereo pair (`A1-A2`).
- **Convert unsupported audio to `.wav` for NLE:** Because DaVinci Resolve and Premiere Pro reject or mark `.ogg`, `.opus`, and `.wma` sources as Offline, keeping this toggle ON automatically renders compatible 48 kHz 24-bit PCM `.wav` copies next to your exported timeline and relinks every cut in the XML/OTIO file automatically.
- **Save location:** Choose your output folder via **Browse...** (BadWords remembers your export format, resolution, toggles, and destination folder across sessions).

## Top Titlebar Menus, `.bws` Projects & AutoSave

![BadWords Top Titlebar Project, Transcript, and Version Menus](images/10b_titlebar_project.png)

- **Project:** **Export Project** saves a portable `.bws` archive (transcript, timestamps, audio preview file, manual markers, Auto-Cut rules, script text, and silence overrides). **Import Project** restores any `.bws` archive later.
- **Transcript:** **Export as `.txt`**, **Export kept text as `.txt`** (omits cut words), **Copy to clipboard**, **Copy kept text**, **Hidden words (N)...**, and **Show hidden word markers**.
- **Version:** Tracks every edit iteration (`Original`, `BadWords Edit 1`, `BadWords Edit 2`...) so you can switch back to earlier marker states anytime (and automatically sync Resolve's active timeline when enabled).
- **Center Source Indicator:** Always shows your exact `Source Timeline` / file name and `Tracks` used for transcription.
- **AutoSave & Crash Recovery:** BadWords saves session progress silently in the background; if your OS or NLE closes unexpectedly, BadWords offers one-click **Restore** on the next launch.
