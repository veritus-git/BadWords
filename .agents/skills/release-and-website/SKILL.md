---
name: release-and-website
description: >-
  Release gate, 11-language i18n check, interactive localhost pre-release review dashboard,
  version/changelog/release_notes sync, and automated badwords.dev deployment via GitHub
  and Frog VPS 15-minute sync. Load before tagging any release or modifying website/docs sync.
---

# Release & Website Deployment Gate

Load this skill before preparing/tagging a BadWords release (`vX.Y.Z`) or modifying `website/`, `scripts/sync_website_release.py`, or `.github/workflows/sync-website.yml`.

## 1. Version & Public Copy Touchpoints

When preparing a release, verify every touchpoint stays synchronized:
1. `src/config/app_constants.py` (`_DEFAULT_VERSION`)
2. `installer/Cargo.toml` and `installer/Cargo.lock`
3. `src/config/release_notes.json` (concise English, human-readable Markdown, zero internal jargon)
4. `CHANGELOG.md`
5. `docs/DEV_STATE.md`
6. `website/` static HTML, changelog card, screenshots (`.webp`), and `?v=` cache-busting query tokens on CSS/JS/images
7. `devlogs/YYYY-MM-DD_<slug>/post.md` (follow `reddit-devlog` skill)

## 2. Public Copy & i18n Quality Gates

- **Solo-dev voice:** ALWAYS use first-person singular (`I` / `my`). NEVER write `we`, `our`, or `us` for the author in release notes, GitHub releases, changelogs, website copy, docs, or Reddit devlogs.
- **ASCII dashes only:** ZERO `\u2014` or `\u2013` across all code, docs, release notes, HTML, and all 11 `src/i18n/*.json` files.
- **11-language i18n parity:** verify all 11 `src/i18n/*.json` locales have identical keys and format placeholders with zero untranslated English leftovers.
- **Never sync prereleases to production website:** tags containing `-` (`-beta`, `-rc`) must remain blocked in `scripts/sync_website_release.py` and `.github/workflows/sync-website.yml`.

## 3. Mandatory Pre-Release PO Approval Gate

**NEVER** publish a tag, GitHub Release, or live website update without explicit PO approval:
1. Prepare all candidate release texts (GitHub Release body, in-app `release_notes.json`, `CHANGELOG.md`, website summary/changelog, optional `devlogs/*/post.md`) and updated website/UI screenshots **before** tagging.
2. When modifying website sections/graphics, capture `before` and `after` section crops into `.dev_workspace/website_redesign_diff/` using `scripts/capture_website_sections.py` (uses local headless Chrome CDP or pairs existing PNGs):
   ```bash
   python3 scripts/capture_website_sections.py --phase before --out-dir .dev_workspace/website_redesign_diff
   # ... apply website edits ...
   python3 scripts/capture_website_sections.py --phase after --out-dir .dev_workspace/website_redesign_diff
   ```
3. Write the release review input JSON (e.g. `.dev_workspace/release_review_input.json` with `version`, `release_date`, `channels`, `sections`, optional `extra_cards`) and launch the reusable interactive dashboard:
   ```bash
   python3 -u scripts/release_dashboard.py \
     --input .dev_workspace/release_review_input.json \
     --output .dev_workspace/release_review_decision.json \
     --port 8765
   ```
   (Omitting `--input` auto-populates baseline texts from `app_constants.py`, `release_notes.json`, `CHANGELOG.md`, `website/`, `devlogs/`, and `.dev_workspace/website_redesign_diff/`.)
4. Give the PO the printed `http://127.0.0.1:<port>/` dashboard URL and `http://127.0.0.1:<port>/preview/` full-website preview URL, then wait in the background (`WaitMsBeforeAsync` + end turn if needed, or read the exit code):
   - **Exit code `0` (`fast_approve`):** publish original texts as-is.
   - **Exit code `0` (`save_edits_and_approve`):** read `.dev_workspace/release_review_decision.json` and apply `channels.<id>.final_content` to the target files before tagging/syncing.
   - **Exit code `2` (`request_changes`):** DO NOT publish; apply the PO's `notes` / `edited_content` and `general_notes`, then re-run the dashboard for final approval.

## 4. Tagging & Automated Production Website Sync

Once approved by the PO:
1. Run full verification (`python3 run_tests.py`, `compileall`, offscreen `gui` import, `cargo test`).
2. Sync `src/`, `installer/`, `setupfiles/` -> `/mnt/dump/BadWords FILES/`.
3. Commit with a conventional English commit message and push: `git push all main`.
4. Tag and push tag to all remotes (`git push all <tag>`), then publish GitHub Release (`gh release create ...`).
5. **Production deployment (`https://badwords.dev`)**:
   - GitHub Actions (`build-installer.yml`) builds platform installers; upon completion, `sync-website.yml` runs `scripts/sync_website_release.py --fetch-sizes --bump-cache ...` to update live installer sizes on `main`.
   - Frog VPS (`frog@100.107.9.8`, alias `callfrog`) runs `/etc/periodic/15min/badwords-website-sync` (`/usr/local/bin/badwords-website-sync.sh`) every 15 minutes, polling `commits?path=website&per_page=1` on GitHub `main` and deploying `website/` into `/var/www/badwords/` behind Nginx + Cloudflare Tunnel.
   - Note: `cp -a` in `badwords-website-sync.sh` overwrites and adds files, so always bump `?v=` query parameters when updating CSS/JS/images.
