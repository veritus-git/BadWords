---
name: ui-visual-qa
description: >-
  Visual verification standard for BadWords PySide6 UI changes: offscreen widget rendering,
  scaling/contrast/i18n inspection, mandatory read_file review of every PNG, headless safety,
  and tests/artifacts cleanup. Load on every GUI, QSS, dialog, or layout change.
---

# UI Visual QA Workflow

Load this skill whenever you add or modify any PySide6 widget, dialog, layout, QSS style, animation, icon, or translation affecting UI layout.

## 1. Empirical Offscreen Capture Rules

1. Always render **real** PySide6 widgets under `QT_QPA_PLATFORM=offscreen` (`BADWORDS_DEV=1 _BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src`). Never fake screenshots with mock labels.
2. Wrap every offscreen Qt capture/test command with an explicit `timeout` (e.g. `timeout 90 ...`) and set `NotificationTimeoutSeconds` so a stray modal dialog can never hang a session.
3. Before closing `SettingsDialog` in headless scripts/tests, clear dirty state or block signals so `UnsavedChangesDialog.exec()` never blocks offscreen runs.
4. Output working inspection PNGs into `tests/artifacts/` in **`--mode raw`** (default: zero outer drop shadow, zero artificial frame, exact rendered widget pixels). Use `--mode reddit` ONLY for `r/BadWordsApp` devlog posts.
5. **Resolution policy:** Public-facing screenshots (GitHub `README.md`, `docs/guide/`, `website/`, Reddit `devlogs/`) MUST be captured in **2K (`--res 1440p`, `2560x1440`) with scaled UI (`133%`, applied automatically when `--scale` is omitted)** so proportions match 1080p at 2K sharpness; only working agent verification captures in `tests/artifacts/` may use smaller resolutions (`1080p` / `720p`). When no `demo_frame.*` exists in `.dev_workspace/mockup_assets/`, `--video-state auto` hides `VideoPreviewWidget` automatically.
6. When capturing full app/editor previews, dialogs, or isolated components, use `scripts/capture_ui.py` (`python3 scripts/capture_ui.py --list` shows views/options and `--view <v> --inspect` prints EVERY visible widget, attribute path, `objectName`, and rect), which loads `.dev_workspace/mockup_assets/demo.bws` by default (`--mock` in CI), and captures ANY element (`--element <alias|panel_*|attr.path|objectName[#idx]>` + `--pad`, or `--crop x,y,w,h`):
   ```bash
   timeout 90 python3 scripts/capture_ui.py \
     --view editor --res 1080p --scale 100 --lang en \
     --mode raw --out tests/artifacts/check_editor.png
   ```

## 2. Mandatory Visual Coverage

Capture all relevant states of the changed UI:
- Primary desktop size (e.g. `1280x780` or `1600x960`) and, for responsive bars/docks/dialogs, extreme scales (`75%`, `100%`, `150%`, `200%`) or narrow `1280px` width.
- Both enabled and disabled states (verify smooth dimming `1.0 <-> 0.35`, zero hard black/white snaps, zero nested `QGraphicsOpacityEffect` artifacts inside frameless dialogs).
- Active localization edge cases (e.g. English `en` plus a longer locale such as Polish `pl` or German `de` when button/label width is tight).

## 3. Mandatory `read_file` Visual Inspection Checklist

Inspect **EVERY** generated PNG with `read_file` before reporting PASS. Check explicitly for:
- Clipped, truncated, overlapping, or misaligned text/widgets.
- Low contrast or light-OS palette leaks (verify dark `Fusion` + `QPalette` immunity).
- System emojis (FORBIDDEN - must be crisp vector SVGs only) or raw native `QToolTip` (must use `IDETooltip` / `shared_tooltip`).
- Untranslated fallback strings on non-English UI or stray long dashes (`\u2014` / `\u2013`).
- Broken borders, invisible icons, unintended scrollbars, or empty dead zones.

If any flaw is visible in a PNG, fix it and re-render + re-inspect until clean.

### Focused Screenshots for PO / Discord Reports

When attaching PNGs to `discord_notify_po` (or showing changed UI to the PO):
- Attach PNGs **only** when the UI/visuals actually changed. Never attach a generic full-window screenshot just to fill an attachment slot.
- Always crop tightly (`--element <alias|panel_*|attr.path|objectName[#idx]>` + `--pad`, or `--crop x,y,w,h`) onto the **exact control, panel, dialog, or state that changed**.
- For visual bugfixes, attach a clear **BEFORE vs AFTER** pair whenever feasible.
- Pass `image_captions` (1 concise Polish sentence per image, matching `images` order) naming the exact widget/area and what visibly changed.

## 4. Artifact Hygiene

At the end of every UI session, prune old temporary PNGs/files (`>= 2 days` old) from `tests/artifacts/`:
```bash
find tests/artifacts -maxdepth 2 -type f -mtime +1 -delete 2>/dev/null || true
```
Never commit `tests/artifacts/` if gitignored, and never leave stale temporary captures cluttering the workspace.
