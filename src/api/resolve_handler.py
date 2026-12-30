#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: resolve_handler.py
ROLE: API Client Facade
DESCRIPTION:
Backward-compatible facade assembling the DaVinci Resolve integration mixins
from the `api.resolve` subpackage.
"""

import os
import queue
import sys
import threading
import time

from .resolve_bridge import ResolveBridgeClient
from .resolve import (
    ResolveAssemblyOpsMixin,
    ResolveRenderingMixin,
    ResolveTimelineOpsMixin,
    ResolveTransportMixin,
)
from engine.proxy_presets import (
    is_audio_render_format_or_codec as _preset_is_audio_render_format_or_codec,
    rank_resolve_proxy_candidates as _preset_rank_resolve_proxy_candidates,
    resolve_proxy_dimensions as _preset_resolve_proxy_dimensions,
    user_proxy_codec_tokens as _preset_user_proxy_codec_tokens,
)

# Import OSDoctor (as per architecture)
try:
    from osdoc import log_error, log_info, log_warn
except ImportError:
    # Fallback for testing without osdoc
    def log_error(m): print(f"[ERR] {m}")
    def log_info(m): print(f"[INFO] {m}")
    def log_warn(m): print(f"[WARN] {m}")


class ResolveHandler(
    ResolveTransportMixin,
    ResolveRenderingMixin,
    ResolveTimelineOpsMixin,
    ResolveAssemblyOpsMixin,
):
    """Unified DaVinci Resolve handler facade (native API + Lua/Python Bridge)."""

    _fusionscript_probe_result = None
    PROXY_POLL_INTERVAL_SECONDS = ResolveRenderingMixin.PROXY_POLL_INTERVAL_SECONDS
    MAX_DIRECT_AUDIO_SOURCES = ResolveTimelineOpsMixin.MAX_DIRECT_AUDIO_SOURCES
    MAX_DIRECT_AUDIO_CLIPS = ResolveTimelineOpsMixin.MAX_DIRECT_AUDIO_CLIPS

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
        self._drt_probe_cached = None

        # Dedicated async queue and worker to execute UI playhead/timeline requests without blocking Qt GUI
        self._shutdown_event = threading.Event()
        self._async_queue = queue.Queue()
        self._async_thread = threading.Thread(target=self._async_worker, daemon=True, name="ResolveAsyncWorker")
        self._async_thread.start()
        # Defer native DaVinciResolveScript/fusionscript.dll loading until _connect
        # confirms embedded execution or an active Resolve process (non-Free).
        self._connect(silent=True)
        self._initial_connect_done = True


__all__ = [
    "ResolveHandler",
    "ResolveBridgeClient",
    "time",
    "_preset_is_audio_render_format_or_codec",
    "_preset_rank_resolve_proxy_candidates",
    "_preset_resolve_proxy_dimensions",
    "_preset_user_proxy_codec_tokens",
]
