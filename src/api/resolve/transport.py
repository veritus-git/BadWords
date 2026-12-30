#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: api/resolve/transport.py
ROLE: Resolve discovery, native/bridge connection management, edition detection, and async playhead queue mixin.
"""

import builtins
import os
import queue
import re
import sys
import threading

from . import _resolve_time_mod
from engine.frame_math import get_exact_fps

try:
    from osdoc import log_error, log_info, log_warn
except ImportError:
    def log_error(m): print(f"[ERR] {m}")
    def log_info(m): print(f"[INFO] {m}")
    def log_warn(m): print(f"[WARN] {m}")


class ResolveTransportMixin:
    """Connection lifecycle, edition detection, async jump queue, and bridge error reporting."""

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
        rh_mod = sys.modules.get("api.resolve_handler")
        rh_cls = getattr(rh_mod, "ResolveHandler", type(self)) if rh_mod is not None else type(self)
        if rh_cls._fusionscript_probe_result is not None:
            return rh_cls._fusionscript_probe_result
        try:
            py_exe = self._resolve_probe_python_exe()
            if not py_exe or not os.path.isfile(py_exe):
                log_warn("Isolated DaVinciResolveScript probe skipped: no Python executable found; skipping native fusionscript load.")
                rh_cls._fusionscript_probe_result = False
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
            rh_cls._fusionscript_probe_result = ok
            return ok
        except Exception as e:
            log_warn(f"Isolated DaVinciResolveScript probe error ({e}); skipping native fusionscript load.")
            rh_cls._fusionscript_probe_result = False
            return False

    def _load_resolve_script_module(self, silent: bool = False):
        """Dynamically imports DaVinciResolveScript using path from OSDoctor."""
        if hasattr(self, 'bmd') and self.bmd:
            return
        if hasattr(self, 'os_doc') and self.os_doc:
            info = self.os_doc.get_resolve_installation_info()
            env_api = os.environ.get("RESOLVE_SCRIPT_API", "")
            if not info.get("installed", False) and not (env_api and os.path.isdir(env_api)):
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

    def _clear_connection_state(self) -> None:
        """Reset cached native and bridge connection state when disconnected."""
        self.backend = None
        self.resolve = None
        self.project_manager = None
        self.project = None
        self.media_pool = None
        self.timeline = None
        self.bridge_project_name = ""
        self.bridge_timeline_name = ""
        self.bridge_product_name = ""
        self.bridge_version = ""
        self.bridge_start_frame = 0
        self.bridge_timelines = []
        self._cached_start_frame = None
        self._cached_start_frame_tl_id = None
        self._drt_probe_cached = None

    def _connect(self, silent: bool = False):
        """Establishes connection to the running Resolve instance."""
        try:
            # ══════════════════════════════════════════════════════════════════════
            # 1. NATIVE RESOLVE CONNECTION (PRIORITY 1: EMBEDDED / DIRECT SCRIPTING)
            # ══════════════════════════════════════════════════════════════════════
            # INVARIANT (Point 16): Always check cached/in-process embedded Resolve objects
            # (Step 1.1 & 1.2) BEFORE short-circuiting on get_resolve_installation_info()['installed'] == False
            # so non-standard Resolve paths still connect when launched from Workspace -> Scripts -> BadWords.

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

            # Standalone guard (after embedded Step 1.1 & 1.2): exit cleanly when Resolve is not installed,
            # unless RESOLVE_SCRIPT_API points to an existing directory or an active Bridge status exists
            # while Resolve is actually running.
            edition_info = self.get_resolve_edition_info() or {}
            installed_flag = bool(edition_info.get("installed", False))

            # Fast OS process guard before attempting either external native scripting or Bridge ping
            # (eliminates pointless 1.5-3.0s startup timeouts when DaVinci Resolve is not running).
            resolve_proc_running = True
            has_real_proc_check = (
                hasattr(self, 'os_doc')
                and self.os_doc
                and hasattr(self.os_doc, 'is_process_running')
            )
            if not self.resolve and has_real_proc_check:
                proc_res = self.os_doc.is_process_running(["Resolve", "resolve", "DaVinci Resolve", "fuscript"])
                resolve_proc_running = (proc_res is True)
                if hasattr(self.os_doc, 'cleanup_stale_bridge_processes'):
                    only_res = self.os_doc.is_process_running(["Resolve", "resolve", "DaVinci Resolve"])
                    self.os_doc.cleanup_stale_bridge_processes(resolve_running=(only_res is True))

            if not self.resolve and not installed_flag:
                env_api = os.environ.get("RESOLVE_SCRIPT_API", "")
                has_env_api = bool(env_api and os.path.isdir(env_api))
                has_recent_bridge = False
                bc = getattr(self, "bridge_client", None)
                if (
                    resolve_proc_running
                    and has_real_proc_check
                    and bc is not None
                    and hasattr(bc, "has_recent_bridge_status")
                ):
                    try:
                        has_recent_bridge = bc.has_recent_bridge_status() is True
                    except Exception:
                        has_recent_bridge = False
                if not has_env_api and not has_recent_bridge:
                    self._clear_connection_state()
                    return

            # 1.3. External scripting: ONLY attempt bmd.scriptapp("Resolve") on Studio or Unknown
            #      DaVinci Resolve Free explicitly blocks external scripting.
            #      Calling bmd.scriptapp("Resolve") on Free can freeze the UI in fusionscript.dll!
            #      Therefore, for Free edition, skip external scripting entirely and go straight to Bridge.
            is_free = (edition_info.get("edition") == "Free")
            is_free_21_1 = (is_free and edition_info.get("is_21_1_or_newer", False))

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

            self._clear_connection_state()
            if not silent:
                log_error("Could not connect to Resolve API object or Bridge.")
                if is_free_21_1:
                    log_info("[Tip] DaVinci Resolve Free 21.1+: open DaVinci Resolve and run 'Workspace -> Scripts -> BadWords Bridge'.")
                elif is_free:
                    log_info("[Tip] DaVinci Resolve Free: run 'Workspace -> Scripts -> BadWords' in Resolve, or start 'BadWords Bridge'.")
                else:
                    log_info("[Tip] Ensure DaVinci Resolve is running and a project is open.")
        except Exception as e:
            self._clear_connection_state()
            if not silent:
                log_error(f"Connection Error: {e}")

    def refresh_context(self, silent: bool = False):
        """Re-fetches current project/timeline in case user switched them."""
        self._tracks_cache = {}
        self._cached_start_frame = None
        self._cached_start_frame_tl_id = None
        self._drt_probe_cached = None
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
            self._clear_connection_state()
            log_info("BadWords Bridge stopped successfully.")
            return bool(res and res.get("ok"))
        except Exception as e:
            log_error(f"stop_bridge error: {e}")
            self._clear_connection_state()
            return False

    def shutdown(self, timeout_secs: float = 1.0) -> None:
        """Idempotently cancels in-flight bridge requests and stops the async worker thread."""
        ev = getattr(self, "_shutdown_event", None)
        already_stopping = False
        if ev is not None:
            already_stopping = ev.is_set()
            ev.set()
        else:
            ev = threading.Event()
            ev.set()
            self._shutdown_event = ev

        bc = getattr(self, "bridge_client", None)
        if bc is not None and hasattr(bc, "request_cancel"):
            try:
                bc.request_cancel()
            except Exception:
                pass

        q = getattr(self, "_async_queue", None)
        t = getattr(self, "_async_thread", None)
        if not already_stopping and q is not None:
            try:
                q.put(None)
            except Exception:
                pass

        if t is not None and t is not threading.current_thread():
            try:
                if t.is_alive():
                    t.join(timeout=max(0.0, float(timeout_secs)))
            except Exception:
                pass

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

    def get_timeline_start_frame(self, timeline_name: str = None):
        """Gets the starting timecode of the timeline in frames (cached to avoid 144 Hz GUI IPC)."""
        if self.backend == 'bridge':
            return self.bridge_start_frame
        target_tl = self.timeline
        if timeline_name and self.project:
            try:
                curr_name = target_tl.GetName() if target_tl else ""
            except Exception:
                curr_name = ""
            if curr_name != timeline_name and hasattr(self, '_resolve_target_timeline'):
                try:
                    resolved = self._resolve_target_timeline(timeline_name)
                    if resolved:
                        target_tl = resolved
                except Exception as e:
                    log_error(f"get_timeline_start_frame: resolve '{timeline_name}' failed: {e}")
        if not target_tl:
            return 0
        is_current_tl = (target_tl is self.timeline)
        tl_id = id(target_tl)
        if is_current_tl and self._cached_start_frame is not None and self._cached_start_frame_tl_id == tl_id:
            return self._cached_start_frame
        try:
            start_f = int(target_tl.GetStartFrame())
            if is_current_tl:
                self._cached_start_frame = start_f
                self._cached_start_frame_tl_id = tl_id
            return start_f
        except Exception as e:
            log_error(f"get_timeline_start_frame: {e}")
            return 86400  # Fallback 01:00:00:00 at 24fps

    def get_timeline_fps(self, timeline_name: str = None) -> float:
        """Returns authoritative timeline FPS normalized via get_exact_fps()."""
        if self.backend == 'native' and self.project:
            target_tl = self.timeline
            if timeline_name:
                try:
                    curr_name = target_tl.GetName() if target_tl else ""
                except Exception:
                    curr_name = ""
                if curr_name != timeline_name and hasattr(self, '_resolve_target_timeline'):
                    try:
                        resolved = self._resolve_target_timeline(timeline_name)
                        if resolved:
                            target_tl = resolved
                    except Exception:
                        pass
            if target_tl is None:
                try:
                    target_tl = self.project.GetCurrentTimeline()
                except Exception:
                    target_tl = None
            if target_tl is not None:
                try:
                    raw_fps = target_tl.GetSetting("timelineFrameRate")
                    if raw_fps is not None and float(raw_fps) > 0:
                        return get_exact_fps(float(raw_fps))
                except (TypeError, ValueError, Exception):
                    pass
        return get_exact_fps(self.fps or 24.0)

    def _async_worker(self):
        """Background thread worker to process UI jump/timeline sync without blocking Qt main thread."""
        # INVARIANT (Point 16): Coalesce consecutive jump commands in strict FIFO order without
        # re-enqueueing non-jump commands at queue tail, call task_done() for every dequeued item,
        # and handle None sentinel safely.
        pending_cmd = None
        while True:
            if pending_cmd is not None:
                cmd = pending_cmd
                pending_cmd = None
            else:
                cmd = self._async_queue.get()

            if cmd is None:
                self._async_queue.task_done()
                break

            cmd_type, args, kwargs = cmd
            stop_after = False

            # Coalesce consecutive jump commands to jump directly to latest position
            if cmd_type == 'jump':
                while True:
                    try:
                        peek = self._async_queue.get_nowait()
                    except queue.Empty:
                        break
                    if peek is None:
                        self._async_queue.task_done()
                        stop_after = True
                        break
                    if peek[0] == 'jump':
                        # Mark the superseded jump complete before replacing it with the newer jump
                        self._async_queue.task_done()
                        cmd = peek
                        cmd_type, args, kwargs = cmd
                    else:
                        # Preserve strict FIFO order by holding the non-jump command locally
                        pending_cmd = peek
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

            if stop_after:
                break

    def set_current_timeline(self, timeline_name: str, async_exec: bool = False) -> bool:
        """
        Sets the active timeline in Resolve by name.
        If async_exec is True, dispatches to background worker immediately without blocking UI.
        """
        if not timeline_name:
            return False

        if async_exec:
            ev = getattr(self, "_shutdown_event", None)
            if ev is not None and ev.is_set():
                return False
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
                    if "start_frame" in res and res["start_frame"] is not None:
                        try:
                            self.bridge_start_frame = int(res["start_frame"])
                        except (TypeError, ValueError):
                            pass
                    if "fps" in res and res["fps"] is not None:
                        try:
                            sfps = float(res["fps"])
                            if sfps > 0:
                                self.fps = get_exact_fps(sfps)
                        except (TypeError, ValueError):
                            pass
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
            ev = getattr(self, "_shutdown_event", None)
            if ev is not None and ev.is_set():
                return
            self._async_queue.put(('jump', (seconds,), {'timeline_name': timeline_name}))
            return

        self._do_jump_to_seconds(seconds, timeline_name)

    def _do_jump_to_seconds(self, seconds, timeline_name: str = None):
        if self.backend == 'bridge':
            try:
                exact_fps = get_exact_fps(self.fps)
                payload = {"seconds": seconds, "fps": exact_fps}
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
            target_frame = start_tc + round(seconds * get_exact_fps(self.fps))
            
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
