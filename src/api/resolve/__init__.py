#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
PACKAGE: api/resolve
ROLE: Modular DaVinci Resolve integration mixins behind the api.resolve_handler facade.
"""

import sys
import time as _stdlib_time


def _resolve_time_mod():
    """Return api.resolve_handler.time so tests patching api.resolve_handler.time.* still apply."""
    rh_mod = sys.modules.get("api.resolve_handler")
    if rh_mod is not None and hasattr(rh_mod, "time"):
        return rh_mod.time
    return _stdlib_time


from .transport import ResolveTransportMixin
from .rendering import ResolveRenderingMixin
from .timeline_ops import ResolveTimelineOpsMixin
from .assembly_ops import ResolveAssemblyOpsMixin

__all__ = [
    "_resolve_time_mod",
    "ResolveTransportMixin",
    "ResolveRenderingMixin",
    "ResolveTimelineOpsMixin",
    "ResolveAssemblyOpsMixin",
]
