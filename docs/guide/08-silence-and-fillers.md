<!--
doc-meta:
  title: Real-Time Silence Tuning & Fillers
  nav_title: 8. Silence Tuning & Fillers
  slug: silence-fillers
  keywords: silence detection -42db padding keep pause island absorption filler words dictionary override lock
  order: 8
-->

# 8. Silence Tuning & Fillers

Dead air and vocal hesitations eat up most of your rough-cut time. BadWords gives you two dedicated left-sidebar panels (**Silence Detection** and **Filler Words**) that update cuts live without waiting for re-renders.

## Silence Detection Panel

Click the silence icon on the left sidebar to open **Silence Detection**:

![Silence Detection Sidebar Panel](images/07_silence_panel.png)

### Mode Toggles

- **Detect and cut silence:** Automatically ripple-deletes detected pauses during **Assemble** or **Export**, and previews the cuts live as dark hatched blocks on the waveform timeline.
- **Detect and mark silence:** Keeps silent pauses on your DaVinci Resolve timeline, tagging them with the **Tan** clip color for manual inspection.
- At the bottom of the panel, a live counter shows exactly how much time is being saved (for example `20 pauses cut · 0:18 removed (16%)`).

### Real-Time In-RAM Sliders (< 5 ms)

Because BadWords calibrates the silence floor automatically and pre-scans quiet segments once during analysis, dragging any slider recalculates cut boundaries directly in RAM in under 5 ms with zero disk writes during drags (zero FFmpeg waiting), keeping even multi-hour (1.5h-5h) projects responsive:

- **Auto-threshold** *(ON by default)*: Automatically calibrates the silence floor from your audio's noise floor and speech level (`P10/P85` + Silero VAD pauses) down to `-78 dB`. Turn OFF to adjust **Silence threshold (dB)** manually.
- **Silence threshold (dB)** *(manual override, default `-42.0`)*: Volume level below which audio is treated as silence when **Auto-threshold** is OFF. Lower values (e.g. `-50.0`) catch only deep silence; higher values (e.g. `-30.0`) also cut room hum or soft background noise.
- **Pauses to remove (%)** *(default `100`)*: Removes the longest pauses first until this percentage of total pause time is cut. Lower it (e.g. `70%`) to tighten pacing while keeping natural rhythm for slower speakers.
- **Min silence duration (s)** *(default `0.20`)*: Minimum pause length required to count as a cuttable silence. Prevents chopping natural micro-pauses between words.
- **Min clip duration (s)** *(default `0.00`)*: Never leaves a kept audio snippet shorter than this value between two silence cuts (keeps only the longer cut of two nearby pauses to avoid jumpy micro-cuts). Set to `0.00` to turn off.
- **Keep pause (s)** *(default `0.10`)*: Leaves this much silence around speech boundaries so words never sound rushed or clipped.
- **Island Absorption:** Tiny non-speech sounds trapped inside a pause (breaths, desk bumps, clicks, coughs) are absorbed into the surrounding silence automatically instead of creating unwanted 2-frame audio blips.

Click the `↺` button next to any parameter to revert it to default. If you manually lock or edit specific silence blocks on the [waveform timeline](09-waveform-and-preview.md), global slider changes respect those locks.

## Filler Words Panel

Click the chat/filler icon on the left sidebar to open **Filler Words**:

![Filler Words Dictionary Panel](images/05d_panel_fillers.png)

- **Built-in Multilingual Dictionary:** Pre-loaded with common hesitation sounds across languages (such as `um`, `umm`, `uh`, `uhh`, `er`, `ah`, `eh`, `mhm`, `yyy`, and more).
- **Custom Edits:** Add or remove comma-separated words directly in the text box (word counter shown below, e.g. `59 / 150 words`), click **Save** to apply, or click `↺` to restore the factory list.
- **Mark filler words automatically:** When enabled, matching filler words are automatically painted **1 - Red** right after transcription completes. Combined with **Red Auto-Cut**, filler words are scheduled for removal automatically.
