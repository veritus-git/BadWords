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
import time
import traceback
import zipfile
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
        self.requestInterruption()

    def _is_cancelled_now(self) -> bool:
        return bool(self._is_cancelled or self.isInterruptionRequested())

    def _cleanup_partial_output(self):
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
            if self._is_cancelled_now():
                self._cleanup_partial_output()
                self.proxy_cancelled.emit()
                return
            clips = self.clips_info
            if not clips and self.source_files and hasattr(self.engine, "probe_media_files"):
                clips = self.engine.probe_media_files(self.source_files)
                self.engine.current_clips_info = clips
                if clips and clips[0].get("fps"):
                    self.target_fps = float(clips[0].get("fps") or self.target_fps)
            if self._is_cancelled_now():
                self._cleanup_partial_output()
                self.proxy_cancelled.emit()
                return

            os_doc = getattr(self.engine, "os_doc", None)
            if os_doc and hasattr(os_doc, "register_proxy_temp_path"):
                os_doc.register_proxy_temp_path(self.output_proxy_mp4)

            def _on_progress(pct: int):
                if not self._is_cancelled_now():
                    self.progress.emit(int(pct))

            ok = self.engine.generate_preview_proxy(
                clips,
                self.output_proxy_mp4,
                target_fps=self.target_fps,
                is_cancelled_cb=self._is_cancelled_now,
                target_height=self.target_height,
                allow_single_clip=self.allow_single_clip,
                progress_callback=_on_progress,
            )
            if self._is_cancelled_now():
                self._cleanup_partial_output()
                self.proxy_cancelled.emit()
                return
            if ok and os.path.isfile(self.output_proxy_mp4) and os.path.getsize(self.output_proxy_mp4) > 0:
                self.proxy_ready.emit(self.output_proxy_mp4)
            else:
                self._cleanup_partial_output()
                self.proxy_failed.emit("Proxy generation returned False")
        except Exception as e:
            if self._is_cancelled_now():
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
        self.requestInterruption()

    def _is_cancelled_now(self) -> bool:
        return bool(self._is_cancelled or self.isInterruptionRequested())

    def _cleanup_partial_outputs(self):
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
            if self._is_cancelled_now():
                self._cleanup_partial_outputs()
                self.proxy_cancelled.emit()
                return
            handler = getattr(self.engine, 'resolve_handler', None)
            if not handler:
                self.proxy_failed.emit("Resolve handler not available")
                return

            def on_progress(p):
                if not self._is_cancelled_now():
                    self.progress.emit(p)

            self._cleanup_partial_outputs()
            if self._is_cancelled_now():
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
                is_cancelled_cb=self._is_cancelled_now,
                cleanup_existing=True,
                proxy_resolution=proxy_res,
                proxy_codec=proxy_codec,
            )
            if self._is_cancelled_now():
                self._cleanup_partial_outputs()
                self.proxy_cancelled.emit()
                return

            if res_path and os.path.isfile(res_path) and os.path.getsize(res_path) > 0:
                if os_doc and hasattr(os_doc, "register_proxy_temp_path"):
                    os_doc.register_proxy_temp_path(res_path)
                final_path = res_path
                audio_wav = getattr(self.engine, 'current_analysis_audio_path', None) or getattr(self.engine, 'last_audio_path', None)
                if audio_wav and os.path.isfile(audio_wav) and hasattr(self.engine, 'mux_audio_into_proxy'):
                    from engine.proxy_presets import parse_proxy_height
                    try:
                        muxed = self.engine.mux_audio_into_proxy(
                            res_path,
                            audio_wav,
                            target_height=parse_proxy_height(proxy_res),
                            is_cancelled_cb=self._is_cancelled_now,
                        )
                    except TypeError:
                        # Backward compatibility for test doubles accepting only (video, audio).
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
                if self._is_cancelled_now():
                    self._cleanup_partial_outputs()
                    self.proxy_cancelled.emit()
                    return
                self.proxy_ready.emit(final_path)
            else:
                self._cleanup_partial_outputs()
                self.proxy_failed.emit("Rendered proxy file not produced")
        except Exception as e:
            if self._is_cancelled_now():
                self._cleanup_partial_outputs()
                self.proxy_cancelled.emit()
            else:
                self._cleanup_partial_outputs()
                self.proxy_failed.emit(str(e))


class ProjectImportWorker(QThread):
    """Loads .bws / JSON projects, checks media, builds assembly audio, and matches Resolve timelines off the GUI thread."""

    status_updated = Signal(str)
    finished_success = Signal(dict, dict)
    finished_error = Signal(str)

    def __init__(self, engine, file_path):
        super().__init__()
        self.engine = engine
        self.file_path = file_path
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True
        self.requestInterruption()

    def _is_cancelled_now(self) -> bool:
        return bool(self._is_cancelled or self.isInterruptionRequested())

    def run(self):
        try:
            if self._is_cancelled_now():
                return
            self.status_updated.emit("Loading project...")
            bws_extras = None

            is_zip = False
            try:
                is_zip = os.path.isfile(self.file_path) and zipfile.is_zipfile(self.file_path)
            except Exception:
                pass

            if is_zip or os.path.isdir(self.file_path) or self.file_path.endswith('.bws'):
                state, _, bws_extras = self.engine.load_bws(self.file_path)
            else:
                state, _ = self.engine.load_project_state(self.file_path)

            if self._is_cancelled_now():
                return

            missing_media = []
            changed_media = []
            relocated_media = {}
            if bws_extras and bws_extras.get("media_inventory"):
                self.status_updated.emit("Checking media...")
                search_dirs = [os.path.dirname(os.path.abspath(self.file_path))]
                reloc_fn = getattr(self.engine, "verify_and_relocate_media_inventory", None)
                if callable(reloc_fn):
                    missing_media, changed_media, relocated_media = reloc_fn(
                        bws_extras["media_inventory"], search_dirs=search_dirs
                    )
                else:
                    missing_media, changed_media = self.engine.verify_media_inventory(bws_extras["media_inventory"])
                if relocated_media:
                    from engine.bws_project import relocate_media_paths_in_state
                    relocate_media_paths_in_state(state, relocated_media)

            # Heal legacy/damaged clips_info (e.g. duration=0.0 or missing) off the GUI thread
            try:
                imp_words = state.get('words_data', []) or []
                imp_src = state.get('transcription_source') or (state.get('settings') or {}).get('transcription_source') or {}
                imp_clips = imp_words[0].get('clips_info') if (imp_words and isinstance(imp_words[0], dict)) else None
                imp_files = imp_src.get('source_files') or ([imp_src['source_file']] if imp_src.get('source_file') else [])
                needs_heal = (
                    (not imp_clips and imp_src.get('source_type') == 'file' and bool(imp_files))
                    or any(float(c.get("duration") or 0.0) <= 0.0 for c in (imp_clips or []) if isinstance(c, dict))
                )
                if needs_heal and hasattr(self.engine, 'heal_clips_info'):
                    imp_prefs = self.engine.load_preferences() if hasattr(self.engine, 'load_preferences') else {}
                    healed_clips = self.engine.heal_clips_info(
                        imp_clips,
                        words_data=imp_words,
                        source_files=imp_files,
                        prefs=imp_prefs,
                    )
                    if healed_clips and imp_words and isinstance(imp_words[0], dict):
                        imp_words[0]['clips_info'] = healed_clips
            except Exception:
                pass

            if self._is_cancelled_now():
                return

            if bws_extras and bws_extras.get("assembly_recipe") and bws_extras.get("audio_path"):
                self.status_updated.emit("Preparing audio...")
                temp_dir = self.engine.os_doc.get_temp_folder()
                out_path = os.path.join(temp_dir, f"bws_assembled_{os.getpid()}_{int(time.time() * 1000)}.flac")
                if self.engine.execute_assembly_recipe(bws_extras["assembly_recipe"], bws_extras["audio_path"], out_path):
                    bws_extras["assembled_audio_path"] = out_path
                    if hasattr(self.engine.os_doc, "register_active_temp_path"):
                        try:
                            self.engine.os_doc.register_active_temp_path(out_path)
                        except Exception:
                            pass

            if self._is_cancelled_now():
                return

            target_name = (state.get('transcription_source') or (state.get('settings') or {}).get('transcription_source') or {}).get("timeline_name", "")

            found_tl = None
            is_exact = False
            exists_by_name = False
            rh = getattr(self.engine, 'resolve_handler', None)
            if bws_extras and bws_extras.get("timeline_fingerprint") and rh and rh.is_connected():
                self.status_updated.emit("Matching timeline...")
                try:
                    found_tl, is_exact = rh.find_timeline_by_fingerprint(
                        bws_extras["timeline_fingerprint"], preferred_name=target_name
                    )
                    if not (found_tl and is_exact) and target_name:
                        exists_by_name = rh.timeline_exists(target_name)
                except Exception as _fe:
                    from osdoc import log_error as _le
                    _le(f"ProjectImportWorker: fingerprint matching error: {_fe}")

            if self._is_cancelled_now():
                return

            meta = {
                "bws_extras": bws_extras,
                "missing_media": missing_media,
                "changed_media": changed_media,
                "relocated_media": relocated_media,
                "imported_path": self.file_path,
                "target_name": target_name,
                "found_tl": found_tl,
                "is_exact": is_exact,
                "exists_by_name": exists_by_name,
            }
            self.finished_success.emit(state, meta)
        except Exception as e:
            if not self._is_cancelled_now():
                self.finished_error.emit(str(e))


class ClipsProbeWorker(QThread):
    """Probes multi-clip media layout and Resolve clip geometry off the GUI thread."""

    ready = Signal(list, object)

    def __init__(self, engine, is_file: bool, sfiles: list, tl_name: str, t_indices: list):
        super().__init__()
        self._engine = engine
        self._is_file = bool(is_file)
        self._sfiles = list(sfiles or [])
        self._tl_name = tl_name
        self._t_indices = list(t_indices or [])
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True
        self.requestInterruption()

    def _is_cancelled_now(self) -> bool:
        return bool(self._is_cancelled or self.isInterruptionRequested())

    def run(self):
        if self._is_cancelled_now():
            return
        layout = []
        clips_info = None
        try:
            if self._is_file and self._sfiles:
                clips_info = self._engine.probe_media_files(self._sfiles)
                if self._is_cancelled_now():
                    return
                self._engine.current_clips_info = clips_info
                if len(self._sfiles) > 1:
                    cur_t = 0.0
                    for c in (clips_info or []):
                        if self._is_cancelled_now():
                            return
                        dur = float(c.get("duration", 0.0))
                        name = c.get("name") or os.path.basename(c.get("path", ""))
                        layout.append({
                            "name": name,
                            "start": cur_t,
                            "end": cur_t + dur,
                            "start_s": cur_t,
                            "end_s": cur_t + dur,
                        })
                        cur_t += dur
            elif not self._is_file and getattr(self._engine, 'resolve_handler', None):
                layout = self._engine.resolve_handler.get_timeline_clips_layout(self._tl_name, self._t_indices) or []
        except Exception as e:
            if not self._is_cancelled_now():
                from osdoc import log_warn
                log_warn(f"ClipsProbeWorker: {e}")
        if not self._is_cancelled_now():
            self.ready.emit(layout, clips_info)


class SilenceDetectWorker(QThread):
    """Runs FFmpeg silence detection asynchronously when silence threshold settings change."""

    detected = Signal(list, dict)

    def __init__(self, engine, wav, thresh, min_dur, pad, auto_on, vad_on):
        super().__init__()
        self.engine = engine
        self.wav = wav
        self.thresh = thresh
        self.min_dur = min_dur
        self.pad = pad
        self.auto_on = auto_on
        self.vad_on = vad_on
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True
        self.requestInterruption()

    def _is_cancelled_now(self) -> bool:
        return bool(self._is_cancelled or self.isInterruptionRequested())

    def run(self):
        try:
            if self._is_cancelled_now():
                return
            from engine.silence_detector import postprocess_silence_ranges
            dur = self.engine._get_audio_duration(self.wav)
            if self._is_cancelled_now():
                return
            raw_silences, sil_meta = self.engine.detect_silence_v2(
                self.wav,
                threshold_db=self.thresh,
                min_dur=self.min_dur,
                auto_threshold=self.auto_on,
                use_vad_guard=self.vad_on,
                total_duration_hint=dur,
                is_cancelled_cb=self._is_cancelled_now,
            )
            if self._is_cancelled_now():
                return
            padded = postprocess_silence_ranges(
                raw_silences,
                duration_s=dur,
                pad_s=self.pad,
            )
            if not self._is_cancelled_now():
                self.detected.emit(padded, sil_meta or {})
        except Exception as e:
            if not self._is_cancelled_now():
                from osdoc import log_error
                log_error(f"SilenceDetectWorker error: {e}")
                self.detected.emit([], {"error": str(e)})





