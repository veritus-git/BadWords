<!--
doc-meta:
  title: Real-Time Silence Tuning & Fillers
  nav_title: 8. Silence Tuning & Fillers
  slug: silence-fillers
  keywords: silence detection -42db padding keep pause island absorption filler words dictionary override lock
  order: 8
-->

# 8. Silence Tuning & Fillers

Open **Silence Detection** on the left sidebar and toggle **Detect and cut silence** (ripple delete) or **Detect and mark silence** (**Tan** timeline markers for manual inspection).

## Real-Time In-RAM Silence Sliders

- **Auto-Normalization:** Audio loudness is normalized automatically before detection so the default `-42.0 dB` threshold works consistently across different microphones and setups.
- **Island Absorption:** Brief non-speech noises such as breaths, desk bumps, or coughs trapped inside silent pauses are absorbed cleanly instead of creating tiny unwanted micro-clips.
- **Instant RAM Preview:** Adjust *Silence threshold (dB)*, *Pauses to remove (%)*, *Min silence duration (s)*, *Min clip duration (s)*, and *Keep pause (s)* with live visual feedback on the waveform in under 5 ms, without re-running FFmpeg.
- **Manual Silence Locks & Overrides:** Right-click or edit individual silence blocks directly on the [waveform timeline](09-waveform-and-preview.md) to lock, disable, or restore specific pauses without global sliders overwriting your choices.

## Filler Words Panel

Open the **Filler Words** sidebar panel to edit your comma-separated hesitation dictionary (such as `um, uh, like, you know`) and toggle automatic **Red** marking right after transcription finishes.
