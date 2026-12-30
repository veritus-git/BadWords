<!--
doc-meta:
  title: Waveform Timeline & Video Preview
  nav_title: 9. Waveform Timeline & Video Preview
  slug: waveform-preview
  keywords: waveform playback skip cuts keep centered proxy 360p 720p 1080p threshold sync playhead volume boost c key jkl edges padlock right click
  order: 9
-->

# 9. Waveform Timeline & Video Preview

The bottom media dock gives you a 60-144 FPS NLE-style waveform timeline and a real-time video monitor so you can inspect every cut, word boundary, and pause before assembling or exporting.

![Audio Preview Controls, Video Monitor, and Waveform Timeline](images/09_audio_video_dock.png)

## Top Transport & Toolbar Controls

### Left Group
- **Timecode Pill (`01:00:00:00`):** Displays your current timeline timecode accurately synced to project frame rate.
- **Keep centered:** Smooth Catch-Playhead auto-scrolls the transcript and timeline as playback advances. If you manually scroll or pan elsewhere to inspect a distant clip, auto-scroll pauses cleanly without fighting your cursor and resumes when playback catches up.
- **Tools Pill:**
  - **Skip cuts** (left icon): When ON, pressing <kbd>Space</kbd> automatically skips over all cut words and cut silence segments so you hear the final edited pacing live.
  - **Word boundaries** (middle icon): Shows or hides individual word cut lines and labels on the zoomed waveform.
  - **Magnetic Snapping (`N`)** (magnet icon): Snaps dragged boundaries cleanly to nearby word and silence edges. Hold <kbd>Alt</kbd> or <kbd>Shift</kbd> while dragging to disable snapping temporarily.

### Center Group
- **Play / Pause (`Space`) & Skip Backward / Forward (`Left` / `Right`):** Control playback or jump in 2-second steps.
- **Seekbar & Final Duration Clock:** Scrub anywhere on the slim progress bar. The left clock shows current position (`0:08`), and the right clock (`1:38`) displays the **final edited duration** after cuts (hover it to see original duration and total seconds removed).

### Right Group
- **Zoom Pill (`-` / `Fit` / `+`):** Zoom out (<kbd>Ctrl</kbd>+<kbd>-</kbd>), fit the full timeline (<kbd>Shift</kbd>+<kbd>Z</kbd>), or zoom in (<kbd>Ctrl</kbd>+<kbd>=</kbd> or <kbd>Alt</kbd> + Mouse Wheel).
- **View Toggles Pill:** Independently show or hide the **Video Preview** monitor and the **Waveform Timeline** ribbon.
- **Speed (`0.5x` - `3.0x`):** Pitch-preserving playback speed (`J` slows/reverses shuttle, `K` resets/stops at `1.0x`, `L` speeds forward).
- **Volume Slider (`0%` - `150%`):** Includes a center tick mark at `100%` and real-time software gain boost up to `150%` for quiet raw microphone recordings.

## Interactive Waveform Editing, Edges & Padlocks

![Zoomed Waveform Timeline with Word Boundaries and Cut Regions](images/08_waveform_timeline_edges.png)

- **Playhead to Cursor (`C`):** Hold <kbd>C</kbd> while moving your mouse over the waveform to scrub the playhead smoothly right under your cursor.
- **Jump to Word (`Ctrl + Left Click`):** Clicking any word in the transcript (or double-clicking on the timeline) moves both BadWords and DaVinci Resolve's playhead to that frame.
- **Resize Dock:** Drag the top edge handle above the dock up or down to resize the waveform height (double-click to reset).
- **Drag Word & Silence Edges:** Zoom in on the waveform to drag word boundaries or silence cut edges horizontally.
- **Boundary Padlocks:** After manually adjusting a word boundary, a padlock icon appears above the edge (auto-locking after 3 seconds, or click the padlock immediately to lock/unlock). Locked word and silence blocks are protected from automatic re-calculations and silence slider updates.
- **Visual Auto-Gain & Multi-Hour Performance:** Quiet microphone tracks automatically scale visually for readability (without altering audio), and tiled cut hatching keeps zooming and panning smooth even on 1.5h-5h recordings.
- **Hidden Word Cues:** Words hidden from the transcript appear as subtle neutral dashed cues along the bottom edge of the waveform; right-click a cue to restore the word back into the transcript.
- **Right-Click Context Menu on Waveform:**
  - *On a word:* **Show '...' in transcript**, **Lock boundary** / **Unlock boundary**, **Reset boundary to BadWords default**, **Add silence block here**, **Zoom to fit (`Shift+Z`)**.
  - *On a silence block:* **Lock silence block** / **Unlock silence block**, **Keep this audio (don't cut silence)** (or **Don't mark this silence**), **Restore automatic silence**, **Reset to automatic silence**, **Remove manual silence block**.

## Video Preview Monitor & Proxy Thresholds

- **Standalone File Mode:** Plays your local video directly by default. When you load high-resolution footage (`>1080p`), a subtle bar appears at the bottom of the monitor offering **Enable proxy (360p)** (or **Hide**), with instant proxy render cancellation and automatic CPU (`libx264`) fallback if a hardware encoder fails. You can also configure automatic local proxies permanently under **Settings -> General -> Local Files Preview Proxy**:
  - **Render Local File Proxy** *(OFF by default)*
  - **Generate Proxy For:** `All videos`, `Above 720p (1080p+)`, `Above 1080p (1440p / 4K+)` *(default)*, or `Above 1440p (4K+)`.
  - **Local Proxy Resolution:** `360p (640x360)` *(default)*, `480p`, `720p`, or `1080p`.
- **DaVinci Resolve Mode:** Off by default to save resources (with a direct link to **Enable in Settings -> DaVinci Resolve**). When enabled, renders a lightweight background proxy (`0-100%` progress card with **Cancel** and **Retry render**) and cleans up temporary proxy files automatically when the session closes.
