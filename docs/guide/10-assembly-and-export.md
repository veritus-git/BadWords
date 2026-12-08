<!--
doc-meta:
  title: Assembly & Multi-NLE Export
  nav_title: 10. Assembly & Multi-NLE Export
  slug: assembly-export
  keywords: assemble export xml fcp7 fcpxml otio edl bws save autosave drop frame 23.976 ogg wav mono stereo
  order: 10
-->

# 10. Assembly & Multi-NLE Export

Configure cut rules per marker color in the **Assembly** sidebar panel (or pin favorite toggles to the main Workspace panel with the star icon).

## DaVinci Resolve Assembly

- **Per-Color Rules:** Enable **Auto-Cut (`A`)** on any marker color to ripple-delete those segments automatically during **Assemble** (Red is enabled by default on new projects). Leave a color unchecked to keep those segments on the timeline as color-coded DaVinci clips (Timeline Heatmap), or use the Scissors (**Cut Now**) button to strip a color immediately.
- **Track Selection:** Expand the **Assemble** menu to include all tracks, transcription tracks only, or a custom track selection.
- **Linked FCP7 XML vs Studio `.drt`:** Assembles non-destructively into a brand-new timeline (`<Name> BadWords Edit 1`) with linked video/audio clips by default, and exact 1-channel Mono vs 2.0 Stereo track mapping.

## Standalone Multi-NLE Export & `.bws` Saves

- **Universal Formats:** Click **Export** in File Mode to generate **Final Cut Pro 7 XML (`.xml`)**, **Apple FCPXML (`.fcpxml`)**, **OpenTimelineIO (`.otio`)**, or **CMX 3600 EDL (`.edl`)** with exact rational NTSC framerates (`24000/1001`, `30000/1001`).
- **Automatic `.ogg` / `.opus` / `.wma` Conversion:** When exporting `.ogg`, `.opus`, or `.wma` sources for NLEs that do not import them reliably, BadWords offers automatic 48 kHz 24-bit `.wav` conversion.
- **Portable `.bws` Projects:** Save and reload complete sessions (transcript, audio, markers, script, and silence overrides) alongside automatic background crash recovery.
