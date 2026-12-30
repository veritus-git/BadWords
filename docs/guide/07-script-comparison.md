<!--
doc-meta:
  title: Script Comparison & Side-by-Side
  nav_title: 7. Script Comparison & Side-by-Side
  slug: script-analysis
  keywords: script compare diff docx pdf txt technical terms hotwords side by side standalone analysis retake go back to default view
  order: 7
-->

# 7. Script Comparison & Side-by-Side

Open the **Script Comparison** panel (top icon on the left sidebar) when you want BadWords to detect mistakes and retakes automatically, either against a written script or directly from speech repetitions.

![Side-by-Side Script Comparison View](images/06_script_side_by_side.png)

## Comparing Against a Script (`Analyze (Compare)`)

1. Paste your written script into the text area or click **Import Script** to load a `.txt`, `.docx`, or `.pdf` file (click **Clear** to reset the box).
   - *Pro tip:* If you import your script on the Welcome screen using **More accurate transcription** before running **Analyze**, BadWords feeds unique technical terms, names, and file paths from your script into Whisper as hotwords and runs the comparison automatically.
2. Click **Analyze (Compare)**.
3. BadWords aligns your spoken recording against the script:
   - Clean **1:1 matching lines** stay uncolored and untouched.
   - **Repeated attempts and false starts** are painted **2 - Blue** (Retakes).
   - **Filler words, stumbles, and wrong lines** are painted **1 - Red** (Errors).
   - **Minor phrasing tweaks or misheard words** are painted **3 - Green** (Typos). You can toggle green typo highlights anytime via **Show detected typos** in the [Assembly panel](10-assembly-and-export.md).
   - *Compare v2.5 matching:* Automatically matches spoken numbers to digits (e.g. `twenty-four` <-> `24`), applies phonetic alignment on misheard words, and displays bracketed `[director cues]` in muted grey italics without flagging them as missing lines.
4. Any words you already painted manually keep their manual color (`manual_status` always overrides automatic passes).

## Side-by-Side View (BETA)

Click **Side-by-Side View (BETA)** in the **Script Comparison** panel to switch the center canvas into a synchronized two-column comparison:

- **Left Column:** Your original written script split into aligned lines with timestamps (unspoken or omitted lines are clearly marked `skipped`).
- **Right Column:** What was actually spoken in the recording, with **Red**, **Blue**, and **Green** tags aligned next to each intended line.
- Click **Go back to default view** in the **Script Comparison** sidebar whenever you want to return to the standard single-column transcript editor.

## Script-Free Repetition Detection (`Analyze (Standalone)`)

When editing unscripted footage (podcasts, interviews, vlogs, commentary), leave the script box empty and click **Analyze (Standalone)**. Standalone analysis (v6.1) runs in the background with a progress bar (never blocking the editor), using language-agnostic retake and self-correction detection to highlight earlier discarded takes in **2 - Blue** so you can review and cut them quickly.
