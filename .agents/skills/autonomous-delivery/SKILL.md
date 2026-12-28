---
name: autonomous-delivery
description: >-
  Default autonomous 3-agent delivery workflow for BadWords: deep read-only
  architecture audit (Main Agent), clean-context implementation (Hydrogen
  Medium/High subagent), and cold skeptical independent verification (fresh
  Hydrogen Med/High or Neon High subagent) in a proportional quality loop with
  mandatory Discord reporting, exact quota/token cost summary, fast regression
  tests, and honest PO manual checklists. Activate automatically on every
  BadWords bugfix, feature, refactor, or UI task unless the PO explicitly
  requests a different mode in the chat.
---

# BadWords Autonomous 3-Agent Delivery Workflow

This is the **default execution mode** for code changes, bugfixes, features,
refactors, and UI work in the BadWords workspace whenever the PO has not
explicitly requested a different mode (such as "audit only", "answer only",
or a multi-session `docs/PLAN_*.md` via `implementation-planning`).

---

## Core Philosophy: Cold Realism, Zero Positivism, Proportional Effort

- Never claim a fix or algorithm is "great" or "stable" based on a single demo
  file or tests written solely by the author.
- Actively search for regressions against what already works.
- Be brutally honest about what automated checks **cannot** prove (live
  DaVinci Resolve behavior, real Windows 11 / macOS hardware, 144 Hz animation
  feel, live speaker audio).
- **Match effort to scope**: never waste tokens or minutes running the entire
  53-module test suite on a tiny isolated UI/slider fix.
- **Quota rule**: If a `[QUOTA TELEMETRY]` notice reports `<= 20%` remaining
  quota, **NEVER** rush, **NEVER** lower code quality, and **NEVER** skip the
  independent Verifier. Keep clean logical checkpoints and avoid wasteful
  redundant retries; the PO is already alerted on Discord.

---

## Scope Tiers & Token Efficiency (Stop Burning 25-30% Quota on Small Bugs!)

Quota is consumed proportionally to token cost (and `Gemini Neon High` is far
more expensive per call than `Gemini Hydrogen`). Never waste 50+ calls or 3x
`Neon High` runs on a localized bugfix!

Classify every incoming task at the end of Phase 1 into one of two tiers:

- **Tier S (Small / Localized - 1-2 files outside core algorithms: single
  widget, slider, QSS, i18n, isolated UI bug like `#030`)**:
  - **Audit (Main Agent)**: Read ONLY the last ~40 lines of `docs/DEV_STATE.md`
    (never all 76 KB!), plus ONLY the touched functions via `grep` / line
    ranges (target `<= 8` tool turns before delegating).
  - **Implementer**: `Gemini Helium (Medium)` (via `nova_run_subagent` on `agy-nova` by default to save primary Atlas/Neon quota; native `invoke_subagent` fallback only if `Nova` is offline/low quota or parallel execution is needed).
  - **Verifier**: Brand-new **`Gemini Helium (Medium)`** (target `<= 10` calls;
    chain commands with `&&`, `read_only=true` on `nova_run_subagent`).
  - **Tests**: Run ONLY targeted tests (`python3 run_tests.py --changed` or
    `python3 run_tests.py tests/test_<target>.py`) + syntax check + 1-2
    targeted PNGs (if visual). **NEVER** run the full 53-module suite!
  - **Loop cap**: Max **2** rounds.
- **Tier M/L (Medium / Large / Core - multi-file feature, Resolve/audio/worker
  fixes, algorithms, installer/updater, cementing a Roadmap point)**:
  - **Audit (Main Agent)**: Targeted line-range reads (NEVER dump entire
    5,000-line files like `main_window.py` or `resolve_handler.py` into
    context; target `<= 12` tool turns before delegating).
  - **Implementer**: `Gemini Helium (High)` (or `Medium` for mechanical parts; default via `nova_run_subagent` on `agy-nova` when available to preserve primary Atlas/Neon quota).
  - **Verifier**:
    - Default (**90% of Tier M/L tasks**, including UI, handlers, Resolve
      bugfixes, extraction, installer): Brand-new **`Gemini Helium (High)`**
      (empirically beat Hydrogen High on `fee53a3` A/B QA: caught 2 real P1 bugs
      at lower quota cost; target `<= 18` calls; chain commands with `&&`,
      `read_only=true` when delegated to `nova_run_subagent`).
    - **`Gemini Neon (High)`** Verifier (native `invoke_subagent` on Atlas) ONLY for **core algorithmic/heuristic
      engines** (`script_compare.py`, `standalone_analyzer.py`, `asr_v2.py`,
      `silence_detector.py`, `assembler.py` frame math) or major Red-Zone /
      Roadmap cementing milestones!
  - **Tests**: Run `python3 run_tests.py --changed` plus directly related core
    suites (`compileall`, offscreen `gui` import, Cargo if Rust changed). Run
    the **full** 53-module `run_tests.py --workers 2` ONLY for cross-cutting
    refactors, Roadmap cementing milestones, or pre-release gates.
  - **Loop cap**: Max **3** rounds. On Round 2+, the fresh Verifier checks ONLY
    the Round-2 fix diff + targeted regression tests instead of re-reading the
    whole codebase.

**Zero Duplicate Work Rule (Critical for Quota):**
- Once the Verifier returns **`PASS`**, the Main Agent MUST NOT re-run the same
  tests, re-capture the same PNGs, or re-read all modified files from scratch.
  Go straight to `DEV_STATE.md` -> commit -> `git push all main` ->
  `discord_notify_po` -> final Polish reply!

## Fast Regression Test Standard (Mandatory for Every New Test)

- Every new test file in `tests/` MUST target **`< 3 seconds`** on RPi 5 (hard
  cap **`< 8 seconds`** for Qt/FFmpeg integration).
- Instantiate the tested widget/panel/engine directly (`SilencePanel`,
  `JumpSlider`, `CompareEngine`) instead of booting a full `BadWordsGUI()`
  window (if `MainWindow` wiring is genuinely needed, construct it ONCE in
  `setUpClass`).
- Never decode multi-minute `.dev_workspace/mockup_assets/demo.bws` repeatedly
  or render repeated 2K PNGs inside unit tests - use tiny synthetic 1-2s
  fixtures (`<= 2s` WAV) and compact widget sizes (`320x200`).
- Never put real `time.sleep(> 0.05)` in unit tests - mock clocks/timers or
  use short `10-20ms` waits.

---

## Phase 1: Deep Audit & Architecture (Main Agent - Gemini Neon High)

1. Read `docs/DEV_STATE.md` first, plus relevant sections of `docs/CEMENTED.md`,
   open reports in `raport/open/`, and relevant PO notes in `raport/notes/`.
2. Inspect the relevant code and data flow **read-only** (scoped to the task
   for Tier S; deep cross-module for Tier M/L) until you understand callers,
   state invariants, 3-Zone boundaries (Red/Yellow/Green), and side effects.
3. **Autonomous Decision Authority (~95% of cases)**:
   - When there is a clear, safe best option that respects PO standards and
     cemented invariants, decide autonomously and proceed straight to Phase 2
     without stopping to ask the PO for routine approval.
4. **Strict Escalation Gate (Ask ONLY as a last resort)**:
   - Pause and ask the PO via MCP tool `discord_ask_po` (which opens/uses the
     task's Discord ticket channel, pings the PO, and can wait for a direct
     2-way reply in Discord; fall back to chat if Discord is unavailable or
     times out) ONLY when:
     - the change is backward-incompatible or risks user data (e.g. `.bws`),
     - you would remove an existing workaround/guard without preserving what
       it protects,
     - two genuinely incompatible UX visions exist with high rework cost.
5. **Draft the Implementation Brief** (concise, self-contained):
   - Scope tier (`Tier S` or `Tier M/L`), exact problem & root cause,
   - Files to touch + 3-Zone / `# INVARIANT:` guards to preserve,
   - Edge cases + fast regression test requirements (`< 3s` target) + 11-lang
     i18n parity if any UI string changes,
   - Visual QA targets if GUI/QSS changes.

---

## Phase 2: Clean-Context Implementation (Subagent 1)

Launch a fresh subagent (prefer MCP **`nova_run_subagent`** on `agy-nova` when available to save ~70-85% of primary Atlas/Neon quota; fall back to native `invoke_subagent` if `Nova` is unavailable/low quota or when parallel subagents are genuinely needed):
- `TypeName`: `"self"` (if native)
- `Role`: `"Implementation Engineer"`
- `Workspace`: `"inherit"` (or `workspace="/mnt/dump/BadWords"` on Nova)
- `Model`: `"Gemini Helium (Medium)"` (Tier S / straightforward) or
  `"Gemini Helium (High)"` (Tier M/L / complex)
- `Prompt`: Full self-contained brief from Phase 1. Instruct it to:
  1. Implement the plan cleanly respecting all BadWords rules (ASCII `-` only,
     license headers on new files, 11-lang i18n parity, zero system emojis,
     no blocking GUI > 15 ms).
  2. Add/update fast regression tests (`< 3s` target on RPi 5) covering the fix
     and edge cases.
  3. Run targeted checks (`python3 run_tests.py --changed` or the specific test
     file) and return an objective summary of files changed, commands run, and
     any caveats (no self-congratulation).

---

## Phase 3: Cold, Skeptical Verification (Subagent 2 - ALWAYS Fresh Context)

**Never** rely on the Implementer's self-check or the Main Agent's own
confirmation alone. After Phase 2 finishes, spawn a **brand-new** subagent via
`invoke_subagent`:

- `TypeName`: `"self"`
- `Role`: `"Skeptical QA Verifier"`
- `Workspace`: `"inherit"`
- `Model`:
  - **Tier S**: `"Gemini Helium (Medium)"`.
  - **Tier M/L (Default - 90% of tasks: UI, panels, handlers, Resolve fixes,
    extraction, installer)**: `"Gemini Helium (High)"`.
  - **Tier M/L (Algorithmic / Core Engine / Cementing ONLY)**:
    `"Gemini Neon (High)"` strictly for core heuristic/algorithmic engines
    (`src/algorithms.py`, `src/engine/script_compare.py`,
    `src/engine/standalone_analyzer.py`, `src/engine/asr_v2.py`,
    `src/engine/silence_detector.py`, `src/assembler.py` frame math) or major
    Red-Zone / Roadmap cementing rewrites.

Give the Verifier **ONLY**:
1. The user-facing goal, scope tier (`Tier S` or `Tier M/L`), and acceptance
   criteria.
2. The changed files / `git diff` scope.
3. Strict rules:
   - **Read-only on production code**: do NOT patch `src/` or `installer/`;
     you may run test suites, temporary comparison scripts, and PNG captures.
   - **Anti-Positivism Cap**: NEVER award `> 6/10` if an algorithm/engine
     change was tested only on 1 demo file or only on tests written by the
     Implementer.
   - **Proportional Tests & Regression Breadth**:
     - For **Tier S**, run ONLY `python3 run_tests.py --changed` (or explicit
       affected test file(s)) + fast syntax check; NEVER waste time running the
       full 53-module suite on a tiny localized fix.
     - For **Tier M/L**, run `python3 run_tests.py --changed` + directly
       affected core suites (`compileall`, offscreen `gui` import, Cargo if
       Rust changed); run the full 53-module `run_tests.py --workers 2` ONLY
       for cross-cutting refactors, cementing milestones, or pre-release gates.
     - Flag any newly added test module slower than `8s` on RPi 5 as a `P1`
       test-performance issue.
     - For algorithm/compare/silence/ASR changes: compare **BEFORE vs AFTER**
       across ALL available real `.bws` projects in `.dev_workspace/`
       (including `.dev_workspace/golden_corpus/` and
       `.dev_workspace/mockup_assets/demo.bws` when present) and explicitly
       flag ANY regression on ANY recording.
   - **Visual QA (for any GUI/QSS/layout change)**:
     - Render 1-2 targeted RAW PNGs (or full matrix for Tier M/L) via
       `scripts/capture_ui.py` into `tests/artifacts/` and inspect **every PNG**
       with `read_file` for alignment, contrast, clipping, and BadWords dark
       theme fidelity.
4. **Required Verifier Return Format**:
   - **Score**: `X/10` and **Verdict**: `PASS` (requires `>= 8.5/10` AND zero
     `P0`/`P1` issues) or `REJECT`.
   - **Findings**: grouped by `P0` (blocker), `P1` (major), `P2` (minor) with
     concrete evidence.
   - **Empirical Proof**: exact commands, test timings, datasets, and BEFORE vs
     AFTER metrics.
   - **Unverified Real-World Gaps**: honest list of everything automated tests
     could NOT verify.
   - **Optional PO Asset Idea**: include ONLY if a concrete PO recording or
     test project would significantly raise automated coverage (otherwise `None`).

---

## Phase 4: Quality Loop (Max 2 Rounds for Tier S / Max 3 Rounds for Tier M/L)

- If Verifier returns **`PASS`** (`>= 8.5/10`, zero `P0`/`P1`) -> proceed to
  Phase 5.
- If Verifier returns **`REJECT`**:
  1. Main Agent reviews all findings objectively without excusing real bugs.
  2. Main Agent sends precise fix instructions to the Implementer via
     `send_message` (or upgrades to a fresh `Gemini Hydrogen (High)` subagent
     if a `Medium` Implementer struggled with complexity).
  3. Once fixed, Main Agent spawns a **brand-new** clean-context Verifier for
     the next round (never reuse the previous Verifier).
- **Circuit Breaker**:
  - If the max round cap is reached without `PASS`, STOP the loop immediately.
  - Do NOT ship broken or half-verified changes.
  - Explain the exact impasse to the PO in chat AND send an amber/red alert
    via `discord_ask_po` / `discord_notify_po`.

---

## Phase 5: Closeout, Mandatory Discord Report, Cost Summary & PO Handoff

1. Follow `session-closeout` (and `crash-reports` / `reddit-devlog` unless PO
   opted out): update `docs/DEV_STATE.md`, resolve any fixed `raport/open/` or
   `raport/notes/` entries, prune `tests/artifacts/` files `>= 2 days` old,
   commit with a conventional message, and `git push all main`.
2. **MANDATORY Discord Summary (`discord_notify_po`)**: At the end of **every**
   completed task (Tier S and Tier M/L alike - never skip!), call MCP tool
   `discord_notify_po` (passing a concise `ticket_name` like
   `030-panel-ciszy` or `10a-okno-statystyki` so the Bot opens/reuses a
   dedicated Discord ticket channel for this task) with:
   - `title`, `level="done"`, `ticket_name`, concise natural Polish `summary` (flowing paragraphs, avoid unnecessary bullet dumps & jargon; **NEVER write quota or token numbers manually** - the bot appends them automatically as a separate last silent message!),
   - `verified` (real metrics & BEFORE/AFTER in plain Polish),
   - `risks_and_gaps` (honest unverified areas),
   - `manual_checklist` (short numbered step-by-step Polish checks for PO),
   - `optional_po_help` (ONLY if genuinely high-value; omit otherwise),
   - `images` (attach focused, tightly cropped PNGs **as often as possible whenever anything visual can be shown**, BEFORE/AFTER pair for visual fixes),
   - `image_captions` (1 short Polish sentence per attached image naming what visibly changed).
   `discord_notify_po` automatically sends 1 clean push notification (plain text preview edited into rich Markdown), attaches screenshots silently, and appends the compact **Limity / Atlas / Nova / Tokeny** block as a separate last silent message. Do NOT waste tokens repeating quota/token blocks manually!
   *(You may also call `discord_open_ticket` earlier if you need to ask a
   question mid-task via `discord_ask_po` or check late PO replies via
   `discord_read_replies`.)*
3. Present the full Polish report in chat using ASCII `-` only, plain human
   user-side scenarios (no raw code/tracebacks unless asked), with these
   mandatory sections:
   - **Co zostalo faktycznie udowodnione** (concrete `%`/numbers, datasets,
     Verifier score & round count).
   - **Czego NIE sprawdzono i jakie sa ryzyka** (cold, honest limitations).
   - **Dokladna checklista manualna dla Ciebie** (always included for code/UI
     changes, step-by-step clicks and expected screen behavior - even for
     things expected to work).
   - **Zuzycie limitu i tokenow w tej sesji** (exact `%` spent from 5h and
     weekly quota + Main & Subagent token breakdown from `session_cost` /
     `get_session_cost`).
   - **Opcjonalne wsparcie od Ciebie** (ONLY when truly valuable - exact
     materials/instructions and what automated test capability it unlocks;
     omit completely otherwise).
   - **Stan raportow bledow (`raport/open/`)** per `crash-reports` skill.
