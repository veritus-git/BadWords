<!--
doc-meta:
  title: Waveform Timeline & Video Preview
  nav_title: 9. Waveform Timeline & Video Preview
  slug: waveform-preview
  keywords: waveform playback cut skipping proxy 360p sync playhead keep centered volume boost c key jkl edges padlock
  order: 9
-->

# 9. Waveform Timeline & Video Preview

The bottom dock combines an interactive NLE-style waveform timeline with a real-time video monitor so you can verify pacing and word boundaries before assembling.

## Playback, Skip Cuts & Navigation

- **Real-Time Cut Skipping:** Press <kbd>Space</kbd> to play with **Skip cuts** active - playback jumps cleanly over red/cut regions and dead air so you hear the final edit flow before exporting.
- **Catch-Playhead (`Keep centered`):** Automatically scrolls pages cleanly while staying out of your way if you manually pan elsewhere on the timeline.
- **Playhead to Cursor (`C`):** Hold <kbd>C</kbd> while moving your mouse over the waveform to scrub the playhead smoothly to the cursor.
- **Shuttle & Volume Boost:** Use <kbd>J</kbd> / <kbd>K</kbd> / <kbd>L</kbd> for shuttle playback, <kbd>Ctrl</kbd>+Click any word to jump both BadWords and DaVinci Resolve to that exact frame, and adjust preview volume from `0%` up to `150%`.

## Word Edges, Padlocks & Video Proxies

- **Trim Word & Silence Edges:** Drag word or silence cut boundaries directly on the waveform; edge locks (padlocks) preserve your fine adjustments across re-calculations.
- **Preview Proxies:** Configure DaVinci Resolve timeline proxy rendering (`Settings -> DaVinci Resolve`, opt-in) and Standalone Local File proxy resolution thresholds (`All`, `Above 720p`, `Above 1080p` default, `Above 1440p` in [Settings](11-settings-and-shortcuts.md)) so heavy 4K/8K footage scrubs smoothly.
