#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: resolve_handler.py
ROLE: API Client
DESCRIPTION:
API integration handler for DaVinci Resolve.
"""

import sys
import time
import os
import re
import threading
import queue
import json
import hashlib
import builtins

from .resolve_bridge import ResolveBridgeClient

# Import OSDoctor (as per architecture)
try:
    from osdoc import log_error, log_info, log_warn
except ImportError:
    # Fallback for testing without osdoc
    def log_error(m): print(f"[ERR] {m}")
    def log_info(m): print(f"[INFO] {m}")
    def log_warn(m): print(f"[WARN] {m}")

class ResolveHandler:
    def __init__(self, os_doctor):
        """
        Initializes the API handler.
        
        Args:
            os_doctor (OSDoctor): Instance to retrieve system paths.
        """
        self.os_doc = os_doctor
        self.resolve = None
        self.project = None
        self.project_manager = None
        self.media_pool = None
        self.timeline = None
        self.fps = 24.0

        # Hybrid backend: 'native' | 'bridge' | None
        self.backend = None
        self.bridge_client = ResolveBridgeClient(install_dir=self.os_doc.install_dir if self.os_doc else None)
        self.bridge_project_name = ""
        self.bridge_timeline_name = ""
        self.bridge_product_name = ""
        self.bridge_version = ""
        self.bridge_start_frame = 0
        self.bridge_timelines = []
        self._tracks_cache = {}
        self._cached_start_frame = None
        self._cached_start_frame_tl_id = None

        # Dedicated async queue and worker to execute UI playhead/timeline requests without blocking Qt GUI
        self._async_queue = queue.Queue()
        self._async_thread = threading.Thread(target=self._async_worker, daemon=True, name="ResolveAsyncWorker")
        self._async_thread.start()
        # Defer native DaVinciResolveScript/fusionscript.dll loading until _connect
        # confirms embedded execution or an active Resolve process (non-Free).
        self._connect(silent=True)
        self._initial_connect_done = True

    _fusionscript_probe_result = None

    def _resolve_probe_python_exe(self) -> str:
        """Resolves a real console Python executable for isolated fusionscript probing (never BadWords.exe or pythonw.exe)."""
        cands = []
        os_doc = getattr(self, "os_doc", None)
        if os_doc is not None:
            if hasattr(os_doc, "get_venv_python_path"):
                try:
                    p = os_doc.get_venv_python_path(prefer_windowless=False)
                    if isinstance(p, str) and p:
                        cands.append(p)
                except TypeError:
                    try:
                        p = os_doc.get_venv_python_path()
                        if isinstance(p, str) and p:
                            cands.append(p)
                    except Exception:
                        pass
                except Exception:
                    pass
            if hasattr(os_doc, "get_python_exe"):
                try:
                    p = os_doc.get_python_exe()
                    if isinstance(p, str) and p:
                        cands.append(p)
                except Exception:
                    pass

        if sys.executable:
            cands.append(sys.executable)

        # Expand any non-python launcher (BadWords.exe) or windowless pythonw.exe to sibling/venv python.exe
        expanded = []
        search_roots = []
        if os_doc is not None:
            inst_dir = getattr(os_doc, "install_dir", None)
            if isinstance(inst_dir, (str, os.PathLike)) and str(inst_dir):
                search_roots.append(str(inst_dir))
                search_roots.append(os.path.dirname(str(inst_dir)))

        for cand in cands:
            if not cand:
                continue
            base = os.path.basename(cand).lower()
            cand_dir = os.path.dirname(cand)
            if base.startswith("pythonw"):
                sib_py = os.path.join(cand_dir, "python.exe")
                expanded.append(sib_py)
            elif base.startswith("python"):
                expanded.append(cand)
            else:
                # e.g. BadWords.exe -> look in sibling/venv Scripts or bin
                if cand_dir:
                    search_roots.insert(0, cand_dir)
                    search_roots.insert(1, os.path.dirname(cand_dir))

        for root in search_roots:
            if not root:
                continue
            expanded.extend([
                os.path.join(root, "venv", "Scripts", "python.exe"),
                os.path.join(root, "Scripts", "python.exe"),
                os.path.join(root, "python.exe"),
                os.path.join(root, "venv", "bin", "python3"),
                os.path.join(root, "venv", "bin", "python"),
            ])

        for p in expanded:
            if p and os.path.isfile(p):
                bname = os.path.basename(p).lower()
                if bname.startswith("python") and not bname.startswith("pythonw"):
                    return p
        return ""

    def _probe_resolve_script_import(self, api_path: str) -> bool:
        """Tests importing DaVinciResolveScript in an isolated child Python so native DLL aborts cannot crash BadWords."""
        if ResolveHandler._fusionscript_probe_result is not None:
            return ResolveHandler._fusionscript_probe_result
        try:
            py_exe = self._resolve_probe_python_exe()
            if not py_exe or not os.path.isfile(py_exe):
                log_warn("Isolated DaVinciResolveScript probe skipped: no Python executable found; skipping native fusionscript load.")
                ResolveHandler._fusionscript_probe_result = False
                return False
            import subprocess
            kwargs = {"capture_output": True, "timeout": 5}
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            res = subprocess.run(
                [py_exe, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import DaVinciResolveScript", api_path],
                **kwargs,
            )
            ok = (res.returncode == 0)
            if not ok:
                log_warn(f"Isolated DaVinciResolveScript probe failed (rc={res.returncode}); skipping native fusionscript load.")
            ResolveHandler._fusionscript_probe_result = ok
            return ok
        except Exception as e:
            log_warn(f"Isolated DaVinciResolveScript probe error ({e}); skipping native fusionscript load.")
            ResolveHandler._fusionscript_probe_result = False
            return False

    def _load_resolve_script_module(self, silent: bool = False):
        """Dynamically imports DaVinciResolveScript using path from OSDoctor."""
        if hasattr(self, 'bmd') and self.bmd:
            return
        if hasattr(self, 'os_doc') and self.os_doc:
            info = self.os_doc.get_resolve_installation_info()
            if not info.get("installed", False):
                return
        api_path = self.os_doc.get_resolve_api_path() if self.os_doc else None
        if not api_path: return
        if not self._probe_resolve_script_import(api_path):
            return

        try:
            if api_path not in sys.path:
                sys.path.append(api_path)
            import DaVinciResolveScript as bmd # type: ignore
            self.bmd = bmd
        except (ImportError, SystemError, OSError, RuntimeError) as e:
            if not silent or not isinstance(e, ImportError):
                log_warn(f"Could not load DaVinciResolveScript ({type(e).__name__}: {e}); falling back to Bridge/file mode.")

    def _connect(self, silent: bool = False):
        """Establishes connection to the running Resolve instance."""
        try:
            # If DaVinci Resolve is not installed on this system, exit immediately and cleanly
            if hasattr(self, 'os_doc') and self.os_doc:
                info = self.os_doc.get_resolve_installation_info()
                if not info.get("installed", False):
                    self.backend = None
                    return
            # ══════════════════════════════════════════════════════════════════════
            # 1. NATIVE RESOLVE CONNECTION (PRIORITY 1: EMBEDDED / DIRECT SCRIPTING)
            # ══════════════════════════════════════════════════════════════════════

            # 1.1. If self.resolve is already cached and responsive, reuse it
            if self.resolve:
                try:
                    self.project_manager = self.resolve.GetProjectManager()
                    self.project = self.project_manager.GetCurrentProject() if self.project_manager else None
                    if self.project:
                        self.backend = 'native'
                        self.media_pool = self.project.GetMediaPool()
                        self.timeline = self.project.GetCurrentTimeline()
                        if self.timeline:
                            self.fps = self.timeline.GetSetting("timelineFrameRate")
                            try: self.fps = float(self.fps)
                            except (TypeError, ValueError): self.fps = 24.0
                        else:
                            self.fps = 24.0
                        log_info(f"Connected to Resolve (native cached). Project: {self.project.GetName()}, FPS: {self.fps}")
                        return
                except Exception:
                    self.resolve = None
                    self.project = None
                    self.project_manager = None

            # 1.2. Embedded in-process execution: Resolve passes 'resolve', 'bmd', or 'fusion'
            #      into globals / builtins / __main__ when executed via Workspace -> Scripts -> BadWords.
            import __main__
            for container in (builtins, __main__):
                if hasattr(container, "resolve") and getattr(container, "resolve"):
                    obj = getattr(container, "resolve")
                    if type(obj).__name__ != 'ResolveHandler' and hasattr(obj, 'GetProjectManager'):
                        self.resolve = obj
                        break

            if not self.resolve:
                for container in (builtins, __main__):
                    for attr in ("fusion", "fu"):
                        if hasattr(container, attr) and getattr(container, attr):
                            try:
                                fu = getattr(container, attr)
                                if hasattr(fu, "GetResolve"):
                                    obj = fu.GetResolve()
                                    if obj and hasattr(obj, 'GetProjectManager'):
                                        self.resolve = obj
                                        break
                            except Exception:
                                pass
                    if self.resolve:
                        break

            if not self.resolve:
                for container in (builtins, __main__):
                    if hasattr(container, "bmd") and getattr(container, "bmd"):
                        try:
                            b = getattr(container, "bmd")
                            if hasattr(b, "scriptapp"):
                                obj = b.scriptapp("Resolve")
                                if obj and hasattr(obj, 'GetProjectManager'):
                                    self.resolve = obj
                                    break
                        except Exception:
                            pass
                    if self.resolve:
                        break

            # 1.3. External scripting: ONLY attempt bmd.scriptapp("Resolve") on Studio or Unknown
            #      DaVinci Resolve Free explicitly blocks external scripting.
            #      Calling bmd.scriptapp("Resolve") on Free can freeze the UI in fusionscript.dll!
            #      Therefore, for Free edition, skip external scripting entirely and go straight to Bridge.
            edition_info = self.get_resolve_edition_info()
            is_free = (edition_info.get("edition") == "Free")
            is_free_21_1 = (is_free and edition_info.get("is_21_1_or_newer", False))

            # Fast OS process guard before attempting either external native scripting or Bridge ping
            # (eliminates pointless 1.5-3.0s startup timeouts when DaVinci Resolve is not running).
            resolve_proc_running = True
            if not self.resolve and hasattr(self, 'os_doc') and self.os_doc and hasattr(self.os_doc, 'is_process_running'):
                resolve_proc_running = bool(
                    self.os_doc.is_process_running(["Resolve", "resolve", "DaVinci Resolve", "fuscript"])
                )
                if hasattr(self.os_doc, 'cleanup_stale_bridge_processes'):
                    only_resolve_running = bool(
                        self.os_doc.is_process_running(["Resolve", "resolve", "DaVinci Resolve"])
                    )
                    self.os_doc.cleanup_stale_bridge_processes(resolve_running=only_resolve_running)

            if not self.resolve and not is_free and resolve_proc_running:
                if not hasattr(self, 'bmd') or not self.bmd:
                    self._load_resolve_script_module()
                if hasattr(self, 'bmd') and self.bmd:
                    try:
                        obj = self.bmd.scriptapp("Resolve")
                        if obj and hasattr(obj, 'GetProjectManager'):
                            self.resolve = obj
                    except Exception as e:
                        if not silent:
                            log_warn(f"External scriptapp('Resolve') attempt: {e}")

            # 1.4. If native resolve object was acquired, initialize project and timeline
            if self.resolve:
                try:
                    self.project_manager = self.resolve.GetProjectManager()
                    self.project = self.project_manager.GetCurrentProject() if self.project_manager else None
                except Exception as e:
                    self.project_manager = None
                    self.project = None
                    self.resolve = None
                    if not silent:
                        log_error(f"Failed to access Resolve project manager: {e}")

                if self.project:
                    self.backend = 'native'
                    self.media_pool = self.project.GetMediaPool()
                    self.timeline = self.project.GetCurrentTimeline()
                    if self.timeline:
                        self.fps = self.timeline.GetSetting("timelineFrameRate")
                        try: self.fps = float(self.fps)
                        except (TypeError, ValueError) as e:
                            if not silent:
                                log_error(f"_connect: failed to parse FPS '{self.fps}', falling back to 24.0: {e}")
                            self.fps = 24.0
                    else:
                        self.fps = 24.0

                    try:
                        if hasattr(self.resolve, 'GetVersion'):
                            v = self.resolve.GetVersion()
                            if isinstance(v, (list, tuple)):
                                self.bridge_version = ".".join(str(x) for x in v[:3])
                            elif isinstance(v, str):
                                self.bridge_version = v
                        if hasattr(self.resolve, 'GetProductName'):
                            self.bridge_product_name = str(self.resolve.GetProductName() or "")
                    except Exception:
                        pass
                    
                    log_info(f"Connected to Resolve (native). Project: {self.project.GetName()}, FPS: {self.fps}")
                    return
                else:
                    if not silent:
                        log_error("No project is open in Resolve.")

            # ══════════════════════════════════════════════════════════════════════
            # 2. RESOLVE FREE / BRIDGE FALLBACK (PRIORITY 2: EXTERNAL LAUNCH WITH BRIDGE)
            # ══════════════════════════════════════════════════════════════════════
            if resolve_proc_running and self.bridge_client.is_bridge_alive(timeout_secs=2.5):
                try:
                    res = self.bridge_client.call("GetTimelineInfo", timeout_secs=6.0)
                    if res and res.get("ok"):
                        self.backend = 'bridge'
                        self.bridge_project_name = res.get("project", "")
                        self.bridge_timeline_name = res.get("current_timeline", "")
                        self.bridge_product_name = res.get("product_name", "")
                        self.bridge_version = res.get("version", "")
                        self.fps = float(res.get("fps", 24.0))
                        self.bridge_start_frame = int(res.get("start_frame", 0))
                        self.bridge_timelines = res.get("timelines", [])
                        log_info(f"Connected to Resolve via BadWords Bridge. Project: {self.bridge_project_name}, FPS: {self.fps}")
                        if self.is_mas_sandbox_active() and not getattr(self, "_mas_connect_logged", False):
                            self._mas_connect_logged = True
                            log_info(
                                "[MAS Sandbox] Mac App Store DaVinci Resolve detected: "
                                "Bridge mailbox and Resolve exchange files run inside the MAS sandbox container. "
                                "Apple App Sandbox blocks direct BadWords.py menu execution and native Studio API; "
                                "for native mode without sandbox restrictions, use Blackmagic Design's standalone installer."
                            )
                        return
                except Exception as b_err:
                    if not silent:
                        log_warn(f"Bridge connection check: {b_err}")
                    self._report_bridge_technical_error("GetTimelineInfo", b_err)

            self.backend = None
            if not silent:
                log_error("Could not connect to Resolve API object or Bridge.")
                if is_free_21_1:
                    log_info("[Tip] DaVinci Resolve Free 21.1+: open DaVinci Resolve and run 'Workspace -> Scripts -> BadWords Bridge'.")
                elif is_free:
                    log_info("[Tip] DaVinci Resolve Free: run 'Workspace -> Scripts -> BadWords' in Resolve, or start 'BadWords Bridge'.")
                else:
                    log_info("[Tip] Ensure DaVinci Resolve is running and a project is open.")
        except Exception as e:
            self.backend = None
            if not silent:
                log_error(f"Connection Error: {e}")

    def refresh_context(self, silent: bool = False):
        """Re-fetches current project/timeline in case user switched them."""
        self._tracks_cache = {}
        self._cached_start_frame = None
        self._cached_start_frame_tl_id = None
        self._connect(silent=silent)

    def is_connected(self) -> bool:
        """Returns True if successfully connected to a running DaVinci Resolve instance with an active project."""
        if self.backend == 'native':
            return bool(self.resolve is not None and self.project is not None)
        elif self.backend == 'bridge':
            return bool(self.bridge_project_name)
        return False

    def is_bridge_connected(self) -> bool:
        """Returns True if connected via Mailbox Bridge."""
        return bool(self.backend == 'bridge' and self.bridge_project_name)

    def is_mas_sandbox_active(self) -> bool:
        """Returns True when Resolve connection or local Resolve install is using a Mac App Store sandbox container."""
        bc = getattr(self, "bridge_client", None)
        if bc is not None and hasattr(bc, "is_mas_bridge_active"):
            try:
                if bc.is_mas_bridge_active() is True:
                    return True
            except Exception:
                pass
        if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_resolve_installation_info"):
            try:
                info = self.os_doc.get_resolve_installation_info()
                if isinstance(info, dict) and info.get("is_mas") is True:
                    return True
            except Exception:
                pass
        return False

    def stop_bridge(self) -> bool:
        """Sends Exit command to BadWords Bridge to shut it down inside DaVinci Resolve."""
        if self.backend != 'bridge':
            return False
        try:
            res = self.bridge_client.call("Exit", timeout_secs=2.0)
            self.backend = None
            self.bridge_project_name = ""
            self.bridge_timeline_name = ""
            self.bridge_timelines = []
            log_info("BadWords Bridge stopped successfully.")
            return bool(res and res.get("ok"))
        except Exception as e:
            log_error(f"stop_bridge error: {e}")
            self.backend = None
            return False

    def get_resolve_edition_info(self) -> dict:
        """Returns edition ('Studio'|'Free'), version, and whether 21.1+ from OSDoctor."""
        if hasattr(self.os_doc, 'get_resolve_installation_info'):
            return self.os_doc.get_resolve_installation_info()
        return {"installed": False, "edition": "Unknown", "version": "", "is_21_1_or_newer": False}

    def is_free_21_1_or_newer(self) -> bool:
        """Returns True if running DaVinci Resolve Free 21.1 or newer."""
        import re

        # 1. Authoritative check via active Bridge or Native connection (live Resolve instance)
        prod = (getattr(self, 'bridge_product_name', '') or '').lower()
        ver = getattr(self, 'bridge_version', '') or ''
        if prod or ver:
            is_studio = 'studio' in prod
            if is_studio:
                return False
            if ver:
                try:
                    parts = [int(p) for p in re.findall(r'\d+', ver)]
                    if parts:
                        major = parts[0]
                        minor = parts[1] if len(parts) > 1 else 0
                        return (major > 21) or (major == 21 and minor >= 1)
                except Exception:
                    pass

        # 2. Local system / native inspection
        info = self.get_resolve_edition_info()
        if info.get("installed"):
            if info.get("edition") == "Studio":
                return False
            if info.get("edition") == "Free":
                return bool(info.get("is_21_1_or_newer"))

        return False

    def get_current_project_name(self) -> str:
        """Returns the active DaVinci Resolve project name, or empty string."""
        if self.backend == 'native' and self.project:
            try:
                return self.project.GetName() or ""
            except Exception:
                pass
        elif self.backend == 'bridge':
            return self.bridge_project_name or ""
        return ""

    def get_current_timeline_name(self) -> str:
        """Returns the name of the currently active timeline in DaVinci Resolve."""
        if self.backend == 'bridge':
            if not self.bridge_timeline_name:
                self.get_all_timelines()
            return self.bridge_timeline_name or ""
        elif self.backend == 'native' and self.project:
            try:
                tl = self.project.GetCurrentTimeline()
                if tl:
                    self.timeline = tl
                    return tl.GetName() or ""
            except Exception:
                pass
            if self.timeline:
                try:
                    return self.timeline.GetName() or ""
                except Exception:
                    pass
        return ""

    def open_page(self, page_name: str = "edit") -> bool:
        """Opens the specified page in DaVinci Resolve (e.g. 'edit', 'cut', 'media')."""
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("OpenPage", {"page_name": page_name}, timeout_secs=2.0)
                return bool(res and res.get("ok"))
            except Exception:
                return False
        if self.resolve:
            try:
                self.resolve.OpenPage(page_name)
                return True
            except Exception:
                return False
        return False

    def get_timeline_start_frame(self):
        """Gets the starting timecode of the timeline in frames (cached to avoid 144 Hz GUI IPC)."""
        if self.backend == 'bridge':
            return self.bridge_start_frame
        if not self.timeline:
            return 0
        tl_id = id(self.timeline)
        if self._cached_start_frame is not None and self._cached_start_frame_tl_id == tl_id:
            return self._cached_start_frame
        try:
            start_f = int(self.timeline.GetStartFrame())
            self._cached_start_frame = start_f
            self._cached_start_frame_tl_id = tl_id
            return start_f
        except Exception as e:
            log_error(f"get_timeline_start_frame: {e}")
            return 86400  # Fallback 01:00:00:00 at 24fps

    def _async_worker(self):
        """Background thread worker to process UI jump/timeline sync without blocking Qt main thread."""
        while True:
            cmd = self._async_queue.get()
            if cmd is None:
                break
            cmd_type, args, kwargs = cmd

            # Coalesce consecutive jump commands to jump directly to latest position
            if cmd_type == 'jump':
                while not self._async_queue.empty():
                    try:
                        peek = self._async_queue.get_nowait()
                        if peek[0] == 'jump':
                            cmd = peek
                            cmd_type, args, kwargs = cmd
                        else:
                            self._async_queue.put(peek)
                            break
                    except queue.Empty:
                        break

            try:
                if cmd_type == 'jump':
                    self._do_jump_to_seconds(*args, **kwargs)
                elif cmd_type == 'set_timeline':
                    self._do_set_current_timeline(*args, **kwargs)
            except Exception as e:
                log_error(f"Async resolve worker error ({cmd_type}): {e}")
            finally:
                self._async_queue.task_done()

    def set_current_timeline(self, timeline_name: str, async_exec: bool = False) -> bool:
        """
        Sets the active timeline in Resolve by name.
        If async_exec is True, dispatches to background worker immediately without blocking UI.
        """
        if not timeline_name:
            return False

        if async_exec:
            self._async_queue.put(('set_timeline', (timeline_name,), {}))
            return True

        return self._do_set_current_timeline(timeline_name)

    def _do_set_current_timeline(self, timeline_name: str) -> bool:
        if not timeline_name:
            return False

        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("SetCurrentTimeline", {"timeline_name": timeline_name}, timeout_secs=3.0)
                if res and res.get("ok"):
                    self.bridge_timeline_name = timeline_name
                    self._cached_start_frame = None
                    self._cached_start_frame_tl_id = None
                    return True
                return False
            except Exception as e:
                log_error(f"set_current_timeline (bridge) error: {e}")
                return False

        if not self.project:
            return False

        try:
            curr_tl = self.project.GetCurrentTimeline()
            if curr_tl and curr_tl.GetName() == timeline_name:
                if self.timeline is not curr_tl:
                    self._cached_start_frame = None
                    self._cached_start_frame_tl_id = None
                self.timeline = curr_tl
                return True

            count = self.project.GetTimelineCount() or 0
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    self.project.SetCurrentTimeline(tl)
                    self.timeline = tl
                    self._cached_start_frame = None
                    self._cached_start_frame_tl_id = None
                    return True
        except Exception as e:
            log_error(f"set_current_timeline error: {e}")
        return False

    def jump_to_seconds(self, seconds, timeline_name: str = None, async_exec: bool = True):
        """
        Moves playhead to a specific second in the timeline.
        By default executes asynchronously so it NEVER blocks the Qt UI.
        """
        if async_exec:
            self._async_queue.put(('jump', (seconds,), {'timeline_name': timeline_name}))
            return

        self._do_jump_to_seconds(seconds, timeline_name)

    def _do_jump_to_seconds(self, seconds, timeline_name: str = None):
        if self.backend == 'bridge':
            try:
                payload = {"seconds": seconds, "fps": self.fps}
                if timeline_name:
                    payload["timeline_name"] = timeline_name
                self.bridge_client.call("JumpToSeconds", payload, timeout_secs=2.0)
            except Exception as e:
                log_error(f"jump_to_seconds (bridge) error: {e}")
            return

        if not self.resolve or not self.timeline: return
        
        try:
            if timeline_name and self.project:
                curr_tl = self.timeline
                if not curr_tl or curr_tl.GetName() != timeline_name:
                    self._do_set_current_timeline(timeline_name)

            # Open Edit Page first
            self.resolve.OpenPage("edit")
            
            start_tc = self.get_timeline_start_frame()
            target_frame = start_tc + round(seconds * self.fps)
            
            self.timeline.SetCurrentTimecode(self._frames_to_tc(target_frame))
        except Exception as e:
            log_error(f"jump_to_seconds error: {e}")

    def _frames_to_tc(self, frames):
        """Helper to convert frames to SMPTE Timecode string."""
        # INVARIANT (Point 13): Round fractional FPS (23.976->24, 29.97->30, 59.94->60)
        # to match AudioPreviewWidget, BadWords Bridge.lua, and resolve_py_bridge.py.
        fps = max(1, int(round(float(self.fps or 24.0))))
        frames = max(0, int(frames))

        f = frames % fps
        s = (frames // fps) % 60
        m = (frames // (fps * 60)) % 60
        h = (frames // (fps * 3600))

        return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"

    def _resolve_rendered_audio_output(self, export_path: str, unique_id: str, reported_path: str = None) -> str:
        """
        Verifies rendered audio file exists and has non-zero size. If Resolve split multi-channel
        tracks into `<unique_id>_A01_L.wav` / `_A01_R.wav` (etc.), mixes them via FFmpeg into `<unique_id>.wav`.
        """
        if reported_path and os.path.isfile(reported_path) and os.path.getsize(reported_path) > 0:
            return reported_path
        if not export_path or not os.path.isdir(export_path):
            return None

        expected_wav = os.path.join(export_path, f"{unique_id}.wav")
        if os.path.isfile(expected_wav) and os.path.getsize(expected_wav) > 0:
            return expected_wav

        audio_exts = (".wav", ".mov", ".mp4", ".m4a", ".aiff", ".flac")
        matched = []
        try:
            for fn in sorted(os.listdir(export_path)):
                if fn.startswith(unique_id) and fn.lower().endswith(audio_exts):
                    fp = os.path.join(export_path, fn)
                    if os.path.isfile(fp) and os.path.getsize(fp) > 0:
                        matched.append(fp)
        except Exception:
            pass

        if len(matched) == 1:
            return matched[0]
        if len(matched) > 1:
            ffmpeg_cmd = "ffmpeg"
            if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_ffmpeg_cmd"):
                try:
                    cmd = self.os_doc.get_ffmpeg_cmd()
                    if isinstance(cmd, str) and cmd:
                        ffmpeg_cmd = cmd
                except Exception:
                    pass
            import subprocess
            ff_args = [ffmpeg_cmd, "-y", "-nostdin"]
            for mp in matched:
                ff_args.extend(["-i", mp])
            ff_args.extend([
                "-filter_complex",
                f"amix=inputs={len(matched)}:duration=longest:normalize=0",
                "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1",
                expected_wav,
            ])
            total_mb = 0.0
            try:
                total_mb = sum(os.path.getsize(p) for p in matched) / (1024.0 * 1024.0)
            except OSError:
                total_mb = 0.0
            merge_timeout = max(180, int(total_mb * 0.25) + 120)
            try:
                kwargs = self.os_doc.get_subprocess_kwargs() if (getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_subprocess_kwargs")) else {}
                res = subprocess.run(
                    ff_args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=merge_timeout,
                    **kwargs,
                )
                if res.returncode == 0 and os.path.isfile(expected_wav) and os.path.getsize(expected_wav) > 0:
                    log_info(f"render_audio: merged {len(matched)} split Resolve audio files into {expected_wav}")
                    return expected_wav
            except Exception as me:
                log_warn(f"render_audio: FFmpeg merge of split Resolve audio files failed ({me}); using {matched[0]}")
            return matched[0]

        log_error(f"render_audio: Resolve produced no audio file matching '{unique_id}' in {export_path}")
        return None

    @staticmethod
    def _get_render_output_bytes(export_path: str, unique_id: str) -> int:
        """Returns total size in bytes of existing files in export_path matching unique_id prefix."""
        if not export_path or not unique_id:
            return 0
        total = 0
        try:
            for fn in os.listdir(export_path):
                if fn.startswith(unique_id):
                    fp = os.path.join(export_path, fn)
                    try:
                        if os.path.isfile(fp):
                            total += os.path.getsize(fp)
                    except OSError:
                        pass
        except OSError:
            return 0
        return total

    def render_audio(
        self,
        unique_id,
        export_path,
        timeline_name=None,
        track_indices=None,
        end_frame_override=None,
        progress_callback=None,
        is_cancelled_cb=None,
    ):
        """
        Renders audio from the specified timeline to a WAV file.
        # INVARIANT (#032): Progress-based stall watchdog (no hardcoded 600s total timeout);
        # StopRendering() before DeleteRenderJob(pid).
        """
        self.last_render_audio_error = None

        if self.backend == 'bridge':
            if is_cancelled_cb and is_cancelled_cb():
                self.last_render_audio_error = "cancelled"
                return None
            req_args = {
                "unique_id": unique_id,
                "export_path": export_path,
                "timeline_name": timeline_name,
                "track_indices": track_indices,
                "end_frame_override": end_frame_override,
            }
            job_id = None
            try:
                start_res = self.bridge_client.call("StartAudioRender", req_args, timeout_secs=25.0)

                # Backwards compatibility if an older BadWords Bridge.lua is still loaded in Resolve
                if start_res and "Unknown function" in str(start_res.get("error", "")):
                    log_warn("render_audio: older Bridge detected, falling back to blocking RenderAudio.")
                    res = self.bridge_client.call("RenderAudio", req_args, timeout_secs=300.0)
                    if res and res.get("ok"):
                        out = self._resolve_rendered_audio_output(export_path, unique_id, res.get("file_path"))
                        if not out:
                            self.last_render_audio_error = "failed"
                        return out
                    log_error(f"render_audio (bridge legacy) failed: {res.get('error') if res else 'unknown'}")
                    self.last_render_audio_error = "failed"
                    return None

                if not start_res or not start_res.get("ok"):
                    log_error(f"render_audio (bridge start) failed: {start_res.get('error') if start_res else 'unknown'}")
                    self.last_render_audio_error = "failed"
                    return None

                job_id = start_res.get("job_id")
                last_pct = -1
                last_bytes = self._get_render_output_bytes(export_path, unique_id)
                last_activity_ts = time.time()
                inactivity_timeout_s = 300.0
                ready_idle_since = None
                not_in_prog_other_ticks = 0
                consecutive_poll_errors = 0

                while True:
                    if self._sleep_interruptible(0.5, is_cancelled_cb):
                        log_info("render_audio (bridge): cancelled by user.")
                        try:
                            self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                        except Exception:
                            pass
                        self.last_render_audio_error = "cancelled"
                        return None

                    try:
                        poll_res = self.bridge_client.call("PollAudioRender", {
                            "job_id": job_id,
                            "export_path": export_path,
                            "unique_id": unique_id,
                        }, timeout_secs=15.0)
                    except Exception as poll_err:
                        consecutive_poll_errors += 1
                        log_warn(f"render_audio (bridge poll) error ({consecutive_poll_errors}/5): {poll_err}")
                        if consecutive_poll_errors >= 5:
                            try:
                                self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self.last_render_audio_error = "failed"
                            return None
                        continue

                    if not poll_res:
                        consecutive_poll_errors += 1
                        log_warn(f"render_audio (bridge poll) empty response ({consecutive_poll_errors}/5)")
                        if consecutive_poll_errors >= 5:
                            log_error("render_audio (bridge): 5 consecutive empty poll responses; cancelling.")
                            try:
                                self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self.last_render_audio_error = "failed"
                            return None
                        continue

                    consecutive_poll_errors = 0
                    state = str(poll_res.get("state", "")).lower()
                    pct = int(poll_res.get("progress") or 0)
                    if pct > last_pct:
                        last_pct = pct
                        last_activity_ts = time.time()
                    cur_bytes = self._get_render_output_bytes(export_path, unique_id)
                    if cur_bytes > last_bytes:
                        last_bytes = cur_bytes
                        last_activity_ts = time.time()
                    if progress_callback and "progress" in poll_res:
                        try:
                            progress_callback(pct)
                        except Exception:
                            pass

                    if state == "complete":
                        out = self._resolve_rendered_audio_output(export_path, unique_id, poll_res.get("file_path"))
                        if not out:
                            self.last_render_audio_error = "failed"
                        return out
                    if state == "cancelled":
                        log_info("render_audio (bridge poll): job reported cancelled.")
                        self.last_render_audio_error = "cancelled"
                        return None
                    if state == "failed" or (poll_res.get("ok") is False and poll_res.get("error")):
                        log_error(f"render_audio (bridge poll) failed: {poll_res.get('error')}")
                        self.last_render_audio_error = "failed"
                        return None

                    in_prog = bool(poll_res.get("in_progress"))
                    if not in_prog:
                        if state in ("ready", "queued", ""):
                            not_in_prog_other_ticks = 0
                            if ready_idle_since is None:
                                ready_idle_since = time.time()
                            elif (time.time() - ready_idle_since) >= 15.0:
                                log_error("render_audio (bridge): job stayed Ready/Queued for 15s without starting; cancelling.")
                                try:
                                    self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                self.last_render_audio_error = "stalled"
                                return None
                        else:
                            ready_idle_since = None
                            not_in_prog_other_ticks += 1
                            if not_in_prog_other_ticks >= 3:
                                log_error(f"render_audio (bridge): stopped unexpectedly in state '{state}' (in_progress=False); cancelling.")
                                try:
                                    self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                self.last_render_audio_error = "failed"
                                return None
                    else:
                        ready_idle_since = None
                        not_in_prog_other_ticks = 0
                        # No fixed total cap while Resolve actively advances % or grows output bytes; abort only on 300s inactivity
                        if (time.time() - last_activity_ts) >= inactivity_timeout_s:
                            log_error(f"render_audio (bridge): stalled at {max(0, last_pct)}% with no progress for {int(inactivity_timeout_s)}s; cancelling.")
                            try:
                                self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self.last_render_audio_error = "stalled"
                            return None
            except Exception as e:
                log_error(f"render_audio (bridge) error: {e}")
                if job_id:
                    try:
                        self.bridge_client.call("CancelAudioRender", {"job_id": job_id}, timeout_secs=3.0)
                    except Exception:
                        pass
                if self.last_render_audio_error is None:
                    self.last_render_audio_error = "failed"
            return None

        if not self.project or not self.timeline:
            self.last_render_audio_error = "failed"
            return None

        target_file = os.path.join(export_path, f"{unique_id}.wav")

        # ── 1. Switch to the requested timeline (if specified) ────────────────
        original_timeline = self.timeline
        switched_timeline = False

        if timeline_name and timeline_name != self.timeline.GetName():
            tl_count = self.project.GetTimelineCount()
            for i in range(1, tl_count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl.GetName() == timeline_name:
                    self.project.SetCurrentTimeline(tl)
                    self.timeline = tl
                    switched_timeline = True
                    log_info(f"Switched to timeline: {timeline_name}")
                    break
            if not switched_timeline:
                log_error(f"Timeline '{timeline_name}' not found. Using current timeline.")

        render_timeline = self.timeline

        # ── 2. Mute / solo audio tracks (if specific tracks were requested) ───
        mute_state_backup = []  # List of indices we explicitly muted
        track_isolated = False
        working_set_name = None

        if track_indices:
            a_track_count = render_timeline.GetTrackCount("audio")
            
            # If all tracks are selected, we skip isolation entirely!
            if len(track_indices) == a_track_count:
                track_indices = None

        if track_indices:
            for _set_name, _get_name in [
                ("SetTrackEnable",   "GetTrackEnable"),
                ("SetTrackEnable",   "GetIsTrackEnabled"),
                ("SetTrackEnabled",  "GetIsTrackEnabled"),
                ("SetTrackEnabled",  "GetTrackEnable"),
            ]:
                if track_isolated:
                    break
                try:
                    _set = getattr(render_timeline, _set_name)
                    _get = getattr(render_timeline, _get_name)
                    if not callable(_set) or not callable(_get):
                        continue

                    # Only mute tracks that are CURRENTLY enabled AND NOT in track_indices
                    for idx in range(1, a_track_count + 1):
                        is_enabled = bool(_get("audio", idx))
                        if is_enabled and (idx not in track_indices):
                            _set("audio", idx, False)
                            mute_state_backup.append(idx)

                    track_isolated = True
                    working_set_name = _set_name
                    log_info(f"Track isolation via {_set_name} / {_get_name}: {track_indices}")
                except Exception:
                    mute_state_backup.clear()

            if not track_isolated:
                log_error("Track isolation unavailable in this Resolve version - rendering all audio tracks instead.")

        # ── 3. Configure render range and execute ─────────────────────────────
        render_ok = False
        mark_range_set = False
        pid = None
        pid_deleted = False
        # These are captured inside the try block and accessed in finally for restore
        _tl_start_for_restore = None
        _tl_end_for_restore   = None

        try:
            if self.resolve:
                try:
                    self.resolve.OpenPage("deliver")
                    time.sleep(0.15)
                except Exception:
                    pass
            self.project.LoadRenderPreset("Audio Only")
            try:
                self.project.SetCurrentRenderMode(1)
            except Exception:
                pass

            tl_start = render_timeline.GetStartFrame()
            tl_end   = render_timeline.GetEndFrame()
            _tl_start_for_restore = tl_start
            _tl_end_for_restore   = tl_end

            if end_frame_override is not None:
                # Convert relative frame to absolute (add TL timecode start offset)
                abs_end_frame = tl_start + end_frame_override
                abs_end_frame = min(abs_end_frame, tl_end)
                log_info(f"render_audio: limiting render to frame {abs_end_frame} "
                         f"(relative {end_frame_override}, tl_start={tl_start})")

                core_audio_settings = {
                    "SelectAllFrames": 0,
                    "MarkIn":          tl_start,
                    "MarkOut":         abs_end_frame,
                    "TargetDir":       export_path,
                    "CustomName":      unique_id,
                    "ExportVideo":     False,
                    "ExportAudio":     True,
                }
                mark_range_set = True
            else:
                core_audio_settings = {
                    "SelectAllFrames": 1,
                    "TargetDir":       export_path,
                    "CustomName":      unique_id,
                    "ExportVideo":     False,
                    "ExportAudio":     True,
                }

            rs_audio_ok = self.project.SetRenderSettings(core_audio_settings)
            if rs_audio_ok is False:
                self.project.SetRenderSettings({"TargetDir": export_path, "CustomName": unique_id})
                self.project.SetRenderSettings({"ExportVideo": False, "ExportAudio": True})
            try:
                self.project.SetRenderSettings({
                    "AudioCodec":      "wav",
                    "AudioBitDepth":   16,
                    "AudioSampleRate": 48000,
                })
            except Exception:
                pass

            pid = self.project.AddRenderJob()
            if not pid:
                log_error("render_audio: AddRenderJob() returned empty/None job ID.")
                self.last_render_audio_error = "failed"
                render_ok = False
            else:
                started = self.project.StartRendering(pid)
                if not started:
                    self.project.StartRendering()

                # Progress-based stall watchdog: no fixed 600s total timeout while Resolve
                # advances CompletionPercentage or writes output bytes; abort on >=300s stall.
                inactivity_timeout_s = 300.0
                last_pct = -1
                last_emitted_pct = -1
                last_bytes = self._get_render_output_bytes(export_path, unique_id)
                last_activity_ts = time.time()
                ready_idle_since = None
                not_in_prog_rendering_ticks = 0
                render_stalled = False
                render_cancelled = False

                while True:
                    if is_cancelled_cb and is_cancelled_cb():
                        log_info("render_audio: cancelled by user.")
                        try:
                            self.project.StopRendering()
                        except Exception:
                            pass
                        render_cancelled = True
                        self.last_render_audio_error = "cancelled"
                        render_ok = False
                        break

                    in_prog = bool(self.project.IsRenderingInProgress())
                    status = self.project.GetRenderJobStatus(pid)
                    s_job = str(status.get("JobStatus") or status.get("Status") or "") if isinstance(status, dict) else ""

                    if isinstance(status, dict) and "CompletionPercentage" in status:
                        pct = max(0, min(100, int(status.get("CompletionPercentage") or 0)))
                        if pct > last_pct:
                            last_pct = pct
                            last_activity_ts = time.time()
                        if progress_callback and pct != last_emitted_pct:
                            last_emitted_pct = pct
                            try:
                                progress_callback(pct)
                            except Exception:
                                pass

                    cur_bytes = self._get_render_output_bytes(export_path, unique_id)
                    if cur_bytes > last_bytes:
                        last_bytes = cur_bytes
                        last_activity_ts = time.time()

                    if s_job in ("Complete", "Completed"):
                        render_ok = True
                        if progress_callback and last_emitted_pct < 100:
                            try:
                                progress_callback(100)
                            except Exception:
                                pass
                        break
                    if s_job in ("Cancelled", "Failed"):
                        render_ok = False
                        self.last_render_audio_error = "failed"
                        log_error(f"Render failed. Status: {status}")
                        break

                    if not in_prog:
                        if s_job == "" and isinstance(status, dict) and status and "JobStatus" not in status and "Status" not in status:
                            render_ok = True
                            break
                        if s_job in ("Ready", "Queued", ""):
                            if ready_idle_since is None:
                                ready_idle_since = time.time()
                            elif (time.time() - ready_idle_since) >= 15.0:
                                log_error(f"render_audio: job stayed '{s_job or 'Ready'}' for 15s without starting; stopping and cancelling job.")
                                try:
                                    self.project.StopRendering()
                                except Exception:
                                    pass
                                render_stalled = True
                                self.last_render_audio_error = "stalled"
                                render_ok = False
                                break
                        else:
                            not_in_prog_rendering_ticks += 1
                            if not_in_prog_rendering_ticks >= 3:
                                recheck = self.project.GetRenderJobStatus(pid)
                                s_recheck = str(recheck.get("JobStatus") or recheck.get("Status") or "") if isinstance(recheck, dict) else ""
                                if s_recheck in ("Complete", "Completed"):
                                    render_ok = True
                                    if progress_callback and last_emitted_pct < 100:
                                        try:
                                            progress_callback(100)
                                        except Exception:
                                            pass
                                else:
                                    render_ok = False
                                    self.last_render_audio_error = "failed"
                                    log_error(f"Render failed (stopped unexpectedly). Status: {recheck}")
                                break
                    else:
                        ready_idle_since = None
                        not_in_prog_rendering_ticks = 0
                        if (time.time() - last_activity_ts) >= inactivity_timeout_s:
                            log_error(
                                f"render_audio: stalled at {max(0, last_pct)}% with no progress for "
                                f"{int(inactivity_timeout_s)}s; stopping and cancelling job."
                            )
                            try:
                                self.project.StopRendering()
                            except Exception:
                                pass
                            render_stalled = True
                            self.last_render_audio_error = "stalled"
                            render_ok = False
                            break

                    if self._sleep_interruptible(0.5, is_cancelled_cb):
                        log_info("render_audio: cancelled by user.")
                        try:
                            self.project.StopRendering()
                        except Exception:
                            pass
                        render_cancelled = True
                        self.last_render_audio_error = "cancelled"
                        render_ok = False
                        break

                self.project.DeleteRenderJob(pid)
                pid_deleted = True

        except Exception as e:
            log_error(f"Render error: {e}")
            if self.last_render_audio_error is None:
                self.last_render_audio_error = "failed"
            render_ok = False

        finally:
            if pid and not pid_deleted:
                if not render_ok:
                    try:
                        self.project.StopRendering()
                    except Exception:
                        pass
                try:
                    self.project.DeleteRenderJob(pid)
                except Exception:
                    pass
            # ── Step A: Restore render range ──────────────────────────────────
            # SetRenderSettings may trigger a Deliver page switch internally.
            # We do this FIRST before OpenPage so it doesn't undo our page switch.
            if mark_range_set:
                try:
                    _rs = _tl_start_for_restore
                    _re = _tl_end_for_restore
                    if _rs is None or _re is None:
                        _rs = render_timeline.GetStartFrame()
                        _re = render_timeline.GetEndFrame()
                    self.project.SetRenderSettings({
                        "SelectAllFrames": 1,
                        "MarkIn":          _rs,
                        "MarkOut":         _re,
                    })
                    log_info(f"render_audio: restored full render range (MarkIn={_rs}, MarkOut={_re}).")
                except Exception as rr_err:
                    log_error(f"render_audio: could not restore render range: {rr_err}")
                    try:
                        self.project.SetRenderSettings({"SelectAllFrames": 1})
                    except Exception:
                        pass

            # -- Step B: Return to Edit page --
            # Must happen AFTER SetRenderSettings (Step A) but BEFORE unmute (Step C).
            # SetTrackEnable only works correctly while on the Edit page.
            if self.resolve:
                try:
                    self.resolve.OpenPage("edit")
                    # Poll for page switch instead of fixed 1.0s wait
                    deadline = time.time() + 2.0
                    while self.resolve.GetCurrentPage() != "edit" and time.time() < deadline:
                        time.sleep(0.1)
                except Exception:
                    pass

            # -- Step C: Restore muted tracks --
            # Now on Edit page - track enable/disable is reliable here.
            if mute_state_backup and working_set_name:
                try:
                    _set = getattr(render_timeline, working_set_name)
                    if callable(_set):
                        for idx in mute_state_backup:
                            _set("audio", idx, True)
                        log_info(f"render_audio: unmuted tracks {mute_state_backup}.")
                except Exception as restore_err:
                    log_error(f"Track restore via {working_set_name} failed: {restore_err}")

            # -- Step D: Restore original timeline --
            if switched_timeline and original_timeline:
                try:
                    self.project.SetCurrentTimeline(original_timeline)
                    self.timeline = original_timeline
                except Exception as tl_err:
                    log_error(f"Could not restore original timeline: {tl_err}")

        if not render_ok:
            if self.last_render_audio_error is None:
                self.last_render_audio_error = "failed"
            return None
        resolved_out = self._resolve_rendered_audio_output(export_path, unique_id, target_file)
        if not resolved_out and self.last_render_audio_error is None:
            self.last_render_audio_error = "failed"
        return resolved_out

    def has_complex_timeline_video(self, timeline_name: str = None) -> bool:
        """
        Detects if the timeline has complex video arrangements (multiple video tracks,
        in-point trims, gaps, transitions, Fusion titles or generators) as opposed to
        raw clips placed back-to-back.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("CheckComplexVideo", {
                    "timeline_name": timeline_name or ""
                }, timeout_secs=5.0)
                if res and res.get("ok"):
                    return bool(res.get("is_complex", False))
            except Exception as e:
                log_error(f"has_complex_timeline_video (bridge) error: {e}")
            return False

        if not self.project:
            return False

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return False

            v_count = target_tl.GetTrackCount("video") or 0
            if v_count > 1:
                for vi in range(2, v_count + 1):
                    v_items = target_tl.GetItemListInTrack("video", vi) or []
                    if len(v_items) > 0:
                        return True

            items_v1 = target_tl.GetItemListInTrack("video", 1) or []
            if not items_v1:
                return False

            prev_end = None
            for item in items_v1:
                left_off = item.GetLeftOffset() or 0
                if left_off > 0:
                    return True  # Trimmed head / in-point
                s_f = item.GetStart()
                dur_f = item.GetDuration()
                if prev_end is not None and s_f != prev_end:
                    return True  # Gap between clips
                prev_end = s_f + dur_f

                mpi = item.GetMediaPoolItem()
                if not mpi:
                    return True  # Fusion title, solid color, generator, etc.

                # Check if transitions exist (callable guard avoids NoneType is not callable on partial Resolve bindings)
                left_tr_fn = getattr(item, "GetLeftTransition", None)
                if callable(left_tr_fn) and left_tr_fn():
                    return True
                right_tr_fn = getattr(item, "GetRightTransition", None)
                if callable(right_tr_fn) and right_tr_fn():
                    return True

            return False
        except Exception as e:
            log_error(f"has_complex_timeline_video error: {e}")
            return False

    @staticmethod
    def _is_audio_render_format_or_codec(fmt_val, codec_val) -> bool:
        """Returns True if Resolve render format/codec points to an audio-only target."""
        f = str(fmt_val or "").strip().lower()
        c = str(codec_val or "").strip().lower()
        if "audio" in f or "audio" in c:
            return True
        audio_tokens = ("wav", "mp3", "aac", "flac", "aiff", "m4a", "ogg", "lpcm", "pcm")
        return (f in audio_tokens) or (c in audio_tokens)

    def _load_video_render_preset(self):
        """Loads a real video render preset from GetRenderPresetList() instead of hardcoded 'Custom'."""
        if not self.project or not hasattr(self.project, "GetRenderPresetList"):
            return None
        try:
            presets_raw = self.project.GetRenderPresetList()
        except Exception:
            return None

        if isinstance(presets_raw, dict):
            raw_items = list(presets_raw.values())
        elif isinstance(presets_raw, (list, tuple)):
            raw_items = list(presets_raw)
        else:
            return None

        names = []
        for item in raw_items:
            pname = None
            if isinstance(item, str):
                pname = item
            elif isinstance(item, dict):
                pname = item.get("Name") or item.get("name") or item.get("PresetName")
            if isinstance(pname, str) and pname.strip():
                names.append(pname.strip())

        def _is_non_video_preset(name: str) -> bool:
            low = name.lower()
            return any(tok in low for tok in ("audio", "xml", "aaf", "wav", "mp3", "aac", "flac"))

        chosen = None
        for target in ("custom export", "h.264 master", "h.265 master", "prores"):
            for pname in names:
                if pname.lower() == target:
                    chosen = pname
                    break
            if chosen:
                break

        if not chosen:
            for pname in names:
                if not _is_non_video_preset(pname) and "prores" in pname.lower():
                    chosen = pname
                    break

        if not chosen:
            for pname in names:
                if not _is_non_video_preset(pname):
                    chosen = pname
                    break

        if chosen:
            try:
                self.project.LoadRenderPreset(chosen)
            except Exception:
                pass
        return chosen

    def _verify_non_audio_render_format(self) -> bool:
        """Checks GetCurrentRenderFormatAndCodec() to ensure Resolve did not fall back to an audio format."""
        try:
            cur_fc = self.project.GetCurrentRenderFormatAndCodec()
        except Exception:
            return True
        if isinstance(cur_fc, dict) and cur_fc:
            cur_f = cur_fc.get("format") or cur_fc.get("Format") or ""
            cur_c = cur_fc.get("codec") or cur_fc.get("Codec") or ""
            if self._is_audio_render_format_or_codec(cur_f, cur_c):
                log_warn(f"render_timeline_video_proxy: rejecting audio format/codec: {cur_fc}")
                return False
        return True

    PROXY_POLL_INTERVAL_SECONDS = 0.25

    @staticmethod
    def _sleep_interruptible(seconds: float, is_cancelled_cb=None) -> bool:
        """Sleeps in ~0.1s slices while checking cancellation; immune to mocked time.time() clocks."""
        total = max(0.0, float(seconds))
        if total <= 0.0:
            return bool(is_cancelled_cb and is_cancelled_cb())
        slice_len = 0.1
        n_slices = max(1, int(total / slice_len))
        rem = total - (n_slices * slice_len)
        for _ in range(n_slices):
            if is_cancelled_cb and is_cancelled_cb():
                return True
            time.sleep(slice_len)
        if rem > 0.005:
            if is_cancelled_cb and is_cancelled_cb():
                return True
            time.sleep(rem)
        return bool(is_cancelled_cb and is_cancelled_cb())

    @staticmethod
    def _cleanup_proxy_candidates(export_path: str, unique_id: str) -> None:
        if not export_path or not unique_id:
            return
        for ext in (".mp4", ".mov", ".avi", ".mkv", ".mxf"):
            cand = os.path.join(export_path, f"{unique_id}{ext}")
            if os.path.isfile(cand):
                try:
                    os.remove(cand)
                except Exception:
                    pass

    @staticmethod
    def _resolve_proxy_dimensions(resolution_choice: str) -> tuple[int, int]:
        """Maps user proxy resolution choice ('360p'/'480p'/'720p'/'1080p') to (width, height). Default: 360p."""
        r = str(resolution_choice or "360p").strip().lower()
        mapping = {
            "360p": (640, 360),
            "480p": (854, 480),
            "720p": (1280, 720),
            "1080p": (1920, 1080),
        }
        return mapping.get(r, (640, 360))

    @staticmethod
    def _user_proxy_codec_tokens(codec_choice: str) -> tuple[str, ...]:
        """Maps user proxy codec preference ('auto', 'h264', 'h265', 'dnxhr_lb', 'prores_proxy', 'mjpeg', 'cineform') to token hints."""
        c = str(codec_choice or "auto").strip().lower()
        if not c or c == "auto":
            return ()
        mapping = {
            "h264": ("h264", "h.264", "avc"),
            "h265": ("h265", "hevc"),
            "dnxhr_lb": ("dnxhr_lb", "dnxhr lb", "dnxhrlb", "dnxhr"),
            "prores_proxy": ("prores422proxy", "proxy", "prores422lt", "prores"),
            "mjpeg": ("mjpeg", "photojpeg", "jpeg"),
            "cineform": ("cineform", "cfhd"),
        }
        return mapping.get(c, (c,))

    def render_timeline_video_proxy(
        self,
        timeline_name: str,
        export_path: str,
        unique_id: str,
        progress_callback=None,
        is_cancelled_cb=None,
        cleanup_existing: bool = False,
        proxy_resolution: str = "360p",
        proxy_codec: str = "auto",
    ) -> str:
        """
        Renders a lightweight timeline video proxy (default 360p, configurable resolution & codec)
        in DaVinci Resolve for 100% visual fidelity of edited timelines (grades, Fusion titles, b-roll, cuts).
        Runs after transcription to prevent GPU/CUDA resource contention.
        Uses non-blocking Start/Poll/Cancel RPCs with >=0.70s polling so Resolve and Qt GUI never freeze.
        """
        proxy_w, proxy_h = self._resolve_proxy_dimensions(proxy_resolution)
        proxy_codec_pref = str(proxy_codec or "auto").strip().lower() or "auto"

        if cleanup_existing:
            self._cleanup_proxy_candidates(export_path, unique_id)
        if self.backend == 'bridge':
            skip_pairs = []
            skip_descs = []
            max_codec_retries = 3
            for attempt in range(max_codec_retries):
                job_id = None
                try:
                    start_res = self.bridge_client.call("StartVideoProxyRender", {
                        "unique_id": unique_id,
                        "export_path": export_path,
                        "timeline_name": timeline_name,
                        "skip_pairs": skip_pairs,
                        "skip_descs": skip_descs,
                        "proxy_width": proxy_w,
                        "proxy_height": proxy_h,
                        "proxy_codec": proxy_codec_pref,
                    }, timeout_secs=20.0)

                    # Backwards compatibility if an older BadWords Bridge.lua is still loaded in Resolve
                    if start_res and "Unknown function" in str(start_res.get("error", "")):
                        log_warn("render_timeline_video_proxy: older Bridge detected, falling back to blocking RenderVideoProxy.")
                        res = self.bridge_client.call("RenderVideoProxy", {
                            "unique_id": unique_id,
                            "export_path": export_path,
                            "timeline_name": timeline_name
                        }, timeout_secs=600.0)
                        if res and res.get("ok"):
                            return res.get("file_path")
                        log_error(f"render_timeline_video_proxy (bridge legacy) failed: {res.get('error') if res else 'unknown'}")
                        return None

                    if not start_res or not start_res.get("ok"):
                        log_error(f"render_timeline_video_proxy (bridge start) failed: {start_res.get('error') if start_res else 'unknown'}")
                        return None

                    job_id = start_res.get("job_id")
                    cur_fmt = str(start_res.get("format") or "")
                    cur_codec = str(start_res.get("codec") or "")
                    cur_desc = str(start_res.get("desc") or "")
                    ready_idle_since = None
                    last_pct = -1
                    last_emitted_pct = -1
                    last_progress_ts = time.time()
                    consecutive_poll_errors = 0
                    not_in_prog_other_ticks = 0
                    should_retry_next_codec = False

                    while True:
                        if self._sleep_interruptible(self.PROXY_POLL_INTERVAL_SECONDS, is_cancelled_cb):
                            try:
                                self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                            except Exception:
                                pass
                            self._cleanup_proxy_candidates(export_path, unique_id)
                            return None

                        try:
                            poll_res = self.bridge_client.call("PollVideoProxyRender", {
                                "job_id": job_id,
                                "export_path": export_path,
                                "unique_id": unique_id,
                            }, timeout_secs=10.0)
                        except Exception as poll_err:
                            consecutive_poll_errors += 1
                            log_warn(f"render_timeline_video_proxy (bridge poll) error ({consecutive_poll_errors}/5): {poll_err}")
                            if consecutive_poll_errors >= 5:
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break
                            continue

                        if not poll_res:
                            consecutive_poll_errors += 1
                            log_warn(f"render_timeline_video_proxy (bridge poll) empty response ({consecutive_poll_errors}/5)")
                            if consecutive_poll_errors >= 5:
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break
                            continue

                        consecutive_poll_errors = 0
                        state = str(poll_res.get("state", "")).lower()
                        pct = int(poll_res.get("progress") or 0)
                        if pct > last_pct:
                            last_pct = pct
                            last_progress_ts = time.time()
                        if progress_callback and "progress" in poll_res and pct != last_emitted_pct:
                            last_emitted_pct = pct
                            try:
                                progress_callback(pct)
                            except Exception:
                                pass

                        if state == "complete":
                            if poll_res.get("file_path"):
                                return poll_res.get("file_path")
                            log_warn(f"render_timeline_video_proxy (bridge poll) completed without file_path (format={cur_fmt}, codec={cur_codec}) - switching codec.")
                            should_retry_next_codec = True
                            break
                        if state in ("failed", "cancelled") or (poll_res.get("ok") is False and poll_res.get("error")):
                            log_warn(f"render_timeline_video_proxy (bridge poll) {state or 'failed'} (format={cur_fmt}, codec={cur_codec}): {poll_res.get('error')}")
                            should_retry_next_codec = True
                            break

                        in_prog = bool(poll_res.get("in_progress"))
                        if not in_prog:
                            if state in ("ready", "queued", ""):
                                not_in_prog_other_ticks = 0
                                if ready_idle_since is None:
                                    ready_idle_since = time.time()
                                elif time.time() - ready_idle_since >= 8.0:
                                    log_warn(f"render_timeline_video_proxy (bridge): job stayed Ready/Queued for 8s (format={cur_fmt}, codec={cur_codec}) - switching codec.")
                                    try:
                                        self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                    except Exception:
                                        pass
                                    should_retry_next_codec = True
                                    break
                            else:
                                ready_idle_since = None
                                not_in_prog_other_ticks += 1
                                if not_in_prog_other_ticks >= 3:
                                    log_warn(f"render_timeline_video_proxy (bridge): stopped unexpectedly in state '{state}' (in_progress=False, format={cur_fmt}, codec={cur_codec}) - switching codec.")
                                    try:
                                        self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                    except Exception:
                                        pass
                                    should_retry_next_codec = True
                                    break
                        else:
                            ready_idle_since = None
                            not_in_prog_other_ticks = 0
                            if last_pct < 100 and (time.time() - last_progress_ts) >= 30.0:
                                log_warn(f"render_timeline_video_proxy (bridge): stalled at {last_pct}% for 30s (format={cur_fmt}, codec={cur_codec}) - cancelling & trying next codec.")
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break
                            elif last_pct >= 100 and (time.time() - last_progress_ts) >= 120.0:
                                log_warn(f"render_timeline_video_proxy (bridge): stalled at 100% finalizing for 120s (format={cur_fmt}, codec={cur_codec}) - cancelling & trying next codec.")
                                try:
                                    self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=5.0)
                                except Exception:
                                    pass
                                should_retry_next_codec = True
                                break

                    if should_retry_next_codec and attempt + 1 < max_codec_retries:
                        if cur_fmt or cur_codec:
                            skip_pairs.append(f"{cur_fmt}::{cur_codec}")
                        if cur_desc:
                            skip_descs.append(cur_desc)
                        continue

                    return None
                except Exception as e:
                    log_error(f"render_timeline_video_proxy (bridge) error: {e}")
                    if job_id:
                        try:
                            self.bridge_client.call("CancelVideoProxyRender", {"job_id": job_id}, timeout_secs=3.0)
                        except Exception:
                            pass
                    return None
            return None

        if not self.project:
            return None

        target_file = None
        original_timeline = self.timeline
        switched_timeline = False

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return None

            if target_tl != self.timeline:
                self.project.SetCurrentTimeline(target_tl)
                self.timeline = target_tl
                switched_timeline = True

            if self.resolve:
                try:
                    self.resolve.OpenPage("deliver")
                    time.sleep(0.15)
                except Exception:
                    pass

            # Clear any leftover "Audio Only" preset via a real video preset, switch to Single Clip mode (1),
            # and explicitly enable ExportVideo=True / ExportAudio=False BEFORE querying or setting format/codec.
            self._load_video_render_preset()
            try:
                self.project.SetCurrentRenderMode(1)
            except Exception:
                pass
            try:
                init_rs_ok = self.project.SetRenderSettings({"ExportVideo": True, "ExportAudio": False})
                if init_rs_ok is False:
                    log_warn("render_timeline_video_proxy: initial SetRenderSettings(ExportVideo=True) returned False")
            except Exception:
                pass

            # Smart cross-platform format + codec selection across ALL formats so Linux Free
            # picks QuickTime DNxHR/CineForm/MJPEG before exotic MP4 codecs like APVYUV422_10.
            rf_formats = self.project.GetRenderFormats() or {}
            preferred_exts = ("mp4", "mov", "avi", "mkv")
            ordered_fmts = []
            seen_fmts = set()
            for want_ext in preferred_exts:
                for k, v in rf_formats.items():
                    ks, vs = str(k).lower(), str(v).lower()
                    if vs == want_ext or ks == want_ext or (want_ext == "mov" and "quicktime" in ks):
                        if (k, v) not in seen_fmts:
                            seen_fmts.add((k, v))
                            ordered_fmts.append((k, v))
            for k, v in rf_formats.items():
                ks, vs = str(k).lower(), str(v).lower()
                if "audio" not in ks and vs not in ("wav", "mp3", "aac", "flac", "aiff", "m4a", "ogg", "dpx", "exr", "tif", "tiff", "png", "jpg", "jpeg"):
                    if (k, v) not in seen_fmts:
                        seen_fmts.add((k, v))
                        ordered_fmts.append((k, v))

            fmt_codecs = []
            for f_name, f_ext in ordered_fmts:
                codecs = {}
                for f_arg in (f_ext, f_name):
                    try:
                        c = self.project.GetRenderCodecs(f_arg)
                        if isinstance(c, dict) and c:
                            codecs = c
                            break
                    except Exception:
                        pass
                if codecs:
                    fmt_codecs.append((f_name, f_ext, codecs))

            preferred_codec_tokens = (
                "h264", "h.264", "avc",
                "dnxhr_lb", "dnxhr lb",
                "mjpeg", "photojpeg", "jpeg",
                "prores422proxy", "proxy", "prores422lt",
                "cineform", "cfhd",
                "dnxhr_sq", "dnxhr sq", "dnxhr", "dnxhd",
                "gv_hq", "grass",
                "vp9", "av1", "h265", "hevc",
                "mpeg4", "mp4v",
            )

            def _is_excluded_proxy_codec(desc, cid):
                dl, cl = str(desc).lower(), str(cid).lower()
                return (
                    "uncompressed" in dl or "uncompressed" in cl
                    or "apvyuv" in dl or "apvyuv" in cl
                    or cl.startswith("apv") or "apv " in dl
                )

            proxy_candidates = []
            seen_cand = set()

            def _push_cand(f_name, f_ext, desc, cid):
                for f_arg in (f_ext, f_name):
                    if not f_arg:
                        continue
                    for c_arg in (cid, desc):
                        if not c_arg:
                            continue
                        key = (str(f_arg), str(c_arg))
                        if key not in seen_cand:
                            seen_cand.add(key)
                            proxy_candidates.append((f_arg, c_arg, str(desc)))

            user_codec_tokens = self._user_proxy_codec_tokens(proxy_codec_pref)
            for tok in user_codec_tokens:
                for f_name, f_ext, codecs in fmt_codecs:
                    for desc, cid in codecs.items():
                        if not _is_excluded_proxy_codec(desc, cid):
                            if tok in str(cid).lower() or tok in str(desc).lower():
                                _push_cand(f_name, f_ext, desc, cid)

            for tok in preferred_codec_tokens:
                for f_name, f_ext, codecs in fmt_codecs:
                    for desc, cid in codecs.items():
                        if not _is_excluded_proxy_codec(desc, cid):
                            if tok in str(cid).lower() or tok in str(desc).lower():
                                _push_cand(f_name, f_ext, desc, cid)
            for f_name, f_ext, codecs in fmt_codecs:
                for desc, cid in codecs.items():
                    if not _is_excluded_proxy_codec(desc, cid):
                        _push_cand(f_name, f_ext, desc, cid)
            for f_name, f_ext, codecs in fmt_codecs:
                for desc, cid in codecs.items():
                    _push_cand(f_name, f_ext, desc, cid)

            # Match Bridge resilience: up to 12 candidate formats/codecs and up to 3 runtime codec retries
            max_attempts = 12
            max_codec_retries = 3
            attempts = 0
            started_failures = 0
            failed_descs = set()
            failed_pairs = set()
            succeeded_descs = set()
            rej_set_fc = 0
            rej_add_job = 0
            rej_start = 0

            for f_arg, c_arg, c_desc in proxy_candidates:
                if is_cancelled_cb and is_cancelled_cb():
                    return None
                pair_key = f"{f_arg}::{c_arg}"
                ext_desc_key = f"{f_arg}::{c_desc}"
                if pair_key in failed_pairs or (c_desc and c_desc in failed_descs) or ext_desc_key in succeeded_descs:
                    continue

                try:
                    self.project.SetCurrentRenderMode(1)
                    self.project.SetRenderSettings({"ExportVideo": True, "ExportAudio": False})
                except Exception:
                    pass

                try:
                    if not self.project.SetCurrentRenderFormatAndCodec(f_arg, c_arg):
                        rej_set_fc += 1
                        continue
                except Exception:
                    rej_set_fc += 1
                    continue

                if not self._verify_non_audio_render_format():
                    continue

                attempts += 1
                succeeded_descs.add(ext_desc_key)
                pid = None
                started = False
                for use_scaled in (True, False):
                    render_settings = {
                        "SelectAllFrames": True,
                        "TargetDir": export_path,
                        "CustomName": unique_id,
                        "ExportVideo": True,
                        "ExportAudio": False,  # Video-only from Resolve; ResolveTimelineProxyWorker muxes the exact selected-tracks WAV via FFmpeg
                    }
                    try:
                        rs_ok = self.project.SetRenderSettings(render_settings)
                    except Exception:
                        rs_ok = False
                    if rs_ok is False:
                        # Fall back to applying core path/mode keys individually so an ignored optional key never blocks rendering
                        try:
                            rs_ok = self.project.SetRenderSettings({"TargetDir": export_path, "CustomName": unique_id})
                            self.project.SetRenderSettings({"SelectAllFrames": 1})
                            self.project.SetRenderSettings({"ExportVideo": True})
                            self.project.SetRenderSettings({"ExportAudio": False})
                        except Exception:
                            rs_ok = False
                    if rs_ok is False:
                        log_warn(f"render_timeline_video_proxy: SetRenderSettings rejected settings (scaled={use_scaled}, format={f_arg}, codec={c_arg})")
                        continue
                    if use_scaled:
                        try:
                            scale_ok = self.project.SetRenderSettings({"FormatWidth": proxy_w, "FormatHeight": proxy_h})
                        except Exception:
                            scale_ok = False
                        if scale_ok is False:
                            log_warn(f"render_timeline_video_proxy: SetRenderSettings rejected {proxy_w}x{proxy_h} scaling (format={f_arg}, codec={c_arg})")
                            continue
                    if not self._verify_non_audio_render_format():
                        continue

                    cand_pid = self.project.AddRenderJob()
                    if not cand_pid:
                        rej_add_job += 1
                        continue
                    cand_started = False
                    try:
                        cand_started = bool(self.project.StartRendering(cand_pid))
                    except Exception:
                        cand_started = False
                    if not cand_started:
                        try:
                            cand_started = bool(self.project.StartRendering())
                        except Exception:
                            cand_started = False
                    if cand_started:
                        pid = cand_pid
                        started = True
                        break
                    rej_start += 1
                    try:
                        self.project.DeleteRenderJob(cand_pid)
                    except Exception:
                        pass

                if started and pid:
                    ready_idle_since = None
                    not_in_prog_other_ticks = 0
                    last_pct = -1
                    last_emitted_pct = -1
                    last_progress_ts = time.time()
                    runtime_failed = False

                    while True:
                        if is_cancelled_cb and is_cancelled_cb():
                            try: self.project.StopRendering()
                            except Exception: pass
                            try: self.project.DeleteRenderJob(pid)
                            except Exception: pass
                            self._cleanup_proxy_candidates(export_path, unique_id)
                            return None
                        status = self.project.GetRenderJobStatus(pid)
                        in_prog = bool(self.project.IsRenderingInProgress())
                        s_job = status.get("JobStatus", "") if isinstance(status, dict) else ""
                        pct = int(status.get("CompletionPercentage", 0) or 0) if isinstance(status, dict) else 0
                        if pct > last_pct:
                            last_pct = pct
                            last_progress_ts = time.time()
                        if progress_callback and isinstance(status, dict) and "CompletionPercentage" in status and pct != last_emitted_pct:
                            last_emitted_pct = pct
                            try:
                                progress_callback(pct)
                            except Exception:
                                pass
                        if s_job in ("Complete", "Completed"):
                            break
                        if s_job in ("Cancelled", "Failed"):
                            log_warn(f"render_timeline_video_proxy: native job {s_job} (format={f_arg}, codec={c_arg}) - switching codec.")
                            runtime_failed = True
                            break
                        if not in_prog:
                            if s_job in ("Ready", "Queued", ""):
                                not_in_prog_other_ticks = 0
                                if ready_idle_since is None:
                                    ready_idle_since = time.time()
                                elif time.time() - ready_idle_since >= 8.0:
                                    log_warn(f"render_timeline_video_proxy: native job stayed Ready/Queued for 8s (format={f_arg}, codec={c_arg}) - switching codec.")
                                    runtime_failed = True
                                    break
                            else:
                                ready_idle_since = None
                                not_in_prog_other_ticks += 1
                                if not_in_prog_other_ticks >= 3:
                                    recheck = self.project.GetRenderJobStatus(pid)
                                    s_recheck = str(recheck.get("JobStatus") or "") if isinstance(recheck, dict) else ""
                                    if s_recheck in ("Complete", "Completed"):
                                        break
                                    log_warn(
                                        f"render_timeline_video_proxy: native job stopped unexpectedly "
                                        f"(status={s_recheck or s_job!r}, format={f_arg}, codec={c_arg}) - switching codec."
                                    )
                                    try: self.project.StopRendering()
                                    except Exception: pass
                                    runtime_failed = True
                                    break
                        else:
                            ready_idle_since = None
                            not_in_prog_other_ticks = 0
                            if last_pct < 100 and (time.time() - last_progress_ts) >= 30.0:
                                log_warn(f"render_timeline_video_proxy: native job stalled at {last_pct}% for 30s (format={f_arg}, codec={c_arg}) - cancelling & trying next codec.")
                                try: self.project.StopRendering()
                                except Exception: pass
                                runtime_failed = True
                                break
                            elif last_pct >= 100 and (time.time() - last_progress_ts) >= 120.0:
                                log_warn(f"render_timeline_video_proxy: native job stalled at 100% finalizing for 120s (format={f_arg}, codec={c_arg}) - cancelling & trying next codec.")
                                try: self.project.StopRendering()
                                except Exception: pass
                                runtime_failed = True
                                break
                        if self._sleep_interruptible(self.PROXY_POLL_INTERVAL_SECONDS, is_cancelled_cb):
                            try: self.project.StopRendering()
                            except Exception: pass
                            try: self.project.DeleteRenderJob(pid)
                            except Exception: pass
                            self._cleanup_proxy_candidates(export_path, unique_id)
                            return None

                    status = self.project.GetRenderJobStatus(pid)
                    try: self.project.DeleteRenderJob(pid)
                    except Exception: pass

                    if not runtime_failed:
                        s_final = status.get("JobStatus", "") if isinstance(status, dict) else ""
                        if s_final in ("Cancelled", "Failed"):
                            runtime_failed = True

                    if not runtime_failed:
                        for ext in [".mp4", ".mov", ".avi", ".mkv", ".mxf"]:
                            cand = os.path.join(export_path, f"{unique_id}{ext}")
                            if os.path.isfile(cand) and os.path.getsize(cand) > 0:
                                target_file = cand
                                break
                        if target_file:
                            break
                        runtime_failed = True
                        log_warn(f"render_timeline_video_proxy: native render finished without output file (format={f_arg}, codec={c_arg}) - trying next codec.")

                    if runtime_failed:
                        started_failures += 1
                        failed_pairs.add(pair_key)
                        if c_desc:
                            failed_descs.add(c_desc)
                        if started_failures >= max_codec_retries:
                            log_error("render_timeline_video_proxy: reached max native codec retries (3).")
                            break

                if attempts >= max_attempts:
                    break

            if not target_file:
                log_error(
                    f"render_timeline_video_proxy: failed to render video proxy for any available format/codec "
                    f"(candidates={len(proxy_candidates)}, attempts={attempts}, rej_fc={rej_set_fc}, rej_add={rej_add_job}, rej_start={rej_start})"
                )
                return None

        except Exception as e:
            log_error(f"render_timeline_video_proxy error: {e}")
        finally:
            try: self.project.SetRenderSettings({"SelectAllFrames": True})
            except Exception: pass
            if self.resolve:
                try: self.resolve.OpenPage("edit")
                except Exception: pass
            if switched_timeline and original_timeline:
                try:
                    self.project.SetCurrentTimeline(original_timeline)
                    self.timeline = original_timeline
                except Exception: pass

        return target_file

    def _collect_clips_by_color(self, tl, color_name):
        clips = []
        for track_type in ["video", "audio"]:
            count = tl.GetTrackCount(track_type)
            for i in range(1, count + 1):
                items = tl.GetItemListInTrack(track_type, i)
                if not items: continue

                # Check track color if clip has no explicit color
                try:
                    track_color = tl.GetTrackColor(track_type, i)
                except Exception:
                    track_color = ""

                if not track_color:
                    track_color = "Blue" if track_type == "video" else "Green"

                for item in items:
                    c = item.GetClipColor()
                    # If clip has no explicit color, it inherits from track
                    actual_color = c if c else track_color

                    if actual_color and actual_color.lower() == color_name.lower():
                        clips.append(item)
        return clips

    def delete_clips_by_color(self, color_name, new_timeline=True):
        """
        Deletes all clips of `color_name` from the active timeline (or a duplicate of it).
        Returns {"ok": bool, "deleted": int, "timeline_name": str, "error": str|None}
        so the GUI can tell the user what actually happened (including 0 clips found).
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("DeleteClipsByColor", {
                    "color_name": color_name,
                    "new_timeline": new_timeline
                }, timeout_secs=15.0)
                if res and res.get("ok"):
                    self.bridge_timeline_name = res.get("timeline_name", self.bridge_timeline_name)
                    return {"ok": True, "deleted": int(res.get("deleted", 0)),
                            "timeline_name": res.get("timeline_name", ""), "error": None}
                err = (res or {}).get("error") or "Bridge did not respond"
                return {"ok": False, "deleted": 0, "timeline_name": (res or {}).get("timeline_name", ""), "error": err}
            except Exception as e:
                log_error(f"delete_clips_by_color (bridge) error: {e}")
                return {"ok": False, "deleted": 0, "timeline_name": "", "error": str(e)}

        if not self.project or not self.timeline:
            return {"ok": False, "deleted": 0, "timeline_name": "", "error": "No active timeline"}

        target_tl = self.timeline

        # Nothing to cut: report it, and don't leave an identical "- Cut X" duplicate behind
        if not self._collect_clips_by_color(target_tl, color_name):
            log_info(f"No clips found with color {color_name}.")
            return {"ok": True, "deleted": 0, "timeline_name": target_tl.GetName(), "error": None}

        try:
            if new_timeline:
                new_name = f"{target_tl.GetName()} - Cut {color_name}"
                duplicated = False
                
                # 1. Try DaVinci 18.5+ API
                try:
                    new_tl = target_tl.DuplicateTimeline(new_name)
                    if new_tl:
                        target_tl = new_tl
                        duplicated = True
                except Exception:
                    pass
                    
                # 2. Try DaVinci 18.1 API (no arguments)
                if not duplicated:
                    try:
                        new_tl = target_tl.DuplicateTimeline()
                        if new_tl:
                            new_tl.SetName(new_name)
                            target_tl = new_tl
                            duplicated = True
                    except Exception:
                        pass
                
                # 3. Fallback: Export and Import DRT
                if not duplicated:
                    log_info("DuplicateTimeline API not available, falling back to DRT duplication...")
                    import tempfile
                    temp_dir = tempfile.gettempdir()
                    drt_path = os.path.join(temp_dir, f"bw_dup_temp.drt")
                    export_type = getattr(self.resolve, 'EXPORT_DRT', None)
                    if export_type is not None:
                        if target_tl.Export(drt_path, export_type):
                            new_tl = self.media_pool.ImportTimelineFromFile(drt_path)
                            if new_tl:
                                new_tl.SetName(new_name)
                                target_tl = new_tl
                                duplicated = True
                                
                                # Cleanup Media Pool duplicates created by import
                                bw_bin = self.get_badwords_resources_bin()
                                if bw_bin:
                                    try:
                                        # Simple cleanup: move everything that is offline/duplicate to resources
                                        pass # Skipping complex cleanup here for simplicity, just letting it import
                                    except Exception:
                                        pass
                            try:
                                if os.path.exists(drt_path): os.remove(drt_path)
                            except: pass

                if duplicated:
                    self.project.SetCurrentTimeline(target_tl)
                    self.timeline = target_tl
                    self.move_to_badwords_bin(new_name, bin_type="edits")
                else:
                    log_error("Failed to duplicate timeline completely, falling back to current.")
        except Exception as e:
            log_error(f"Error during duplication attempt: {e}")

        # Collect clips matching color (again: a duplicated timeline has its own items)
        clips_to_delete = self._collect_clips_by_color(target_tl, color_name)
        tl_name = target_tl.GetName()

        if not clips_to_delete:
            log_info(f"No clips found with color {color_name}.")
            return {"ok": True, "deleted": 0, "timeline_name": tl_name, "error": None}

        try:
            # timeline.DeleteClips(clipList, bool_ripple)
            res = target_tl.DeleteClips(clips_to_delete, True)
            if not res:
                log_error("DeleteClips returned False. Trying without ripple.")
                res = target_tl.DeleteClips(clips_to_delete, False)
            if not res:
                log_error("DeleteClips returned False without ripple too.")
                return {"ok": False, "deleted": 0, "timeline_name": tl_name, "error": "DaVinci Resolve refused to delete the clips"}
            return {"ok": True, "deleted": len(clips_to_delete), "timeline_name": tl_name, "error": None}
        except Exception as e:
            log_error(f"delete_clips_by_color error: {e}")
            return {"ok": False, "deleted": 0, "timeline_name": tl_name, "error": str(e)}

    def _report_bridge_technical_error(self, op_name: str, err):
        """Send an opt-in auto-report only for technical Bridge protocol/handler errors when Bridge is alive."""
        try:
            err_str = str(err or "")
            if not err_str:
                return
            from startup.crash_report import is_technical_bridge_error, send_nonfatal_technical_report
            if not is_technical_bridge_error(err_str):
                return
            is_protocol_err = (
                "was acknowledged by Resolve" in err_str
                or "Failed to parse bridge response" in err_str
                or "Handler error" in err_str
                or "Invalid request" in err_str
            )
            if is_protocol_err or self.bridge_client.is_bridge_alive(timeout_secs=0.5):
                send_nonfatal_technical_report(
                    f"Resolve Bridge error ({op_name})",
                    err_str,
                    extra_context={
                        "bridge_backend": str(self.backend or ""),
                        "bridge_version": str(getattr(self, "bridge_version", "")),
                    },
                )
        except Exception:
            pass

    def get_all_timelines(self):
        """
        Returns a list of all timeline names in the current project.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetTimelineInfo", timeout_secs=6.0)
                if res and res.get("ok"):
                    self.bridge_timelines = res.get("timelines", [])
                    self.bridge_project_name = res.get("project", "")
                    self.bridge_timeline_name = res.get("current_timeline", "")
                    self.bridge_product_name = res.get("product_name", "")
                    self.bridge_version = res.get("version", "")
                    self.fps = float(res.get("fps", 24.0))
                    self.bridge_start_frame = int(res.get("start_frame", 0))
                    return self.bridge_timelines
            except Exception as e:
                log_error(f"get_all_timelines (bridge) error: {e}")
                self._report_bridge_technical_error("get_all_timelines", e)
                if not self.bridge_client.is_bridge_alive(timeout_secs=0.8):
                    self.backend = None
                    self.bridge_project_name = ""
                    self.bridge_timeline_name = ""
            return self.bridge_timelines

        if self.project_manager:
            try:
                curr_proj = self.project_manager.GetCurrentProject()
                if curr_proj:
                    self.project = curr_proj
            except Exception:
                pass

        if not self.project:
            return []
        try:
            count = self.project.GetTimelineCount()
            names = []
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl:
                    names.append(tl.GetName())
            return names
        except Exception as e:
            log_error(f"get_all_timelines error: {e}")
            return []

    def get_audio_tracks(self, timeline_name=None):
        """
        Returns a list of audio track labels for the specified timeline.
        """
        if self.backend == 'bridge':
            if not hasattr(self, '_tracks_cache'):
                self._tracks_cache = {}
            cache_key = str(timeline_name or self.bridge_timeline_name or "")
            if cache_key and cache_key in self._tracks_cache:
                return self._tracks_cache[cache_key]

            try:
                res = self.bridge_client.call("GetAudioTracks", {"timeline_name": timeline_name}, timeout_secs=6.0)
                if res and res.get("ok"):
                    tracks = res.get("tracks", [])
                    res_tracks = []
                    for i, t in enumerate(tracks):
                        idx = t.get('index', i + 1)
                        custom_name = (t.get('name') or "").strip()
                        if custom_name and custom_name not in (f"Audio {idx}", f"A{idx}"):
                            res_tracks.append(f"A{idx}: {custom_name}")
                        else:
                            res_tracks.append(f"A{idx}")
                    if cache_key:
                        self._tracks_cache[cache_key] = res_tracks
                    return res_tracks
            except Exception as e:
                log_error(f"get_audio_tracks (bridge) error: {e}")
                self._report_bridge_technical_error("get_audio_tracks", e)
                if not self.bridge_client.is_bridge_alive(timeout_secs=0.8):
                    self.backend = None
                    self.bridge_project_name = ""
                    self.bridge_timeline_name = ""
            return []

        if not self.project:
            return []
        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return []

            a_count = target_tl.GetTrackCount("audio") or 0
            _get_name_fn = getattr(target_tl, "GetTrackName", None)
            
            tracks = []
            for i in range(1, a_count + 1):
                custom_name = ""
                if callable(_get_name_fn):
                    try:
                        custom_name = _get_name_fn("audio", i)
                    except Exception:
                        pass
                if custom_name and custom_name.strip() and custom_name.strip() not in (f"Audio {i}", f"A{i}"):
                    tracks.append(f"A{i}: {custom_name.strip()}")
                else:
                    tracks.append(f"A{i}")
            return tracks

        except Exception as e:
            log_error(f"get_audio_tracks error: {e}")
            return []

    def get_audio_track_subtypes(self, timeline_name=None):
        """
        Returns a mapping of 1-based audio track index -> lowercased Resolve track subtype
        (e.g. {1: 'stereo', 2: 'mono'}), or {} if unavailable.
        """
        if self.backend == 'bridge':
            if not hasattr(self, '_tracks_cache'):
                self._tracks_cache = {}
            base_key = str(timeline_name or getattr(self, 'bridge_timeline_name', '') or "")
            cache_key = f"__subtypes__:{base_key}"
            if base_key and cache_key in self._tracks_cache:
                return dict(self._tracks_cache[cache_key])
            try:
                res = self.bridge_client.call("GetTimelineTracks", {"timeline_name": timeline_name}, timeout_secs=6.0)
                if res and res.get("ok"):
                    subtypes = {}
                    raw_tracks = res.get("audio_tracks")
                    if raw_tracks is None:
                        raw_tracks = res.get("tracks", [])
                    for i, t in enumerate(raw_tracks or []):
                        idx = int(t.get("index", i + 1))
                        st = str(t.get("subtype") or "").strip().lower()
                        if st:
                            subtypes[idx] = st
                    if base_key and subtypes:
                        self._tracks_cache[cache_key] = dict(subtypes)
                    return subtypes
            except Exception as e:
                log_error(f"get_audio_track_subtypes (bridge) error: {e}")
            return {}

        if not self.project:
            return {}
        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                return {}
            _get_sub_fn = getattr(target_tl, "GetTrackSubType", None)
            if not callable(_get_sub_fn):
                return {}
            a_count = target_tl.GetTrackCount("audio") or 0
            subtypes = {}
            for i in range(1, a_count + 1):
                try:
                    st = _get_sub_fn("audio", i)
                    if st:
                        subtypes[i] = str(st).strip().lower()
                except Exception:
                    pass
            return subtypes
        except Exception as e:
            log_error(f"get_audio_track_subtypes error: {e}")
            return {}

    def get_timeline_tracks(self, timeline_name=None):
        """
        Returns (audio_tracks, video_tracks) where each is a list of (index, name) tuples.
        Works across both native/Direct API and bridge backends.
        """
        if not hasattr(self, '_tracks_cache'):
            self._tracks_cache = {}
        cache_key = f"tl_tracks_{timeline_name or self.bridge_timeline_name or ''}"
        if cache_key in self._tracks_cache:
            return self._tracks_cache[cache_key]

        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetTimelineTracks", {
                    "timeline_name": timeline_name or ""
                }, timeout_secs=5.0)
                if res and res.get("ok"):
                    a_tracks = [(t.get("index", i + 1), t.get("name", f"Audio {i+1}"))
                                for i, t in enumerate(res.get("audio_tracks", []))]
                    v_tracks = [(t.get("index", i + 1), t.get("name", f"Video {i+1}"))
                                for i, t in enumerate(res.get("video_tracks", []))]
                    self._tracks_cache[cache_key] = (a_tracks, v_tracks)
                    return a_tracks, v_tracks
            except Exception as e:
                log_error(f"get_timeline_tracks (bridge) error: {e}")
            return [], []

        if not self.project:
            return [], []

        target_tl = self.timeline
        if timeline_name and (not target_tl or target_tl.GetName() != timeline_name):
            try:
                cnt = self.project.GetTimelineCount()
                for i in range(1, cnt + 1):
                    tl = self.project.GetTimelineByIndex(i)
                    if tl and tl.GetName() == timeline_name:
                        target_tl = tl
                        break
            except Exception:
                pass

        if not target_tl:
            try:
                target_tl = self.project.GetCurrentTimeline()
            except Exception:
                pass

        if not target_tl:
            return [], []

        audio_tracks = []
        video_tracks = []

        try:
            ac = target_tl.GetTrackCount("audio") or 0
            _get_a_name = getattr(target_tl, "GetTrackName", None)
            for i in range(1, ac + 1):
                tname = ""
                if callable(_get_a_name):
                    try: tname = _get_a_name("audio", i)
                    except Exception: pass
                if not tname: tname = f"Audio {i}"
                audio_tracks.append((i, tname))
        except Exception:
            pass

        try:
            vc = target_tl.GetTrackCount("video") or 0
            _get_v_name = getattr(target_tl, "GetTrackName", None)
            for i in range(1, vc + 1):
                tname = ""
                if callable(_get_v_name):
                    try: tname = _get_v_name("video", i)
                    except Exception: pass
                if not tname: tname = f"Video {i}"
                video_tracks.append((i, tname))
        except Exception:
            pass

        res = (audio_tracks, video_tracks)
        self._tracks_cache[cache_key] = res
        return res

    def get_timeline_clips_layout(self, timeline_name=None, track_indices=None) -> list[dict]:
        """
        Returns a sorted list of clip boundary dicts for timeline preview:
        [{"name": str, "start_s": float, "end_s": float, "track": int, "track_type": str}]
        Supports gaps, overlaps, and multi-track inspection across Direct API and Mailbox Bridge.
        """
        clips_layout = []
        fps = float(self.fps or 24.0)

        if self.backend == 'bridge':
            # INVARIANT: Bridge fingerprint must strip clip names and match Native schema (start, duration, left_offset) 1:1.
            try:
                res = self.bridge_client.call("GetTimelineStructure", {
                    "timeline_name": timeline_name or ""
                }, timeout_secs=5.0)
                if res and res.get("ok"):
                    fps = float(res.get("fps") or fps)
                    tracks = res.get("tracks", [])
                    filtered_tracks = []
                    if track_indices:
                        filtered_tracks = [t for t in tracks if t.get("type") == "audio" and t.get("index") in track_indices]
                    if not filtered_tracks:
                        filtered_tracks = [t for t in tracks if t.get("type") == "audio"]
                    if not filtered_tracks:
                        filtered_tracks = [t for t in tracks if t.get("type") == "video"]

                    for tr in filtered_tracks:
                        tr_idx = tr.get("index", 1)
                        tr_type = tr.get("type", "audio")
                        for c in tr.get("clips", []):
                            s_s = max(0.0, float(c.get("start", 0)) / fps)
                            dur_s = max(0.0, float(c.get("duration", 0)) / fps)
                            if dur_s <= 0.001:
                                continue
                            clips_layout.append({
                                "name": c.get("name") or f"Clip {len(clips_layout)+1}",
                                "start_s": s_s,
                                "end_s": s_s + dur_s,
                                "track": tr_idx,
                                "track_type": tr_type
                            })
            except Exception as e:
                log_error(f"get_timeline_clips_layout (bridge) error: {e}")

        elif self.project:
            try:
                target_tl = self._resolve_target_timeline(timeline_name)
                if target_tl:
                    fps = float(self.fps or target_tl.GetSetting("timelineFrameRate") or 24.0)
                    tl_start_frame = int(target_tl.GetStartFrame() or 0)
                    a_count = target_tl.GetTrackCount("audio") or 0
                    check_tracks = track_indices if track_indices else list(range(1, a_count + 1))
                    for ai in check_tracks:
                        items = target_tl.GetItemListInTrack("audio", ai) or []
                        for item in items:
                            try:
                                abs_s = int(item.GetStart()) - tl_start_frame
                                dur = int(item.GetDuration())
                                if dur <= 0:
                                    continue
                                s_s = max(0.0, abs_s / fps)
                                dur_s = max(0.0, dur / fps)
                                c_name = ""
                                try:
                                    c_name = item.GetName() or ""
                                except Exception:
                                    pass
                                if not c_name:
                                    try:
                                        mpi = item.GetMediaPoolItem()
                                        if mpi:
                                            c_name = mpi.GetName() or mpi.GetClipProperty("Clip Name") or mpi.GetClipProperty("File Name") or ""
                                    except Exception:
                                        pass
                                if not c_name:
                                    c_name = f"A{ai} Clip"

                                clips_layout.append({
                                    "name": c_name,
                                    "start_s": s_s,
                                    "end_s": s_s + dur_s,
                                    "track": ai,
                                    "track_type": "audio"
                                })
                            except Exception:
                                pass
            except Exception as e:
                log_error(f"get_timeline_clips_layout (direct) error: {e}")

        # Deduplicate overlapping identical intervals on multiple tracks and sort by start_s
        unique_clips = []
        seen = set()
        for c in sorted(clips_layout, key=lambda x: (x["start_s"], x["end_s"])):
            key = (round(c["start_s"], 3), round(c["end_s"], 3))
            if key not in seen:
                seen.add(key)
                unique_clips.append(c)

        # Fallback: if clip names are generic or empty, enrich from get_direct_audio_info
        try:
            has_generic_names = any(not c.get("name") or c.get("name").startswith("Clip ") for c in unique_clips)
            if has_generic_names:
                d_info = self.get_direct_audio_info(timeline_name, track_indices)
                d_clips = (d_info or {}).get("clips", [])
                if d_clips:
                    for i, c in enumerate(unique_clips):
                        if not c.get("name") or c.get("name").startswith("Clip "):
                            c_dur = c["end_s"] - c["start_s"]
                            best_match = None
                            for dc in d_clips:
                                if abs(dc.get("duration_s", 0.0) - c_dur) < 0.05:
                                    best_match = dc
                                    break
                            if best_match and best_match.get("file_path"):
                                c["name"] = os.path.basename(best_match["file_path"])
                            elif i < len(d_clips) and d_clips[i].get("file_path"):
                                c["name"] = os.path.basename(d_clips[i]["file_path"])
        except Exception as e:
            pass

        return unique_clips


    def get_next_badwords_edit_index(self, original_name):
        """
        Calculates the next suffix index for the new Edit timeline.
        """
        base_name = re.sub(r" BadWords Edit \d+$", "", original_name)
        idx = 1

        if self.backend == 'bridge':
            self.get_all_timelines()
            for name in (self.bridge_timelines or []):
                if name.startswith(f"{base_name} BadWords Edit "):
                    try:
                        curr_idx = int(name.split(" BadWords Edit ")[-1])
                        if curr_idx >= idx: idx = curr_idx + 1
                    except (ValueError, IndexError):
                        pass
            return base_name, idx

        if not self.project:
            return base_name, 1

        count_map = self.project.GetTimelineCount()
        for i in range(1, count_map + 1):
            tl = self.project.GetTimelineByIndex(i)
            if not tl: continue
            name = tl.GetName()
            if name.startswith(f"{base_name} BadWords Edit "):
                try:
                    curr_idx = int(name.split(" BadWords Edit ")[-1])
                    if curr_idx >= idx: idx = curr_idx + 1
                except (ValueError, IndexError):
                    pass  # nazwa nie zawiera poprawnego indeksu — pomijamy
        
        return base_name, idx

    def _resolve_target_timeline(self, timeline_name: str = None):
        """
        Locates the target timeline object and ensures it is active in DaVinci Resolve.
        In DaVinci Resolve, GetItemListInTrack only returns clips for the currently active timeline.
        """
        if not self.project:
            return None

        curr_tl = None
        try:
            curr_tl = self.project.GetCurrentTimeline()
        except Exception:
            pass

        if curr_tl and (not timeline_name or curr_tl.GetName() == timeline_name):
            self.timeline = curr_tl
            return curr_tl

        count = self.project.GetTimelineCount() or 0
        for i in range(1, count + 1):
            tl = self.project.GetTimelineByIndex(i)
            if tl and tl.GetName() == timeline_name:
                try:
                    self.project.SetCurrentTimeline(tl)
                except Exception:
                    pass
                self.timeline = tl
                return tl

        if timeline_name:
            return None

        if curr_tl:
            self.timeline = curr_tl
            return curr_tl

        return None

    def get_selected_tracks_end_seconds(self, timeline_name, track_indices):
        """
        Returns the end time (in seconds, from position 0) of the last clip on the
        specified audio track indices within the named timeline.

        CRITICAL: DaVinci Resolve's GetStart() returns ABSOLUTE timeline frame positions
        (e.g. if the timeline starts at 01:00:00:00 @ 60fps, GetStartFrame() = 216000).
        GetStart() on a clip that starts at the first frame of the TL would return 216000,
        NOT 0. We must subtract GetStartFrame() to get a 0-based position that matches
        the WAV file timestamps from Whisper.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetDirectAudioInfo", {
                    "timeline_name": timeline_name,
                    "track_indices": track_indices
                }, timeout_secs=10.0)
                if res and res.get("ok"):
                    raw_clips = res.get("clips", [])
                    if not raw_clips:
                        return None
                    fps = float(self.fps or 24.0)
                    start_frame = int(res.get("start_frame") if res.get("start_frame") is not None else (self.bridge_start_frame or 0))
                    max_rel_frame = 0
                    for c in raw_clips:
                        if c.get("track_type") and c.get("track_type") != "audio":
                            continue
                        abs_end = int(c.get("end_frame", 0))
                        rel_end = abs_end - start_frame
                        if rel_end > max_rel_frame:
                            max_rel_frame = rel_end
                    if max_rel_frame > 0:
                        end_seconds = max_rel_frame / fps
                        log_info(f"get_selected_tracks_end_seconds (bridge): selected tracks end at {end_seconds:.3f}s (rel frame {max_rel_frame}).")
                        return end_seconds
            except Exception as e:
                log_error(f"get_selected_tracks_end_seconds (bridge) error: {e}")
            return None

        if not self.project:
            return None

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                log_error(f"get_selected_tracks_end_seconds: timeline '{timeline_name}' not found.")
                return None

            fps = self.fps
            if not fps or fps == 0:
                return None

            # The offset to subtract — timeline start timecode in frames
            tl_start_frame = target_tl.GetStartFrame()
            log_info(f"get_selected_tracks_end_seconds: tl_start_frame={tl_start_frame}, fps={fps}")

            max_rel_frame = 0  # relative to timeline start = 0
            for idx in track_indices:
                items = target_tl.GetItemListInTrack("audio", idx)
                if not items:
                    log_info(f"  track A{idx}: no items.")
                    continue
                for item in items:
                    abs_end = item.GetStart() + item.GetDuration()
                    rel_end = abs_end - tl_start_frame  # 0-based
                    log_info(f"  track A{idx}: abs_end={abs_end}, rel_end={rel_end} ({rel_end/fps:.2f}s)")
                    if rel_end > max_rel_frame:
                        max_rel_frame = rel_end

            if max_rel_frame == 0:
                log_error(f"get_selected_tracks_end_seconds: no clips found on tracks {track_indices}.")
                return None

            end_seconds = max_rel_frame / fps
            log_info(f"get_selected_tracks_end_seconds: selected tracks end at {end_seconds:.3f}s (rel frame {max_rel_frame}).")
            return end_seconds

        except Exception as e:
            log_error(f"get_selected_tracks_end_seconds error: {e}")
            return None

    @staticmethod
    def _exact_resolve_fps(f_rate: float) -> float:
        """Converts nominal NTSC rates to exact fractional frame rates (24000/1001, 30000/1001, etc.)."""
        try:
            fr = float(f_rate or 24.0)
        except (TypeError, ValueError):
            return 24.0
        if abs(fr - 23.976) < 0.01:
            return 24000.0 / 1001.0
        if abs(fr - 29.97) < 0.01:
            return 30000.0 / 1001.0
        if abs(fr - 47.952) < 0.01:
            return 48000.0 / 1001.0
        if abs(fr - 59.94) < 0.01:
            return 60000.0 / 1001.0
        return fr if fr > 0.0 else 24.0

    def _count_source_audio_streams(self, file_path: str) -> int:
        """
        Fast cached check returning the number of embedded audio streams in `file_path`
        (Decision 6A: multi-stream OBS files fall back to Resolve render so track selection is 100% exact).
        """
        if not file_path or not os.path.isfile(file_path):
            return 0
        cache = getattr(self, "_source_audio_stream_count_cache", None)
        if cache is None:
            cache = {}
            self._source_audio_stream_count_cache = cache
        try:
            st = os.stat(file_path)
            ck = (os.path.abspath(file_path), int(st.st_size), float(st.st_mtime))
        except OSError:
            return 0
        if ck in cache:
            return cache[ck]

        count = 1
        try:
            from osdoc import get_ffprobe_cmd, get_ffmpeg_cmd, get_subprocess_kwargs
            sp_kw = self.os_doc.get_subprocess_kwargs() if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_subprocess_kwargs") else get_subprocess_kwargs()
            ffprobe_bin = self.os_doc.get_ffprobe_cmd() if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_ffprobe_cmd") else get_ffprobe_cmd()
            if ffprobe_bin:
                res = subprocess.run(
                    [ffprobe_bin, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", file_path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", errors="replace", timeout=8, **sp_kw,
                )
                if res.returncode == 0:
                    lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
                    count = len(lines)
                    cache[ck] = count
                    return count
            ffmpeg_bin = self.os_doc.get_ffmpeg_cmd() if getattr(self, "os_doc", None) and hasattr(self.os_doc, "get_ffmpeg_cmd") else get_ffmpeg_cmd()
            if ffmpeg_bin:
                import assembler as _asm
                res_ff = subprocess.run(
                    [ffmpeg_bin, "-nostdin", "-i", file_path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", timeout=8, **sp_kw,
                )
                parsed = _asm.parse_ffmpeg_probe_stderr(res_ff.stderr or "")
                count = len(parsed.get("audio_streams") or [])
        except Exception:
            count = 1
        cache[ck] = count
        return count

    MAX_DIRECT_AUDIO_SOURCES = 32
    MAX_DIRECT_AUDIO_CLIPS = 64

    def get_direct_audio_info(self, timeline_name, track_indices=None):
        """
        Uses Resolve's scripting API to inspect the audio clips on the given timeline
        WITHOUT requiring an XML export.
        # INVARIANT (Decision 6A): Both Bridge (Free 21.1+) and Native paths reject direct extraction
        # and fall back to Resolve render if any clip has speed != 100%, Audio FX, disabled clip/track,
        # or if any source container holds >=2 audio streams (e.g. OBS Game + Mic recordings).
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetDirectAudioInfo", {
                    "timeline_name": timeline_name,
                    "track_indices": track_indices
                }, timeout_secs=10.0)
                if res and res.get("ok"):
                    if res.get("requires_render"):
                        log_info(
                            f"get_direct_audio_info (bridge): requires_render=True "
                            f"(reason={res.get('render_reason') or 'unknown'}) - falling back to render."
                        )
                        return None
                    raw_clips = res.get("clips", [])
                    if not raw_clips:
                        return None
                    # Filter for AUDIO tracks first! Every audio clip MUST have a valid file_path on disk.
                    raw_audio_clips = [c for c in raw_clips if c.get("track_type") == "audio"]
                    if raw_audio_clips:
                        for c in raw_audio_clips:
                            fp = c.get("file_path") or ""
                            if not fp or not os.path.isfile(fp):
                                log_info(
                                    f"get_direct_audio_info (bridge): audio clip missing valid file_path '{fp}' - falling back to render."
                                )
                                return None
                        audio_clips = raw_audio_clips
                    else:
                        # Fallback if no audio tracks found, try video clips with valid file_path
                        audio_clips = [c for c in raw_clips if c.get("file_path")]
                    if not audio_clips:
                        return None
                    # Guard clip_enabled / clip_speed / audio_fx even if older Bridge omitted requires_render
                    for c in audio_clips:
                        if c.get("clip_enabled") is False:
                            log_info("get_direct_audio_info (bridge): disabled clip detected - falling back to render.")
                            return None
                        try:
                            spd = float(c.get("clip_speed", 100.0) or 100.0)
                            if abs(spd - 100.0) > 0.5:
                                log_info(f"get_direct_audio_info (bridge): clip speed {spd}% - falling back to render.")
                                return None
                        except (TypeError, ValueError):
                            pass
                        fx_str = str(c.get("audio_fx") or "").strip()
                        if fx_str not in ("", "0", "None", "false", "nil"):
                            log_info(f"get_direct_audio_info (bridge): Audio FX '{fx_str}' - falling back to render.")
                            return None

                    ordered_sources = []
                    seen_sources = set()
                    for c in audio_clips:
                        fp = c.get("file_path") or ""
                        if not fp:
                            continue
                        norm_fp = os.path.normcase(os.path.abspath(fp))
                        if norm_fp not in seen_sources:
                            seen_sources.add(norm_fp)
                            ordered_sources.append(fp)

                    if not (1 <= len(ordered_sources) <= self.MAX_DIRECT_AUDIO_SOURCES):
                        log_info(
                            f"get_direct_audio_info (bridge): {len(ordered_sources)} source file(s) "
                            f"(limit 1..{self.MAX_DIRECT_AUDIO_SOURCES}) - falling back to render."
                        )
                        return None

                    for fp in ordered_sources:
                        if not os.path.isfile(fp):
                            log_info(f"get_direct_audio_info (bridge): source not on disk '{fp}' - falling back to render.")
                            return None
                        # Decision 6A: Multi-stream source container (e.g. OBS Game + Mic) -> let Resolve render exact track
                        if self._count_source_audio_streams(fp) >= 2:
                            log_info(
                                f"get_direct_audio_info (bridge): multi-stream source file '{os.path.basename(fp)}' "
                                f"(>=2 audio streams) - falling back to Resolve render for exact track selection."
                            )
                            return None

                    fps = self._exact_resolve_fps(float(res.get("fps") or self.fps or 24.0))
                    tl_start_frame = int(
                        res.get("tl_start_frame")
                        if res.get("tl_start_frame") is not None
                        else (res.get("start_frame") if res.get("start_frame") is not None else (self.bridge_start_frame or 0))
                    )

                    # Deduplicate parallel audio tracks (e.g. A1 + A2 stereo pair from the SAME file).
                    # Simultaneous clips from DIFFERENT files keep distinct keys and trigger overlap -> render.
                    seen_intervals = set()
                    unique_clips = []
                    for c in audio_clips:
                        fp = c.get("file_path") or ""
                        norm_fp = os.path.normcase(os.path.abspath(fp)) if fp else ""
                        key = (c.get("start_frame"), c.get("duration"), c.get("left_offset"), norm_fp)
                        if key in seen_intervals:
                            continue
                        seen_intervals.add(key)
                        unique_clips.append(c)

                    if len(unique_clips) > self.MAX_DIRECT_AUDIO_CLIPS:
                        log_info(
                            f"get_direct_audio_info (bridge): {len(unique_clips)} clips exceed cap "
                            f"({self.MAX_DIRECT_AUDIO_CLIPS}) - falling back to render."
                        )
                        return None

                    # Resolve 0-based timeline start frames (supports both absolute start_frame + tl_start_frame and explicit rel_start_frame)
                    raw_starts = [int(c.get("start_frame", 0) or 0) for c in unique_clips]
                    min_raw_start = min(raw_starts) if raw_starts else 0
                    base_offset = tl_start_frame if (tl_start_frame > 0 and min_raw_start >= tl_start_frame) else 0
                    for c in unique_clips:
                        if c.get("rel_start_frame") is not None:
                            c["_rel_start_f"] = max(0, int(c.get("rel_start_frame") or 0))
                        else:
                            c["_rel_start_f"] = max(0, int(c.get("start_frame", 0) or 0) - base_offset)

                    # Sort unique clips by relative timeline start frame
                    unique_clips.sort(key=lambda c: c["_rel_start_f"])

                    # If multiple clips exist, check for timeline overlap:
                    for i in range(len(unique_clips) - 1):
                        end_f = int(unique_clips[i]["_rel_start_f"]) + int(unique_clips[i].get("duration", 0) or 0)
                        next_start_f = int(unique_clips[i+1]["_rel_start_f"])
                        if end_f > next_start_f:
                            log_info("get_direct_audio_info (bridge): overlapping audio clips on timeline, falling back to render.")
                            return None

                    clips_seconds = [
                        {
                            "src_in_s": float(c.get("left_offset", 0)) / fps,
                            "duration_s": float(c.get("duration", 0)) / fps,
                            "tl_start_s": float(c["_rel_start_f"]) / fps,
                            "file_path": c.get("file_path", ""),
                        }
                        for c in unique_clips
                    ]
                    if len(ordered_sources) > 1:
                        mode = "multi_source"
                    elif len(clips_seconds) == 1:
                        mode = "single_uncut"
                    else:
                        mode = "single_source_multicopy"
                    return {
                        "mode": mode,
                        "source_file": ordered_sources[0],
                        "source_files": ordered_sources,
                        "clips": clips_seconds,
                        "fps": fps,
                    }
            except Exception as e:
                log_error(f"get_direct_audio_info (bridge) error: {e}")
            return None

        if not self.project:
            return None

        target_tl = self._resolve_target_timeline(timeline_name)
        if not target_tl:
            log_info(f"get_direct_audio_info: timeline '{timeline_name}' not found.")
            return None

        try:
            fps = self.fps
            try:
                fps = float(target_tl.GetSetting("timelineFrameRate")) or fps
            except Exception:
                pass
            fps = self._exact_resolve_fps(fps)

            a_track_count = target_tl.GetTrackCount("audio")
            if a_track_count == 0:
                return None

            # Which audio tracks to inspect
            if track_indices:
                check_tracks = [i for i in track_indices if 1 <= i <= a_track_count]
            else:
                check_tracks = list(range(1, a_track_count + 1))

            if not check_tracks:
                return None

            tl_start_frame = int(target_tl.GetStartFrame())
            ordered_sources = []
            seen_sources = set()
            seen_clip_keys = set()
            collected_clips = []  # {src_in_f, src_out_f, tl_start_f, file_path}

            for ai in check_tracks:
                try:
                    if hasattr(target_tl, "GetIsTrackEnabled") and target_tl.GetIsTrackEnabled("audio", ai) is False:
                        if track_indices:
                            log_info(f"get_direct_audio_info: selected track A{ai} is disabled - render required.")
                            return None
                        continue
                except Exception:
                    pass

                raw_items = target_tl.GetItemListInTrack("audio", ai)
                if not raw_items:
                    continue

                for item in raw_items:
                    try:
                        # -- Clip enabled check --
                        try:
                            if hasattr(item, "GetClipEnabled") and item.GetClipEnabled() is False:
                                log_info(f"get_direct_audio_info: clip on A{ai} is disabled - render required.")
                                return None
                        except Exception:
                            pass

                        # -- Speed check --
                        # GetProperty returns a string; '100.00' means normal speed.
                        try:
                            speed_str = item.GetProperty("Clip Speed") or ""
                            speed_val = float(speed_str.replace("%", "").strip() or "100")
                            if abs(speed_val - 100.0) > 0.5:
                                log_info(f"get_direct_audio_info: clip on A{ai} has speed {speed_val}% - render required.")
                                return None
                        except (ValueError, AttributeError):
                            pass  # property unavailable - assume normal speed

                        # -- Audio FX check --
                        try:
                            fx = item.GetProperty("Audio FX") or ""
                            if str(fx).strip() not in ("", "0", "None", "false"):
                                log_info(f"get_direct_audio_info: clip on A{ai} has Audio FX '{fx}' - render required.")
                                return None
                        except Exception:
                            pass  # property unavailable - assume no FX

                        # -- Media pool item / file path --
                        pool_item = item.GetMediaPoolItem()
                        if not pool_item:
                            log_info(f"get_direct_audio_info: clip on A{ai} has no pool item - render required.")
                            return None

                        fp = pool_item.GetClipProperty("File Path") or ""
                        if not fp:
                            log_info(f"get_direct_audio_info: clip on A{ai} has no file path - render required.")
                            return None

                        if not os.path.isfile(fp):
                            log_info(f"get_direct_audio_info: source not on disk: '{fp}' - render required.")
                            return None

                        norm_fp = os.path.normcase(os.path.abspath(fp))
                        if norm_fp not in seen_sources:
                            seen_sources.add(norm_fp)
                            ordered_sources.append(fp)

                        # -- Clip geometry (all in frames) --
                        abs_start = int(item.GetStart())
                        duration = int(item.GetDuration())
                        src_in_f = int(item.GetLeftOffset())  # offset from media head
                        tl_rel_start = abs_start - tl_start_frame

                        # Deduplicate only identical intervals from the SAME normalized file path
                        clip_key = (tl_rel_start, duration, src_in_f, norm_fp)
                        if clip_key in seen_clip_keys:
                            continue
                        seen_clip_keys.add(clip_key)

                        collected_clips.append({
                            "src_in_f":   src_in_f,
                            "src_out_f":  src_in_f + duration,
                            "tl_start_f": tl_rel_start,  # 0-based
                            "file_path":  fp,
                        })

                    except Exception as ci_err:
                        log_error(f"get_direct_audio_info: skipping clip on A{ai}: {ci_err}")
                        return None  # conservative: any error -> render

            if not collected_clips:
                log_info("get_direct_audio_info: no clips found.")
                return None

            if not (1 <= len(ordered_sources) <= self.MAX_DIRECT_AUDIO_SOURCES):
                log_info(
                    f"get_direct_audio_info: {len(ordered_sources)} source files "
                    f"(limit 1..{self.MAX_DIRECT_AUDIO_SOURCES}) - render required."
                )
                return None

            if not (1 <= len(collected_clips) <= self.MAX_DIRECT_AUDIO_CLIPS):
                log_info(
                    f"get_direct_audio_info: {len(collected_clips)} clips "
                    f"(limit 1..{self.MAX_DIRECT_AUDIO_CLIPS}) - render required."
                )
                return None

            # Decision 6A: Multi-stream source container (e.g. OBS Game + Mic) -> let Resolve render exact track
            for fp in ordered_sources:
                if self._count_source_audio_streams(fp) >= 2:
                    log_info(
                        f"get_direct_audio_info: multi-stream source file '{os.path.basename(fp)}' "
                        f"(>=2 audio streams) - render required for exact track selection."
                    )
                    return None

            # Sort by timeline position
            collected_clips.sort(key=lambda c: c["tl_start_f"])

            # Check for timeline overlap:
            for i in range(len(collected_clips) - 1):
                end_f = collected_clips[i]["tl_start_f"] + (collected_clips[i]["src_out_f"] - collected_clips[i]["src_in_f"])
                next_start_f = collected_clips[i+1]["tl_start_f"]
                if end_f > next_start_f:
                    log_info("get_direct_audio_info: overlapping clips detected across tracks - render required.")
                    return None

            # Convert frame counts to seconds for FFmpeg
            clips_seconds = [
                {
                    "src_in_s":   c["src_in_f"] / fps,
                    "duration_s": (c["src_out_f"] - c["src_in_f"]) / fps,
                    "tl_start_s": float(max(0, c["tl_start_f"])) / fps,
                    "file_path":  c["file_path"],
                }
                for c in collected_clips
            ]

            if len(ordered_sources) > 1:
                mode = "multi_source"
            elif len(clips_seconds) == 1:
                mode = "single_uncut"
            else:
                mode = "single_source_multicopy"
            log_info(
                f"get_direct_audio_info: mode={mode}, sources={len(ordered_sources)}, "
                f"clips={len(clips_seconds)}, fps={fps}, primary='{ordered_sources[0]}'"
            )
            return {
                "mode":         mode,
                "source_file":  ordered_sources[0],
                "source_files": ordered_sources,
                "clips":        clips_seconds,
                "fps":          fps,
            }

        except Exception as e:
            log_error(f"get_direct_audio_info: unexpected error: {e}")
            return None

    # ── Timeline Fingerprinting (BWS) ────────────────────────────────────────

    def compute_timeline_fingerprint(self, timeline_name):
        """
        Generate a content-based SHA-256 fingerprint for a DaVinci Resolve timeline.

        The hash is computed from the timeline's structural content (clip layout),
        NOT its name. This means:
        - Renaming the timeline does NOT change the fingerprint.
        - Adding/removing/moving clips DOES change it.

        Hash inputs:
        - FPS, start frame offset
        - For each track (audio + video), for each clip:
            - Source file basename (portable across machines)
            - Source file size (catches re-renders of same-name files)
            - Clip start frame (relative to TL start)
            - Clip duration (frames)
            - Clip left offset (source in-point)
        """
        import hashlib

        if self.backend == 'bridge':
            # INVARIANT: Bridge fingerprint must strip clip names and match Native schema (start, duration, left_offset) 1:1.
            try:
                res = self.bridge_client.call("GetTimelineStructure", {
                    "timeline_name": timeline_name
                }, timeout_secs=15.0)
                if res and res.get("ok"):
                    norm_tracks = []
                    for tr in (res.get("tracks") or []):
                        clips = []
                        for c in (tr.get("clips") or []):
                            clips.append({
                                "start": int(c.get("start") or 0),
                                "duration": int(c.get("duration") or 0),
                                "left_offset": int(c.get("left_offset") or 0),
                            })
                        if clips:
                            norm_tracks.append({
                                "type": tr.get("type", ""),
                                "index": int(tr.get("index") or 0),
                                "clips": clips,
                            })
                    fp_data = {
                        "fps": float(res.get("fps") or self.fps or 24.0),
                        "start_frame": int(res.get("start_frame") or 0),
                        "tracks": norm_tracks
                    }
                    canonical = json.dumps(fp_data, sort_keys=True, separators=(',', ':'))
                    fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
                    log_info(f"compute_timeline_fingerprint (bridge): '{timeline_name}' → {fingerprint[:16]}...")
                    return fingerprint
            except Exception as e:
                log_error(f"compute_timeline_fingerprint (bridge) error: {e}")
                self._report_bridge_technical_error("compute_timeline_fingerprint", e)
            return None

        try:
            target_tl = self._resolve_target_timeline(timeline_name)
            if not target_tl:
                log_error(f"compute_timeline_fingerprint: timeline '{timeline_name}' not found.")
                return None

            fps = self.fps
            try:
                fps = float(target_tl.GetSetting("timelineFrameRate")) or fps
            except Exception:
                pass

            tl_start_frame = int(target_tl.GetStartFrame())

            fp_data = {
                "fps": fps,
                "start_frame": tl_start_frame,
                "tracks": []
            }

            for track_type in ("video", "audio"):
                try:
                    track_count = target_tl.GetTrackCount(track_type)
                except Exception:
                    continue
                for idx in range(1, track_count + 1):
                    try:
                        items = target_tl.GetItemListInTrack(track_type, idx)
                    except Exception:
                        continue
                    if not items:
                        continue
                    track_clips = []
                    for item in items:
                        try:
                            pool_item = item.GetMediaPoolItem()
                            track_clips.append({
                                "start": int(item.GetStart()) - tl_start_frame,
                                "duration": int(item.GetDuration()),
                                "left_offset": int(item.GetLeftOffset()),
                            })
                        except Exception:
                            # Include a placeholder so clip count is preserved in hash
                            track_clips.append({"start": 0, "duration": 0, "left_offset": 0})
                    fp_data["tracks"].append({
                        "type": track_type,
                        "index": idx,
                        "clips": track_clips
                    })

            canonical = json.dumps(fp_data, sort_keys=True, separators=(',', ':'))
            fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
            log_info(f"compute_timeline_fingerprint: '{timeline_name}' → {fingerprint[:16]}...")
            return fingerprint

        except Exception as e:
            log_error(f"compute_timeline_fingerprint error: {e}")
            return None

    def find_timeline_by_fingerprint(self, target_fingerprint, preferred_name: str = None):
        """
        Scan timelines in the current project and find one whose
        content fingerprint matches the target.
        Fast path: checks preferred_name first to prevent unnecessary scans and UI lag.

        Returns (timeline_name, exact_match) or (None, False).
        """
        if not target_fingerprint or not self.is_connected():
            return None, False

        try:
            # 1. Fast path: check preferred_name first!
            if preferred_name:
                fp = self.compute_timeline_fingerprint(preferred_name)
                if fp and fp == target_fingerprint:
                    log_info(f"find_timeline_by_fingerprint: fast match found on preferred_name → '{preferred_name}'")
                    return preferred_name, True

            # 2. Otherwise scan remaining timelines
            tls = self.get_all_timelines()
            for tl_name in tls:
                if preferred_name and tl_name == preferred_name:
                    continue
                fp = self.compute_timeline_fingerprint(tl_name)
                if fp and fp == target_fingerprint:
                    log_info(f"find_timeline_by_fingerprint: match found → '{tl_name}'")
                    return tl_name, True
        except Exception as e:
            log_error(f"find_timeline_by_fingerprint error: {e}")

        return None, False

    def timeline_exists(self, timeline_name):
        """Returns True if a timeline with the given name exists in the current project."""
        if self.backend == 'bridge':
            if not self.bridge_timelines:
                self.get_all_timelines()
            return timeline_name in (self.bridge_timelines or [])
        try:
            if not self.project: return False
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    return True
            return False
        except Exception:
            return False

    def delete_timeline_by_name(self, timeline_name: str) -> bool:
        """Deletes a timeline by name from the media pool."""
        if not timeline_name:
            return False
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("DeleteTimelineByName", {"timeline_name": timeline_name}, timeout_secs=5.0)
                if res and res.get("ok"):
                    if timeline_name in self.bridge_timelines:
                        self.bridge_timelines.remove(timeline_name)
                    return True
                return False
            except Exception as e:
                log_error(f"delete_timeline_by_name (bridge) error: {e}")
                return False
        if not self.project or not self.media_pool:
            return False
        try:
            count = self.project.GetTimelineCount() or 0
            for i in range(count, 0, -1):
                t = self.project.GetTimelineByIndex(i)
                if t and t.GetName() == timeline_name:
                    return bool(self.media_pool.DeleteTimelines([t]))
        except Exception as e:
            log_error(f"delete_timeline_by_name error: {e}")
        return False

    def get_next_xml_index(self, source_tl_name):
        """
        Calculates the next suffix index for BadWords Filtered timelines.
        Format: '{source_tl_name} BadWords Filtered N'
        """
        base_name = re.sub(r" BadWords (Filtered|Edit) \d+$", "", source_tl_name)
        idx = 1
        if self.backend == 'bridge':
            for name in (self.bridge_timelines or []):
                if name.startswith(f"{base_name} BadWords Filtered "):
                    try:
                        curr_idx = int(name.split(" BadWords Filtered ")[-1])
                        if curr_idx >= idx: idx = curr_idx + 1
                    except (ValueError, IndexError):
                        pass
            return base_name, idx

        if not self.project:
            return base_name, 1

        count_map = self.project.GetTimelineCount()
        for i in range(1, count_map + 1):
            tl = self.project.GetTimelineByIndex(i)
            if not tl: continue
            name = tl.GetName()
            if name.startswith(f"{base_name} BadWords Filtered "):
                try:
                    curr_idx = int(name.split(" BadWords Filtered ")[-1])
                    if curr_idx >= idx: idx = curr_idx + 1
                except (ValueError, IndexError):
                    pass  # nazwa nie zawiera poprawnego indeksu — pomijamy
        return base_name, idx

    # ── BadWords Bin Management ──────────────────────────────────────────────
    # All files produced by BadWords land here. Structure:
    #   Master/
    #     BadWords/
    #       Edits/       ← final output timelines ("BadWords Edit N")
    #       Resources/   ← everything else (filtered TLs, temp imports, etc.)

    def _get_or_create_folder(self, parent_folder, name):
        """Returns existing subfolder by name, or creates it."""
        try:
            for sub in parent_folder.GetSubFolderList():
                if sub.GetName() == name:
                    return sub
            return self.media_pool.AddSubFolder(parent_folder, name)
        except Exception as e:
            log_error(f"_get_or_create_folder('{name}') error: {e}")
            return None

    def get_badwords_root_bin(self):
        """Returns (or creates) the top-level 'BadWords' bin under Master."""
        try:
            root = self.media_pool.GetRootFolder()
            return self._get_or_create_folder(root, "BadWords")
        except Exception as e:
            log_error(f"get_badwords_root_bin error: {e}")
            return None

    def get_badwords_edits_bin(self):
        """Returns (or creates) BadWords/Edits — for final assembled timelines."""
        bw = self.get_badwords_root_bin()
        if not bw: return None
        return self._get_or_create_folder(bw, "Edits")

    def get_badwords_resources_bin(self):
        """Returns (or creates) BadWords/Resources — for all intermediate files."""
        bw = self.get_badwords_root_bin()
        if not bw: return None
        return self._get_or_create_folder(bw, "Resources")

    def move_to_badwords_bin(self, item_name, bin_type="resources"):
        """
        Moves a Media Pool item by name to the appropriate BadWords bin.
        bin_type: 'edits' or 'resources'
        """
        try:
            target_bin = self.get_badwords_edits_bin() if bin_type == "edits" else self.get_badwords_resources_bin()
            if not target_bin:
                return
            item = self.find_timeline_item_recursive(self.media_pool.GetRootFolder(), item_name)
            if item:
                self.media_pool.MoveClips([item], target_bin)
                log_info(f"Moved '{item_name}' to BadWords/{bin_type.capitalize()}.")
        except Exception as e:
            log_error(f"move_to_badwords_bin('{item_name}') error: {e}")

    def find_timeline_item_recursive(self, folder, name):
        """Recursively finds a timeline MediaPoolItem by name."""
        for clip in folder.GetClipList():
            if clip.GetClipProperty("Type") == "Timeline" and clip.GetName() == name:
                return clip
        
        for sub in folder.GetSubFolderList():
            res = self.find_timeline_item_recursive(sub, name)
            if res: return res
        return None

    def delete_item(self, item):
        if self.media_pool and item:
            try:
                self.media_pool.DeleteClips([item])
            except Exception as e:
                log_error(f"delete_item: DeleteClips failed: {e}")

    # ── XML Pre-filter Pipeline ─────────────────────────────────────────────

    def can_use_drt(self, timeline_name: str = None) -> bool:
        """
        Fast probe to check if native DRT export is supported and non-blocking on this Resolve instance.
        Returns False immediately without freezing UI if DRT export is blocked or restricted.
        """
        if self.is_free_21_1_or_newer():
            return False

        if getattr(self, '_drt_probe_cached', None) is True:
            return True

        from osdoc import get_resolve_exchange_temp_dir
        temp_probe_path = os.path.join(get_resolve_exchange_temp_dir(self.os_doc, self), f"bw_drt_probe_{int(time.time())}.drt")
        try:
            ok, _ = self.export_timeline_drt(timeline_name or "", temp_probe_path, timeout_secs=8.0)
            if ok:
                self._drt_probe_cached = True
            try:
                if os.path.exists(temp_probe_path):
                    os.remove(temp_probe_path)
            except Exception:
                pass
            log_info(f"can_use_drt: DRT capability probe result: {bool(ok)}")
            return bool(ok)
        except Exception as e:
            log_info(f"can_use_drt: DRT capability probe exception: {e}")
            return False

    def export_timeline_drt(self, timeline_name: str, output_path: str, timeout_secs: float = 15.0) -> tuple[bool, int]:
        """
        Exports the named timeline as native .drt to output_path.
        Returns (success: bool, start_frame: int).
        Uses a fast timeout (default 3.0s) so blocked exports never freeze the UI.
        """
        if self.backend == 'bridge':
            if self.is_free_21_1_or_newer():
                log_info("export_timeline_drt: Resolve Free 21.1+ detected — bypassing DRT export directly to XML.")
                return False, 0
            try:
                res = self.bridge_client.call("ExportTimelineDrt", {
                    "timeline_name": timeline_name,
                    "output_path": output_path
                }, timeout_secs=timeout_secs)
                if res and res.get("ok"):
                    return True, int(res.get("start_frame") or 0)
                log_error(f"export_timeline_drt (bridge) failed: {res}")
                return False, 0
            except Exception as e:
                log_error(f"export_timeline_drt (bridge) error: {e}")
                return False, 0

        try:
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    target_tl = tl
                    break
            if not target_tl:
                log_error(f"export_timeline_drt: timeline '{timeline_name}' not found.")
                return False, 0
            export_type = getattr(self.resolve, 'EXPORT_DRT', 1)
            ok = target_tl.Export(output_path, export_type)
            start_f = target_tl.GetStartFrame() or 0
            return bool(ok and os.path.exists(output_path)), start_f
        except Exception as e:
            log_error(f"export_timeline_drt error: {e}")
            return False, 0

    def import_timeline_drt(self, drt_path: str, timeline_name: str = None) -> tuple[bool, str]:
        """
        Imports a native .drt file into Resolve as a timeline.
        Returns (success: bool, actual_timeline_name: str).
        """
        if self.backend == 'bridge':
            try:
                payload = {"drt_path": drt_path}
                if timeline_name:
                    payload["timeline_name"] = timeline_name
                res = self.bridge_client.call("ImportTimelineDrt", payload, timeout_secs=30.0)
                if res and res.get("ok"):
                    actual = res.get("timeline_name") or timeline_name or ""
                    if actual and actual not in self.bridge_timelines:
                        self.bridge_timelines.append(actual)
                    return True, actual
                log_error(f"import_timeline_drt (bridge) failed: {res}")
                return False, ""
            except Exception as e:
                log_error(f"import_timeline_drt (bridge) error: {e}")
                return False, ""

        try:
            if not self.media_pool:
                log_error("import_timeline_drt: media_pool not available.")
                return False, ""
            root_folder = self.media_pool.GetRootFolder()
            if root_folder:
                self.media_pool.SetCurrentFolder(root_folder)
            new_tl = self.media_pool.ImportTimelineFromFile(drt_path)
            if not new_tl:
                return False, ""
            actual_name = new_tl.GetName()
            if timeline_name and timeline_name != actual_name:
                try:
                    new_tl.SetName(timeline_name)
                    actual_name = new_tl.GetName()
                except Exception:
                    pass
            return True, actual_name
        except Exception as e:
            log_error(f"import_timeline_drt error: {e}")
            return False, ""

    def export_timeline_xml(self, timeline_name, output_path):
        """
        Exports the named timeline as FCP7 XML to output_path.
        Returns True on success, False otherwise.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("ExportTimelineXml", {
                    "timeline_name": timeline_name,
                    "output_path": output_path
                }, timeout_secs=30.0)
                return bool(res and res.get("ok"))
            except Exception as e:
                log_error(f"export_timeline_xml (bridge) error: {e}")
                return False

        try:
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == timeline_name:
                    target_tl = tl
                    break

            if not target_tl:
                log_error(f"export_timeline_xml: timeline '{timeline_name}' not found.")
                return False

            export_type = getattr(self.resolve, 'EXPORT_FCP_7_XML', None)
            if export_type is None:
                log_error("export_timeline_xml: resolve.EXPORT_FCP_7_XML constant not available.")
                return False

            result = target_tl.Export(output_path, export_type)
            if result:
                log_info(f"Exported timeline XML: {output_path}")
            else:
                log_error(f"export_timeline_xml: Export() returned False for '{timeline_name}'.")
            return bool(result)
        except Exception as e:
            log_error(f"export_timeline_xml error: {e}")
            return False

    def import_timeline_xml(self, xml_path: str, timeline_name: str = None) -> bool:
        """
        Imports an FCP7 XML into Resolve as a timeline.
        Works across both native API and Mailbox Bridge.
        """
        if self.backend == 'bridge':
            try:
                payload = {"xml_path": xml_path}
                if timeline_name:
                    payload["timeline_name"] = timeline_name
                res = self.bridge_client.call("ImportTimelineXml", payload, timeout_secs=30.0)
                if res and res.get("ok"):
                    imported_name = res.get("timeline_name") or timeline_name
                    if imported_name and imported_name not in self.bridge_timelines:
                        self.bridge_timelines.append(imported_name)
                    return True
                log_error(f"import_timeline_xml (bridge) failed: {res}")
                return False
            except Exception as e:
                log_error(f"import_timeline_xml (bridge) error: {e}")
                return False

        try:
            if not self.media_pool:
                log_error("import_timeline_xml: media_pool not available.")
                return False

            root_folder = self.media_pool.GetRootFolder()
            if root_folder:
                self.media_pool.SetCurrentFolder(root_folder)

            import_options = {"importSourceClips": True}
            if timeline_name:
                import_options["timelineName"] = timeline_name

            new_tl = self.media_pool.ImportTimelineFromFile(xml_path, import_options)
            if not new_tl and timeline_name:
                new_tl = self.media_pool.ImportTimelineFromFile(
                    xml_path, {"timelineName": timeline_name, "importSourceClips": False}
                )
            if not new_tl and timeline_name:
                new_tl = self.media_pool.ImportTimelineFromFile(
                    xml_path, {"timelineName": timeline_name}
                )
            if not new_tl:
                new_tl = self.media_pool.ImportTimelineFromFile(xml_path)
            return bool(new_tl is not None)
        except Exception as e:
            log_error(f"import_timeline_xml error: {e}")
            return False

    def assemble_nested_timeline(self, source_timeline_name: str, new_timeline_name: str, ops: list) -> bool:
        """
        TIER 3 fallback: Assembles a new timeline by slicing the source timeline as a nested MediaPoolItem.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("AssembleNestedTimeline", {
                    "source_timeline_name": source_timeline_name,
                    "new_timeline_name": new_timeline_name,
                    "ops": ops
                }, timeout_secs=60.0)
                if res and res.get("ok"):
                    if new_timeline_name not in self.bridge_timelines:
                        self.bridge_timelines.append(new_timeline_name)
                    return True
                log_error(f"assemble_nested_timeline (bridge) failed: {res}")
                return False
            except Exception as e:
                log_error(f"assemble_nested_timeline (bridge) error: {e}")
                return False

        try:
            if not self.media_pool or not self.project:
                log_error("assemble_nested_timeline: media_pool or project not available.")
                return False

            root = self.media_pool.GetRootFolder()
            src_item = self.find_timeline_item_recursive(root, source_timeline_name)
            if not src_item:
                for c in (root.GetClipList() or []):
                    if c.GetName() == source_timeline_name:
                        src_item = c
                        break
            if not src_item:
                log_error(f"assemble_nested_timeline: source timeline item '{source_timeline_name}' not found in Media Pool.")
                return False

            new_tl = self.media_pool.CreateEmptyTimeline(new_timeline_name)
            if not new_tl:
                log_error(f"assemble_nested_timeline: CreateEmptyTimeline failed for '{new_timeline_name}'.")
                return False

            self.project.SetCurrentTimeline(new_tl)
            clip_infos = []
            for op in ops:
                sf = int(op.get('s', op.get('startFrame', 0)))
                ef = int(op.get('e', op.get('endFrame', 0)))
                if ef > sf:
                    clip_infos.append({
                        "mediaPoolItem": src_item,
                        "startFrame": sf,
                        "endFrame": ef
                    })
            if not clip_infos:
                return False
            return bool(self.media_pool.AppendToTimeline(clip_infos))
        except Exception as e:
            log_error(f"assemble_nested_timeline error: {e}")
            return False

    def filter_xml_tracks(self, input_path, output_path, track_indices):
        """
        Filters an FCP7 XML file to keep only the specified audio track indices (1-based).
        Video clips are trimmed to end at the max end frame of the kept audio tracks.
        Returns True on success, False otherwise.
        """
        try:
            import xml.etree.ElementTree as ET

            tree = ET.parse(input_path)
            root = tree.getroot()

            keep_set = set(track_indices)

            # Diagnostic: log media paths
            all_paths = [el.text for el in root.iter('pathurl') if el.text]
            log_info(f"filter_xml_tracks: media paths in XML: {all_paths[:10]}")

            # ── Step 1: Filter audio tracks, collect kept elements ─────────────
            kept_track_elements = []
            for audio_section in root.iter('audio'):
                tracks = audio_section.findall('track')
                log_info(f"filter_xml_tracks: found {len(tracks)} audio tracks; keeping {sorted(keep_set)}")
                for i, t in enumerate(tracks):
                    clips = t.findall('.//name')
                    clip_name = clips[0].text if clips else '(unknown)'
                    log_info(f"  track[{i+1}]: '{clip_name}' -> {'KEEP' if (i+1) in keep_set else 'REMOVE'}")
                for idx, track in reversed(list(enumerate(tracks))):
                    if (idx + 1) not in keep_set:
                        audio_section.remove(track)
                    else:
                        kept_track_elements.append(track)

            # ── Step 2: Find max end frame of kept audio tracks ───────────────
            max_end_frame = None
            for track in kept_track_elements:
                for clipitem in track.findall('.//clipitem'):
                    end_el = clipitem.find('end')
                    if end_el is not None and end_el.text:
                        try:
                            end_f = int(end_el.text)
                            if max_end_frame is None or end_f > max_end_frame:
                                max_end_frame = end_f
                        except ValueError:
                            pass

            if max_end_frame is not None:
                log_info(f"filter_xml_tracks: audio ends at frame {max_end_frame}. Trimming video and duration.")

                # ── Step 3: Trim video clips to max_end_frame ─────────────────
                # This is the real fix for timeline length — video clips set the TL length.
                for video_section in root.iter('video'):
                    for track in video_section.findall('track'):
                        clips_to_remove = []
                        for clipitem in track.findall('clipitem'):
                            start_el = clipitem.find('start')
                            end_el   = clipitem.find('end')
                            if start_el is None or end_el is None:
                                continue
                            try:
                                clip_start = int(start_el.text)
                                clip_end   = int(end_el.text)
                            except ValueError:
                                continue

                            if clip_start >= max_end_frame:
                                # Entirely after the audio — remove
                                clips_to_remove.append(clipitem)
                            elif clip_end > max_end_frame:
                                # Partially overlapping — trim to exact audio end
                                end_el.text = str(max_end_frame)
                                # Also adjust the source out-point to match the cut
                                source_out = clipitem.find('out')
                                if source_out is not None:
                                    try:
                                        source_in  = int(clipitem.find('in').text) if clipitem.find('in') is not None else 0
                                        new_dur    = max_end_frame - clip_start
                                        source_out.text = str(source_in + new_dur)
                                    except Exception:
                                        pass

                        for ci in clips_to_remove:
                            track.remove(ci)

                # ── Step 4: Patch sequence <duration> ────────────────────────
                for seq in root.iter('sequence'):
                    dur_el = seq.find('duration')
                    if dur_el is not None:
                        dur_el.text = str(max_end_frame)
                    out_el = seq.find('out')
                    if out_el is not None:
                        out_el.text = str(max_end_frame)
                    break

            # ── Step 5: Write output ──────────────────────────────────────────
            tree.write(output_path, encoding="unicode", xml_declaration=False)
            with open(output_path, 'r', encoding='utf-8') as f:
                content = f.read()
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n' + content)

            log_info(f"Filtered XML written to: {output_path}")
            return True
        except Exception as e:
            log_error(f"filter_xml_tracks error: {e}")
            return False

    def apply_ops_cuts_to_timeline_xml(self, xml_path, ops, output_path, audio_only_mode=False, tl_start_frame=None, audio_track_filter=None, video_track_filter=None, preserve_track_order=False, link_av_clips=True, link_all_tracks=False, audio_track_subtypes=None, new_timeline_name=None):
        """
        Takes Resolve's NATIVE FCP7 XML export of a timeline and applies the
        BadWords op-cuts to it, producing a new XML ready for import.

        WHY THIS APPROACH:
        Building XML from scratch (build_edit_xml_from_ops) skips any clip that
        has no GetMediaPoolItem() — adjustment clips, generators, Fusion comps, etc.
        By modifying Resolve's OWN export, ALL clip types are preserved because
        Resolve already knows how to represent and re-import them.

        ALGORITHM:
        - ops is a sorted list of {'s': int, 'e': int, 'type': str} in 0-based frames.
        - In FCP7 XML, clipitem <start>/<end> are almost always 0-based relative to the sequence start.
        - We detect if clipitems are already 0-based (min_abs_start < tl_start_frame):
          If so, xml_base_offset = 0 (we do NOT subtract or add tl_start_frame, which would cause huge gaps).
          If min_abs_start >= tl_start_frame and tl_start_frame > 0, xml_base_offset = tl_start_frame.
        - For each clipitem that overlaps with kept ops: emit one clipitem per op-overlap,
          adjusting <in>/<out>/<start>/<end>/<duration> accordingly.
        - Returns (success: bool, color_schedule: dict)
          color_schedule maps dest_start_frame → color|None for reapply_clip_colors().
        """
        import xml.etree.ElementTree as ET
        import copy
        import re

        def _is_mono_channel_clip_name(clip_name: str) -> bool:
            raw_name = (clip_name or "").strip()
            if not raw_name:
                return False
            stem = os.path.splitext(raw_name)[0].strip()
            pat = r'(?i)(?:audio\s*\d+\s*[-_]\s*[lr]|[-_.\s]\s*ch(?:annel)?\s*\d+|[-_.]\s*[lr]|\(\s*[lr]\s*\))\s*$'
            return bool(re.search(pat, raw_name) or (stem and re.search(pat, stem)))

        def _is_mono_clipitem(ci_el, unlinked_elem_ids: set) -> bool:
            if id(ci_el) in unlinked_elem_ids:
                return True
            if (ci_el.get('premiereChannelType') or '').strip().lower() == 'mono':
                return True
            st_idx = (ci_el.findtext('sourcetrack/trackindex') or '').strip()
            if st_idx.isdigit() and int(st_idx) >= 2:
                return True
            if _is_mono_channel_clip_name(ci_el.findtext('name') or ''):
                return True
            return False

        COLOR_MAP = {
            "bad":          "Violet",
            "repeat":       "Navy",
            "typo":         "Olive",
            "inaudible":    "Chocolate",
            "silence_mark": "Tan",
        }
        
        _AUDIO_EXTS = {
            '.wav', '.mp3', '.aac', '.m4a', '.flac', '.ogg', '.wma', '.aiff', '.aif'
        }

        try:
            tree = ET.parse(xml_path)
            root = tree.getroot()

            # ── 1. Determine xml_base_offset ──────────────────────────────────────────────
            if tl_start_frame is None:
                try:
                    tl_start_frame = self.get_timeline_start_frame() or 0
                except Exception:
                    tl_start_frame = 0

            min_abs_start = None
            for ci in root.iter('clipitem'):
                s_el = ci.find('start')
                if s_el is not None and s_el.text and s_el.text.strip() != '-1':
                    try:
                        v = int(s_el.text)
                        if v >= 0 and (min_abs_start is None or v < min_abs_start):
                            min_abs_start = v
                    except ValueError:
                        pass

            if min_abs_start is not None and min_abs_start >= tl_start_frame and tl_start_frame > 0:
                xml_base_offset = tl_start_frame
            else:
                xml_base_offset = 0

            log_info(f"apply_ops_cuts: tl_start_frame={tl_start_frame}, xml_base_offset={xml_base_offset}, "
                     f"min_abs_start={min_abs_start}, ops={len(ops)}, audio_only_mode={audio_only_mode}, "
                     f"preserve_order={preserve_track_order}")

            # ── 1.5. Build Master File Registry ───────────────────────────────────────────
            # In FCP7 XML, clipitems reference master <file id="..."> elements.
            # We index all file IDs so shallow or cross-track references preserve full media info and pathurl.
            file_registry = {}  # fid -> {'elem': copy.deepcopy(file_el), 'has_valid_file': bool, 'is_audio': bool, 'audio_channels': int}
            for file_el in root.iter('file'):
                fid = file_el.get('id')
                if not fid:
                    continue
                path_el = file_el.find('pathurl')
                has_file = bool(path_el is not None and path_el.text and path_el.text.strip())
                is_aud = False
                if has_file:
                    raw = path_el.text.strip()
                    ext = os.path.splitext(raw)[1].lower()
                    is_aud = (ext in _AUDIO_EXTS)
                ch_count = 0
                ch_txt = file_el.findtext('media/audio/channelcount')
                if ch_txt:
                    try:
                        ch_count = int(ch_txt.strip())
                    except (ValueError, TypeError):
                        ch_count = 0
                if fid not in file_registry or (has_file and not file_registry[fid]['has_valid_file']):
                    file_registry[fid] = {
                        'elem': copy.deepcopy(file_el),
                        'has_valid_file': has_file,
                        'is_audio': is_aud,
                        'audio_channels': ch_count or (file_registry.get(fid, {}).get('audio_channels', 0)),
                    }
                elif ch_count > 0 and file_registry[fid].get('audio_channels', 0) <= 0:
                    file_registry[fid]['audio_channels'] = ch_count

            # ── 1.55. Extract Original Audio Stereo/Multi-Channel Pair Groups ──────────────
            # In DaVinci Resolve FCP7 XML exports, a Stereo audio track (e.g. A1) is exported as
            # TWO <track> elements (Left Ch 1 + Right Ch 2) whose <clipitem>s share a <link>
            # <groupindex> (or totalExplodedTrackCount / matching file+range+sequential sourcetrack).
            # Preserving these stereo groups prevents stereo WAV/MOV tracks from collapsing into
            # left-channel-only mono on filter or re-import!
            orig_audio_pair_map = {}  # orig_ci_id -> (pair_group_id, groupindex_str)
            unlinked_mono_pair_elems = set()  # id(orig_ci_elem) for unlinked 1ch/2ch split mono clips across tracks
            _pair_counter = [0]
            _subtypes_map = {int(k): str(v).strip().lower() for k, v in (audio_track_subtypes or {}).items() if v}

            def _analyze_audio_section_groups(audio_sec):
                tracks = list(audio_sec.findall('track'))
                n_tracks = len(tracks)
                if n_tracks == 0:
                    return []

                # Map orig clipitem id -> (track_idx_0, ci_elem)
                ci_to_track = {}
                ci_links_to = {}
                for t0, tr in enumerate(tracks):
                    for ci in tr:
                        if ci.tag == 'clipitem':
                            cid = ci.get('id')
                            if cid:
                                ci_to_track[cid] = (t0, ci)
                                refs_set = set()
                                for lnk in ci.findall('link'):
                                    if (lnk.findtext('mediatype') or '').strip().lower() == 'audio':
                                        ref = (lnk.findtext('linkclipref') or '').strip()
                                        if ref:
                                            refs_set.add(ref)
                                ci_links_to[cid] = refs_set

                # Union-find over track indices that belong to the same logical audio track
                parent = list(range(n_tracks))
                def _find(x):
                    while parent[x] != x:
                        parent[x] = parent[parent[x]]
                        x = parent[x]
                    return x
                def _union(a, b):
                    ra, rb = _find(a), _find(b)
                    if ra != rb:
                        if ra < rb:
                            parent[rb] = ra
                        else:
                            parent[ra] = rb

                # 1. Inspect original <link> tags with <groupindex> between audio clipitems
                seen_pair_sets = {}
                for t0, tr in enumerate(tracks):
                    for ci in tr:
                        if ci.tag != 'clipitem':
                            continue
                        cid = ci.get('id')
                        if not cid:
                            continue
                        grouped_refs = {}
                        for lnk in ci.findall('link'):
                            if (lnk.findtext('mediatype') or '').strip().lower() != 'audio':
                                continue
                            gidx = (lnk.findtext('groupindex') or '').strip()
                            ref = (lnk.findtext('linkclipref') or '').strip()
                            if gidx and ref and ref in ci_to_track:
                                grouped_refs.setdefault(gidx, set()).add(ref)
                        for gidx, refs in grouped_refs.items():
                            if len(refs) >= 2:
                                ref_tracks = sorted({ci_to_track[r][0] for r in refs})
                                for rt in ref_tracks[1:]:
                                    _union(ref_tracks[0], rt)
                                key = (gidx, tuple(sorted(refs)))
                                if key not in seen_pair_sets:
                                    _pair_counter[0] += 1
                                    seen_pair_sets[key] = (_pair_counter[0], gidx)
                                pid, gstr = seen_pair_sets[key]
                                for r in refs:
                                    orig_audio_pair_map[r] = (pid, gstr)

                # 2. Fallback: exploded track attributes (currentExplodedTrackIndex / totalExplodedTrackCount)
                idx = 0
                while idx < n_tracks:
                    tr = tracks[idx]
                    try:
                        tot = int(tr.get('totalExplodedTrackCount') or 0)
                        cur = int(tr.get('currentExplodedTrackIndex') or -1)
                    except (ValueError, TypeError):
                        tot, cur = 0, -1
                    if tot >= 2 and cur == 0 and idx + tot <= n_tracks:
                        ok_run = True
                        for off in range(1, tot):
                            try:
                                if int(tracks[idx + off].get('totalExplodedTrackCount') or 0) != tot or int(tracks[idx + off].get('currentExplodedTrackIndex') or -1) != off:
                                    ok_run = False
                                    break
                            except (ValueError, TypeError):
                                ok_run = False
                                break
                        if ok_run:
                            for off in range(1, tot):
                                _union(idx, idx + off)
                            idx += tot
                            continue
                    idx += 1

                # 3. Fallback: pair adjacent track clipitems ONLY when they are genuinely linked
                # exploded stereo pairs (mutual audio <link>, identical non-mono-split names, same file+range,
                # and not two independent Resolve tracks). Unlinked A1(ch1)+A2(ch2) clips stay separate Mono!
                subtypes_match_xml_tracks = bool(_subtypes_map) and (len(_subtypes_map) == n_tracks)
                for t0 in range(n_tracks - 1):
                    sub_a = _subtypes_map.get(t0 + 1, "") if subtypes_match_xml_tracks else ""
                    sub_b = _subtypes_map.get(t0 + 2, "") if subtypes_match_xml_tracks else ""
                    separate_resolve_tracks = (sub_a == "mono" or sub_b == "mono" or (bool(sub_a) and bool(sub_b)))
                    cis_a = [c for c in tracks[t0] if c.tag == 'clipitem']
                    cis_b = [c for c in tracks[t0 + 1] if c.tag == 'clipitem']
                    if not cis_a or not cis_b:
                        continue
                    b_by_sig = {}
                    for cb in cis_b:
                        cid_b = cb.get('id')
                        if cid_b and cid_b in orig_audio_pair_map:
                            continue
                        fb = cb.find('file')
                        fid_b = fb.get('id') if fb is not None else None
                        if fid_b and cb.findtext('sourcetrack/trackindex') == '2':
                            sig = (fid_b, cb.findtext('start'), cb.findtext('end'))
                            b_by_sig.setdefault(sig, []).append(cb)
                    pair_list = []
                    for ca in cis_a:
                        cid_a = ca.get('id')
                        if cid_a and cid_a in orig_audio_pair_map:
                            continue
                        fa = ca.find('file')
                        fid_a = fa.get('id') if fa is not None else None
                        if fid_a and ca.findtext('sourcetrack/trackindex') == '1':
                            sig = (fid_a, ca.findtext('start'), ca.findtext('end'))
                            matches = b_by_sig.get(sig)
                            if matches:
                                cb = matches.pop(0)
                                cid_b = cb.get('id')
                                name_a = (ca.findtext('name') or '').strip()
                                name_b = (cb.findtext('name') or '').strip()
                                is_linked_pair = bool(
                                    cid_a and cid_b
                                    and cid_b in ci_links_to.get(cid_a, ())
                                    and cid_a in ci_links_to.get(cid_b, ())
                                )
                                is_split_mono_names = (
                                    _is_mono_channel_clip_name(name_a)
                                    or _is_mono_channel_clip_name(name_b)
                                    or (name_a != name_b)
                                )
                                if (not separate_resolve_tracks) and is_linked_pair and (not is_split_mono_names):
                                    pair_list.append((cid_a, cid_b))
                                else:
                                    unlinked_mono_pair_elems.add(id(ca))
                                    unlinked_mono_pair_elems.add(id(cb))
                    if pair_list:
                        _union(t0, t0 + 1)
                        for id_a, id_b in pair_list:
                            _pair_counter[0] += 1
                            orig_audio_pair_map[id_a] = (_pair_counter[0], "1")
                            orig_audio_pair_map[id_b] = (_pair_counter[0], "1")

                # Also detect unlinked split-mono pairs (trackindex=1 vs trackindex=2) across non-adjacent tracks
                for ta in range(n_tracks):
                    for ca in tracks[ta]:
                        if ca.tag != 'clipitem':
                            continue
                        cid_a = ca.get('id')
                        if cid_a and cid_a in orig_audio_pair_map:
                            continue
                        fa = ca.find('file')
                        fid_a = fa.get('id') if fa is not None else None
                        if not fid_a or ca.findtext('sourcetrack/trackindex') != '1':
                            continue
                        sig_a = (fid_a, ca.findtext('start'), ca.findtext('end'))
                        for tb in range(n_tracks):
                            if tb == ta:
                                continue
                            for cb in tracks[tb]:
                                if cb.tag != 'clipitem':
                                    continue
                                cid_b = cb.get('id')
                                if cid_b and cid_b in orig_audio_pair_map:
                                    continue
                                fb = cb.find('file')
                                fid_b = fb.get('id') if fb is not None else None
                                if fid_b == fid_a and cb.findtext('sourcetrack/trackindex') == '2':
                                    if (fid_b, cb.findtext('start'), cb.findtext('end')) == sig_a:
                                        unlinked_mono_pair_elems.add(id(ca))
                                        unlinked_mono_pair_elems.add(id(cb))

                # Build ordered logical groups (1-based logical track index -> list of XML track indices)
                groups_by_root = {}
                ordered_roots = []
                for t0 in range(n_tracks):
                    r = _find(t0)
                    if r not in groups_by_root:
                        groups_by_root[r] = []
                        ordered_roots.append(r)
                    groups_by_root[r].append(t0)
                return [groups_by_root[r] for r in ordered_roots]

            # ── 1.6. Track Filtering ──────────────────────────────────────────────────────
            def _filter_section_tracks(section_el, keep_indices, preserve_order, logical_groups=None):
                if keep_indices is None or section_el is None:
                    return
                tracks = list(section_el.findall('track'))
                if logical_groups is None:
                    logical_groups = [[i] for i in range(len(tracks))]
                keep_xml_indices = set()
                for logical_idx_0, xml_indices in enumerate(logical_groups):
                    if (logical_idx_0 + 1) in keep_indices:
                        keep_xml_indices.update(xml_indices)
                for i, tr in enumerate(tracks):
                    if i not in keep_xml_indices:
                        if preserve_order or (i == 0 and not keep_indices):
                            for ci in list(tr):
                                if ci.tag in ('clipitem', 'generatoritem'):
                                    tr.remove(ci)
                        else:
                            section_el.remove(tr)

            for video_sec in root.iter('video'):
                if audio_only_mode:
                    for tr in video_sec.findall('track'):
                        for ci in list(tr):
                            if ci.tag in ('clipitem', 'generatoritem'):
                                tr.remove(ci)
                elif video_track_filter is not None:
                    _filter_section_tracks(video_sec, video_track_filter, preserve_track_order)

            single_track_multich_tracks = {}  # id(track_el) -> subtype_str or "stereo"
            for audio_sec in root.iter('audio'):
                logical_audio_groups = _analyze_audio_section_groups(audio_sec)
                all_a_tracks = list(audio_sec.findall('track'))
                is_explicit_mono_outputs = (audio_sec.findtext('outputs/group/numchannels') == '1')
                for l_idx_0, xml_indices in enumerate(logical_audio_groups):
                    if len(xml_indices) != 1:
                        continue
                    tr_el = all_a_tracks[xml_indices[0]]
                    l_sub = _subtypes_map.get(l_idx_0 + 1, "")
                    if l_sub == "mono" or is_explicit_mono_outputs or tr_el.get('premiereTrackType') == 'Mono':
                        continue
                    if l_sub in ("stereo", "5.1", "5.1film", "7.1", "7.1film", "quad", "adaptive") or any(
                        tok in l_sub for tok in ("stereo", "5.1", "7.1")
                    ):
                        single_track_multich_tracks[id(tr_el)] = l_sub
                    elif not l_sub:
                        # Heuristic for Resolve FCP7 XML exports (1 <track> per Resolve track, no <outputs>):
                        # if clips reference multi-channel media (>=2ch) with sourcetrack=1 and are NOT
                        # 1ch mono split clips, mark track as multi-channel candidate (checked per-clip below).
                        has_multich_clip = any(
                            file_registry.get(
                                (ci.find('file').get('id') if ci.find('file') is not None else None), {}
                            ).get('audio_channels', 0) >= 2
                            and ci.findtext('sourcetrack/trackindex') == '1'
                            and not _is_mono_clipitem(ci, unlinked_mono_pair_elems)
                            for ci in tr_el.findall('clipitem')
                        )
                        if has_multich_clip:
                            single_track_multich_tracks[id(tr_el)] = "stereo"
                if audio_track_filter is not None:
                    _filter_section_tracks(audio_sec, audio_track_filter, preserve_track_order, logical_groups=logical_audio_groups)

            # ── 2. Build dest_offset lookup: for a 0-based src frame, return dest frame ──
            sorted_ops = sorted(ops, key=lambda x: x['s'])
            dest_offsets = []
            acc = 0
            for op in sorted_ops:
                dest_offsets.append(acc)
                acc += (op['e'] - op['s'])
            total_dest_frames = acc

            def op_color_for_src(src_0based):
                """Return the color string for the op containing src_0based, or None."""
                for op in sorted_ops:
                    if op['s'] <= src_0based < op['e']:
                        c = COLOR_MAP.get(op['type'])
                        if not c and str(op['type']).startswith('custom_'):
                            c = op['type'].split('_')[1]
                        return c
                return None

            # ── 3. Process all tracks ──────────────────────────────────────────────────────
            color_schedule = {}  # dest_start -> color|None
            ci_id_counter = [0]
            emitted_fids = set()
            from collections import defaultdict
            links_map = defaultdict(list)
            stereo_pair_links = defaultdict(list)  # (op_idx, orig_pair_id) -> list of emitted item dicts

            for sec_name in ('video', 'audio'):
                is_vid_sec = (sec_name == 'video')
                for sec_el in root.iter(sec_name):
                    tracks = list(sec_el.findall('track'))
                    for track_idx_0, track in enumerate(tracks):
                        track_idx = track_idx_0 + 1
                        track_ci_counter = 0
                        original_items = [ci for ci in track if ci.tag in ('clipitem', 'generatoritem')]
                        for ci in original_items:
                            track.remove(ci)

                        has_normal_clips = any(item.find('file') is not None for item in original_items)

                        for ci in original_items:
                            if has_normal_clips and ci.find('sequence') is not None:
                                continue
                            orig_ci_id = ci.get('id')
                            orig_pair_info = orig_audio_pair_map.get(orig_ci_id) if (not is_vid_sec and orig_ci_id) else None
                            is_orig_mono_clip = (not is_vid_sec) and _is_mono_clipitem(ci, unlinked_mono_pair_elems)

                            s_el  = ci.find('start')
                            e_el  = ci.find('end')
                            in_el = ci.find('in')
                            out_el = ci.find('out')

                            if s_el is None or e_el is None:
                                continue
                            try:
                                abs_s = int(s_el.text)
                                abs_e = int(e_el.text)
                            except (ValueError, TypeError):
                                continue

                            # Convert to 0-based
                            src_s = abs_s - xml_base_offset
                            src_e = abs_e - xml_base_offset
                            orig_dur = src_e - src_s

                            # Source in/out (media head offsets)
                            try:    src_in  = int(in_el.text)  if in_el  is not None and in_el.text  else 0
                            except (ValueError, AttributeError) as e:
                                log_error(f"apply_ops_cuts: failed to parse src_in '{in_el.text if in_el is not None else None}': {e}")
                                src_in  = 0
                            try:    src_out = int(out_el.text) if out_el is not None and out_el.text else src_in + orig_dur
                            except (ValueError, AttributeError) as e:
                                log_error(f"apply_ops_cuts: failed to parse src_out '{out_el.text if out_el is not None else None}': {e}")
                                src_out = src_in + orig_dur

                            # Find all op-overlaps for this clipitem
                            for i, op in enumerate(sorted_ops):
                                overlap_s = max(src_s, op['s'])
                                overlap_e = min(src_e, op['e'])
                                if overlap_e <= overlap_s:
                                    continue

                                clip_offset = overlap_s - src_s
                                seg_dur     = overlap_e - overlap_s

                                new_dest_rel = dest_offsets[i] + (overlap_s - op['s'])
                                new_dest_s = new_dest_rel + xml_base_offset
                                new_dest_e = new_dest_s + seg_dur
                                new_src_in  = src_in  + clip_offset
                                new_src_out = new_src_in + seg_dur

                                new_ci = copy.deepcopy(ci)
                                ci_id_counter[0] += 1
                                track_ci_counter += 1
                                new_ci_id = f"bw-ci-{ci_id_counter[0]}"
                                new_ci.set('id', new_ci_id)

                                # Remove stale links referencing original uncut IDs
                                for l in list(new_ci.findall('link')):
                                    new_ci.remove(l)

                                orig_ci_dur = ci.findtext('duration')
                                def _set(el_name, val):
                                    el = new_ci.find(el_name)
                                    if el is None:
                                        el = ET.SubElement(new_ci, el_name)
                                    el.text = str(val)

                                _set('start',    new_dest_s)
                                _set('end',      new_dest_e)
                                if orig_ci_dur:
                                    _set('duration', orig_ci_dur)
                                else:
                                    _set('duration', seg_dur)
                                _set('in',       new_src_in)
                                _set('out',      new_src_out)

                                fid = None
                                file_el = new_ci.find('file')
                                if file_el is not None:
                                    fid = file_el.get('id')
                                    reg = file_registry.get(fid)
                                    if reg and reg['has_valid_file']:
                                        # REAL PHYSICAL MEDIA FILE on disk:
                                        # FCP7 XML spec requires master definition on FIRST occurrence,
                                        # and shallow reference <file id="..." /> on all subsequent occurrences.
                                        new_ci.tag = 'clipitem'
                                        file_idx = list(new_ci).index(file_el)
                                        new_ci.remove(file_el)
                                        if fid not in emitted_fids:
                                            emitted_fids.add(fid)
                                            new_ci.insert(file_idx, copy.deepcopy(reg['elem']))
                                        else:
                                            shallow_el = ET.Element('file', {'id': fid})
                                            new_ci.insert(file_idx, shallow_el)
                                        # INVARIANT (DaVinci Resolve FCP7 XML Stereo vs Mono Preservation):
                                        # Resolve exports a 2.0 Stereo clip on a 2.0 track with
                                        # <sourcetrack><trackindex>1</trackindex></sourcetrack>; on re-import that
                                        # forces 1.0 Left-only Mono. However, 1-channel Mono clips on a 2.0 track
                                        # (e.g. trackindex>=2, '-L'/'-R' split clips, or unlinked A1/A2 mono pairs)
                                        # MUST keep their <sourcetrack> so they stay 1ch Mono!
                                        if not is_vid_sec and id(track) in single_track_multich_tracks:
                                            f_ch = int(reg.get('audio_channels', 0) or 0)
                                            if f_ch != 1 and not is_orig_mono_clip:
                                                for st in list(new_ci.findall('sourcetrack')):
                                                    new_ci.remove(st)
                                    else:
                                        # Non-physical file (compound clip, generator, title, solid, adjustment clip)
                                        new_ci.tag = 'generatoritem'
                                        new_ci.remove(file_el)
                                        for st in list(new_ci.findall('sourcetrack')):
                                            new_ci.remove(st)

                                track.append(new_ci)
                                color_schedule[new_dest_rel] = op_color_for_src(op['s'])

                                item_meta = {
                                    'elem': new_ci,
                                    'track_elem': track,
                                    'id': new_ci_id,
                                    'mediatype': 'video' if is_vid_sec else 'audio',
                                    'trackindex': track_idx,
                                    'clipindex': track_ci_counter,
                                    'file_id': fid,
                                    'groupindex': orig_pair_info[1] if orig_pair_info else None,
                                }
                                l_key = i if link_all_tracks else (i, fid if fid else f"nonfile_{new_ci_id}")
                                links_map[l_key].append(item_meta)
                                if orig_pair_info is not None:
                                    stereo_pair_links[(i, orig_pair_info[0])].append(item_meta)

            # ── 3.1. Track Packing (when preserve_track_order is False) ───────────
            # Run BEFORE rebuilding <link> tags so every <trackindex> reflects the final track layout.
            if not preserve_track_order:
                for section_tag in ('video', 'audio'):
                    for sec in root.iter(section_tag):
                        tracks = list(sec.findall('track'))
                        if audio_only_mode and section_tag == 'video':
                            for tr in tracks[1:]:
                                sec.remove(tr)
                            continue
                        # A track is non-empty if it contains ANY clipitem or generatoritem
                        non_empty = [tr for tr in tracks if any(ci.tag in ('clipitem', 'generatoritem') for ci in tr)]
                        if non_empty:
                            for tr in tracks:
                                if tr not in non_empty:
                                    sec.remove(tr)
                        elif len(tracks) > 1:
                            for tr in tracks[1:]:
                                sec.remove(tr)

            # Recompute authoritative 1-based trackindex for every surviving track
            final_track_index = {}
            for section_tag in ('video', 'audio'):
                for sec in root.iter(section_tag):
                    for idx_0, tr in enumerate(sec.findall('track')):
                        final_track_index[id(tr)] = idx_0 + 1

            # ── 3.2. Rebuild XML Links (ALWAYS preserve stereo pairs + optional A/V linking) ──
            # Collect final link targets per clipitem id to avoid duplicate <link> elements
            ci_link_targets = defaultdict(list)  # item_id -> list of (target_item, groupindex_or_None)
            ci_link_seen = defaultdict(set)      # item_id -> set of target_ids
            ci_by_id = {}

            # 1. Mandatory stereo / multi-channel audio pair links (with <groupindex>)
            for _sp_key, sp_items in stereo_pair_links.items():
                if len(sp_items) > 1:
                    for item in sp_items:
                        ci_by_id[item['id']] = item
                        for target in sp_items:
                            if target['id'] not in ci_link_seen[item['id']]:
                                ci_link_seen[item['id']].add(target['id'])
                                ci_link_targets[item['id']].append((target, target.get('groupindex') or "1"))

            # 2. Optional A/V or cross-track links
            if link_av_clips or link_all_tracks:
                for _group_key, items in links_map.items():
                    if len(items) > 1:
                        # When link_all_tracks is False, link_av_clips only links Video <-> Audio
                        # from the same file; never cross-link independent audio-only tracks!
                        if not link_all_tracks and not any(it['mediatype'] == 'video' for it in items):
                            continue
                        for item in items:
                            ci_by_id[item['id']] = item
                            for target in items:
                                if target['id'] not in ci_link_seen[item['id']]:
                                    ci_link_seen[item['id']].add(target['id'])
                                    gidx = target.get('groupindex') if target['mediatype'] == 'audio' else None
                                    ci_link_targets[item['id']].append((target, gidx))

            for item_id, targets in ci_link_targets.items():
                if len(targets) <= 1:
                    continue
                src_elem = ci_by_id[item_id]['elem']
                for target, gidx in targets:
                    t_idx = final_track_index.get(id(target['track_elem']), target['trackindex'])
                    link_el = ET.SubElement(src_elem, 'link')
                    ET.SubElement(link_el, 'linkclipref').text = target['id']
                    ET.SubElement(link_el, 'mediatype').text = target['mediatype']
                    ET.SubElement(link_el, 'trackindex').text = str(t_idx)
                    ET.SubElement(link_el, 'clipindex').text = str(target['clipindex'])
                    if gidx:
                        ET.SubElement(link_el, 'groupindex').text = str(gidx)

            # ── 4. Patch sequence <name>, <duration>, <in> and <out> ──────────────────────
            for seq in root.findall('.//sequence'):
                def _patch(tag, val):
                    el = seq.find(tag)
                    if el is None:
                        el = ET.SubElement(seq, tag)
                    el.text = str(val)
                if new_timeline_name:
                    _patch('name', new_timeline_name)
                _patch('duration', total_dest_frames)
                if xml_base_offset > 0:
                    _patch('in',  xml_base_offset)
                    _patch('out', xml_base_offset + total_dest_frames)
                else:
                    _patch('in',  -1)
                    _patch('out', -1)
                break

            # ── 5. Inject dummy video block for pure audio sequences only ────────────
            # Scope strictly to sequence/media so we never inject <video> into a .wav <file><media>.
            if audio_only_mode:
                for media_el in root.findall('.//sequence/media'):
                    if media_el.find('video') is None:
                        video_el = ET.Element('video')
                        format_el = ET.SubElement(video_el, 'format')
                        sc_el = ET.SubElement(format_el, 'samplecharacteristics')
                        ET.SubElement(sc_el, 'width').text = '1920'
                        ET.SubElement(sc_el, 'height').text = '1080'
                        media_el.insert(0, video_el)

            # ── 6. Write output XML ────────────────────────────────────────────────────────
            raw = ET.tostring(root, encoding='unicode', xml_declaration=False)
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                f.write(raw)

            log_info(f"apply_ops_cuts: wrote {output_path} "
                     f"(tl_start={tl_start_frame}, xml_base={xml_base_offset}, total_dest={total_dest_frames}f, "
                     f"color_entries={len(color_schedule)})")
            return True, color_schedule

        except Exception as e:
            import traceback
            log_error(f"apply_ops_cuts_to_timeline_xml error: {e}\n{traceback.format_exc()}")
            return False, {}


    def import_xml_as_timeline(self, xml_path, source_tl_name, audio_only_mode: bool = False, *args, **kwargs):
        """
        Imports a filtered FCP7 XML into Resolve as a new named timeline.
        """
        base_name, xml_idx = self.get_next_xml_index(source_tl_name)
        xml_tl_name = f"{base_name} BadWords Filtered {xml_idx}"

        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("ImportTimelineXml", {
                    "xml_path": xml_path,
                    "timeline_name": xml_tl_name
                }, timeout_secs=30.0)
                if res and res.get("ok"):
                    return res.get("timeline_name") or xml_tl_name
            except Exception as e:
                log_error(f"import_xml_as_timeline (bridge) error: {e}")
            return None

        try:
            if not self.media_pool:
                log_error("import_xml_as_timeline: media_pool not available.")
                return None

            base_name, xml_idx = self.get_next_xml_index(source_tl_name)
            xml_tl_name = f"{base_name} BadWords Filtered {xml_idx}"

            # Source clips are already in the user's media pool (they came from
            # the original timeline). We do NOT change the current folder — clips
            # that Resolve touches will stay in their original location.
            import_options = {
                "timelineName":      xml_tl_name,
                "importSourceClips": True,
            }
            log_info(f"import_xml_as_timeline: importing as '{xml_tl_name}' from '{xml_path}'")
            new_tl = self.media_pool.ImportTimelineFromFile(xml_path, import_options)

            if not new_tl:
                log_error(f"import_xml_as_timeline: ImportTimelineFromFile returned None for '{xml_path}'.")
                log_error("  Possible causes: XML malformed, media paths wrong, or Resolve API version mismatch.")
                return None

            name = new_tl.GetName()
            log_info(f"import_xml_as_timeline: Imported timeline '{name}' successfully.")

            # Diagnostic
            try:
                a_cnt = new_tl.GetTrackCount("audio")
                v_cnt = new_tl.GetTrackCount("video")
                log_info(f"import_xml_as_timeline: result has {v_cnt} video track(s), {a_cnt} audio track(s).")
            except Exception:
                pass

            # NOTE: Filtered timeline intentionally left in its landing folder.
            # No Resources bin is created — source clips stay where they are.

            return name

        except Exception as e:
            log_error(f"import_xml_as_timeline error: {e}")
            return None

    def get_optimal_source_item(self, original_timeline_name):
        """
        AUTO-SOURCING LOGIC:
        Condition A: Exactly 1 uncut clip on the timeline -> returns the MediaPoolItem of that clip.
        Condition B: Timeline is cut or multi-clip -> returns the entire Timeline from Media Pool as a clip.
        """
        if not self.project or not self.media_pool: 
            return None, None

        # 1. Find the timeline object to count its contents
        target_tl = None
        count = self.project.GetTimelineCount()
        for i in range(1, count + 1):
            tl = self.project.GetTimelineByIndex(i)
            if tl.GetName() == original_timeline_name:
                target_tl = tl
                break
                
        if not target_tl:
            log_error(f"Could not find timeline '{original_timeline_name}'.")
            return None, None

        # 2. Count clips on all tracks
        total_v_items = 0
        v_track_count = target_tl.GetTrackCount("video")
        v_clips_all = []
        for i in range(1, v_track_count + 1):
            items = target_tl.GetItemListInTrack("video", i)
            if items: 
                total_v_items += len(items)
                v_clips_all.extend(items)

        total_a_items = 0
        a_track_count = target_tl.GetTrackCount("audio")
        a_clips_all = []
        for i in range(1, a_track_count + 1):
            items = target_tl.GetItemListInTrack("audio", i)
            if items: 
                total_a_items += len(items)
                a_clips_all.extend(items)

        # 3. Logika A/B
        is_single_uncut = False
        source_media_item = None
        context_type = 'video'

        if total_v_items == 1 and total_a_items <= 1:
            v_pool_item = v_clips_all[0].GetMediaPoolItem()
            # Adjustment clips, generators, etc. have no MediaPoolItem → fall to Condition B.
            if v_pool_item is None:
                log_info("Auto-Sourcing: V1 clip has no MediaPoolItem (adjustment/generator). "
                         "Falling to Condition B.")
            elif total_a_items == 1:
                a_pool_item = a_clips_all[0].GetMediaPoolItem()
                if a_pool_item is None:
                    log_info("Auto-Sourcing: A1 clip has no MediaPoolItem. Falling to Condition B.")
                else:
                    v_path = v_pool_item.GetClipProperty("File Path")
                    a_path = a_pool_item.GetClipProperty("File Path")

                    # Critical condition: Ensure video and audio originate from the same physical file
                    # Guards against errors when the user manually replaced the audio track
                    if v_path and a_path and v_path == a_path:
                        source_media_item = v_pool_item
                        is_single_uncut = True
                        context_type = 'video'
            else:
                source_media_item = v_pool_item
                is_single_uncut = True
                context_type = 'video'

        elif total_v_items == 0 and total_a_items == 1:
            source_media_item = a_clips_all[0].GetMediaPoolItem()
            is_single_uncut = True
            context_type = 'audio'


        # RETURN RESULT BASED ON CONDITIONS
        if is_single_uncut and source_media_item:
            log_info("Auto-Sourcing: Condition A (Single clip). Using base file.")
            return source_media_item, context_type

        # CONDITION B (Entire Timeline as a clip)
        log_info("Auto-Sourcing: Condition B (Complex assembly). Using timeline from Media Pool.")
        root_folder = self.media_pool.GetRootFolder()
        timeline_media_item = self.find_timeline_item_recursive(root_folder, original_timeline_name)
        
        context_type = 'audio' if total_v_items == 0 else 'video'
        
        return timeline_media_item, context_type

    # ==========================================
    # XML ASSEMBLY PIPELINE (PRIMARY PATH)
    # ==========================================

    def _path_to_fileurl(self, path):
        """
        Converts a filesystem path to a valid file:// URL for FCP7 XML.
        Handles Windows drive letters and Linux/macOS absolute paths.
        Spaces and special chars are percent-encoded (RFC 3986).
        """
        import urllib.parse
        # Normalise separators
        path = path.replace('\\', '/')
        # Windows: "C:/..." → "/C:/..."
        if len(path) >= 2 and path[1] == ':':
            path = '/' + path
        # Quote everything except safe URL characters (slashes, colon for drive)
        encoded = urllib.parse.quote(path, safe='/:@')
        return 'file://' + encoded

    def _get_fps_params(self, fps):
        """
        Returns (timebase_int, is_ntsc) for FCP7 XML <rate> elements.

        FCP7 XML encodes FPS as an integer <timebase> + boolean <ntsc>.
        NTSC fractional rates (23.976, 29.97, 59.94 etc.) must set ntsc=TRUE
        so Resolve reconstructs the exact rational rate (e.g. 24000/1001).

        24fps, 30fps, 48fps, 60fps are CLEAN integer rates — ntsc=FALSE.
        """
        # NTSC rates: map the rounded integer (as Resolve reports it) to the
        # exact fractional value. ONLY the fractional variants are NTSC.
        # 24/30/48/60 are clean rates and must NOT appear in this map.
        NTSC_MAP = {
            23: 23.976,   # 23.976 rounds to 23 in some APIs, or to 24
            29: 29.97,    # 29.97 rounds to 30
            47: 47.952,   # 47.952 rounds to 48
            59: 59.94,    # 59.94 rounds to 60
        }
        rounded = int(round(fps))
        # Primary detection: if actual fps differs from its nearest integer by >0.01
        # it is definitively a fractional (NTSC) rate.
        if abs(fps - rounded) > 0.01:
            return rounded, True
        # Secondary: catch values like 23.976 or 29.97 that some Resolve versions
        # report with higher floating-point precision.
        for tb, ntsc_rate in NTSC_MAP.items():
            if abs(fps - ntsc_rate) < 0.02:
                return tb, True
        # Clean integer rate (24, 30, 48, 60, etc.)
        return rounded, False

    def _build_source_clip_map(self, timeline, track_type, track_idx, tl_start_frame=0):
        """
        Returns an ordered list of clip dicts for one track on the given timeline.
        Each dict:
          abs_start  – raw frame from item.GetStart() (may be timecode-absolute or 0-based)
          abs_end    – abs_start + duration
          rel_start  – 0-based position from TL start  = abs_start - tl_start_frame
          rel_end    – rel_start + duration
          src_in     – source media in-point (frames from media file beginning)
          src_out    – source media out-point (exclusive)
          file_path  – absolute filesystem path to the media file
        Clips are sorted by rel_start ascending.
        Using rel_start/rel_end in op_to_clipitems guarantees correct mapping
        regardless of whether GetStart() uses timecode-absolute or 0-based space.
        """
        clips = []
        try:
            items = timeline.GetItemListInTrack(track_type, track_idx)
            if not items:
                return clips
            for item in items:
                try:
                    pool_item = item.GetMediaPoolItem()
                    if not pool_item:
                        continue
                    fp          = pool_item.GetClipProperty("File Path") or ""
                    abs_start   = int(item.GetStart())
                    duration    = int(item.GetDuration())
                    src_in      = int(item.GetLeftOffset())  # frames from media head to in-point
                    rel_start   = abs_start - tl_start_frame
                    # CRITICAL: total source file duration prevents Freeze Time in FCP7 XML.
                    # When src_in > 0 and <file><duration> < src_out, Resolve freezes the clip.
                    try:
                        total_frames = int(pool_item.GetClipProperty("Frames") or 0)
                    except Exception:
                        total_frames = 0
                    if total_frames <= 0:
                        # Fallback: at minimum must be >= src_in + duration
                        total_frames = src_in + duration
                    clips.append({
                        "abs_start":    abs_start,
                        "abs_end":      abs_start + duration,
                        "rel_start":    rel_start,              # KEY: 0-based from TL start
                        "rel_end":      rel_start + duration,   # KEY: 0-based from TL start
                        "src_in":       src_in,
                        "src_out":      src_in + duration,
                        "file_path":    fp,
                        "total_frames": total_frames,           # KEY: full source file length
                    })
                except Exception as ci_err:
                    log_error(f"_build_source_clip_map: skipping clip: {ci_err}")
            clips.sort(key=lambda c: c["rel_start"])
        except Exception as e:
            log_error(f"_build_source_clip_map({track_type}, {track_idx}): {e}")
        return clips

    def build_edit_xml_from_ops(self, ops, source_tl_name, new_tl_name,
                                 track_indices, audio_only_mode, output_path,
                                 preserve_track_order=False):
        """
        Constructs a complete FCP7 XML file ready to be imported as a new
        DaVinci Resolve timeline.

        Returns: (success: bool, color_schedule: dict)
          color_schedule maps dest_start_frame → color_string (or None for normal clips).
          This schedule covers EVERY clipitem (including multi-clip-source splits),
          enabling reapply_clip_colors() to verify/correct colors with 100% coverage.
        """
        import xml.etree.ElementTree as ET

        # Resolve clip colors — same map used in XML and in API verification pass
        COLOR_MAP = {
            "bad":          "Violet",
            "repeat":       "Navy",
            "typo":         "Olive",
            "inaudible":    "Chocolate",
            "silence_mark": "Tan",
        }

        try:
            # ── 1. Find source timeline ───────────────────────────────────────
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl.GetName() == source_tl_name:
                    target_tl = tl
                    break
            if not target_tl:
                log_error(f"build_edit_xml_from_ops: timeline '{source_tl_name}' not found.")
                return False, {}

            # ── 2. FPS & rate params ──────────────────────────────────────────
            try:
                raw_fps = float(target_tl.GetSetting("timelineFrameRate"))
            except Exception:
                raw_fps = self.fps or 24.0
            timebase, is_ntsc = self._get_fps_params(raw_fps)
            ntsc_str = "TRUE" if is_ntsc else "FALSE"
            log_info(f"build_edit_xml_from_ops: fps={raw_fps} → timebase={timebase}, ntsc={ntsc_str}")

            tl_start_frame = int(target_tl.GetStartFrame())

            # ── 3. Determine which audio tracks to include ────────────────────
            a_track_count = target_tl.GetTrackCount("audio")
            v_track_count = target_tl.GetTrackCount("video")

            if track_indices:
                audio_tracks_src = sorted(set(i for i in track_indices
                                              if 1 <= i <= a_track_count))
            else:
                audio_tracks_src = list(range(1, a_track_count + 1))

            # Build clip maps — pass tl_start_frame so clips store rel_start/rel_end
            # Video: always ALL video tracks (user decision)
            video_clip_maps = {}
            if not audio_only_mode:
                for vi in range(1, v_track_count + 1):
                    clips = self._build_source_clip_map(target_tl, "video", vi, tl_start_frame)
                    if clips:
                        video_clip_maps[vi] = clips

            # Audio: only selected tracks
            audio_clip_maps = {}
            for ai in audio_tracks_src:
                clips = self._build_source_clip_map(target_tl, "audio", ai, tl_start_frame)
                if clips:
                    audio_clip_maps[ai] = clips

            log_info(f"build_edit_xml_from_ops: {len(video_clip_maps)} video track(s), "
                     f"{len(audio_clip_maps)} audio track(s), tl_start={tl_start_frame}")

            # ── 4. Filter ops ─────────────────────────────────────────────────
            # IMPORTANT: `ops` (clean_ops from engine) is ALREADY filtered by
            # calculate_timeline_structure() which respects do_auto_del, do_silence_cut etc.
            # The ONLY thing we skip here is 'silence_cut' — a cut-point marker with
            # zero payload that AppendToTimeline also never placed on the timeline.
            # We do NOT touch 'bad' here — if auto_del was ON, they’re already gone.
            # If auto_del was OFF, red clips MUST appear in the output (Violet color).
            kept_ops = [op for op in ops
                        if op["type"] != "silence_cut" and (op["e"] - op["s"]) >= 2]

            if not kept_ops:
                log_error("build_edit_xml_from_ops: no ops to assemble after filtering.")
                return False, {}


            # ── 5. Helper: map one op range onto source clips ─────────────────
            def op_to_clipitems(op, clip_map):
                """
                Maps one op (in 0-based frames, same space as ops list) onto the
                source clips using their rel_start/rel_end fields (also 0-based).
                Returns a list of segment dicts for clips that overlap the op.
                Correctly handles multi-clip source timelines with any number of
                sequential or non-sequential clips.
                """
                result = []
                for clip in clip_map:
                    # All in 0-based space — no tl_start_frame addition needed
                    overlap_start = max(op["s"], clip["rel_start"])
                    overlap_end   = min(op["e"], clip["rel_end"])
                    if overlap_end <= overlap_start:
                        continue
                    offset  = overlap_start - clip["rel_start"]
                    src_in  = clip["src_in"] + offset
                    dur     = overlap_end - overlap_start
                    src_out = src_in + dur
                    # op_offset: how many frames into the op this segment starts.
                    # CRITICAL for correct dest_pos placement when a clip boundary
                    # falls inside an op (prevents marker / timeline desync).
                    op_offset = overlap_start - op["s"]
                    result.append({
                        "src_in":    src_in,
                        "src_out":   src_out,
                        "duration":  dur,
                        "file_path": clip["file_path"],
                        "op_offset": op_offset,
                    })
                return result

            # ── 6. Build XML tree ─────────────────────────────────────────────
            # Collect unique file paths for the <file> registry
            file_registry = {}  # path → xml id string
            file_id_counter = [0]

            def get_file_id(path):
                if path not in file_registry:
                    file_id_counter[0] += 1
                    file_registry[path] = f"file-{file_id_counter[0]}"
                return file_registry[path]

            # Build file_total_frames map: path → max known total frames
            # Used in <file> elements to prevent Freeze Time when src_in > 0
            file_total_frames = {}
            for cm_dict in list(video_clip_maps.values()) + list(audio_clip_maps.values()):
                for clip in cm_dict:
                    fp = clip["file_path"]
                    tf = clip.get("total_frames", 0)
                    if tf > file_total_frames.get(fp, 0):
                        file_total_frames[fp] = tf

            # color_schedule: dest_start_frame → color_string|None
            # Every clipitem (including multi-clip splits) gets an entry.
            # This is the source of truth for reapply_clip_colors().
            color_schedule = {}

            # Pre-walk all ops to register files in order
            for op in kept_ops:
                for vm in video_clip_maps.values():
                    for seg in op_to_clipitems(op, vm):
                        get_file_id(seg["file_path"])
                for am in audio_clip_maps.values():
                    for seg in op_to_clipitems(op, am):
                        get_file_id(seg["file_path"])

            def make_rate_elem(parent, ntsc=ntsc_str, tb=timebase):
                r = ET.SubElement(parent, "rate")
                ET.SubElement(r, "timebase").text = str(tb)
                ET.SubElement(r, "ntsc").text = ntsc
                return r

            # Audio-only file extensions — used to emit correct <mediatype> in <file>
            _AUDIO_EXTS = {
                ".wav", ".mp3", ".aac", ".aiff", ".aif", ".flac",
                ".m4a", ".ogg", ".opus", ".w64", ".caf",
            }

            def make_file_elem(parent, path, emit_full):
                """
                Emits <file id="file-N"> with full content (first time),
                or a self-closing reference <file id="file-N"/> (subsequent).
                Includes <duration> = total source frames to prevent Freeze Time
                when src_in > 0 (trimmed clips).

                CRITICAL: <mediatype> MUST be emitted for audio-only source files
                (e.g. .wav).  Without it, Resolve cannot determine the stream type
                and marks every clip on the imported timeline as "media offline"
                (red error).  For mixed-media files (video+audio) the element is
                omitted — Resolve defaults to "video" which is correct.
                """
                fid = get_file_id(path)
                file_el = ET.SubElement(parent, "file", id=fid)
                if emit_full:
                    ET.SubElement(file_el, "name").text = path.split("/")[-1].split("\\")[-1]
                    ET.SubElement(file_el, "pathurl").text = self._path_to_fileurl(path)
                    make_rate_elem(file_el)
                    # Full source file duration — MUST be >= max(src_out) for all clips
                    # using this file, otherwise Resolve shows Freeze Time.
                    tf = file_total_frames.get(path, 0)
                    if tf > 0:
                        ET.SubElement(file_el, "duration").text = str(tf)
                    # Emit <mediatype> only for audio-only source files.
                    # Resolve requires this to correctly link .wav/.mp3/etc. clips.
                    # For video files (even those with embedded audio) the element
                    # must be absent — Resolve then defaults to "video" correctly.
                    ext = os.path.splitext(path)[1].lower()
                    if ext in _AUDIO_EXTS:
                        ET.SubElement(file_el, "mediatype").text = "audio"
                        log_info(f"make_file_elem: audio-only source detected ({ext}), "
                                 f"emitting <mediatype>audio</mediatype> for '{path.split('/')[-1]}'")
                # else: empty element = reference only

            def make_clipitem(parent, ci_id, dest_start, dest_end,
                              src_in, src_out, duration, file_path,
                              color=None, sourcetrack_type=None, sourcetrack_idx=None):
                ci = ET.SubElement(parent, "clipitem", id=ci_id)
                ET.SubElement(ci, "name").text = file_path.split("/")[-1].split("\\")[-1]
                ET.SubElement(ci, "duration").text = str(duration)
                make_rate_elem(ci)
                ET.SubElement(ci, "start").text   = str(dest_start)
                ET.SubElement(ci, "end").text     = str(dest_end)
                ET.SubElement(ci, "in").text      = str(src_in)
                ET.SubElement(ci, "out").text     = str(src_out)
                # First emission of a file path includes full definition; subsequent refs only
                first_emit = file_path not in getattr(make_clipitem, "_emitted_files", set())
                if not hasattr(make_clipitem, "_emitted_files"):
                    make_clipitem._emitted_files = set()
                make_file_elem(ci, file_path, emit_full=first_emit)
                make_clipitem._emitted_files.add(file_path)
                # PRIMARY color embed — Resolve honours <logginginfo><clipcolor> on import
                # reapply_clip_colors() will verify and correct these after import
                if color:
                    li = ET.SubElement(ci, "logginginfo")
                    ET.SubElement(li, "clipcolor").text = color
                # Audio sourcetrack sub-element (emit for ALL audio streams, including audio-only .wav,
                # so multi-channel tracks bind Ch 1 & Ch 2 properly instead of defaulting to Ch 1 only)
                if sourcetrack_type:
                    st = ET.SubElement(ci, "sourcetrack")
                    ET.SubElement(st, "mediatype").text = sourcetrack_type
                    if sourcetrack_idx is not None:
                        ET.SubElement(st, "trackindex").text = str(sourcetrack_idx)
                # Record in color_schedule for reapply verification
                color_schedule[dest_start] = color
                return ci

            # Reset statics
            if hasattr(make_clipitem, "_emitted_files"):
                del make_clipitem._emitted_files

            # Root
            xmeml = ET.Element("xmeml", version="5")
            seq   = ET.SubElement(xmeml, "sequence", id="sequence-1")
            ET.SubElement(seq, "name").text = new_tl_name

            # Calculate total destination frames
            total_dest_frames = sum(op["e"] - op["s"] for op in kept_ops)
            ET.SubElement(seq, "duration").text = str(total_dest_frames)
            make_rate_elem(seq)

            media = ET.SubElement(seq, "media")

            # ── VIDEO section ─────────────────────────────────────────
            video_el = ET.SubElement(media, "video")

            # Format
            fmt = ET.SubElement(video_el, "format")
            sc  = ET.SubElement(fmt, "samplecharacteristics")
            try:
                w = int(target_tl.GetSetting("timelineResolutionWidth")  or 1920)
                h = int(target_tl.GetSetting("timelineResolutionHeight") or 1080)
            except Exception:
                w, h = 1920, 1080
            ET.SubElement(sc, "width").text  = str(w)
            ET.SubElement(sc, "height").text = str(h)
            make_rate_elem(sc)

            if not audio_only_mode and video_clip_maps:
                ci_counter = [0]
                for vi_src, vclips in sorted(video_clip_maps.items()):
                    v_track_el = ET.SubElement(video_el, "track")
                    dest_pos = 0
                    for op in kept_ops:
                        op_dur = op["e"] - op["s"]
                        color  = COLOR_MAP.get(op["type"])
                        if not color and str(op["type"]).startswith("custom_"):
                            color = op["type"].split("_")[1]
                        segs = op_to_clipitems(op, vclips)
                        for seg in segs:
                            # dest_start accounts for where in the op this segment begins
                            # (op_offset > 0 when a clip boundary falls inside the op)
                            ci_dest_start = dest_pos + seg["op_offset"]
                            ci_counter[0] += 1
                            make_clipitem(
                                v_track_el,
                                ci_id      = f"clipitem-v{vi_src}-{ci_counter[0]}",
                                dest_start = ci_dest_start,
                                dest_end   = ci_dest_start + seg["duration"],
                                src_in     = seg["src_in"],
                                src_out    = seg["src_out"],
                                duration   = seg["duration"],
                                file_path  = seg["file_path"],
                                color      = color,
                            )
                        # ALWAYS advance by full op duration — keeps all tracks in sync
                        dest_pos += op_dur
            else:
                # Empty video track placeholder (required by FCP7 XML schema)
                ET.SubElement(video_el, "track")

            # ── AUDIO section ─────────────────────────────────────────
            audio_el = ET.SubElement(media, "audio")

            if audio_clip_maps:
                ci_counter_a = [0]
                sorted_src_tracks = sorted(audio_clip_maps.keys())

                if preserve_track_order:
                    # Emit one <track> per position from 1 to max selected source track.
                    # Non-selected positions get an empty <track> element (gap placeholder).
                    # sourcetrack_idx uses out_idx (sequential channel of source file),
                    # NOT ai_src — because trackindex refers to the source FILE's audio
                    # channel, not the source timeline track number.
                    max_src_track  = sorted_src_tracks[-1]
                    track_positions = range(1, max_src_track + 1)
                else:
                    # Pack tracks sequentially: A1→1, A4→2, etc.
                    track_positions = range(1, len(sorted_src_tracks) + 1)

                for track_pos in track_positions:
                    a_track_el = ET.SubElement(audio_el, "track")

                    if preserve_track_order:
                        ai_src = track_pos
                    else:
                        ai_src = sorted_src_tracks[track_pos - 1]

                    if ai_src not in audio_clip_maps:
                        # Gap placeholder — empty track, no clipitems
                        continue

                    aclips  = audio_clip_maps[ai_src]
                    # out_idx = sequential rank among selected tracks (1-based).
                    # This is the SOURCE FILE's channel index — NOT the TL track number.
                    out_idx = sorted_src_tracks.index(ai_src) + 1

                    dest_pos = 0
                    for op in kept_ops:
                        op_dur = op["e"] - op["s"]
                        color  = COLOR_MAP.get(op["type"])
                        if not color and str(op["type"]).startswith("custom_"):
                            color = op["type"].split("_")[1]
                        segs = op_to_clipitems(op, aclips)
                        for seg in segs:
                            ci_dest_start = dest_pos + seg["op_offset"]
                            ci_counter_a[0] += 1
                            make_clipitem(
                                a_track_el,
                                ci_id            = f"clipitem-a{ai_src}-{ci_counter_a[0]}",
                                dest_start       = ci_dest_start,
                                dest_end         = ci_dest_start + seg["duration"],
                                src_in           = seg["src_in"],
                                src_out          = seg["src_out"],
                                duration         = seg["duration"],
                                file_path        = seg["file_path"],
                                color            = color,
                                sourcetrack_type = "audio",
                                sourcetrack_idx  = out_idx,
                            )
                        # ALWAYS advance by full op duration — keeps all tracks in sync
                        dest_pos += op_dur
            else:
                ET.SubElement(audio_el, "track")

            # ── 7. Write XML with proper declaration ──────────────────
            tree = ET.ElementTree(xmeml)
            raw_bytes = ET.tostring(xmeml, encoding="unicode", xml_declaration=False)
            with open(output_path, "w", encoding="utf-8") as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                f.write(raw_bytes)

            log_info(f"build_edit_xml_from_ops: wrote {output_path} "
                     f"({len(kept_ops)} ops, {total_dest_frames} frames, "
                     f"{len(color_schedule)} colored clipitems)")
            return True, color_schedule

        except Exception as e:
            import traceback
            log_error(f"build_edit_xml_from_ops error: {e}\n{traceback.format_exc()}")
            return False, {}

    def reapply_clip_colors(self, tl_name, color_schedule):
        """
        POST-IMPORT COLOR VERIFICATION & CORRECTION.
        Works across both Direct API and BadWords Bridge.
        """
        if not color_schedule:
            log_info("reapply_clip_colors: empty schedule, skipping.")
            return

        # Normalize schedule colors to Title Case
        norm_schedule = {}
        for k, v in color_schedule.items():
            if v:
                norm_schedule[int(k)] = str(v).capitalize()
            else:
                norm_schedule[int(k)] = None

        colored_entries = {k: v for k, v in norm_schedule.items() if v}
        if not colored_entries:
            log_info("reapply_clip_colors: no colored clips in schedule, skipping.")
            return

        if self.backend == 'bridge':
            try:
                sched_list = []
                for k, v in colored_entries.items():
                    sched_list.append({"start_frame": k, "color": v})

                res = self.bridge_client.call("ReapplyClipColors", {
                    "timeline_name": tl_name,
                    "color_schedule": sched_list
                }, timeout_secs=30.0)
                applied = res.get("applied", 0) if res else 0
                log_info(f"reapply_clip_colors (bridge): '{tl_name}' — applied {applied} clip color(s).")
                return bool(res and res.get("ok"))
            except Exception as e:
                log_error(f"reapply_clip_colors (bridge) error: {e}")
                return False

        try:
            target_tl = None
            count = self.project.GetTimelineCount()
            for i in range(1, count + 1):
                tl = self.project.GetTimelineByIndex(i)
                if tl and tl.GetName() == tl_name:
                    target_tl = tl
                    break
            if not target_tl:
                log_error(f"reapply_clip_colors: timeline '{tl_name}' not found.")
                return

            # CRITICAL: Activate timeline so Resolve permits modifying clip properties!
            try:
                self.project.SetCurrentTimeline(target_tl)
            except Exception as e:
                log_error(f"reapply_clip_colors: SetCurrentTimeline failed: {e}")

            tl_start = int(target_tl.GetStartFrame() or 0)

            # Find earliest clip start across tracks to handle timecode offsets
            min_clip_start = None
            for track_type in ("video", "audio"):
                tc = target_tl.GetTrackCount(track_type) or 0
                for ti in range(1, tc + 1):
                    for it in (target_tl.GetItemListInTrack(track_type, ti) or []):
                        if it:
                            try:
                                s = int(it.GetStart())
                                if min_clip_start is None or s < min_clip_start:
                                    min_clip_start = s
                            except Exception:
                                pass

            candidate_offsets = [tl_start]
            if min_clip_start is not None and min_clip_start not in candidate_offsets:
                candidate_offsets.append(min_clip_start)
            if 0 not in candidate_offsets:
                candidate_offsets.append(0)

            def sched_color(item_start):
                """Returns expected color for a clip at item_start with +/-2 frames tolerance."""
                for off in candidate_offsets:
                    rel = item_start - off
                    for delta in (0, -1, 1, -2, 2):
                        test_key = rel + delta
                        if test_key in norm_schedule:
                            return norm_schedule[test_key]
                return False  # not found

            corrected = 0
            ok_count  = 0
            missed    = 0

            def verify_track(track_type, track_count):
                nonlocal corrected, ok_count, missed
                for ti in range(1, track_count + 1):
                    try:
                        items = target_tl.GetItemListInTrack(track_type, ti) or []
                        for item in items:
                            if not item:
                                continue
                            item_start = int(item.GetStart())
                            expected_color = sched_color(item_start)
                            if expected_color is False or not expected_color:
                                if expected_color is False:
                                    missed += 1
                                else:
                                    ok_count += 1
                                continue

                            try:
                                actual_color = item.GetClipColor() or ""
                            except Exception:
                                actual_color = ""
                            if actual_color.lower() == expected_color.lower():
                                ok_count += 1
                            else:
                                item.SetClipColor(expected_color)
                                corrected += 1
                    except Exception as te:
                        log_error(f"reapply_clip_colors verify {track_type}{ti}: {te}")

            v_count = target_tl.GetTrackCount("video")
            a_count = target_tl.GetTrackCount("audio")
            verify_track("video", v_count)
            verify_track("audio", a_count)

            log_info(f"reapply_clip_colors: '{tl_name}' — "
                     f"{ok_count} ok from XML, {corrected} corrected via API"
                     + (f", {missed} unmatched (normal)" if missed else "."))

        except Exception as e:
            log_error(f"reapply_clip_colors error: {e}")

    # ==========================================
    # LEGACY FALLBACK: APPEND TO TIMELINE
    # !! ABSOLUTE LAST RESORT — used only when XML import fails !!
    # Do NOT call this directly; engine.py calls it only as an emergency fallback.
    # ==========================================

    def generate_timeline_from_ops(self, ops, source_item, new_tl_name, audio_only_mode=False, progress_callback=None):
        if not self.media_pool or not ops: return False
        
        COLOR_MAP = {
            "bad": "Violet", "repeat": "Navy", "typo": "Olive",
            "inaudible": "Chocolate", "silence_mark": "Tan",
            "silence_cut": None, "normal": None 
        }
        
        # [CRITICAL OPTIMIZATION] Lock UI rendering by switching to the Media page
        if self.resolve:
            self.resolve.OpenPage("media")
            
        try:
            log_info(f"Creating timeline: {new_tl_name} (AudioOnly: {audio_only_mode})")

            # Place new timeline directly in BadWords/ root bin (no Edits subfolder).
            bw_bin = self.get_badwords_root_bin()
            if bw_bin:
                self.media_pool.SetCurrentFolder(bw_bin)

            new_tl = self.media_pool.CreateEmptyTimeline(new_tl_name)
            if not new_tl:
                log_error("Failed to create new timeline.")
                return False
            
            self.project.SetCurrentTimeline(new_tl)

            
            clip_infos = []
            valid_ops = []
            
            for op in ops:
                if op.get('type') == 'silence_cut': continue
                start_f = int(op['s'])
                end_f = int(op['e'])
                if (end_f - start_f) < 2: continue
                
                clip_infos.append({
                    "mediaPoolItem": source_item,
                    "startFrame": start_f,
                    # CRITICAL FIX: Resolve AppendToTimeline uses EXCLUSIVE endFrame
                    # (first frame NOT included in the clip, same as Python slices).
                    # Old code used end_f - 1 (inclusive), which lost 1 frame per clip.
                    # At 55 clips / 25fps that caused ~2.2 seconds of cumulative drift.
                    "endFrame": end_f,
                })
                valid_ops.append(op)

            if not clip_infos:
                log_info("No clips to append.")
                return True

            total_clips = len(clip_infos)
            chunk_size = 50 # Process 50 clips at a time
            
            log_info(f"Starting lazy assembly of {total_clips} clips in chunks of {chunk_size}...")
            
            for i in range(0, total_clips, chunk_size):
                chunk = clip_infos[i:i + chunk_size]
                self.media_pool.AppendToTimeline(chunk)
                
                if progress_callback:
                    current_count = min(i + chunk_size, total_clips)
                    progress_callback(current_count, total_clips)
                    
                # NOTE: time.sleep(0.05) is removed because the UI is frozen on the Media page.

            # Cleanup video if audio_only_mode
            if audio_only_mode:
                video_garbage = new_tl.GetItemListInTrack("video", 1) or []
                if video_garbage:
                    try: new_tl.DeleteClips(video_garbage, False)
                    except Exception as e: log_error(f"Failed to delete video garbage clips: {e}")

            # Apply Colors
            video_items = [] if audio_only_mode else (new_tl.GetItemListInTrack("video", 1) or [])
            audio_items = new_tl.GetItemListInTrack("audio", 1) or []
            
            if video_items:
                for i, item in enumerate(video_items):
                    if item and i < len(valid_ops):
                        op_type = str(valid_ops[i]['type'])
                        color = COLOR_MAP.get(op_type)
                        if not color and op_type.startswith("custom_"):
                            color = op_type.split("_")[1]
                        if color: item.SetClipColor(color)
            
            if len(audio_items) == len(valid_ops):
                 for i, item in enumerate(audio_items):
                    if item:
                        op_type = str(valid_ops[i]['type'])
                        color = COLOR_MAP.get(op_type)
                        if not color and op_type.startswith("custom_"):
                            color = op_type.split("_")[1]
                        if color: item.SetClipColor(color)
            else:
                current_rec_head = new_tl.GetStartFrame()
                ops_map = []
                for op in valid_ops:
                    dur = int(op['e']) - int(op['s'])
                    ops_map.append({'op': op, 'start': current_rec_head, 'dur': dur})
                    current_rec_head += dur
                
                for a_item in audio_items:
                    if not a_item: continue
                    a_start = a_item.GetStart()
                    match = next((m for m in ops_map if abs(m['start'] - a_start) <= 2), None)
                    if match:
                        op_type = str(match['op']['type'])
                        color = COLOR_MAP.get(op_type)
                        if not color and op_type.startswith("custom_"):
                            color = op_type.split("_")[1]
                        if color: a_item.SetClipColor(color)

            # Reset Playhead
            try:
                start_frame = new_tl.GetStartFrame()
                new_tl.SetCurrentTimecode(self._frames_to_tc(start_frame))
            except Exception as e:
                log_error(f"Failed to reset playhead: {e}")

            # >>> AGGRESSIVE SWIG/RPC MEMORY CLEANUP <<<
            # We must sever the Python references to Resolve's internal C++ objects.
            # If we don't, the RPC server gets bloated and freezes Resolve on subsequent runs.
            try:
                del video_items
                del audio_items
                del clip_infos
                del valid_ops
                # Delete ops_map if it exists in the local scope
                if 'ops_map' in locals():
                    del ops_map
                del new_tl
            except Exception:
                pass
                
            import gc
            gc.collect()
            # >>> END CLEANUP <<<

            return True

        except Exception as e:
            log_error(f"Generate Timeline Error: {e}")
            import traceback
            log_error(traceback.format_exc())
            return False
            
        finally:
            # ALWAYS return to the Edit page, even if the process failed
            if self.resolve:
                self.resolve.OpenPage("edit")
    def get_timeline_source_files(self, timeline_name, track_indices=None):
        """
        Returns a list of all unique file paths used by clips on the specified timeline (audio and video).
        Supports both direct Python API and Bridge IPC backend.
        """
        if self.backend == 'bridge':
            try:
                res = self.bridge_client.call("GetDirectAudioInfo", {
                    "timeline_name": timeline_name,
                    "track_indices": track_indices
                }, timeout_secs=10.0)
                if res and res.get("ok"):
                    clips = res.get("clips", [])
                    fps = [c.get("file_path") for c in clips if c.get("file_path")]
                    return list(dict.fromkeys(fps))
            except Exception as e:
                log_error(f"get_timeline_source_files (bridge) error: {e}")
            return []

        if not self.project: return []
        
        target_tl = self._resolve_target_timeline(timeline_name)
        if not target_tl: return []
        
        source_paths = set()
        
        # 1. Check audio tracks
        a_track_count = target_tl.GetTrackCount("audio") or 0
        check_tracks = track_indices if track_indices else list(range(1, a_track_count + 1))
        for ai in check_tracks:
            if not (1 <= ai <= a_track_count): continue
            items = target_tl.GetItemListInTrack("audio", ai)
            for item in (items or []):
                try:
                    pool_item = item.GetMediaPoolItem()
                    if pool_item:
                        fp = pool_item.GetClipProperty("File Path")
                        if fp:
                            source_paths.add(fp)
                except Exception:
                    pass

        # 2. Check video tracks for original video clips
        v_track_count = target_tl.GetTrackCount("video") or 0
        for vi in range(1, v_track_count + 1):
            items = target_tl.GetItemListInTrack("video", vi)
            for item in (items or []):
                try:
                    pool_item = item.GetMediaPoolItem()
                    if pool_item:
                        fp = pool_item.GetClipProperty("File Path")
                        if fp:
                            source_paths.add(fp)
                except Exception:
                    pass
                    
        return list(source_paths)
