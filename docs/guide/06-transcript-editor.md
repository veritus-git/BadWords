<!--
doc-meta:
  title: Transcript Editor & Color Marking
  nav_title: 6. Transcript Editor & Color Marking
  slug: transcript-editor
  keywords: transcript editor colors red blue green eraser custom markers selection marquee brush inline edit inaudible search ctrl+f undo redo
  order: 6
-->

# 6. Transcript Editor & Color Marking

After transcription finishes, BadWords opens the **Transcript Editor**. Every word on screen is bound to its exact start and end timestamp on the audio track, and words scheduled to be removed appear with a live strikethrough preview.

![Transcript Canvas with Color Markers and Selection](images/04_transcript_markers.png)

## Built-In Color Markers & Resolve Clip Colors

Paint words by clicking or dragging across them. Manual color marks always take priority over automatic Script Comparison or Filler passes, and every edit supports full **Undo / Redo** (<kbd>Ctrl</kbd>+<kbd>Z</kbd> / <kbd>Ctrl</kbd>+<kbd>Y</kbd>).

| Marker Tool | Shortcut | Resolve Clip Color | Recommended Usage / Automatic Meaning |
| :--- | :---: | :--- | :--- |
| **1 - Red** | `1` | **Violet** | Errors, coughs, stumbles, and filler words (`um`, `uh`). **Auto-Cut is ON by default** for new projects. |
| **2 - Blue** | `2` | **Navy** | Retakes, false starts, and earlier repeated attempts. |
| **3 - Green** | `3` | **Olive** | Minor phrasing deviations or script typos flagged during Script Comparison. |
| **4 - Eraser** | `4` | *Default (Uncolored)* | Clears color marks from selected words so they remain in your edit normally. |
| **Inaudible `(...)`** | - | **Chocolate** | Unintelligible sound or mumbles where Whisper detected audio without clear speech. |
| **Silence** | - | **Tan** | Silent pauses tagged in DaVinci Resolve when **Detect and mark silence** is enabled. |
| **Custom Markers** | Custom | User chosen | Custom categories (such as *B-Roll*, *Zoom In*, *Title*, or *SFX*). |

> [!NOTE]
> **Reserved colors:** Standard **Green** (`Olive`), **Blue** (`Navy`), **Tan** (silence), and **Chocolate** (inaudible) are reserved for built-in states and cannot be selected for custom markers so clip colors never collide inside DaVinci Resolve.

## Mouse Selection Modes & Right-Click Editing

Configure how your Left Mouse Button behaves under **Settings -> Editor & Canvas -> Left Mouse Button (LMB)**:

- **Text Selection (Notepad)** *(Default LMB)*: Drag across lines cleanly like selecting text in a text editor; releasing applies the active marker color.
- **Marquee Box Selection** *(Default RMB)*: Drag a rectangular selection box over multiple words at once.
- **Brush Painting**: Paint individual words continuously as the cursor touches them.

Right-click any word in the transcript to open its context menu:

- **Edit word:** Edit the word's text with an in-flow inline editor that expands smoothly without covering neighboring words (useful to fix spelling before exporting `.txt` or reference scripts) without breaking its audio timestamps. Press <kbd>Enter</kbd> to save or <kbd>Esc</kbd> to cancel.
- **Transcribe (...):** Appears on `(...)` inaudible tokens to manually type what was spoken.
- **Split word (add space):** Splits a merged token into two separate words.
- **Jump to waveform:** Scrolls and centers the bottom waveform timeline directly on that word.
- **Hide from text (keeps audio):** Non-destructively hides a hallucinated or unwanted word from the transcript without changing audio timing. A subtle vertical 3-dash marker appears between neighboring words (toggleable in **Transcript -> Show hidden word markers**); click the marker, right-click the bottom-edge cue on the waveform, or open **Transcript -> Hidden words (N)...** to restore any word or all hidden words anytime (saved inside `.bws` projects).

## Workspace & Markers Panel (Right Sidebar)

![Workspace and Markers Sidebar Panel](images/05a_panel_main.png)

- **Marking Mode:** Switch between **Red (Errors)**, **Blue (Retakes)**, **Green (Typos)**, **Eraser (Clear)**, and any custom markers you created.
- **Brush Icon (Clear all markings):** Resets all manual and automatic word highlights in the transcript (with a confirmation prompt).
- **`+ add custom marker`:** Jumps directly to **Settings -> Custom Markers** to create new color tags and assign hotkeys.
- **Pinned Favorites:** Displays any toggles or color **Auto-Cut (`A`)** buttons you starred (`★`) in the **Assembly** panel so you can control them from one tab.
- **Analysis Timer & Action Button:** Shows how long analysis took (`Analyzed in X:XX min`) above the green **Assemble** (Resolve mode) or **Export** (File mode) button.

## Colors in This Edit Panel (Color Legend)

![Colors in This Edit Panel](images/05c_panel_colors.png)

Click the palette icon on the right activity bar to open **Colors in this edit**. It summarizes every active marker color in your current project, shows how many segments and seconds are **kept** vs **removed**, reminds you of the corresponding DaVinci Resolve clip color, and gives you quick **Remove** checkboxes synced directly with **Assembly Options**.

## Live Transcript Search

Click the magnifying glass icon in the top-right corner of the transcript canvas or press <kbd>Ctrl</kbd>+<kbd>F</kbd> (<kbd>Cmd</kbd>+<kbd>F</kbd> on macOS):

- Highlights every match across the transcript with a live counter (`e.g. 4/18`).
- Press <kbd>Enter</kbd> / <kbd>Shift</kbd>+<kbd>Enter</kbd> (or click the arrows) to step through matches.
- Press <kbd>Esc</kbd> or <kbd>Ctrl</kbd>+<kbd>F</kbd> again to close the search bar.
