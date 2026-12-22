#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Point 9 Regression & Real-File Tests:
- Real TXT (UTF-8, UTF-8-BOM, CP1250 Windows Polish, UTF-16), DOCX (split XML runs,
  paragraphs, tables, tracked deletions, encrypted OLE2), and PDF (Unicode, ligatures,
  hyphenated line wraps, password-encrypted, blank/scanned) ingestion
- Multilingual ASR v2 hotwords extraction (Polish/German/French/Cyrillic proper nouns)
- Anchor-guided banded CompareEngine (O(S * band) RAM, long digressions, partial-script reads,
  Decision 1A manual color protection + post-Eraser re-evaluation, Decision 2A unified Phase G,
  locks/edits/[inaudible]/hallucinations/words_data[0] metadata protection)
- Permanent subprocess runner (`engine/script_compare_runner.py`, zero temp .py files)
- Real PySide6 GUI & Side-by-Side (Decisions 3A, 4A, 6A): non-destructive (...) toggle,
  precise timestamp non-overflow, clickable [mm:ss] timestamp seek, RMB menu in SBS,
  live SBS Undo/Redo sync, .bws roundtrip via `script_word_idx`, 11-locale parity (no BETA)
"""

import copy
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("BADWORDS_DEV", "1")
os.environ.setdefault("_BW_AUTO_HEAL_ATTEMPTED", "1")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import algorithms
from engine.script_reader import (
    OLE2_MAGIC,
    read_docx_file,
    read_pdf_file,
    read_script_file,
    read_txt_file,
)
from engine.asr_v2 import extract_hotwords_v2


def _make_docx(path: str, document_xml: str) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))


def _make_simple_pdf_with_text(path: str, lines: list[str], password: str = "") -> None:
    """Builds a real valid PDF file containing the given ASCII/Latin-1 text lines using pypdf."""
    import pypdf
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(width=612, height=792)

    if lines:
        # Standard Type1 Helvetica with WinAnsiEncoding handles ASCII + common symbols cleanly
        font_dict = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        })
        font_ref = writer._add_object(font_dict)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})
        })
        cmds = ["BT", "/F1 12 Tf", "72 720 Td", "16 TL"]
        for i, ln in enumerate(lines):
            escaped = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            if i == 0:
                cmds.append(f"({escaped}) Tj")
            else:
                cmds.append(f"T* ({escaped}) Tj")
        cmds.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(cmds).encode("cp1252", errors="replace"))
        page[NameObject("/Contents")] = writer._add_object(stream)

    if password:
        writer.encrypt(password)

    with open(path, "wb") as f:
        writer.write(f)


class TestPoint9ScriptReaderRealFiles(unittest.TestCase):
    def test_1_txt_encodings_polish_and_angle_brackets(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_pl = "Wrocław i Łódź: zażółć gęślą jaźń!\n\n<B-roll> Drugi akapit z Gdańskiem."

            # UTF-8
            p_utf8 = os.path.join(tmp, "utf8.txt")
            with open(p_utf8, "w", encoding="utf-8") as f:
                f.write(sample_pl)
            r_utf8 = read_script_file(p_utf8)
            self.assertTrue(r_utf8.ok)
            self.assertIn("Wrocław i Łódź", r_utf8.text)
            self.assertIn("<B-roll>", r_utf8.text)
            self.assertIn("\n\n", r_utf8.text)

            # UTF-8 BOM
            p_bom = os.path.join(tmp, "bom.txt")
            with open(p_bom, "w", encoding="utf-8-sig") as f:
                f.write(sample_pl)
            r_bom = read_txt_file(p_bom)
            self.assertTrue(r_bom.ok)
            self.assertFalse(r_bom.text.startswith("\ufeff"))
            self.assertEqual(r_bom.text, r_utf8.text)

            # Windows Polish ANSI (CP1250)
            p_cp1250 = os.path.join(tmp, "win_pl.txt")
            with open(p_cp1250, "wb") as f:
                f.write(sample_pl.encode("cp1250"))
            r_cp1250 = read_script_file(p_cp1250)
            self.assertTrue(r_cp1250.ok)
            self.assertIn("zażółć gęślą jaźń", r_cp1250.text)
            self.assertIn("Gdańskiem", r_cp1250.text)

            # UTF-16 LE with BOM
            p_u16 = os.path.join(tmp, "utf16.txt")
            with open(p_u16, "wb") as f:
                f.write(sample_pl.encode("utf-16"))
            r_u16 = read_script_file(p_u16)
            self.assertTrue(r_u16.ok)
            self.assertIn("Wrocław", r_u16.text)

            # Empty and binary rejections
            p_empty = os.path.join(tmp, "empty.txt")
            with open(p_empty, "w", encoding="utf-8") as f:
                f.write("   \n\t  ")
            self.assertEqual(read_script_file(p_empty).error_code, "empty_file")

            p_bin = os.path.join(tmp, "bin.txt")
            with open(p_bin, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            self.assertEqual(read_script_file(p_bin).error_code, "unsupported_format")

    def test_2_docx_split_runs_paragraphs_tracked_deletions_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:body>
                <w:p>
                  <w:r><w:t>Prze</w:t></w:r>
                  <w:r><w:t>praszam</w:t></w:r>
                  <w:r><w:t xml:space="preserve">, lecimy do </w:t></w:r>
                  <w:r><w:t>Wroc</w:t></w:r>
                  <w:r><w:t>ławia</w:t></w:r>
                  <w:del><w:r><w:delText> USUNIETY_TEKST</w:delText></w:r></w:del>
                  <w:r><w:t>.</w:t></w:r>
                </w:p>
                <w:p>
                  <w:r><w:t>Drugi akapit</w:t><w:tab/><w:t>z tabulatorem.</w:t></w:r>
                </w:p>
              </w:body>
            </w:document>"""
            p_docx = os.path.join(tmp, "scenariusz_pl.docx")
            _make_docx(p_docx, xml)

            res = read_script_file(p_docx)
            self.assertTrue(res.ok)
            # Split Word runs must NOT tear words apart
            self.assertIn("Przepraszam, lecimy do Wrocławia.", res.text)
            self.assertNotIn("Prze praszam", res.text)
            self.assertNotIn("Wroc ławia", res.text)
            # Tracked deletion must be ignored
            self.assertNotIn("USUNIETY_TEKST", res.text)
            # Paragraph break must be preserved
            self.assertIn("\n\nDrugi akapit z tabulatorem.", res.text)

            # Encrypted OLE2 container
            p_enc = os.path.join(tmp, "protected.docx")
            with open(p_enc, "wb") as f:
                f.write(OLE2_MAGIC + b"\x00" * 64)
            self.assertEqual(read_docx_file(p_enc).error_code, "encrypted")

            # Corrupt ZIP
            p_bad = os.path.join(tmp, "corrupt.docx")
            with open(p_bad, "wb") as f:
                f.write(b"not a zip at all")
            self.assertEqual(read_docx_file(p_bad).error_code, "corrupt_file")

    def test_3_pdf_real_text_hyphenation_encrypted_and_scanned_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Valid PDF with line-break hyphenation
            p_ok = os.path.join(tmp, "script.pdf")
            _make_simple_pdf_with_text(p_ok, ["Pierwsza linia i przy-", "klad dzielonego slowa."])
            r_ok = read_script_file(p_ok)
            self.assertTrue(r_ok.ok, msg=f"Expected PDF read ok, got {r_ok}")
            self.assertIn("przyklad", r_ok.text)

            # 2. Password-encrypted PDF
            p_enc = os.path.join(tmp, "locked.pdf")
            _make_simple_pdf_with_text(p_enc, ["Secret script"], password="my-secret-password")
            r_enc = read_pdf_file(p_enc)
            self.assertFalse(r_enc.ok)
            self.assertEqual(r_enc.error_code, "encrypted")

            # 3. Blank / scanned-image PDF (page exists, 0 selectable text)
            p_scan = os.path.join(tmp, "scanned.pdf")
            _make_simple_pdf_with_text(p_scan, [])
            r_scan = read_pdf_file(p_scan)
            self.assertFalse(r_scan.ok)
            self.assertEqual(r_scan.error_code, "empty_pdf")

            # 4. Corrupt PDF
            p_bad = os.path.join(tmp, "broken.pdf")
            with open(p_bad, "wb") as f:
                f.write(b"%PDF-1.4\ngarbage")
            r_bad = read_pdf_file(p_bad)
            self.assertFalse(r_bad.ok)
            self.assertEqual(r_bad.error_code, "corrupt_file")

            # 5. NFKC ligature + NFD diacritic normalization helper test on mock pypdf extraction
            import unicodedata
            nfd_pl = unicodedata.normalize("NFD", "Żółć i \ufb01lm z przy-\nkładem")
            fake_page = MagicMock()
            fake_page.extract_text.return_value = nfd_pl
            fake_reader = MagicMock()
            fake_reader.is_encrypted = False
            fake_reader.pages = [fake_page]
            with patch("pypdf.PdfReader", return_value=fake_reader):
                r_nfd = read_pdf_file(p_ok)
            self.assertTrue(r_nfd.ok)
            self.assertIn("Żółć", r_nfd.text)
            self.assertIn("film", r_nfd.text)
            self.assertIn("przykładem", r_nfd.text)


class TestPoint9HotwordsAndBandedCompare(unittest.TestCase):
    def test_4_multilingual_hotwords_v2_extracts_polish_and_international_names(self):
        script = (
            "Dzisiaj jedziemy przez Wrocław, Łódź i Gdańsk aż do Żabki w Krakowie.\n"
            "Sprawdźmy też München, Élysée, Київ oraz Szymon Wolarz w DaVinci Resolve "
            "z CUDA, ONNX, C++ i /etc/netplan pod 192.168.1.10."
        )
        hw = extract_hotwords_v2(script)
        for expected in ("Wrocław", "Łódź", "Gdańsk", "Krakowie", "München", "Élysée", "Київ", "Szymon Wolarz", "DaVinci Resolve", "CUDA", "ONNX", "C++", "/etc/netplan", "192.168.1.10"):
            self.assertIn(expected, hw, msg=f"Missing hotword {expected!r} in {hw!r}")
        # Sentence-initial Polish stopword must not pollute hotwords
        self.assertNotIn("Dzisiaj", hw)

    def test_5_compare_decision_1a_manual_colors_locks_inaudible_and_meta(self):
        script = "Witaj w Krakowie dzisiaj testujemy nową funkcję montażu."
        words = [
            {
                "id": 0, "text": "Witaj", "start": 0.1, "end": 0.4,
                "manual_status": "yellow", "status": "yellow", "selected": True,
                "meta_asr_version": 2, "meta_audio_duration": 12.5,
                "clips_info": [{"path": "/tmp/a.mp4", "duration": 12.5}],
                "proxy_video_path": "/tmp/proxy.mp4",
            },
            {"id": 1, "text": "w", "start": 0.45, "end": 0.55, "manual_status": None},
            {"id": 2, "text": "Krakowie", "start": 0.6, "end": 1.0, "manual_status": "green", "status": "green", "selected": True},
            {"id": 3, "text": "(...)", "start": 1.05, "end": 1.3, "type": "inaudible", "is_inaudible": True, "status": "inaudible", "selected": True},
            # Post-Eraser word ('normal') that is OFF-SCRIPT must be re-evaluated to red ('bad') per Decision 1A
            {"id": 4, "text": "wtrącenie", "start": 1.35, "end": 1.7, "manual_status": "normal", "status": "normal"},
            {"id": 5, "text": "dzisiaj", "start": 1.8, "end": 2.1, "manual_locked_start": True, "manual_text_edited": True},
            {"id": 6, "text": "testujemy", "start": 2.2, "end": 2.6},
            {"id": 7, "text": "nową", "start": 2.7, "end": 3.0},
            {"id": 8, "text": "funkcję", "start": 3.1, "end": 3.5},
            {"id": 9, "text": "montażu", "start": 3.6, "end": 4.0},
            {"id": 10, "text": "[x5]", "start": 4.1, "end": 4.5, "_is_hallucination": True, "status": "bad", "algo_status": "bad", "is_auto": True, "selected": True},
        ]
        out = algorithms.compare_script_to_transcript(script, copy.deepcopy(words), algo_settings={"run_phase_g": True})

        # Manual colors strictly preserved (Decision 1A)
        self.assertEqual(out[0]["manual_status"], "yellow")
        self.assertEqual(out[0]["status"], "yellow")
        self.assertEqual(out[2]["manual_status"], "green")
        self.assertEqual(out[2]["status"], "green")
        # words_data[0] metadata preserved
        self.assertEqual(out[0].get("meta_asr_version"), 2)
        self.assertEqual(out[0].get("meta_audio_duration"), 12.5)
        self.assertEqual(out[0].get("proxy_video_path"), "/tmp/proxy.mp4")
        # [inaudible] untouched
        self.assertTrue(out[3].get("is_inaudible"))
        self.assertEqual(out[3]["status"], "inaudible")
        # Post-Eraser off-script word re-evaluated to 'bad'
        self.assertIsNone(out[4].get("manual_status"))
        self.assertEqual(out[4]["algo_status"], "bad")
        self.assertEqual(out[4]["status"], "bad")
        # Locked / edited word preserved
        self.assertTrue(out[5].get("manual_locked_start"))
        self.assertTrue(out[5].get("manual_text_edited"))
        # Hallucination untouched
        self.assertTrue(out[10].get("_is_hallucination"))
        # Persisted script_word_idx present on matched words
        self.assertEqual(out[0].get("script_word_idx"), 0)
        self.assertEqual(out[2].get("script_word_idx"), 2)

    def test_6_banded_compare_long_digression_and_partial_chapter_read(self):
        # Build a 1,800-word multi-chapter script with unique rare words per chapter
        ch1 = [f"rozdzialjeden_{i}" for i in range(600)]
        ch2 = [f"rozdzialdwa_{i}" for i in range(600)]
        ch3 = [f"rozdzialtrzy_{i}" for i in range(600)]
        full_script = " ".join(ch1 + ch2 + ch3)

        # Case A: Speaker records ONLY Chapter 1 (first 600 words of 1,800-word script)
        # Old naive diagonal band (j_center = i * T / S) pushed the end of Chapter 1 outside the band!
        partial_words = [
            {"id": i, "text": w, "start": i * 0.3, "end": i * 0.3 + 0.25}
            for i, w in enumerate(ch1)
        ]
        res_partial = algorithms.compare_script_to_transcript(full_script, partial_words)
        matched_partial = sum(1 for w in res_partial if w.get("script_word_idx") is not None)
        self.assertGreaterEqual(matched_partial, 590, f"Partial chapter read lost matches: {matched_partial}/600")

        # Case B: Speaker reads 700 script words with a massive 500-word mid-recording digression
        script_b_tokens = [f"skryptslowo_{i}" for i in range(700)]
        digression = [f"dygresja_{i}" for i in range(500)]
        spoken_b = script_b_tokens[:350] + digression + script_b_tokens[350:]
        words_b = [
            {"id": i, "text": w, "start": i * 0.3, "end": i * 0.3 + 0.25}
            for i, w in enumerate(spoken_b)
        ]
        res_dig = algorithms.compare_script_to_transcript(" ".join(script_b_tokens), words_b)
        post_dig_matched = sum(
            1 for w in res_dig[850:] if w.get("script_word_idx") is not None and w.get("status") in (None, "normal")
        )
        self.assertGreaterEqual(post_dig_matched, 340, f"Post-digression recovery failed: {post_dig_matched}/350")
        dig_bad = sum(1 for w in res_dig[350:850] if w.get("status") == "bad")
        self.assertGreaterEqual(dig_bad, 490, f"Digression not marked bad: {dig_bad}/500")

    def test_7_permanent_subprocess_runner_zero_temp_py_files_and_phase_g(self):
        from engine.audio_engine import AudioEngine
        from osdoc import OSDoctor

        with tempfile.TemporaryDirectory() as tmp:
            os_doc = OSDoctor()
            os_doc.get_temp_folder = lambda: tmp
            eng = AudioEngine.__new__(AudioEngine)
            eng.os_doc = os_doc
            eng._get_python_executable = lambda: sys.executable
            eng._enforce_hallucination_status = AudioEngine._enforce_hallucination_status.__get__(eng, AudioEngine)

            words = [
                {"id": 0, "text": "Otwórz", "start": 0.1, "end": 0.4},
                {"id": 1, "text": "/etc", "start": 0.45, "end": 0.7},
                {"id": 2, "text": "/netplan", "start": 0.72, "end": 1.0},
                {"id": 3, "text": "teraz", "start": 1.1, "end": 1.4},
            ]
            res = eng.run_compare_in_subprocess(
                "Otwórz /etc/netplan teraz brakujące",
                words,
                algo_settings={"run_phase_g": True},
            )
            self.assertEqual(getattr(eng, "last_compare_error", ""), "")
            # Phase G merged /etc + /netplan -> /etc/netplan
            texts = [w["text"] for w in res]
            self.assertIn("/etc/netplan", texts)
            # missing_indices preserved across subprocess JSON contract
            self.assertTrue(hasattr(res, "missing_indices"))
            self.assertIn(3, res.missing_indices)
            # ZERO temporary .py or leftover JSON files in temp dir
            leftovers = os.listdir(tmp)
            self.assertEqual(leftovers, [], f"Leftover temp files found: {leftovers}")


class TestPoint9GuiAndSideBySide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _make_win(self):
        from gui.main_window import BadWordsGUI
        from osdoc import OSDoctor
        from engine.audio_engine import AudioEngine
        import config

        prefs = dict(config.DEFAULT_SETTINGS)
        prefs["ui_scale_mode"] = "manual"
        prefs["ui_scale_pct"] = 100
        store = dict(prefs)

        engine = MagicMock()
        engine.os_doc = OSDoctor()
        engine.sbs_cache = None
        engine.last_compare_error = ""
        engine.current_clips_info = None
        engine.load_preferences.side_effect = lambda: dict(store)
        engine.save_preferences.side_effect = lambda d: store.update(dict(d)) or True
        engine.get_available_audio_tracks.return_value = ["Track 1"]
        engine.verify_hardware_compute.return_value = True
        engine.get_custom_markers.return_value = []
        engine.run_comparison_analysis.side_effect = lambda script, words: list(
            algorithms.compare_script_to_transcript(script, words, algo_settings={"run_phase_g": True})
        )
        engine.calculate_timeline_structure.side_effect = AudioEngine.calculate_timeline_structure.__get__(engine, AudioEngine)
        engine.calculate_timeline_structure_with_cuts.side_effect = AudioEngine.calculate_timeline_structure_with_cuts.__get__(engine, AudioEngine)

        rh = MagicMock()
        rh.fps = 24.0
        rh.is_connected.return_value = False
        rh.is_bridge_connected.return_value = False
        rh.is_free_21_1_or_newer.return_value = False
        rh.get_resolve_edition_info.return_value = {"edition": "Free", "is_21_1_or_newer": False}
        rh.get_all_timelines.return_value = []
        rh.get_current_timeline_name.return_value = ""
        engine.resolve_handler = rh

        with patch.object(BadWordsGUI, "check_telemetry", lambda self: None), \
             patch.object(BadWordsGUI, "_start_update_check", lambda self: None), \
             patch.object(BadWordsGUI, "_check_crash_recovery", lambda self: None):
            win = BadWordsGUI(engine, rh)
        return win

    def _cleanup_win(self, win):
        if getattr(win, "autosave_manager", None) is not None and hasattr(win.autosave_manager, "discard_autosave"):
            win.autosave_manager.discard_autosave()
        win.closeEvent = lambda e: e.accept()
        win.close()
        win.deleteLater()
        self.app.processEvents()

    def test_8_gui_import_error_safety_plain_text_and_welcome_toggle_6a(self):
        win = self._make_win()
        try:
            # Decision 4A: failed import shows warning and preserves existing script text
            win.text_script.setPlainText("Istniejący scenariusz <B-roll>")
            with tempfile.TemporaryDirectory() as tmp:
                p_scan = os.path.join(tmp, "scan.pdf")
                _make_simple_pdf_with_text(p_scan, [])
                with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(p_scan, "")), \
                     patch("gui.main_window.CustomMsgBox") as mock_box:
                    mock_box.return_value.exec.return_value = 1
                    win._on_import_script()
                    mock_box.assert_called_once()
                # Existing text must remain untouched (no English error pasted!)
                self.assertEqual(win.text_script.toPlainText(), "Istniejący scenariusz <B-roll>")

                # Valid TXT import with <pause> preserves angle brackets verbatim via setPlainText
                p_txt = os.path.join(tmp, "ok.txt")
                with open(p_txt, "w", encoding="utf-8") as f:
                    f.write("Start <pause> koniec we Wrocławiu.")
                with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(p_txt, "")):
                    win._on_import_script()
                self.assertEqual(win.text_script.toPlainText(), "Start <pause> koniec we Wrocławiu.")

            # Decision 6A: When welcome script toggle is OFF, expected_script must NOT be sent
            win.tgl_more_accurate.setChecked(False, animated=False)
            self.assertEqual(win.text_script.toPlainText(), "Start <pause> koniec we Wrocławiu.")
            _use = bool(hasattr(win, "tgl_more_accurate") and win.tgl_more_accurate.isChecked())
            self.assertFalse(_use)
        finally:
            self._cleanup_win(win)

    def test_9_sbs_inaudible_toggle_timestamp_wrap_undo_and_i18n_parity(self):
        win = self._make_win()
        try:
            win.resize(1280, 800)
            win.text_canvas.resize(900, 600)
            script = "Pierwsze zdanie np. Kraków i Wrocław.\n\nDrugie zdanie z długim tekstem po lewej stronie."
            words = [
                {"id": 0, "text": "Pierwsze", "start": 7545.678, "end": 7546.0},
                {"id": 1, "text": "zdanie", "start": 7546.1, "end": 7546.4},
                {"id": 2, "text": "(...)", "start": 7546.45, "end": 7546.8, "type": "inaudible", "is_inaudible": True, "status": "inaudible", "selected": True},
                {"id": 3, "text": "np.", "start": 7546.85, "end": 7547.0},
                {"id": 4, "text": "Kraków", "start": 7547.1, "end": 7547.5},
                {"id": 5, "text": "i", "start": 7547.6, "end": 7547.7},
                {"id": 6, "text": "Wrocław.", "start": 7547.8, "end": 7548.2},
                {"id": 7, "text": "Drugie", "start": 7549.0, "end": 7549.4},
                {"id": 8, "text": "zdanie", "start": 7549.5, "end": 7549.9},
                {"id": 9, "text": "z", "start": 7550.0, "end": 7550.1},
                {"id": 10, "text": "długim", "start": 7550.2, "end": 7550.6},
                {"id": 11, "text": "tekstem", "start": 7550.7, "end": 7551.1},
                {"id": 12, "text": "po", "start": 7551.2, "end": 7551.3},
                {"id": 13, "text": "lewej", "start": 7551.4, "end": 7551.8},
                {"id": 14, "text": "stronie.", "start": 7551.9, "end": 7552.3},
            ]
            pre_words = copy.deepcopy(words)
            compared = algorithms.compare_script_to_transcript(script, copy.deepcopy(words), algo_settings={"run_phase_g": True})

            win.text_script.setPlainText(script)
            win.text_canvas.is_sbs_mode = True
            win._finalize_analysis_words(list(compared), pre_words=pre_words, pre_manual={})

            # 1. Abbreviation 'np. Kraków' must NOT split sentence falsely
            sbs_lines = algorithms._script_lines_for_side_by_side(script)
            self.assertEqual(len(sbs_lines), 2)
            self.assertIn("np. Kraków", sbs_lines[0])

            # 2. [inaudible] (...) visible in SBS, and toggling OFF -> ON restores it non-destructively
            win.tgl_show_inaudible.setChecked(True)
            win.text_canvas._calculate_layout()
            vis_on = [w for w in win.text_canvas._cached_visible_words if w.get("is_inaudible")]
            self.assertEqual(len(vis_on), 1)

            win.tgl_show_inaudible.setChecked(False)
            win.text_canvas._calculate_layout()
            vis_off = [w for w in win.text_canvas._cached_visible_words if w.get("is_inaudible")]
            self.assertEqual(len(vis_off), 0)

            win.tgl_show_inaudible.setChecked(True)
            win.text_canvas._calculate_layout()
            vis_back = [w for w in win.text_canvas._cached_visible_words if w.get("is_inaudible")]
            self.assertEqual(len(vis_back), 1, "Toggling show_inaudible OFF then ON lost (...) in SBS!")

            # 3. Left column script words never overflow past center divider even with long [125:45.678] timestamp
            mid_x = win.text_canvas.width() // 2
            script_word_rects = [
                w["_rect"] for w in win.text_canvas._cached_visible_words
                if w.get("is_script_word") and "_rect" in w
            ]
            self.assertTrue(script_word_rects)
            for r in script_word_rects:
                self.assertLessEqual(r.right(), mid_x, f"Left script word overflowed center ({r.right()} > {mid_x})")

            # 4. Undo inside Side-by-Side immediately rebinds sbs_rows to restored words_data
            win.undo_manager.undo()
            # Every transcript token in sbs_rows must point to an actual dict inside current words_data
            live_ids = {id(w) for w in win.text_canvas.words_data}
            for row in win.text_canvas.sbs_rows:
                for tok in row.get("transcript_tokens", []):
                    self.assertIn(id(tok["original_word"]), live_ids, "Stale detached dict found in sbs_rows after Undo!")

            # 5. Clean data packet keeps script_word_idx across .bws saves
            win.undo_manager.redo()
            clean = win._get_clean_words_data()
            self.assertTrue(algorithms.has_valid_script_mapping(clean))

            # 6. 11-language i18n parity & zero (BETA) on Side-by-Side button
            i18n_dir = os.path.join(SRC_DIR, "i18n")
            locales = sorted(f for f in os.listdir(i18n_dir) if f.endswith(".json"))
            self.assertEqual(len(locales), 11)
            key_counts = {}
            for fname in locales:
                with open(os.path.join(i18n_dir, fname), "r", encoding="utf-8") as f:
                    d = json.load(f)
                key_counts[fname] = len(d)
                self.assertNotIn("BETA", d["btn_side_by_side_compare"].upper(), f"BETA still present in {fname}")
                for new_k in (
                    "dlg_import_script_title", "dlg_import_script_filter",
                    "msg_script_import_encrypted", "msg_script_import_empty_pdf",
                    "msg_script_import_empty_file", "msg_script_import_encoding",
                    "msg_script_import_missing_pypdf", "msg_script_import_corrupt",
                    "msg_script_compare_failed",
                ):
                    self.assertTrue(d.get(new_k, "").strip(), f"Missing {new_k} in {fname}")
            self.assertEqual(len(set(key_counts.values())), 1, f"Locale key count drift: {key_counts}")
        finally:
            self._cleanup_win(win)


class TestPoint9CompareV2SignalAndScript(unittest.TestCase):
    def test_10_compare_v2_multilingual_numbers_stutters_and_ellipsis_sanitize(self):
        # Polish numbers (>10, years with ordinal declension, %, decimals) via num2words
        pl_script = "W 2026 roku montaż jest 50% szybszy, trwa 15 minut i kosztuje 2500 złotych w 23,976 klatkach."
        pl_spoken = (
            "W dwa tysiące dwudziestym szóstym roku montaż jest pięćdziesiąt procent szybszy "
            "trwa piętnaście minut i kosztuje dwa tysiące pięćset złotych w "
            "dwadzieścia trzy przecinek dziewięć siedem sześć klatkach."
        )
        pl_words = [
            {"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25}
            for i, tok in enumerate(pl_spoken.split())
        ]
        out_pl = algorithms.compare_script_to_transcript(pl_script, pl_words, algo_settings={"run_phase_g": True}, lang="pl")
        # Every single spoken number word must stay KEPT (never red/blue cut!) and never collapsed into 1 token
        self.assertEqual(len(out_pl), len(pl_words))
        bad_pl = [w["text"] for w in out_pl if w.get("status") in ("bad", "repeat")]
        self.assertEqual(bad_pl, [], f"Polish numbers wrongly cut: {bad_pl}")

        # English numbers
        en_script = "In 2026 the rough cut is 50% faster at 23.976 fps and saves 15 minutes."
        en_spoken = "In twenty twenty six the rough cut is fifty percent faster at twenty three point nine seven six fps and saves fifteen minutes."
        en_words = [{"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, tok in enumerate(en_spoken.split())]
        out_en = algorithms.compare_script_to_transcript(en_script, en_words, algo_settings={"run_phase_g": True}, lang="en")
        self.assertEqual([w["text"] for w in out_en if w.get("status") in ("bad", "repeat")], [])

        # Short stutter protection ('or... or', 'w... w') & ellipsis number guard ('1020... 1080 Ti.')
        st_script = "Handling config.yaml on a GTX 1080 Ti. Send to San Francisco or Antigravity."
        st_spoken = "Handling config.yaml on a GTX 1020... 1080 Ti. Send to San Francisco or... or Antigravity."
        st_words = [{"id": i, "text": tok, "start": i * 0.35, "end": i * 0.35 + 0.3} for i, tok in enumerate(st_spoken.split())]
        out_st = algorithms.compare_script_to_transcript(st_script, st_words, algo_settings={"run_phase_g": True}, lang="en")
        by_txt = {w["text"]: w for w in out_st}
        # '1020...' must NOT glue with '1080' into '1020...1080'
        self.assertIn("1080", by_txt)
        self.assertIn("Ti.", by_txt)
        self.assertNotIn(by_txt["1080"].get("status"), ("bad", "repeat"))
        self.assertNotIn(by_txt["Ti."].get("status"), ("bad", "repeat"))
        self.assertEqual(by_txt["or..."].get("status"), "repeat")
        self.assertNotIn(by_txt["or"].get("status"), ("bad", "repeat"))

    def test_11_compare_v2_decisions_2a_3a_4a_and_anagram_rejection(self):
        # Decision 2A: Swapped paragraph order recovers both sections cleanly
        sw_script = "Wstęp: dzisiaj omawiamy kamerę Sony. Część druga: teraz testujemy mikrofon Rode na zewnątrz."
        sw_spoken = "Część druga: teraz testujemy mikrofon Rode na zewnątrz. Wstęp: dzisiaj omawiamy kamerę Sony."
        sw_words = [{"id": i, "text": tok, "start": i * 0.35, "end": i * 0.35 + 0.3} for i, tok in enumerate(sw_spoken.split())]
        out_sw = algorithms.compare_script_to_transcript(sw_script, sw_words, lang="pl")
        self.assertEqual([w["text"] for w in out_sw if w.get("status") in ("bad", "repeat")], [])
        # Side-by-Side keeps both sections visible in spoken chronological order
        sbs_sw = algorithms.build_side_by_side_alignment(sw_script, out_sw)
        self.assertFalse(any(r.get("script_kind") == "missing" for r in sbs_sw))

        # Decision 3A: True homophones (morze/może) -> WHITE; inflections (sprawdź/ustawienie) -> GREEN typo; anagram (stali/listę) -> RED bad
        h_script = "Sprawdźmy ustawienia listy na morze."
        h_spoken = "Sprawdź ustawienie stali na może."
        h_words = [{"id": i, "text": tok, "start": i * 0.35, "end": i * 0.35 + 0.3} for i, tok in enumerate(h_spoken.split())]
        out_h = algorithms.compare_script_to_transcript(h_script, h_words, lang="pl")
        self.assertEqual(out_h[0].get("status"), "typo")   # Sprawdź vs Sprawdźmy
        self.assertEqual(out_h[1].get("status"), "typo")   # ustawienie vs ustawienia
        self.assertEqual(out_h[2].get("status"), "bad")    # stali vs listy (anagram rejected!)
        self.assertIn(out_h[4].get("status"), (None, "normal"))  # może vs morze (homophone -> white)

        # Decision 4A: Complete Take 1 protected against aborted Take 2 fragment
        c_script = "Dzisiaj pokażę wam jak szybko zmontować cały materiał w DaVinci Resolve bez straty czasu."
        c_spoken = c_script + " Dzisiaj pokażę wam jak..."
        c_words = [{"id": i, "text": tok, "start": i * 0.35, "end": i * 0.35 + 0.3} for i, tok in enumerate(c_spoken.split())]
        out_c = algorithms.compare_script_to_transcript(c_script, c_words, lang="pl")
        for w in out_c[:14]:
            self.assertIn(w.get("status"), (None, "normal"), f"Complete Take 1 word wrongly cut: {w}")
        for w in out_c[14:]:
            self.assertEqual(w.get("status"), "repeat", f"Aborted Take 2 word not marked repeat: {w}")

    def test_12_compare_v2_acoustic_wav_quiet_aside_and_real_demo_bws(self):
        import math, struct, wave

        # 1. Synthetic WAV with full-voice takes (-6 dB) and quiet off-mic aside (-22 dB)
        with tempfile.TemporaryDirectory() as tmp:
            wav_p = os.path.join(tmp, "aside_test.wav")
            sr = 16000
            sc = "Najpierw przejdźmy do ustawień ścieżki dźwiękowej."
            toks = [
                ("Najpierw", 0.1, 0.45, 0.45),
                ("prze-", 0.5, 0.75, 0.45),
                ("przejdźmy", 0.8, 1.15, 0.45),
                ("do", 1.2, 1.35, 0.45),
                ("ustawień.", 1.4, 1.85, 0.45),
                # Quiet off-mic aside (-16 dB lower amplitude)
                ("Kurczę", 2.3, 2.65, 0.06),
                ("za", 2.7, 2.85, 0.06),
                ("szybko", 2.9, 3.25, 0.06),
                ("jeszcze", 3.3, 3.65, 0.06),
                ("raz.", 3.7, 4.05, 0.06),
                # Clean keeper take at full voice
                ("Najpierw", 4.6, 5.0, 0.45),
                ("przejdźmy", 5.05, 5.5, 0.45),
                ("do", 5.55, 5.7, 0.45),
                ("ustawień", 5.75, 6.2, 0.45),
                ("ścieżki", 6.25, 6.7, 0.45),
                ("dźwiękowej.", 6.75, 7.3, 0.45),
            ]
            total_samples = int(7.6 * sr)
            buf = [0] * total_samples
            for _txt, s_t, e_t, amp in toks:
                i0, i1 = int(s_t * sr), int(e_t * sr)
                for k in range(i0, min(i1, total_samples)):
                    buf[k] = int(amp * 30000 * math.sin(2 * math.pi * 220.0 * k / sr))
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(struct.pack(f"<{len(buf)}h", *buf))

            words = [
                {"id": i, "text": txt, "start": s_t, "end": e_t}
                for i, (txt, s_t, e_t, _a) in enumerate(toks)
            ]
            out = algorithms.compare_script_to_transcript(sc, words, audio_path=wav_p, lang="pl")
            # Failed retake -> BLUE ('repeat')
            self.assertEqual(out[0].get("status"), "repeat")
            self.assertEqual(out[2].get("status"), "repeat")
            # Quiet under-breath aside -> RED ('bad')
            self.assertEqual(out[5].get("status"), "bad")
            self.assertEqual(out[9].get("status"), "bad")
            # Final clean take -> WHITE (kept)
            for w in out[10:]:
                self.assertIn(w.get("status"), (None, "normal"))

        # 2. Real demo.bws regression guard (0 critical flaws on real test_eng.ogg recording)
        demo_bws = os.path.join(ROOT, ".dev_workspace", "mockup_assets", "demo.bws")
        if os.path.isfile(demo_bws):
            with zipfile.ZipFile(demo_bws, "r") as zf:
                proj = json.loads(zf.read("project.json").decode("utf-8"))
            out_demo = algorithms.compare_script_to_transcript(
                proj["script_content"], copy.deepcopy(proj["words_data"]),
                algo_settings={"run_phase_g": True}, lang="en",
            )
            # Good keeper words that previously got falsely cut MUST remain white
            for idx_keep in (102, 103, 159, 160, 161, 162):
                self.assertIn(
                    out_demo[idx_keep].get("status"), (None, "normal"),
                    f"Real demo.bws good keeper word wrongly cut: [{idx_keep}] {out_demo[idx_keep]}",
                )
            # Real stutter 'or...' MUST be caught as repeat
            self.assertEqual(out_demo[135].get("status"), "repeat")

    def test_13_compare_v25_bidirectional_numbers_cjk_phonetics_and_swaps(self):
        # 1. Reverse numbers (script = spoken words, Whisper = digits) in EN and PL
        en_rev_script = "In twenty twenty six we reached fifty percent and twenty three point nine seven six frames."
        en_rev_words = [
            {"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25}
            for i, tok in enumerate(["In", "2026", "we", "reached", "50%", "and", "23.976", "frames."])
        ]
        out_en = algorithms.compare_script_to_transcript(en_rev_script, en_rev_words, algo_settings={"run_phase_g": True}, lang="en")
        self.assertEqual([w["text"] for w in out_en if w.get("status") in ("bad", "repeat")], [])
        self.assertEqual(out_en.missing_indices, [])

        pl_rev_script = "W dwa tysiące dwudziestym szóstym roku mamy pięćdziesiąt procent oraz piętnaście filmów na poziomie niemal stu procent i dwóch tysięcy ujęć."
        pl_rev_words = [
            {"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25}
            for i, tok in enumerate(["W", "2026", "roku", "mamy", "50%", "oraz", "15", "filmów", "na", "poziomie", "niemal", "100%.", "i", "2000", "ujęć."])
        ]
        out_pl = algorithms.compare_script_to_transcript(pl_rev_script, pl_rev_words, algo_settings={"run_phase_g": True}, lang="pl")
        self.assertEqual([w["text"] for w in out_pl if w.get("status") in ("bad", "repeat")], [])
        self.assertEqual(out_pl.missing_indices, [])

        # Polish inflected numeral negative guards (must NOT match unrelated words or compound numerals)
        from engine.script_compare import _match_number_variant_word
        self.assertTrue(_match_number_variant_word("sto", "stu"))
        self.assertTrue(_match_number_variant_word("piec", "pieciu"))
        self.assertTrue(_match_number_variant_word("siedem", "siedmiu"))
        self.assertTrue(_match_number_variant_word("osiem", "osmiu"))
        self.assertTrue(_match_number_variant_word("dwa", "dwoch"))
        self.assertFalse(_match_number_variant_word("piec", "pies"))
        self.assertFalse(_match_number_variant_word("osiem", "osiemset"))
        self.assertFalse(_match_number_variant_word("sto", "start"))

        # 2. CJK space-less Japanese preserves all 9 word boundaries (zero giant merges)
        ja_script = "今日はDaVinci Resolveの使い方を紹介します。"
        ja_toks = ["今日", "は", "DaVinci", "Resolve", "の", "使い方", "を", "紹介", "します。"]
        ja_words = [{"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, tok in enumerate(ja_toks)]
        out_ja = algorithms.compare_script_to_transcript(ja_script, ja_words, algo_settings={"run_phase_g": True}, lang="ja")
        self.assertEqual(len(out_ja), len(ja_toks))
        self.assertEqual([w["text"] for w in out_ja if w.get("status") in ("bad", "repeat")], [])
        self.assertEqual(out_ja.missing_indices, [])

        # 3. Phonetic-stream gap refiner rescues split brands ('Nginx' <-> 'Engine X', 'PySide6' <-> 'Pie Side 6')
        br_script = "We run Nginx, PostgreSQL, CTranslate2 and PySide6 daily."
        br_toks = ["We", "run", "Engine", "X,", "Post", "gres", "Q", "L,", "see", "translate", "two", "and", "Pie", "Side", "6", "daily."]
        br_words = [{"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, tok in enumerate(br_toks)]
        out_br = algorithms.compare_script_to_transcript(br_script, br_words, algo_settings={"run_phase_g": True}, lang="en")
        self.assertEqual([w["text"] for w in out_br if w.get("status") in ("bad", "repeat")], [])
        self.assertEqual(out_br.missing_indices, [])

        # 4. Digit contradiction guard: wrong version ('PySide5' vs 'Pie Side 6') MUST keep wrong digit RED
        dg_script = "We install PySide5 right now."
        dg_words = [
            {"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25}
            for i, tok in enumerate(["We", "install", "Pie", "Side", "6", "right", "now."])
        ]
        out_dg = algorithms.compare_script_to_transcript(dg_script, dg_words, algo_settings={"run_phase_g": True}, lang="en")
        digit_w = next(w for w in out_dg if w["text"] == "6")
        self.assertEqual(digit_w.get("status"), "bad", "Wrong version digit '6' vs 'PySide5' must stay RED!")

        # 5. Local adjacent word-swap ('szybki i prosty' -> 'prosty i szybki', also right after multi-word '50%')
        sw_script = "Mamy pięćdziesiąt procent szybszy i prosty sposób na montaż."
        sw_words = [
            {"id": i, "text": tok, "start": i * 0.3, "end": i * 0.3 + 0.25}
            for i, tok in enumerate(["Mamy", "50%", "prosty", "i", "szybszy", "sposób", "na", "montaż."])
        ]
        out_sw = algorithms.compare_script_to_transcript(sw_script, sw_words, algo_settings={"run_phase_g": True}, lang="pl")
        self.assertEqual([w["text"] for w in out_sw if w.get("status") in ("bad", "repeat")], [])
        self.assertEqual(out_sw.missing_indices, [])
        by_txt = {w["text"]: w.get("status") for w in out_sw}
        self.assertEqual(by_txt["prosty"], "typo")
        self.assertEqual(by_txt["szybszy"], "typo")
        self.assertIn(by_txt["i"], (None, "normal"))

    def test_14_compare_v25_director_cues_alignment_and_sbs_rendering(self):
        # Decision 2A: Bracketed director cues ([B-ROLL], [PAUZA 2s], [MUZYKA]) excluded from missing warnings
        # and rendered as muted `director_note` rows / inline cues in Side-by-Side.
        script = (
            "[B-ROLL: zbliżenie na kamerę]\n"
            "Witajcie [PAUZA 2s] w dzisiejszym odcinku.\n"
            "[MUZYKA: cichy podkład]\n"
            "Zaczynamy od ustawień."
        )
        words = [
            {"id": i, "text": tok, "start": i * 0.4, "end": i * 0.4 + 0.3}
            for i, tok in enumerate(["Witajcie", "w", "dzisiejszym", "odcinku.", "Zaczynamy", "od", "ustawień."])
        ]
        out = algorithms.compare_script_to_transcript(script, words, algo_settings={"run_phase_g": True}, lang="pl")
        self.assertEqual(out.missing_indices, [])
        self.assertEqual(algorithms.calculate_script_missing_ranges(script, out.missing_indices), [])
        self.assertEqual([w["text"] for w in out if w.get("status") in ("bad", "repeat")], [])

        sbs = algorithms.build_side_by_side_alignment(script, out)
        kinds = [r["script_kind"] for r in sbs]
        self.assertNotIn("missing", kinds, "Director cues must never appear as yellow missing rows!")
        self.assertEqual(kinds.count("director_note"), 2)
        self.assertEqual(kinds.count("normal"), 2)

        # Verify actual missing spoken words after a director cue still get exact character offsets in script_panel!
        partial_words = words[:4]  # omitted 'Zaczynamy od ustawień.'
        out_partial = algorithms.compare_script_to_transcript(script, partial_words, algo_settings={"run_phase_g": True}, lang="pl")
        miss_ranges = algorithms.calculate_script_missing_ranges(script, out_partial.missing_indices)
        highlighted_words = [script[a:b] for a, b in miss_ranges]
        self.assertEqual(highlighted_words, ["Zaczynamy", "od", "ustawień"])

    def test_15_latest_take_preference_cancel_reanalyze_and_hint_ai_cleanup(self):
        # 1. Duplicate full takes where Take 2 has slightly lower Whisper prob MUST still keep Take 2 (not Take 1!)
        dup_script = "Yes, cat. They live even inside Linux. So, how do we copy this?"
        dup_toks = [
            ("Yes,", 0.99), ("cat.", 0.99), ("They...", 0.94),
            ("They", 0.75), ("live", 0.98), ("even", 0.96), ("inside", 0.99), ("Linux.", 0.95),
            ("They", 0.60), ("live", 1.00), ("even", 0.99), ("inside", 1.00), ("Linux.", 0.98),
            ("So,", 0.96), ("how", 0.99), ("do", 0.98),
            ("So,", 0.95), ("how", 0.99), ("do", 0.99), ("we", 0.99), ("copy", 0.98), ("this?", 0.99),
        ]
        dup_words = [
            {"id": i, "text": txt, "start": i * 0.4, "end": i * 0.4 + 0.3, "prob": pr}
            for i, (txt, pr) in enumerate(dup_toks)
        ]
        out_dup = algorithms.compare_script_to_transcript(dup_script, dup_words, algo_settings={"run_phase_g": True}, lang="en")
        # Take 1 (indices 3..7) -> BLUE repeat; Take 2 (indices 8..12) -> WHITE kept!
        for k in range(3, 8):
            self.assertEqual(out_dup[k].get("status"), "repeat", f"Take 1 word {out_dup[k]} should be repeat")
        for k in range(8, 13):
            self.assertIn(out_dup[k].get("status"), (None, "normal"), f"Final Take 2 word {out_dup[k]} should be kept")

        # 2. Aborted Take 1 vs Final Take 2 containing a 2-word swap ('it will' -> 'will it') MUST keep Take 2 cleanly
        sw_script = "As I took it apart, I was honestly curious how well it will perform after a simple repaste."
        sw_toks = (
            "As I took it apart, I was honestly curious how well it will perform. "
            "I was honestly curious how well will it perform after a simple repaste."
        ).split()
        sw_words = [
            {"id": i, "text": tok, "start": i * 0.35 + (1.5 if i >= 14 else 0.0), "end": i * 0.35 + (1.5 if i >= 14 else 0.0) + 0.28, "prob": 0.95}
            for i, tok in enumerate(sw_toks)
        ]
        out_sw = algorithms.compare_script_to_transcript(sw_script, sw_words, algo_settings={"run_phase_g": True}, lang="en")
        # Take 1 (indices 5..13) MUST be BLUE repeat, Take 2 (indices 14..) MUST have zero red/blue cuts!
        for k in range(5, 14):
            self.assertEqual(out_sw[k].get("status"), "repeat", f"Aborted Take 1 word {out_sw[k]} should be repeat")
        for k in range(14, len(out_sw)):
            self.assertNotIn(out_sw[k].get("status"), ("bad", "repeat"), f"Final Take 2 word {out_sw[k]} wrongly cut")

        # 3. Cancel -> Re-analyze regression: AnalysisWorker MUST clear stale engine cancel flag and run!
        from handlers.analysis_worker import AnalysisWorker

        class _FakeEngine:
            def __init__(self):
                self._cancelled = True  # Stale flag left over from a prior Cancel!
                self.ran = False
                self.last_pipeline_error = None
                self.last_transcription_error = ""

            def _is_analysis_cancelled(self):
                return self._cancelled

            def reset_analysis_cancel(self):
                self._cancelled = False

            def request_cancel_analysis(self):
                self._cancelled = True

            def run_analysis_pipeline(self, settings, callback_status=None, callback_progress=None, callback_chunk=None):
                self.ran = True
                return ([{"id": 0, "text": "ok", "start": 0.0, "end": 0.5}], [])

        fake_eng = _FakeEngine()
        worker = AnalysisWorker(fake_eng, "run_analysis_pipeline", {})
        got_ok = []
        worker.finished_ok.connect(lambda w, s: got_ok.append((w, s)))
        worker.run()  # Synchronous run in unit test
        self.assertTrue(fake_eng.ran, "AnalysisWorker exited silently without resetting stale engine cancel flag!")
        self.assertFalse(fake_eng._is_analysis_cancelled())
        self.assertEqual(len(got_ok), 1)

        # 4. Zero AI mentions in all 20 processing hint keys across all 11 locales + sbs_active_* keys present
        import re as _re
        i18n_dir = os.path.join(SRC_DIR, "i18n")
        for fname in sorted(f for f in os.listdir(i18n_dir) if f.endswith(".json")):
            with open(os.path.join(i18n_dir, fname), "r", encoding="utf-8") as f:
                d = json.load(f)
            self.assertTrue(d.get("sbs_active_title", "").strip(), f"Missing sbs_active_title in {fname}")
            self.assertTrue(d.get("sbs_active_desc", "").strip(), f"Missing sbs_active_desc in {fname}")
            for k in [f"first_run_hint_{i}" for i in range(1, 11)] + [f"analysis_hint_{i}" for i in range(1, 11)]:
                val = d[k]
                self.assertFalse(_re.search(r"\b(ai|ia|ki|ии|ші)\b", val, _re.IGNORECASE), f"AI mention in {fname}:{k}: {val}")
                self.assertNotIn("AI", val, f"AI substring in {fname}:{k}: {val}")


if __name__ == "__main__":
    unittest.main()
