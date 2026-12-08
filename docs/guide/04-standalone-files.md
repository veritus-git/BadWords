<!--
doc-meta:
  title: Welcome Screen & Standalone Files
  nav_title: 4. Welcome Screen & Standalone Files
  slug: welcome-workspaces
  keywords: welcome screen standalone file drop zone queue fast silence bws import
  order: 4
-->

# 4. Welcome Screen & Standalone Files

When BadWords opens, the Welcome Screen gives you two top workspace tabs and two source modes:

- **Transcript Workspace:** Full speech-to-text rough cutting with verbatim transcription, [script comparison](07-script-comparison.md), filler flagging, and per-color cut rules.
- **Silence Detection (Fast Silence):** Instant silence cutting or marker tagging via FFmpeg normalization with zero AI transcription - ideal for podcasts, gameplay recordings, or music-heavy edits.

## Source Modes: DaVinci Resolve vs Local Files

- **DaVinci Resolve Mode:** Select any open timeline and check one or more dialogue audio tracks (`A1`, `A2`, etc.). When multiple tracks are selected, BadWords mixes them into a single stream for transcription while keeping all selected tracks in your final assembled timeline.
- **Standalone File Mode (`File`):** Drop one or multiple local video or audio files (`MP4`, `MOV`, `MKV`, `WAV`, `MP3`, `FLAC`, `OGG`, `OPUS`, `WMA`) directly into the file queue without opening DaVinci Resolve.
- **Import Project (`.bws`):** Reopen any saved `.bws` archive directly from the Welcome Screen or the top Project menu to resume editing or export again.
