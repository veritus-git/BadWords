<!--
doc-meta:
  title: Transcript Editor & Color Marking
  nav_title: 6. Transcript Editor & Color Marking
  slug: transcript-editor
  keywords: editor colors red blue green eraser marquee brush text select inaudible search ctrl+f custom markers inline edit context menu
  order: 6
-->

# 6. Transcript Editor & Color Marking

Words appear in the central transcript canvas bound to frame-accurate timestamps, with live strikethrough previews on any words scheduled to be cut.

## Built-in Color Markers

- **1 - Red**: Filler words, stutters, coughs, and obvious speech mistakes (Auto-Cut is enabled by default for new projects).
- **2 - Blue**: Repeated takes, false starts, and alternate attempts.
- **3 - Green**: Minor script deviations or typos flagged for quick visual review.
- `4` **Eraser**: Clears any manual or automatic color mark so the word stays in the edit.
- **Custom Markers:** Add your own categories (such as B-Roll, Zoom, or SFX) under **Settings -> Custom Markers**.

## Selection, Editing & Search

- **Selection Modes:** Choose LMB and RMB behavior in **Settings -> Editor & Canvas**: **Text Selection** (Notepad-style drag, default LMB), **Marquee Box** (rectangular drag, default RMB), or **Brush**.
- **Inline Word Editing:** Fix misspelled words directly in the transcript (for cleaner `.txt` exports or reference) without breaking audio timestamps.
- **Inaudible Fragments:** Unintelligible moments appear as `(...)` tokens and can be hidden, kept uncolored, or tagged with Chocolate color in the [Assembly panel](10-assembly-and-export.md).
- **Live Transcript Search:** Press `Ctrl+F` (`Cmd+F` on macOS) to search words and step through matches.

> [!NOTE]
> Manual color marks always take priority over automatic Script Comparison or Filler passes, and all marking edits support full Undo/Redo (`Ctrl+Z` / `Ctrl+Y`).
