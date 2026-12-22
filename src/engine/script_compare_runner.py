#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: script_compare_runner.py
ROLE: Permanent Isolated Subprocess Runner for Script Comparison
DESCRIPTION:
Replaces the legacy on-the-fly temp-script generator (`compare_*_runner.py`).
Invoked by AudioEngine via `[python_exec, runner_path, "--config", cfg_json]`
so heavy script alignment never contends with the Qt GUI GIL and never writes
executable Python scripts into temp folders (avoiding Windows antivirus blocks).
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def _ensure_src_on_path() -> None:
    src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BadWords script comparison runner")
    parser.add_argument("--config", required=True, help="Path to UTF-8 JSON config file")
    args = parser.parse_args(argv)

    _ensure_src_on_path()

    try:
        with open(args.config, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        from engine.script_compare import run_script_comparison

        result = run_script_comparison(
            cfg.get("script_text", ""),
            cfg.get("words_data", []),
            mode=cfg.get("mode", "linear"),
            algo_settings=cfg.get("algo_settings") or {},
            audio_path=cfg.get("audio_path") or None,
            lang=cfg.get("lang") or None,
        )

        output_path = cfg["output_json_path"]
        payload = {
            "words_data": list(result),
            "missing_indices": list(getattr(result, "missing_indices", []) or []),
            "alignment_mode": str(getattr(result, "alignment_mode", "linear")),
        }
        tmp_out = f"{output_path}.tmp"
        with open(tmp_out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp_out, output_path)
        return 0
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(f"COMPARE_ERROR: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
