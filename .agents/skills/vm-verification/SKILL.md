---
name: vm-verification
description: >-
  Procedure for verifying BadWords Windows 11, clean-OS Linux, installer, updater, and windowing
  changes on the local KVM VMs (badwords-win11, badwords-linux-kde) and generating a concise
  Polish manual verification checklist for the PO.
---

# Local KVM VM Verification Workflow

Load this skill whenever you modify Windows-specific code (`mixins.py`, Win32 APIs, paths, VC++ checks), the Rust installer (`installer/`), `setupfiles/` (`setup.py`, `updater.py`, `.ps1`, `.sh`), startup self-heal, or clean-OS Linux/desktop integration.

## 1. Local VMs Inventory

- `badwords-win11`: Clean Windows 11 desktop environment (Win32 frameless windows, resize flicker, DPI scaling, Defender `pip` behavior, Rust `.exe` installer, VC++ runtime).
- `badwords-linux-kde`: Clean Linux KDE desktop environment (Wayland/X11 windowing, `kdialog` fatal error fallback, `.sh` bootstrap, clean `python-build-standalone` + FFmpeg setup).

## 2. Safe Non-Destructive Inspection First

1. Check VM availability read-only:
   ```bash
   virsh list --all 2>/dev/null || virsh --connect qemu:///system list --all 2>/dev/null || true
   ```
2. If the relevant VM is **already running** and reachable over SSH/guest-agent without interactive credentials:
   - Run targeted smoke checks (build/copy test artifact, execute installer/CLI checks, inspect logs/exit codes).
   - Never modify host libvirt XML, destroy disks, or wipe PO user data inside a VM.
3. If the VM is **`shut off`** or requires an interactive GUI desktop session (e.g. visual Win32 resize drag test, KDE compositor feel, live DaVinci Resolve GUI):
   - Report the exact VM status honestly (never claim a VM check passed if the VM was off or unreachable).
   - Do not fail silently; verify everything possible via automated unit tests, `cargo test`, and CI workflows first.

## 3. Mandatory Polish Manual Checklist for the PO

Whenever a change touches Windows/installer/clean-Linux desktop behavior, include a short, concrete **Polish manual checklist** in your final reply:
- Exact action to perform (what to launch, drag, click, or toggle).
- Exact visual/behavioral symptom that confirms PASS vs FAIL.
- Keep it short (3-6 bullet points max) and written in plain Polish with ASCII `-` only.
