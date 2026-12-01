---
name: cementing
description: >-
  How to formally close (cement) a BadWords module or roadmap point: `# INVARIANT:` guards,
  regression tests, `docs/CEMENTED.md` entry, `ROADMAP_CEMENTING.md` tick, and the Sec. 3 index
  bullet in `.agents/rules/architecture.md`. Load only when closing/cementing a module or point.
---

# Cementing a Module

1. **Decouple** the module (no monolith growth, e.g. `main_window.py`).
2. **Invariants:** add `# INVARIANT:` comments at the exact guarded code lines.
3. **Tests:** add regression tests (real widgets/subprocess/file roundtrips, not mocks only); `python3 run_tests.py` must pass.
4. **`docs/CEMENTED.md`:** add an entry using its "Documentation Template" (Status, Files, How It Works, OS-Specific Behavior, Invariants, Regression Tests, Do Not Change Without PO Approval). Mark `BETA` instead of `Cemented` while stabilization is still open.
5. **Roadmap:** tick `[x]` in `ROADMAP_CEMENTING.md` (if the module belongs to a roadmap point).
6. **Rules index:** add a 3-4 word bullet to Sec. 3 of `.agents/rules/architecture.md`; keep that file `< 4,000` chars (`wc -m`), compressing wording if needed - never dropping invariants.
7. Finish with `.agents/skills/session-closeout/SKILL.md`.
