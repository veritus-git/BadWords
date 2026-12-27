#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: analysis_worker.py
ROLE: Background Handler
DESCRIPTION:
Background thread processing analysis jobs without freezing the GUI.
"""

import inspect
import os
import traceback
from PySide6.QtCore import QThread, Signal


def is_technical_analysis_error(exc: Exception, msg: str = "") -> bool:
    """
    Returns True ONLY for unexpected technical errors that should generate a crash report.
    User-side network/firewall errors, disk-full conditions, missing input files,
    environmental FFmpeg/render issues, and cancellations are filtered out so user noise
    never pollutes telemetry.
    """
    if getattr(exc, "technical", True) is False:
        return False
    if isinstance(exc, MemoryError):
        return False
    text = f"{exc} {msg}".lower()
    if exc.__class__.__name__ in ("ModelDownloadError", "LowMemoryError"):
        if "no space left" in text or "errno 28" in text:
            return False
        return bool(getattr(exc, "technical", False))

    non_bug_markers = (
        "no space left",
        "errno 28",
        "winerror 112",
        "not enough space on the disk",
        "access is denied",
        "winerror 5",
        "winerror 32",
        "permissionerror",
        "errno 13",
        "read-only file system",
        "operation not permitted",
        "no such file",
        "does not exist",
        "not found",
        "no audio",
        "no clips",
        "empty audio",
        "cancelled",
        "canceled",
        "localentrynotfounderror",
        "connectionerror",
        "connecttimeout",
        "readtimeout",
        "name resolution",
        "getaddrinfo",
        "network is unreachable",
        "firewall",
        "ffmpeg could not be started",
        "ffmpeg was not found",
        "_arraymemoryerror",
        "memoryerror",
    )
    if any(m in text for m in non_bug_markers):
        return False
    try:
        from engine.transcription import is_host_ram_oom_error
        if is_host_ram_oom_error(f"{exc}\n{msg}"):
            return False
    except ImportError:
        pass
    return True


def _maybe_send_analysis_crash_report(engine, exc: Exception, tb_text: str):
    """Submits an opt-in sanitized crash report for unexpected AnalysisWorker failures."""
    try:
        from startup import crash_report
        src_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        os_doc = getattr(engine, "os_doc", None) if engine is not None else None
        app_data_dir = getattr(os_doc, "app_data_dir", None) if os_doc is not None else None
        if crash_report.get_auto_crash_report_pref(src_dir, app_data_dir=app_data_dir) is not True:
            return
        err_msg = f"{type(exc).__name__}: {exc}"
        crash_report.send_report_async(
            err_msg,
            tb_text=tb_text,
            src_dir=src_dir,
            timeout=15,
            category="Auto crash (AnalysisWorker)",
            app_data_dir=app_data_dir,
            bypass_rate_limit=False,
        )
    except Exception:
        pass


class AnalysisWorker(QThread):
    progress = Signal(int)
    status = Signal(str)
    chunk_ready = Signal(dict)
    finished_ok = Signal(object, object)
    error = Signal(str)

    def __init__(self, engine, pipeline_func_name, settings):
        super().__init__()
        self.engine = engine
        self.pipeline_func_name = pipeline_func_name
        self.settings = settings
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True
        self.requestInterruption()
        cancel_fn = getattr(self.engine, "request_cancel_analysis", None)
        if callable(cancel_fn):
            try:
                cancel_fn()
            except Exception:
                pass

    def _is_cancelled_anywhere(self) -> bool:
        """
        # INVARIANT (#033): Treat cancellation on EITHER the QThread worker OR the
        AudioEngine as an intentional user abort so closeEvent / Cancel races can never
        raise 'Analysis pipeline failed to produce results.' or emit bogus crash reports.
        """
        if self._is_cancelled or self.isInterruptionRequested():
            return True
        eng_check = getattr(self.engine, "_is_analysis_cancelled", None)
        if callable(eng_check):
            try:
                if eng_check() is True:
                    return True
            except Exception:
                pass
        return False

    def run(self):
        # INVARIANT (Cancel -> Re-Analyze): Check ONLY this new worker's own cancel flag
        # BEFORE calling reset_analysis_cancel(). Checking self.engine._is_analysis_cancelled()
        # before resetting caused every subsequent Analyze click after a Cancel to exit
        # silently on line 1 without launching any subprocess!
        if self._is_cancelled or self.isInterruptionRequested():
            return
        captured_tb = ""
        try:
            reset_fn = getattr(self.engine, "reset_analysis_cancel", None)
            if callable(reset_fn):
                reset_fn()
            if self._is_cancelled or self.isInterruptionRequested():
                return
            if hasattr(self.engine, "last_pipeline_error"):
                self.engine.last_pipeline_error = None
            func = getattr(self.engine, self.pipeline_func_name)
            sig = inspect.signature(func)

            # Resolve custom Resolve track names off the GUI thread if needed
            unresolved_names = self.settings.get("_unresolved_track_names") if isinstance(self.settings, dict) else None
            if unresolved_names and not self.settings.get("track_indices"):
                rh = getattr(self.engine, "resolve_handler", None)
                tl_name = self.settings.get("timeline_name")
                if rh is not None and tl_name:
                    try:
                        a_tracks, _ = rh.get_timeline_tracks(tl_name)
                        resolved_idx = []
                        for name in unresolved_names:
                            for idx, tname in (a_tracks or []):
                                if name in (tname, f"A{idx}", f"Audio {idx}"):
                                    resolved_idx.append(idx)
                                    break
                        if resolved_idx:
                            self.settings["track_indices"] = sorted(set(resolved_idx))
                    except Exception:
                        pass

            def _emit_status(msg):
                if not self._is_cancelled_anywhere():
                    self.status.emit(msg)

            def _emit_progress(val):
                if not self._is_cancelled_anywhere():
                    self.progress.emit(val)

            def _emit_chunk(data):
                if not self._is_cancelled_anywhere():
                    self.chunk_ready.emit(data)

            kwargs = {
                'callback_status': _emit_status,
                'callback_progress': _emit_progress,
            }
            if 'callback_chunk' in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                kwargs['callback_chunk'] = _emit_chunk

            words_data, segments_data = func(
                self.settings,
                **kwargs
            )
            if self._is_cancelled_anywhere():
                return
            if words_data is None and segments_data is None:
                pipe_err = getattr(self.engine, "last_pipeline_error", None)
                if isinstance(pipe_err, tuple) and len(pipe_err) == 2 and isinstance(pipe_err[0], Exception):
                    captured_tb = str(pipe_err[1] or "")
                    raise pipe_err[0]
                last_tx = str(getattr(self.engine, "last_transcription_error", "") or "").strip()
                txt_fn = getattr(self.engine, "txt", None)
                if last_tx and callable(txt_fn):
                    try:
                        msg = txt_fn("msg_transcription_failed_detail", detail=last_tx)
                    except Exception:
                        msg = f"Transcription failed.\n\n{last_tx}"
                    raise RuntimeError(msg)
                if callable(txt_fn):
                    try:
                        raise RuntimeError(txt_fn("msg_analysis_failed"))
                    except RuntimeError:
                        raise
                    except Exception:
                        pass
                raise RuntimeError("Analysis pipeline failed to produce results.")
            self.finished_ok.emit(words_data, segments_data)
        except Exception as e:
            if self._is_cancelled_anywhere():
                return
            from osdoc import log_error
            tb_text = captured_tb or traceback.format_exc()
            log_error(f"AnalysisWorker error: {e}\n{tb_text}")
            if is_technical_analysis_error(e, str(e)):
                _maybe_send_analysis_crash_report(self.engine, e, tb_text)
            self.error.emit(str(e))


class BackgroundProxyWorker(QThread):
    proxy_ready = Signal(str)
    proxy_failed = Signal(str)
    proxy_cancelled = Signal()
    progress = Signal(int)

    def __init__(
        self,
        engine,
        clips_info,
        output_proxy_mp4: str,
        target_fps: float = 30.0,
        source_files: list = None,
        target_height: int = 360,
        allow_single_clip: bool = False,
    ):
        super().__init__()
        self.engine = engine
        self.clips_info = clips_info
        self.output_proxy_mp4 = output_proxy_mp4
        self.target_fps = target_fps
        self.source_files = list(source_files or [])
        self.target_height = int(target_height or 360)
        self.allow_single_clip = bool(allow_single_clip)
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def _cleanup_partial_output(self):
        import os
        if self.output_proxy_mp4 and os.path.exists(self.output_proxy_mp4):
            try:
                os.remove(self.output_proxy_mp4)
            except Exception:
                pass
        os_doc = getattr(self.engine, "os_doc", None)
        if os_doc and hasattr(os_doc, "unregister_proxy_temp_path"):
            os_doc.unregister_proxy_temp_path(self.output_proxy_mp4)

    def run(self):
        try:
            import os
            clips = self.clips_info
            if not clips and self.source_files and hasattr(self.engine, "probe_media_files"):
                clips = self.engine.probe_media_files(self.source_files)
                self.engine.current_clips_info = clips
                if clips and clips[0].get("fps"):
                    self.target_fps = float(clips[0].get("fps") or self.target_fps)
            if self._is_cancelled:
                self._cleanup_partial_output()
                self.proxy_cancelled.emit()
                return

            os_doc = getattr(self.engine, "os_doc", None)
            if os_doc and hasattr(os_doc, "register_proxy_temp_path"):
                os_doc.register_proxy_temp_path(self.output_proxy_mp4)

            def _on_progress(pct: int):
                if not self._is_cancelled:
                    self.progress.emit(int(pct))

            ok = self.engine.generate_preview_proxy(
                clips,
                self.output_proxy_mp4,
                target_fps=self.target_fps,
                is_cancelled_cb=lambda: self._is_cancelled,
                target_height=self.target_height,
                allow_single_clip=self.allow_single_clip,
                progress_callback=_on_progress,
            )
            if self._is_cancelled:
                self._cleanup_partial_output()
                self.proxy_cancelled.emit()
                return
            if ok and os.path.isfile(self.output_proxy_mp4) and os.path.getsize(self.output_proxy_mp4) > 0:
                self.proxy_ready.emit(self.output_proxy_mp4)
            else:
                self._cleanup_partial_output()
                self.proxy_failed.emit("Proxy generation returned False")
        except Exception as e:
            if self._is_cancelled:
                self._cleanup_partial_output()
                self.proxy_cancelled.emit()
            else:
                self._cleanup_partial_output()
                self.proxy_failed.emit(str(e))


class ResolveTimelineProxyWorker(QThread):
    proxy_ready = Signal(str)
    proxy_failed = Signal(str)
    proxy_cancelled = Signal()
    progress = Signal(int)

    def __init__(self, engine, timeline_name: str, export_path: str, unique_id: str):
        super().__init__()
        self.engine = engine
        self.timeline_name = timeline_name
        self.export_path = export_path
        self.unique_id = unique_id
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def _cleanup_partial_outputs(self):
        import os
        os_doc = getattr(self.engine, "os_doc", None)
        for ext in (".mp4", ".mov", ".avi", ".mkv", ".mxf"):
            for name in (self.unique_id, f"{self.unique_id}_muxed"):
                cand = os.path.join(self.export_path, f"{name}{ext}")
                if os.path.isfile(cand):
                    try:
                        os.remove(cand)
                    except Exception:
                        pass
                if os_doc and hasattr(os_doc, "unregister_proxy_temp_path"):
                    os_doc.unregister_proxy_temp_path(cand)

    def run(self):
        try:
            import os
            handler = getattr(self.engine, 'resolve_handler', None)
            if not handler:
                self.proxy_failed.emit("Resolve handler not available")
                return

            def on_progress(p):
                if not self._is_cancelled:
                    self.progress.emit(p)

            self._cleanup_partial_outputs()
            if self._is_cancelled:
                self.proxy_cancelled.emit()
                return

            prefs = {}
            if hasattr(self.engine, 'load_preferences'):
                try:
                    prefs = self.engine.load_preferences() or {}
                except Exception:
                    prefs = {}
            proxy_res = str(prefs.get("resolve_proxy_resolution", "360p") or "360p")
            proxy_codec = str(prefs.get("resolve_proxy_codec", "auto") or "auto")

            os_doc = getattr(self.engine, "os_doc", None)
            res_path = handler.render_timeline_video_proxy(
                self.timeline_name,
                self.export_path,
                self.unique_id,
                progress_callback=on_progress,
                is_cancelled_cb=lambda: self._is_cancelled,
                cleanup_existing=True,
                proxy_resolution=proxy_res,
                proxy_codec=proxy_codec,
            )
            if self._is_cancelled:
                self._cleanup_partial_outputs()
                self.proxy_cancelled.emit()
                return

            if res_path and os.path.isfile(res_path) and os.path.getsize(res_path) > 0:
                if os_doc and hasattr(os_doc, "register_proxy_temp_path"):
                    os_doc.register_proxy_temp_path(res_path)
                final_path = res_path
                audio_wav = getattr(self.engine, 'current_analysis_audio_path', None) or getattr(self.engine, 'last_audio_path', None)
                if audio_wav and os.path.isfile(audio_wav) and hasattr(self.engine, 'mux_audio_into_proxy'):
                    muxed = self.engine.mux_audio_into_proxy(res_path, audio_wav)
                    if isinstance(muxed, str) and os.path.isfile(muxed):
                        final_path = muxed
                        if os_doc and hasattr(os_doc, "register_proxy_temp_path"):
                            os_doc.register_proxy_temp_path(final_path)
                        if os.path.abspath(final_path) != os.path.abspath(res_path):
                            try:
                                os.remove(res_path)
                            except Exception:
                                pass
                            if os_doc and hasattr(os_doc, "unregister_proxy_temp_path"):
                                os_doc.unregister_proxy_temp_path(res_path)
                if self._is_cancelled:
                    self._cleanup_partial_outputs()
                    self.proxy_cancelled.emit()
                    return
                self.proxy_ready.emit(final_path)
            else:
                self._cleanup_partial_outputs()
                self.proxy_failed.emit("Rendered proxy file not produced")
        except Exception as e:
            if self._is_cancelled:
                self._cleanup_partial_outputs()
                self.proxy_cancelled.emit()
            else:
                self._cleanup_partial_outputs()
                self.proxy_failed.emit(str(e))





