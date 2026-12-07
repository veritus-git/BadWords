#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
HuggingFace Hub 1.x / 2.x (hf_xet) silent tqdm progress aggregation.

In huggingface_hub 2.x, snapshot_download / xet_get instantiate two separate
byte-unit progress bars for the same download:
  1. Transfer bar (desc='Downloading bytes' / name='...transfer', omits {total_fmt})
  2. Reconstruction bar (desc='Reconstructing...' / 'reconstructing file')

Summing both bars into one denominator doubles the apparent total size, causing
downloads to climb smoothly to 50% and then jump abruptly from 50% to 99%.
Tracking file reconstruction and network transfer bars separately keeps the
uncompressed file total as the denominator and scales transfer progress smoothly
across 0..95% while disk reconstruction completes 95..99%.
"""

import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple


def is_transfer_progress_bar(kwargs: Dict[str, Any]) -> bool:
    """Returns True if tqdm kwargs describe a HuggingFace network transfer bar."""
    name = str(kwargs.get("name") or "").lower()
    if "transfer" in name:
        return True
    desc = str(kwargs.get("desc") or "").lower()
    if "downloading bytes" in desc:
        return True
    bar_fmt = str(kwargs.get("bar_format") or "")
    if "{n_fmt" in bar_fmt and "{total_fmt" not in bar_fmt:
        return True
    return False


def compute_dual_bar_pct(
    file_bars: Dict[int, Tuple[float, float]],
    transfer_bars: Dict[int, Tuple[float, float]],
    expected_bytes: float,
    main_threshold: float = 10_000_000.0,
) -> int:
    """Computes monotonic 0..99 progress percentage from separated file and transfer bars."""
    file_n = sum(v[0] for v in file_bars.values())
    file_tot = sum(v[1] for v in file_bars.values())
    tx_n = sum(v[0] for v in transfer_bars.values())
    tx_tot = sum(v[1] for v in transfer_bars.values())

    exp = max(0.0, float(expected_bytes or 0.0))
    if file_tot > 0:
        has_main = any(v[1] >= main_threshold for v in file_bars.values())
        if has_main or (exp > 0 and file_tot >= exp * 0.25):
            denom = file_tot
        else:
            denom = max(file_tot, exp)
    else:
        denom = max(tx_tot, exp)

    if denom <= 0:
        return 0

    file_pct = min(100.0, (file_n * 100.0) / denom) if file_bars else 0.0
    if transfer_bars and tx_n > 0:
        tx_pct = min(100.0, (tx_n * 100.0) / denom)
        eff_pct = max(file_pct, min(95.0, tx_pct * 0.95))
    else:
        eff_pct = file_pct

    return max(0, min(99, int(eff_pct)))


def make_silent_tqdm_class(
    dl_state: Dict[str, Any],
    emit_fn: Callable[[int], None],
    expected_bytes: float = 0.0,
    main_threshold: float = 10_000_000.0,
    min_byte_total: float = 512 * 1024.0,
):
    """Creates a silent duck-typed tqdm class aggregating HF 1.x/2.x bars cleanly."""
    lock = dl_state.get("lock") or dl_state.get("bars_lock")
    if lock is None:
        lock = threading.Lock()
        dl_state["lock"] = lock
    if "file_bars" not in dl_state:
        dl_state["file_bars"] = {}
    if "transfer_bars" not in dl_state:
        dl_state["transfer_bars"] = {}
    if "bars" not in dl_state:
        dl_state["bars"] = dl_state["file_bars"]

    class _SilentTqdm:
        """Pure-ASCII silent tqdm replacement handling HuggingFace Xet dual bars."""

        def __init__(self, *args, **kwargs):
            self._iterable = args[0] if args else kwargs.get("iterable")
            self.total = float(kwargs.get("total") or 0)
            self.n = float(kwargs.get("initial") or 0)
            self._is_transfer = is_transfer_progress_bar(kwargs)
            self._is_bytes = (
                bool(kwargs.get("unit") in ("B", "iB", "bytes"))
                or (self.total > min_byte_total)
                or self._is_transfer
            )
            self.disable = False
            self._start_t = time.time()
            if self._is_bytes and self.total > 0:
                self._record_unlocked(emit=False)

        def _bucket_unlocked(self) -> Dict[int, Tuple[float, float]]:
            return dl_state["transfer_bars"] if self._is_transfer else dl_state["file_bars"]

        def _record_unlocked(self, emit: bool = False) -> None:
            if not self._is_bytes or (self.total <= 0 and expected_bytes <= 0):
                return
            capped_n = min(self.n, self.total) if self.total > 0 else self.n
            with lock:
                bucket = self._bucket_unlocked()
                bucket[id(self)] = (max(0.0, capped_n), max(0.0, self.total))
                pct = compute_dual_bar_pct(
                    dl_state["file_bars"],
                    dl_state["transfer_bars"],
                    expected_bytes=expected_bytes,
                    main_threshold=main_threshold,
                )
            if emit and self.n > 0:
                emit_fn(pct)

        @property
        def format_dict(self):
            elapsed = max(0.001, time.time() - self._start_t)
            return {
                "n": self.n,
                "total": self.total,
                "elapsed": elapsed,
                "rate": (self.n / elapsed) if self.n > 0 else None,
                "unit": "B" if self._is_bytes else "it",
            }

        def update(self, n=1):
            self.n += float(n or 0)
            if not self._is_bytes and self.total > min_byte_total:
                self._is_bytes = True
            if self._is_bytes and (self.total > 0 or expected_bytes > 0):
                dl_state["tqdm_active"] = True
                self._record_unlocked(emit=True)

        def _maybe_mark_transfer_from_desc(self, desc: Any) -> None:
            if desc and "downloading bytes" in str(desc).lower() and not self._is_transfer:
                with lock:
                    old = dl_state["file_bars"].pop(id(self), None)
                    self._is_transfer = True
                    self._is_bytes = True
                    if old is not None:
                        dl_state["transfer_bars"][id(self)] = old

        def set_description(self, desc=None, *args, **kwargs):
            self._maybe_mark_transfer_from_desc(desc)

        def set_description_str(self, desc=None, *args, **kwargs):
            self._maybe_mark_transfer_from_desc(desc)

        def set_postfix(self, *args, **kwargs):
            pass

        def set_postfix_str(self, *args, **kwargs):
            pass

        def refresh(self, *args, **kwargs):
            if not self._is_bytes and self.total > min_byte_total:
                self._is_bytes = True
            if self.total > 0 and self._is_bytes:
                self._record_unlocked(emit=False)

        def reset(self, total=None):
            self.n = 0.0
            self._start_t = time.time()
            if total is not None:
                self.total = float(total or 0)
            if self.total > 0 and self._is_bytes:
                self._record_unlocked(emit=False)

        def clear(self, *args, **kwargs):
            pass

        def display(self, *args, **kwargs):
            pass

        def write(self, *args, **kwargs):
            pass

        def close(self):
            pass

        def __iter__(self):
            if self._iterable is not None:
                for item in self._iterable:
                    yield item
                    self.update(1)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

        def __getattr__(self, _name: str):
            return lambda *a, **kw: None

        @classmethod
        def get_lock(cls):
            if not hasattr(cls, "_lock"):
                cls._lock = threading.RLock()
            return cls._lock

        @classmethod
        def set_lock(cls, new_lock):
            cls._lock = new_lock

    return _SilentTqdm
