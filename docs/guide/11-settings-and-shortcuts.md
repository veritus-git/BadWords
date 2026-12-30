<!--
doc-meta:
  title: Settings & Keyboard Shortcuts
  nav_title: 11. Settings & Keyboard Shortcuts
  slug: settings-reference
  keywords: settings scaling 75% 200% dpi shortcuts custom markers language export import reset audio output search basic advanced support privacy
  order: 11
-->

# 11. Settings & Keyboard Shortcuts

Click the gear icon in the bottom-left corner (or press <kbd>Escape</kbd>) to open the **Settings** window.

- **Instant Search (`Search settings...`):** Type any keyword in your active UI language or in English to jump straight to matching options across all 9 categories.
- **Basic View vs Advanced View:** Switch at the top of Settings. **Basic View** keeps everyday options clean; **Advanced View** unlocks chunking parameters, application folder/log paths, track order preservation, and the full **AI Engine** tuning parameters.
- **Apply / Reset:** Every row has an individual `↺` reset button. Scaling and restart-sensitive options take effect cleanly when you click **Apply**.

![Settings General Tab](images/11_settings_general_proxy.png)

## All 9 Settings Categories

### 1. General
- **Version & Updates:** Displays installed version, **Check now**, **Update Now** (when a release is available), **Notify me about new versions**, **Notify me about beta versions**, and **Auto-update on startup**.
- **Language:** Switch UI across 11 languages (English, Polish, German, Spanish, French, Italian, Portuguese, Dutch, Russian, Ukrainian, and Chinese).
- **Audio Output Device:** Choose specific headphones/speakers or keep **Auto (System Default)** (automatically switches on audio hotplug).
- **App Icon:** Pick from 4 window/titlebar icon styles.
- **Show panel headers** *(Advanced)*: Toggle descriptions at the top of sidebar panels.
- **Local Files Preview Proxy:** Enable/disable local video proxies and choose **Generate Proxy For** (`All videos`, `Above 720p`, `Above 1080p`, `Above 1440p`) and **Local Proxy Resolution** (`360p`-`1080p`).
- **Application Folder & Logs** *(Advanced)*: View install folder, **Copy Path**, **Open Folder**, or **Open Log File**.
- **Import Settings / Export Settings:** Back up or migrate your `settings.json` configuration.

### 2. Appearance
- **UI Scaling:** Adjust scale from `75%` to `200%` or click `↺` to follow your OS `System` DPI automatically.
- **Always on top:** Keeps BadWords floating above DaVinci Resolve and other windows *(note: on Linux Wayland, you may need to right-click the titlebar/taskbar and choose "Keep Above Others")*.
- **Transcript Typography:** Choose any system **Transcript font**, **Font size (pt)** (`8-48 pt`), **Line spacing (px)** (`0-40 px`, Advanced) with a live preview box.

### 3. Editor & Canvas

![Settings Editor and Canvas Tab](images/15_settings_editor.png)

- **Display Mode:** Switch between **Segmented blocks** (dialogue chunks with timestamps) and **Continuous Flow** (single running paragraph).
- **Left Mouse Button (LMB):** Choose `Text Selection (Notepad)`, `Marquee Box Selection`, or `Brush Painting`.
- **Line Chunking & Timestamps** *(Advanced, applies to Segmented blocks)*: Configure **Max chunk words** (`15`), **Lookahead words** (`3`), **Min chunk chars** (`7`), and **Precise timestamps (ms)** (`[01:08.432]`). Note: changing chunking parameters applies on the next **Analyze**.

### 4. DaVinci Resolve
- **Timeline Assembly Method:** `XML` (FCP7 XML, default) vs `DRT` (Studio / Free <21.1 only).
- **Link matching Audio & Video** / **Link all tracks in cut** / **Preserve original tracks order** *(Advanced)*.
- **Sync DaVinci Timeline on Chapter Switch** & **Render DaVinci Timeline Preview Proxy** (resolution `360p`-`1080p` and codec).

### 5. Shortcuts

![Settings Shortcuts Tab](images/14_settings_shortcuts.png)

Customize marker keys, mouse **Jump to word** combo (`CTRL`/`ALT`/`SHIFT` + `Left`/`Right Click`), playback, and timeline navigation keys. Duplicate bindings highlight automatically with a red border so conflicts are easy to spot.

### 6. Custom Markers
Create custom DaVinci clip-color categories (for example *B-Roll*, *Zoom*, *SFX*), drag rows to reorder them, assign shortcuts, and **Export** / **Import** marker presets as JSON.

### 7. AI Engine *(Advanced parameters)*
Choose **Whisper Model**, **Device** (`Auto` / `CPU` / `GPU`), **Compute type** (`Auto`, `float16`, `int8`, `float32`, `int8_float16`, `int8_float32`), **Fallback language** (visible when Multilingual mode is active on NVIDIA/MLX), the **Auto-threshold** silence calibration toggle, FFmpeg silence defaults, **Initial prompt**, **VAD Filter**, **Condition on Previous Text**, **Beam Size**, **Temperature**, **Log-Prob Threshold**, **No-Speech Threshold**, **Patience**, **Compression Ratio**, **No-Repeat N-Gram Size**, **Length Penalty**, and **Repetition Penalty**.

### 8. Support & Feedback
Submit a **Bug / Crash Report**, **Feature Suggestion**, or **Question / Feedback** directly from inside the app. You can attach up to 5 screenshots (drag & drop, browse, or paste via <kbd>Ctrl</kbd>+<kbd>V</kbd>), and BadWords automatically attaches scrubbed diagnostic logs (usernames, personal paths, and media filenames stripped).

### 9. About & Privacy
View version/license info, links to GitHub/email/Buy Me a Coffee, manage **Local Usage Stats** (tracks total audio processed, sessions, words, and estimated tokens locally in `user.json` with a **Reset stats** button; never uploaded and excluded from settings export/import), and manage two **independent** privacy toggles (isolated in `user.json`): **Enable Anonymous Telemetry** (+ optional **Share your general location**) and **Automatic Error & Crash Reports**.

## Default Keyboard & Mouse Shortcuts

| Action | Default Shortcut |
| :--- | :--- |
| Switch to Red / Blue / Green / Eraser | `1` / `2` / `3` / `4` |
| Play / Stop Preview | `Space` |
| Shuttle Reverse / Stop (1x) / Forward | `J` / `K` / `L` |
| Skip Backward / Forward (2s) | `Left` / `Right` |
| Hold Playhead to Cursor | `C` (hold) |
| Toggle Magnetic Snapping | `N` |
| Previous / Next Word Boundary | `,` / `.` |
| Timeline Zoom In / Out / Fit | `Ctrl+=` / `Ctrl+-` / `Shift+Z` |
| Jump to Timeline Start / End | `Home` / `End` |
| Jump to Word (Sync Audio & Resolve) | `Ctrl + Left Click` |
| Search Transcript | `Ctrl+F` (`Cmd+F` on macOS) |
| Undo / Redo Markings & Edits | `Ctrl+Z` / `Ctrl+Y` |
| Open Settings | `Escape` |
