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
1. Prepare all candidate release texts (GitHub Release body, in-app `release_notes.json`, `CHANGELOG.md`, website summary/changelog) and updated website/UI screenshots **before** tagging.
2. Launch the interactive pre-release review dashboard on `localhost` (implemented in `#024`), showing:
   - full release notes for every channel with inline editing and review notes,
   - before/after slider comparisons for modified website sections and graphics,
   - direct `localhost` link to inspect the full website,
   - dedicated fast-approve vs save-edits/request-changes actions.
3. Wait in the background for the PO's signal from the dashboard. Apply any PO edits/notes before proceeding.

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
