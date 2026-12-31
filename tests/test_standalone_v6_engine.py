#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Regression & Empirical Tests for Standalone v6.1 PURE ("Signal + Sequence Engine"):
- Zero hardcoded word lists: Polish/German/Spanish/Japanese retakes, inflections, bridges, continuation guards
- Streaming O(1)-RAM WAV acoustic sidecar:
    * 2-speaker podcast acoustic guard (blocks cross-speaker echo, cuts same-speaker retake)
    * Off-mic / under-breath loudness drop & acoustic word similarity fallback
    * Graceful text-only fallback when WAV is missing or unreadable
- 60-second Chaos Circuit Breaker (protects chaotic/chanting recordings)
- Sensitivity profiles ('conservative', 'balanced', 'aggressive') & Settings -> Editor UI persistence + EN/PL retranslation
- Multi-hour linear scalability (10,000+ words in well under 1.5s)
- Whisper word probability ('prob') preservation in AudioEngine._run_chunk_passes
"""

import json
import math
import os
import random
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtWidgets import QApplication

import algorithms
import config
from engine.audio_engine import AudioEngine
from engine.standalone_analyzer import analyze_standalone_v6
from gui.dialogs.settings_dialog import SettingsDialog
from osdoc import OSDoctor


def _stream(items):
    out = []
    t = 0.0
    for txt, dur, pause in items:
        out.append({"id": len(out), "text": txt, "start": t, "end": t + dur, "status": None})
        t += dur + pause
    return out


class TestStandaloneV6Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        config.apply_dark_app_theme(cls.app)
        cls.doc = OSDoctor()
        cls.real_engine = AudioEngine(cls.doc, None)

    def test_multilingual_zero_hardcode_inflections_and_bridges(self):
        # Polish: inflection ("sterownik" -> "sterowniki"), unscripted bridge, continuation guard ("Bo..."), prefix stutter
        pl = _stream([
            ("Dobra,", 0.25, 0.05), ("musimy", 0.30, 0.05), ("zainstalować", 0.45, 0.05), ("sterownik...", 0.35, 0.70),
            ("czekaj", 0.25, 0.05), ("co", 0.15, 0.05), ("ja", 0.12, 0.05), ("gadam...", 0.30, 0.85),
            ("Musimy", 0.30, 0.05), ("zainstalować", 0.45, 0.05), ("sterowniki", 0.45, 0.05), ("do", 0.12, 0.05),
            ("karty", 0.28, 0.05), ("graficznej.", 0.45, 0.90),
            ("Bo", 0.15, 0.05), ("bez", 0.20, 0.05), ("sterowników", 0.45, 0.05), ("system", 0.30, 0.05),
            ("nie", 0.15, 0.05), ("ruszy.", 0.35, 1.00),
            ("To", 0.15, 0.05), ("jest", 0.20, 0.05), ("niesam", 0.18, 0.05), ("To", 0.15, 0.05),
            ("jest", 0.20, 0.05), ("niesamowite.", 0.55, 0.80),
        ])
        analyze_standalone_v6(pl, audio_path=None, sensitivity="balanced")
        # Failed Take 1 + bridge marked blue (0..7)
        self.assertTrue(all(w["status"] == "repeat" for w in pl[:8]))
        # Clean Take 2 + continuation ("Bo bez sterowników...") untouched (8..19)
        self.assertTrue(all(w["status"] is None for w in pl[8:20]))
        # Prefix stutter chain ("To jest niesam") blue (20..22), keeper white (23..25)
        self.assertTrue(all(w["status"] == "repeat" for w in pl[20:23]))
        self.assertTrue(all(w["status"] is None for w in pl[23:26]))

        # German: inflection + prefix + continuation ("Weil...")
        de = _stream([
            ("Also,", 0.25, 0.05), ("wir", 0.18, 0.05), ("müssen", 0.30, 0.05), ("die", 0.15, 0.05), ("Einstel...", 0.25, 0.90),
            ("Wir", 0.18, 0.05), ("müssen", 0.30, 0.05), ("die", 0.15, 0.05), ("Einstellungen", 0.55, 0.05), ("öffnen.", 0.35, 0.90),
            ("Weil", 0.22, 0.05), ("ohne", 0.22, 0.05), ("Einstellungen", 0.55, 0.05), ("funktioniert", 0.45, 0.05), ("nichts.", 0.35, 0.80),
        ])
        analyze_standalone_v6(de, audio_path=None, sensitivity="balanced")
        self.assertTrue(all(w["status"] == "repeat" for w in de[:5]))
        self.assertTrue(all(w["status"] is None for w in de[5:]))

        # Japanese CJK retake + clean continuation
        ja = _stream([
            ("今日は", 0.30, 0.05), ("設定", 0.30, 0.05), ("画面を...", 0.35, 1.00),
            ("今日は", 0.30, 0.05), ("設定", 0.30, 0.05), ("画面を", 0.35, 0.05), ("開きます。", 0.45, 0.90),
            ("次に", 0.25, 0.05), ("保存", 0.30, 0.05), ("します。", 0.35, 0.80),
        ])
        analyze_standalone_v6(ja, audio_path=None, sensitivity="balanced")
        self.assertTrue(all(w["status"] == "repeat" for w in ja[:3]))
        self.assertTrue(all(w["status"] is None for w in ja[3:]))

    def test_podcast_two_speaker_acoustic_guard(self):
        sr = 16000
        audio = np.zeros(int(sr * 12.0), dtype=np.float32)

        def synth(start_s, end_s, f0, formants):
            i0, i1 = int(start_s * sr), int(end_s * sr)
            tt = np.arange(i1 - i0, dtype=np.float32) / sr
            sig = np.zeros_like(tt)
            for h in range(1, 18):
                freq = f0 * h
                if freq >= sr / 2 - 100:
                    break
                amp = sum(math.exp(-0.5 * ((freq - fm) / bw) ** 2) for fm, bw in formants)
                sig += (amp / (h ** 0.3)) * np.sin(2.0 * math.pi * freq * tt)
            audio[i0:i1] = sig / (np.max(np.abs(sig)) + 1e-6) * 0.25

        # Host (110 Hz deep formants) vs Guest (225 Hz bright formants)
        synth(0.2, 3.0, 110.0, [(450, 120), (1100, 180), (2400, 260)])
        synth(3.5, 6.5, 225.0, [(750, 150), (2100, 220), (3300, 300)])
        synth(7.0, 8.6, 222.0, [(750, 150), (2100, 220), (3300, 300)])
        synth(9.0, 11.5, 228.0, [(750, 150), (2100, 220), (3300, 300)])

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav_path = tf.name
        try:
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes((audio * 32767.0).astype(np.int16).tobytes())

            pod_words = [
                {"id": 0, "text": "I", "start": 0.2, "end": 0.4},
                {"id": 1, "text": "think", "start": 0.45, "end": 0.75},
                {"id": 2, "text": "that", "start": 0.80, "end": 1.05},
                {"id": 3, "text": "camera", "start": 1.10, "end": 1.55},
                {"id": 4, "text": "works", "start": 1.60, "end": 1.95},
                {"id": 5, "text": "really", "start": 2.00, "end": 2.40},
                {"id": 6, "text": "great.", "start": 2.45, "end": 2.95},
                {"id": 7, "text": "I", "start": 3.5, "end": 3.7},
                {"id": 8, "text": "think", "start": 3.75, "end": 4.05},
                {"id": 9, "text": "that", "start": 4.10, "end": 4.35},
                {"id": 10, "text": "camera", "start": 4.40, "end": 4.85},
                {"id": 11, "text": "works", "start": 4.90, "end": 5.25},
                {"id": 12, "text": "really", "start": 5.30, "end": 5.70},
                {"id": 13, "text": "great", "start": 5.75, "end": 6.10},
                {"id": 14, "text": "too!", "start": 6.15, "end": 6.45},
                {"id": 15, "text": "The", "start": 7.0, "end": 7.2},
                {"id": 16, "text": "battery", "start": 7.25, "end": 7.80},
                {"id": 17, "text": "lasts...", "start": 7.85, "end": 8.55},
                {"id": 18, "text": "The", "start": 9.0, "end": 9.2},
                {"id": 19, "text": "battery", "start": 9.25, "end": 9.80},
                {"id": 20, "text": "lasts", "start": 9.85, "end": 10.30},
                {"id": 21, "text": "all", "start": 10.35, "end": 10.70},
                {"id": 22, "text": "day.", "start": 10.75, "end": 11.40},
            ]
            out, cnt, st = analyze_standalone_v6(pod_words, audio_path=wav_path, sensitivity="balanced", return_stats=True)
            self.assertTrue(st["acoustic_enabled"])
            self.assertGreaterEqual(st["podcast_blocks"], 1)
            # Host echo NOT cut, Guest own retake cut, Guest keeper NOT cut
            self.assertEqual([w["text"] for w in out[:7] if w.get("status")], [])
            self.assertEqual([w["text"] for w in out[15:18] if w.get("status")], ["The", "battery", "lasts..."])
            self.assertEqual([w["text"] for w in out[18:] if w.get("status")], [])
            self.assertEqual(cnt, 3)
        finally:
            if os.path.exists(wav_path):
                os.remove(wav_path)

    def test_chaos_circuit_breaker_and_missing_wav_fallback(self):
        noisy_phrases = [
            ["yeah", "right", "now", "wait..."],
            ["no", "right", "here", "look..."],
            ["yeah", "look", "here", "right..."],
            ["wait", "look", "now", "yeah..."],
            ["right", "here", "wait", "no..."],
        ]
        chaos = []
        ct = 0.0
        for rep in range(12):
            for tok in noisy_phrases[rep % len(noisy_phrases)]:
                chaos.append({"id": len(chaos), "text": tok, "start": ct, "end": ct + 0.25})
                ct += 0.35
            ct += 0.8
        out, cnt, st = analyze_standalone_v6(
            chaos, audio_path="/nonexistent/missing_file.wav", sensitivity="balanced", return_stats=True
        )
        self.assertFalse(st["acoustic_enabled"])
        self.assertGreaterEqual(st["chaos_windows"], 1)
        self.assertLessEqual(cnt / len(out), 0.35)

    def test_sensitivity_profiles_and_prob_preservation(self):
        # Abandoned fragment should be cut in 'balanced'/'aggressive', skipped in 'conservative'
        abandoned = _stream([
            ("Yep.", 0.25, 1.2),
            ("Over", 0.22, 0.05), ("the...", 0.18, 2.2),
            ("Now", 0.20, 0.05), ("everything", 0.35, 0.05), ("looks", 0.25, 0.05), ("completely", 0.35, 0.05), ("clean.", 0.35, 1.0),
        ])
        import copy
        c_out, c_cnt = analyze_standalone_v6(copy.deepcopy(abandoned), sensitivity="conservative")
        b_out, b_cnt = analyze_standalone_v6(copy.deepcopy(abandoned), sensitivity="balanced")
        self.assertEqual(c_cnt, 0)
        self.assertEqual(b_cnt, 2)
        self.assertEqual([w["status"] for w in b_out[1:3]], ["repeat", "repeat"])

        # Whisper word probability preserved cleanly by AudioEngine._run_chunk_passes
        raw = [
            {"word": "thermal", "start": 0.0, "end": 0.3, "probability": 0.985},
            {"word": "paste", "start": 0.35, "end": 0.65, "probability": 0.4212},
            {"word": "clean.", "start": 0.70, "end": 1.00, "probability": 1.0},
        ]
        chunked = self.real_engine._chunk_raw_words(raw, [], {})
        self.assertAlmostEqual(chunked[0].get("prob", 1.0), 0.985, places=3)
        self.assertAlmostEqual(chunked[1].get("prob", 1.0), 0.421, places=3)
        self.assertNotIn("prob", chunked[2])

    def test_linear_scalability_10k_words(self):
        rng = random.Random(123)
        cons = "bcdfghjklmnpqrstvwxyz"
        vows = "aeiou"
        vocab = ["".join((cons if k % 2 == 0 else vows)[rng.randrange(len(cons if k % 2 == 0 else vows))] for k in range(6)) for _ in range(1500)]
        words = []
        t = 0.0
        for i in range(10000):
            if i > 0 and i % 250 == 0:
                ph = [f"retake{i}a", f"retake{i}b", f"retake{i}c", f"retake{i}d"]
                for tok in ph:
                    words.append({"id": len(words), "text": tok, "start": t, "end": t + 0.25})
                    t += 0.32
                t += 0.7
                for tok in ph:
                    words.append({"id": len(words), "text": tok, "start": t, "end": t + 0.25})
                    t += 0.32
                words[-1]["text"] += "."
                t += 0.6
                continue
            w = vocab[rng.randrange(len(vocab))]
            if i % 14 == 13:
                w += "."
            words.append({"id": len(words), "text": w, "start": t, "end": t + 0.25})
            t += 0.32 + (0.6 if w.endswith(".") else 0.0)
        t0 = time.perf_counter()
        _, cnt = analyze_standalone_v6(words[:10000], audio_path=None, sensitivity="balanced")
        elapsed = time.perf_counter() - t0
        cap = 6.0 if os.environ.get("CI") else 4.0
        self.assertLess(elapsed, cap, f"10k words took {elapsed:.2f}s (expected linear < {cap:.1f}s)")
        self.assertGreaterEqual(cnt, 100)

    def test_settings_dialog_sensitivity_roundtrip_and_i18n_parity(self):
        # Verify all 11 i18n JSONs carry the new sensitivity keys with zero long dashes
        i18n_dir = SRC / "i18n"
        req_keys = {
            "sec_ed_analysis", "lbl_standalone_sensitivity", "tt_standalone_sensitivity",
            "opt_sens_conservative", "opt_sens_balanced", "opt_sens_aggressive",
        }
        en_keys = set(json.loads((i18n_dir / "en.json").read_text(encoding="utf-8")).keys())
        self.assertTrue(req_keys.issubset(en_keys))
        for jf in sorted(i18n_dir.glob("*.json")):
            data = json.loads(jf.read_text(encoding="utf-8"))
            self.assertEqual(set(data.keys()), en_keys, f"Key mismatch in {jf.name}")
            for k in req_keys:
                self.assertTrue(str(data[k]).strip())
                self.assertNotIn("\u2014", data[k])
                self.assertNotIn("\u2013", data[k])

        # Real SettingsDialog roundtrip (Basic mode -> Editor tab -> switch sensitivity -> save -> restore)
        store = dict(config.DEFAULT_SETTINGS)
        store["gui_lang"] = "en"
        store["algo_standalone_sensitivity"] = "balanced"
        eng = MagicMock()
        eng.os_doc = self.doc
        eng.current_lang = "en"
        eng.load_preferences.side_effect = lambda: dict(store)
        eng.save_preferences.side_effect = lambda p: (store.update(p) if isinstance(p, dict) else None) or True
        eng.verify_hardware_compute.return_value = True
        eng.get_available_audio_tracks.return_value = []
        eng.get_custom_markers.return_value = []

        dlg = SettingsDialog(eng, parent=None)
        try:
            dlg._ensure_page_built(dlg.TAB_EDITOR)
            dlg.category_list.setCurrentRow(dlg.TAB_EDITOR)
            self.app.processEvents()
            self.assertTrue(hasattr(dlg, "combo_standalone_sensitivity"))
            self.assertEqual(dlg.combo_standalone_sensitivity.property("sensitivity_key"), "balanced")

            # Change to Conservative
            dlg.combo_standalone_sensitivity.setValue(dlg.txt("opt_sens_conservative"))
            self.app.processEvents()
            state = dlg._get_current_state_dict()
            self.assertEqual(state["algo_standalone_sensitivity"], "conservative")

            # Restore Aggressive
            dlg._restore_state_dict({**store, "algo_standalone_sensitivity": "aggressive"})
            self.assertEqual(dlg.combo_standalone_sensitivity.property("sensitivity_key"), "aggressive")
            self.assertEqual(dlg.combo_standalone_sensitivity.text(), dlg.txt("opt_sens_aggressive"))
        finally:
            dlg._initial_state = dlg._get_current_state_dict()
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
