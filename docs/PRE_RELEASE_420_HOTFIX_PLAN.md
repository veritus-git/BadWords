<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# Plan Naprawy Przed Wydaniem BadWords `4.2.0` (`PRE_RELEASE_420_HOTFIX_PLAN.md`)

> **Cel dokumentu (Etap 2 z 3):** Pelna analiza przyczyn zrodlowych dla wszystkich 23 zgloszen przedwydaniowych (`HF-01`..`HF-23`) oraz crash raportu `#017`, podzial na **6 malych, niezaleznych i bezpiecznych sesji naprawczych (`H1` -> `H6`)** z gotowymi mikro-promptami do wklejenia w Etapie 3 - bez naruszania zacementowanych modulow z `docs/CEMENTED.md` (Sekcje 2, 3, 4, 6, 7, 8, 9, 10, 11, 12).
>
> **Jak z tego korzystac (Etap 3):**
> 1. Product Owner zatwierdza lub koryguje 7 ponizszych decyzji (`D1`-`D7`).
> 2. Wybierasz kolejna otwarta sesje (`[ ]`), kopiujesz jej **Mikro-prompt do wklejenia** do swiezego czatu i realizujesz wylacznie ten jeden zakres.
> 3. Po zakonczeniu kazdej sesji agent uruchamia testy automatyczne (oraz PNG / VM gdzie wymagane), aktualizuje `docs/DEV_STATE.md`, odhacza sesje tutaj (`[x]`), synchronizuje `/mnt/dump/BadWords FILES/`, robi commit i `git push all main`.
> 4. Raport `#017` (`raport/open/2026-12-02_017_364d0b19_macos`) naprawiamy w `H1`, a formalnie przenosimy do `raport/resolved/` w `H6` po potwierdzeniu na macOS (lub od razu w `H1` po empirycznej weryfikacji PO).

---

## Decyzje Product Ownera do zatwierdzenia przed startem Etapu 3 (`D1` - `D7`)

> Status: **OCZEKUJA NA ZATWIERDZENIE PO** (po zatwierdzeniu zamien status na `ZATWIERDZONE` przed startem odpowiedniej sesji).

1. **Decyzja D1 (`HF-01` - DaVinci Resolve z Mac App Store, sesje `H1` + `H5`):**
   - **Co da sie zrobic:** Wdrazanie `BadWords Bridge.lua` do kontenera MAS (`~/Library/Containers/com.blackmagic-design.DaVinciResolve*/Data/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility`), publikacja aktywnej sciezki skrzynki `MailboxDir` w `Fusion.prefs` i przekierowanie plikow wymiany (render audio / XML / proxy) do wnetrza kontenera MAS, aby **BadWords Bridge dzialal rowniez z wersja z Mac App Store** (wymaga klikniecia "Zezwol", jesli macOS 14/15 zapyta o dostep do danych innej aplikacji).
   - **Czego sandbox Apple NIE przepusci:** Bezposredniego uruchamiania `BadWords.py` ze srodka MAS Resolve (sandbox blokuje uruchamianie zewnetrznych aplikacji i gniazd IPC, a Free 21.1+ dodatkowo usunelo Pythona) oraz natywnego polaczenia `Studio API`.
   - **Proponowany wybor (`D1-A`, zalecane):** Pelne wsparcie **BadWords Bridge** w kontenerze MAS + czytelna informacja w UI/logach o ograniczeniach sandboxa MAS (dla pelnego trybu natywnego zalecana jest wersja bezposrednio ze strony Blackmagic Design). Alternatywa (`D1-B`): tylko wykrywanie MAS i komunikat z instrukcja pobrania wersji ze strony Blackmagic Design.

2. **Decyzja D2 (`HF-09` - Wzmocnienie glosnosci 0-200%, 50% paska = 100%, sesja `H3`):**
   - **Fakt techniczny:** W Qt 6 metoda `QAudioOutput.setVolume()` twardo ucina wartosci powyzej `1.0` (`100%`) na Windows, macOS i Linux. Aby `101%-200%` faktycznie poglasnialo na wszystkich 3 systemach, powyzej `100%` trzeba przelaczyc dzwiek na `QAudioBufferOutput` + programowe wzmocnienie `numpy` (z miekkim ogranicznikiem przeciw przesterowi) -> `QAudioSink`, przy zachowaniu natywnego `QAudioOutput` w zakresie `0%-100%` (zero opoznien).
   - **Proponowany wybor (`D2-A`, zalecane):** Pelne `0-200%` z automatycznym przelaczaniem na programowe wzmocnienie powyzej `100%`, srodkowa podzialka `100%`, podpowiedz `%` przy przesuwaniu i zapamietywanie poziomu w `settings.json` (domyslnie `100`). Alternatywa (`D2-B`): pozostanie przy `0-100%` bez dodawania drugiej sciezki `QAudioSink` tuz przed `4.2.0`.

3. **Decyzja D3 (`HF-14` - Zakres pre-loadingu `SettingsDialog` w tle, sesja `H4`):**
   - **Fakt techniczny:** `BootSplash` nie moze ladowac `MainWindow`/`SettingsDialog` (niezmiennik Sekcji 6 `CEMENTED.md`), a preload nie moze wywolywac `winId()` ani `show()` (niezmiennik Sekcji 4 - zero mikro-okienek na Windows 11).
   - **Proponowany wybor (`D3-A`, zalecane):** Cichy pre-loading w tle ~1 s po wyswietleniu okna glownego: ukryta konstrukcja `SettingsDialog` (bez `winId()`/`show()` i bez wczesnego `UpdateCheck` / importu `faster_whisper`) + przyrostowe dobudowywanie zakladek `1..8` po jednej co `60-80 ms` w chwilach bezczynnosci (z pauza podczas analizy AI). Efekt: otwarcie zebatki w `< 15 ms` kosztem ~15 MB RAM. Alternatywa (`D3-B`): preload wylacznie szkieletu + zakladki General (pozostale budowane po kliknieciu jak w S8).

4. **Decyzja D4 (`HF-07` i `HF-08` - Migracja istniejacych uzytkownikow dla skrotu `C` i `Keep centered`, sesja `H3`):**
   - `Keep centered` nie bylo dotychczas w ogole zapisywane w `settings.json`, a skrot `timeline_playhead_to_cursor` u testerow zapisal sie jako pusty `""`.
   - **Proponowany wybor (`D4-A`, zalecane):**
     - `HF-07`: Jednorazowa migracja przy aktualizacji: jesli `timeline_playhead_to_cursor == ""` i klawisz `C` nie jest zajety przez inny skrot, ustawiamy `"C"`.
     - `HF-08`: Zapisujemy nowy klucz `preview_keep_centered` (domyslnie `True`). Jesli plik `settings.json` juz istnial bez tego klucza, ustawiamy jednorazowo `True` (bo wczesniej opcja nie byla zapisywana), a kazde reczne wylaczenie przez uzytkownika od tej pory jest trwale pamietane. (Alternatywa `D4-B`: dla istniejacych `settings.json` seedowac `False`, a `True` dawac tylko calkiem nowym instalacjom; i skrot `C` tylko dla nowych instalacji / po Reset.)

5. **Decyzja D5 (`HF-17` - Odswiezenie przypietej ikony w Docku macOS, sesja `H4`):**
   - Po podmianie `BadWords.app/Contents/Resources/icon.icns` i ponownym podpisaniu ad-hoc (`codesign --force --deep --sign -`), Finder i LaunchServices (`lsregister -f`) odswiezaja ikone po cichu, ale **przypieta ikona w Docku macOS** trzyma cache w RAM procesu `Dock` do jego restartu lub ponownego logowania.
   - **Proponowany wybor (`D5-A`, zalecane):** Ciche odswiezenie (`codesign` + `lsregister -f` + `noteFileSystemChanged` + odswiezenie dzialajacej ikony na glownym watku) bez restartowania Docka uzytkownika. Alternatywa (`D5-B`): dodatkowo `killall Dock` po zmianie ikony (natychmiastowa zmiana przypietej ikony, ale powoduje ~1-sekundowe migniecie calego Docka).

6. **Decyzja D6 (`HF-20` - 10 vs 11 jezykow w instalatorze Rust, w tym chinski `zh`, sesja `H5`):**
   - Aplikacja BadWords ma **11 jezykow** (w tym `zh`), a instalator Rust (`installer/src/i18n.rs`) ma obecnie **10 jezykow** (brak `zh`, poniewaz domyslna czcionka `egui` nie ma znakow CJK i wyswietlilaby puste kwadraty).
   - **Proponowany wybor (`D6-A`, zalecane):** Dodac `zh` jako 11. jezyk w instalatorze Rust z lekkim ladowaniem systemowej czcionki CJK w locie (Win `msyh.ttc`, macOS `PingFang.ttc`, Linux `NotoSansCJK` - bez powiekszania binarki o 15 MB; przy braku czcionki CJK w systemie jezyk spada bezpiecznie na EN). Alternatywa (`D6-B`): zostac w instalatorze Rust przy obecnych 10 jezykach.

7. **Decyzja D7 (`HF-18` - Zapamietywanie FPS/rozdzielczosci w `ExportDialog`, sesja `H2`):**
   - **Proponowany wybor (`D7-A`, zalecane):** Zapisywac i przywracac w `settings.json` wszystkie ustawienia eksportu (`export_dest_dir` jesli katalog istnieje, `export_format`, `export_preserve_audio`, `export_convert_nle_wav`, `export_resolution`, `export_fps`) przy kliknieciu `Export`. Dla klipow **audio-only** przywracamy zapisane `export_fps` i `export_resolution`; dla klipow **wideo** nadal domyslnie wykrywamy FPS zrodlowego wideo (zeby nie przestawiac przypadkowo 30 fps wideo na 60 fps z poprzedniego projektu audio), a rozdzielczosc trzymamy na `original` lub wybranym presecie. Alternatywa (`D7-B`): zawsze twardo przywracac zapisane FPS/rozdzielczosc rowniez na klipach wideo.

---

## Checklista postepu napraw (`H1` - `H6`)

- [ ] **H1** - DaVinci Resolve: naprawa Bridge + crash `#017` (`fu:SavePrefs()` nil + `QThread` SIGABRT), Proxy 360p (`ReplaceExistingFilesInPlace`) i wsparcie Mac App Store (`HF-01`, `HF-02`, `HF-03`)
- [ ] **H2** - Eksport plikowy i Resolve XML: czyste rozdzielenie Mono 1ch vs Stereo 2ch, naprawa pustych plikow `email1` + ratowanie `.bws` oraz zapamietywanie ustawien `ExportDialog` (`HF-04`, `HF-05`, `HF-18`)
- [ ] **H3** - Odtwarzanie i os czasu: plynny playhead 60-144 FPS bez pauzy `Skip cuts`, skrot `C` z przytrzymaniem, domyslne `Keep centered`, suwak glosnosci 0-200%, uklad dolnego paska i scalanie blokow `(...)` (`HF-06`, `HF-07`, `HF-08`, `HF-09`, `HF-10`, `HF-11`)
- [ ] **H4** - Plynnosc okien i UI: usuniecie migotania przy resizingu na Windows, natychmiastowy pasek po `Analyze`, bezpieczny pre-load Ustawien, dokladny `%` pobierania modeli, natychmiastowa skala na macOS i ikona `BadWords.app` (`HF-12`, `HF-13`, `HF-14`, `HF-15`, `HF-16`, `HF-17`)
- [ ] **H5** - Instalator Rust i skrypty: okno bledu GPU/OpenGL + poprawna komenda dla OS + menu CLI fallback, ekran koncowy z instrukcja startu (11 jezykow), pakowanie `ffprobe`, sciezki MAS i utwardzenie `pip`/`onnxruntime` na Windows (`HF-19`, `HF-20`, `HF-21`, czesc instalatorowa `HF-01` i `HF-05`)
- [ ] **H6** - Finalne domkniecie `4.2.0`: lekka higiena logow z `HF-22`, uzupelnienie opisow akcji PPM (`HF-23`), zamkniecie raportu `#017`, pelna weryfikacja regresyjna i gotowosc do tagu `v4.2.0` (`HF-22`, `HF-23`, `#017`)

---

## Pelna macierz przyczyn zrodlowych (`HF-01` - `HF-23`)

| ID | Priorytet | Zweryfikowana przyczyna zrodlowa (pliki i mechanizm) | Sesja |
| :--- | :--- | :--- | :--- |
| **`HF-01`** | Krytyczny | `src/osdoc.py:1148-1315` stawia nie-MAS sciezke pierwsza, tworzy ja i aktywnie KASUJE `BadWords.py`/`BadWords Bridge.lua` z kontenerow MAS; `installer/src/os/mod.rs:417`, `setup.py:192`, `updater.py:1291` nie znaja sciezek MAS; `src/api/resolve_bridge.py:95-140` zawsze wybiera `install_dir/bridge` (poza sandboxem MAS), a w Resolve 21.1+ `io == nil` blokuje `bridge_status.json`; `osdoc.py:731` kieruje temp poza kontener MAS. | **H1** (+ **H5** instalator) |
| **`HF-02`** | Krytyczny | (1) Regresja S5 w `setupfiles/BadWords Bridge.lua:349-393, 2104-2114`: `fu:SavePrefs()` zwraca w Lua `nil` (nie `true`), wiec warunek `if ok and saved` zawsze zawodzi i kazdy `bridge_ack` oraz `bridge_respond` wykonuje 5x pelny zapis `Fusion.prefs` + 5x `50 ms` (10 zapisow / 450-1000 ms na 1 wywolanie!), przekraczajac 0.45 s `retry_grace` w `resolve_bridge.py:499` i nadpisujac `req_id`! (2) Crash `#017` SIGABRT: `main_window.py:6467` zamyka `_timeline_worker` PRZED `_ref_worker`, a `_RefWorker._on_done()` (`:3008`) nie sprawdza `self._is_closing` i odpala nowe `_TimelineWorker` w trakcie `app.quit()`. Dodatkowo `_TrackWorker` (`:3201`) to zmienna lokalna bez referencji na `self` (natychmiastowy SIGABRT!), a kilka watkow brakuje na liscie zamykania. | **H1** |
| **`HF-03`** | Wysoki | Regresja S5 (`33b8d87e`) w `src/api/resolve_handler.py:1249` i `setupfiles/BadWords Bridge.lua:1110`: w trybie Single Clip (`SetCurrentRenderMode(1)` + `CustomName`) przekazano klucz `"ReplaceExistingFilesInPlace": True`, ktory Resolve akceptuje wylacznie w trybie Individual Clips (mode 0). Po dodaniu w S5 sprawdzania wyniku `SetRenderSettings(...) == False`, Resolve odrzuca 100% kodekow (`DNxHRLB`, `KJP2K_*`, `scaled=True/False`) zanim powstanie zadanie renderu. | **H1** |
| **`HF-04`** | Krytyczny | (1) Eksport plikowy `Preserve original audio tracks` (`src/assembler.py:1387-1399`): S4 wyemitowalo dwa zduplikowane tagi `<audio><channelcount>1</channelcount></audio>` w `<file><media>` (niepoprawne FCP7 XML), przez co Resolve odrzuca deskryptor, sonduje fizyczny plik stereo z dysku i robi 2 tracki Stereo 2.0; ponadto `:1582-1584` nadal linkuje A1<->A2 dla klipow z wideo. (2) Resolve XML assembly (`src/api/resolve_handler.py:3228-3256, 3394-3405`): oznacza cale sciezki `2.0` (nawet gdy leza na nich 1-kanalowe klipy `Audio 1-L`/`Audio 1-R`!) i slepo usuwa `<sourcetrack>` dla kazdego klipu z pliku >=2ch, zamieniajac Mono na Stereo; Regula 3 (`:3154-3186`) dodatkowo spina A1+A2 w pare stereo; Bridge `get_audio_track_subtypes` (`:1678`) wywoluje `GetAudioTracks` (bez pola `subtype`) zamiast `GetTimelineTracks`. | **H2** |
| **`HF-05`** | Wysoki | Zgloszenie `email1` (Hervans): (1) Instalator Rust (`installer/src/engine.rs:2485-2805`) w ogole nie pakuje `ffprobe.exe`/`ffprobe`; (2) `AudioEngine.probe_media_files()` (`src/engine/audio_engine.py:133-194`) wywoluje gole `"ffprobe"` bez szukania w `bin/` ani fallbacku na `ffmpeg -i` i po cichu zwraca `duration=0.0` (ten sam blad w `audio_engine.py:94`, `assembler.py:1177`, `file_drop_zone.py:356`); (3) wszystkie 4 eksportery (`assembler.py:1285, 1665, 2092, 2161`) przycinaja `dur_f = max(1, 0) = 1` klatka -> zero nakladan z `kept_ops` -> puste tracki 1-2 KB mimo poprawnego `<duration>`; (4) **pulapka odzysku `.bws`**: w zapisanym `.bws` uzytkownika istnieje juz zepsute `clips_info` z `duration: 0.0`, a `main_window.py:4226` sprawdza tylko `if not clips_info:`! | **H2** (+ **H5** `ffprobe` w Rust) |
| **`HF-06`** | Wysoki | (1) `src/gui/components/audio_preview.py:1823-1828` twardo obcina interpolacje `max_lead = 60 ms`, podczas gdy `QMediaPlayer.positionChanged` na Windows (WASAPI) i Linux (PipeWire) przychodzi co `80-200 ms` -> playhead zamarza na `60..150 ms` i skacze ("pila"), a `update_timer` nie uzywa `Qt.PreciseTimer` (`:797`). Bonus: `sync_playback()` wola `resolve_handler.get_timeline_start_frame()` -> synchroniczny IPC `GetStartFrame()` w 60-144 Hz na Studio! (2) Pauza `Skip cuts` na Windows (`:1711-1728, 1748-1796, 2578-2594`): skok `set_position_ms` uzbraja `_clock_priming = True`, po czym blokady `pos_ms == _clock_baseline_ms` (`:1780`), tolerancja `150 ms` (`:1771`) i przejsciowe `BufferingMedia` (`:1748`) zamrazaja playhead na krawedzi ciecia; dodatkowo ucinanie `int(c_end * 1000)` moze podwajajaco uruchomic skok. | **H3** |
| **`HF-07`** | Sredni | `src/config/settings_defaults.py:116` ma `"timeline_playhead_to_cursor": ""`. Sam `QShortcut` (`main_window.py:5999`) nie daje zdarzenia zwolnienia klawisza i powtarza sie z opoznieniem auto-repeat OS. Potrzebna obsluga w `BadWordsGUI.eventFilter` (`KeyPress`/`KeyRelease` z filtrem `isAutoRepeat()`) + ciagle sledzenie myszy w `WaveformTimelineWidget.mouseMoveEvent` bez kolizji z `Keep centered` i polami tekstowymi. | **H3** |
| **`HF-08`** | Niski | `Keep centered` (`audio_preview.py:519-521, 2177-2185`) w ogole nie jest zapisywane ani odczytywane z `settings.json` i zawsze startuje jako `False`. Wymaga dodania `preview_keep_centered: True` do `settings_defaults.py`, zapisu przy przelaczeniu i czystego odtwarzania stanu. | **H3** |
| **`HF-09`** | Sredni | `audio_preview.py:699-703` ma zakres `0..100` (`setValue(100)`), brak zapisu/podpowiedzi, a na Linux `_force_system_volume` (`:2734-2752`) odpala watek + `pactl` co piksel przesuniecia. W Qt 6 `QAudioOutput.setVolume()` twardo ucina wartosci > `1.0`, wiec zakres `101-200%` wymaga programowego wzmocnienia (`QAudioBufferOutput` + `numpy` soft-clip + `QAudioSink`) przy zachowaniu natywnego `QAudioOutput` dla `0-100%`. | **H3** |
| **`HF-10`** | Niski | W `src/gui/components/audio_preview.py:638-726` `view_pill` (Video/Timeline) jest dodawane na samym koncu `_right_controls_widget` za `slider_vol`. Przeniesienie go miedzy `zoom_pill` a `cb_speed` nie zmienia naturalnej szerokosci prawej sekcji (`r_nat` zmiana = 0 px), zachowujac 100% wycentrowanie Play/Seekbar w `75%-200%` i `1280px`. | **H3** |
| **`HF-11`** | Sredni | `transcription_canvas.py:535-536` i `algorithms.py:1768-1799` splaszczaja sasiednie fragmenty `is_inaudible` do jednego `(...)`, ale `waveform_timeline.py:2270-2471` (`_get_indexed_word_handles_cache`) zostawia kazdy pod-fragment osobno, rysujac wewnetrzne szwy i etykiety `(...)`. Bonus: `audio_preview.py:2658` gasi podswietlenie karaoke w polowie takiego bloku, a `jump_to_adjacent_word` (`:1009`) zatrzymuje sie na ukrytych czesciach. | **H3** |
| **`HF-12`** | Krytyczny | 4 wzmacniajace sie przyczyny w `src/gui/components/mixins.py` (Red Zone): (1) `WM_ERASEBKGND` (`:1297-1312`) przy kazdym kroku resizingu robi niebuforowany GDI `FillRect` na 100% okna PRZED `BitBlt` z Qt -> naprzemienne klatki DWM (ciemna plama <-> UI = mocne migotanie na obu oknach); (2) `_WindowBorderOverlay` (`:310-335, 1134-1144`) jest pelnoekranowym widgetem nad calym UI, wymuszajac 100% inwalidacji widgetow na kazdym 1 px; (3) `SetWindowRgn(..., True)` (`:852`) i 6 synchronicznych wywolan Win32 w `_record_normal_geometry` co 1 px; (4) kosztowne przeliczanie `QTextDocument`/`setFixedWidth`/`splitter.setSizes` w `titlebar.py:483`, `settings_dialog.py:703`, `main_window.py:989`. | **H4** |
| **`HF-13`** | Wysoki | (1) `main_window.py:4755` -> `transcription.py:887` (`model_cache_folder`) wykonuje `from faster_whisper.utils import _MODELS` na watku GUI PRZED `self.repaint()` (`:4891`) -> importuje `faster_whisper`+`ctranslate2`+`av`+`onnxruntime`+`huggingface_hub` = **0.5-4.0 s** zamrozenia! (2) `_reset_session_media_state()` (`:4706`) i `WaveformWorker.wait(250)` (`waveform_timeline.py:441`) biegna PRZED `go_to_page(1)`; (3) Fast Silence (`:3348-3414`) robi synchroniczny `save_preferences` (`os.fsync`), `reset`, i synchroniczny RPC `rh.get_current_timeline_name()` PRZED pierwszym malowaniem strony postepu. | **H4** |
| **`HF-14`** | Sredni | S2 usunelo stary preload Ustawien (`main_window.py:626`), bo budowal wszystkie 9 zakladek synchronicznie (~900 ms). S8 dodalo budowe przyrostowa, ale tylko po `showEvent` (`settings_dialog.py:1424`). Przy bezpiecznym preloadzie w tle trzeba zablokowac wczesny `UpdateCheckThread` w Tab 0 (`:1941`), usunac import `faster_whisper` z `model_cache_folder` (w Tab 6 `:3328`), oraz dodac `_stop_background_tasks()` w `BadWordsGUI.closeEvent()` (`:6498`) przeciw SIGABRT przy szybkim wyjsciu. | **H4** |
| **`HF-15`** | Sredni | S1A wylaczylo paski HF/tqdm (`HF_HUB_DISABLE_PROGRESS_BARS=1`, `TQDM_DISABLE=1`) w `transcription.py`, `wcpp_backend.py`, `asr_v2.py` i `audio_engine.py`, aby zapobiec crashom `cp1252`, ale zadna z 4 sciezek pobierania (`faster-whisper`, `mlx-whisper`, `ggml`, ONNX alignery / Silero VAD) nie emituje juz `DL_PROGRESS: N`, a `transcription.py:762-766` nie dopisuje `%` do tekstu statusu w `ProcessingView`. | **H4** |
| **`HF-16`** | Sredni | Na macOS (1) `SettingsDialog.rebuild_ui_for_scale()` (`:623-701`) wywoluje `_build_ui()`, ktorego `finally:` (`:1470`) przedwczesnie wlacza `setUpdatesEnabled(True)` w polowie przebudowy, bez `layout().activate()` i bez odswiezenia marginesow `_CenteredPageHost`; (2) `BadWordsGUI.rebuild_ui_for_scale()` (`main_window.py:749-984`) przelicza layout canvasu/paneli przed aktywacja nowego `centralWidget` i na nieaktywnym oknie w tle na macOS wola samo `update()` zamiast aktywacji layoutu + `repaint()` + odroczonej synchronizacji 0 ms. Warunek odroczenia `was_fs` w `settings_dialog.py:576` ma dzialac wylacznie dla prawdziwego Fullscreen Space. | **H4** |
| **`HF-17`** | Sredni | `update_macos_bundle_icon()` (`src/gui/utils.py:857-886`) jest martwym kodem bez ani jednego wywolania (usuniete przy `70ad0c1` dla Windowsa). Ponadto wewnatrz funkcji: (a) wywoluje `set_macos_runtime_icon()` / AppKit z watku roboczego (ryzyko SIGABRT!); (b) sprawdza tylko 2 sciezki `.app`; (c) samo `touch` bez `codesign --force --deep --sign -` + `lsregister -f` + `noteFileSystemChanged` nie odswieza cache ikon na macOS 13-15. | **H4** |
| **`HF-18`** | Wysoki | W `src/gui/dialogs/export_dialog.py` zapamietywane jest wylacznie `export_fps` (czesciowo i bez deklaracji w `settings_defaults.py`). Wszystkie pozostale kontrolki (`combo_fmt`, `combo_res`, `tgl_audio`, `tgl_convert_nle_wav`, `txt_dest_dir`) sa na sztywno resetowane przy kazdym otwarciu okna. | **H2** |
| **`HF-19`** | Wysoki | (1) `installer/src/os/mod.rs:80-86` pokazuje okno bledu (`MessageBoxW`) tylko na Windows; na Linux/macOS robi samo `eprintln!`, wiec przy kliknieciu bez terminala znika bez slowa (plus brak `panic::set_hook` przy `panic = "abort"`). (2) `installer/src/main.rs:173` wypisuje na sztywno komende Windows PowerShell (`windows-setup.ps1`) rowniez na Linux i macOS! (3) `setupfiles/setup.py:4747` ma `elif ARGS.install or ARGS.version:`, a one-linery przekazują `--version v4.2.0` -> pomija cale menu i od razu odpala opcje 1; rowniez `installer/src/main.rs:101` kieruje samo `--cli` bez flag akcji od razu w instalacje. (4) `linux-setup.sh` i `mac-setup.sh` nie ustawiaja `BADWORDS_BOOTSTRAP=1` (krytyczne przy dialogu bledu). | **H5** |
| **`HF-20`** | Sredni | `installer/src/main.rs:2365-2403` (`Screen::Complete`) ma ~300 px wolnego miejsca w pionie i nie zawiera instrukcji uruchomienia (Desktop / w DaVinci Resolve / BadWords Bridge), a `setupfiles/setup.py:3833-3856` wspomina tylko o `Workspace -> Scripts -> BadWords`. `installer/src/i18n.rs` ma obecnie 10 jezykow (brak `zh`, plus drobna literowka ES zamiast PT w linii 489). | **H5** |
| **`HF-21`** | Sredni | `onnxruntime 1.32.0` jest prawdziwa paczka PyPI. W `installer/src/engine.rs:4361` przekazano `skip_pip = false` do `asr_sync.py` (w przeciwienstwie do `setup.py:3747` i `updater.py:1938`), przez co instalator instalowal `onnxruntime` w 3 oddzielnych wywolaniach `pip --no-cache-dir` (bez izolowanego katalogu tymczasowego i bez retry). Na Windows Windows Defender (`MsMpEng.exe`) potrafi na moment zablokowac swiezo rozpakowywany wheel w `%TEMP%\pip-unpack-*` -> `FileNotFoundError` i ostrzezenie w kroku 3, po czym krok 4 (`faster-whisper`) dociagnal go ponownie i weryfikacja przeszla. Bonus: `updater.py:1770` wywoluje `pip.exe install --upgrade pip` na Windows zamiast `python -m pip`. | **H5** |
| **`HF-22`** | Niski / Diag. | **Zero bledu w kodzie BadWords.** Wszystkie 3 przebiegi GPU (`10:27` = 61.7 s, `10:43` = 67.2 s, `11:25` = 32.8 s) mialy w 100% identyczny backend `cuda_fw`, `large-v3`, `int8_float16`, 4 chunki VAD, `mms_fa_onnx_int8` i `recovered=0`. Przyczyna ~2x roznicy to stan zasilania/taktowania laptopa Windows (bateria/tryb cichy vs zasilacz/wydajnosc + rozgrzanie cache systemu i CUDA/Defender po swiezym pobraniu 3 GB modelu; w przebiegu 2 doszlo +5 s od otwarcia Ustawien w trakcie transkrypcji). Opcjonalny szlif: deduplikacja `PATH` w `osdoc.py:1928` (`setup_cuda_dll_paths`) i rozbicie `load=/infer=/align=` w logu `asr_v2.py`. | **H6** |
| **`HF-23`** | Niski | `src/config/release_notes.json`, `CHANGELOG.md`, `devlogs/2026-12-02_badwords-4-2-0/post.md` i opis GitHub Release nie eksponuja wyraznie akcji pod **PPM** na transkrypcie (`Edit word`, `Transcribe (...)`, `Split word`, `Jump to waveform`, `Delete`) oraz na osi czasu (`Show in transcript`, `Lock/Unlock boundary`, `Reset boundary`, `Lock/Keep/Restore/Add/Remove silence block`, `Zoom to fit`). | **H6** |

---

## Szczegolowy plan sesji i gotowe mikro-prompty (`H1` - `H6`)

### H1. DaVinci Resolve: Bridge + crash `#017`, Proxy 360p i Mac App Store (`HF-01`, `HF-02`, `HF-03`)

- **Cel:** Przywrocenie 100% niezawodnosci integracji DaVinci Resolve na macOS, Linux i Windows: usuniecie kaskady `disappeared without Ack` (10x `SavePrefs` przez zwrot `nil`), usuniecie crasha `QThread: Destroyed while thread '' is still running` (`#017` SIGABRT + `_TrackWorker` bez referencji), przywrocenie dzialajacego renderu Proxy 360p (usuniecie `ReplaceExistingFilesInPlace` w Single Clip mode) oraz naprawa obslugi Mac App Store Resolve po stronie aplikacji (zgodnie z Decyzja `D1`).
- **Zakres plikow:** `setupfiles/BadWords Bridge.lua`, `src/api/resolve_bridge.py`, `src/api/resolve_handler.py`, `src/osdoc.py`, `src/config/runtime_data.py`, `src/gui/main_window.py` (wylacznie cykl zycia watkow Resolve i `_is_closing` guardy), `src/gui/views/welcome_view.py` (`_refreshing_connection` guard), `tests/test_s5_resolve_proxy_and_bridge.py` + nowy `tests/test_h1_resolve_bridge_proxy_mas.py`.
- **Ryzyka regresji i niezmienniki `CEMENTED.md`:**
  - Zachowac Sekcje 6 & 8: `sync_resolve_scripts` nigdy nie kasuje `BadWords.py` na podstawie edycji i nigdy nie pisze do realnych katalogow Resolve w trybie DEV.
  - Zachowac Sekcje 11: read-only handlery Lua nadal uzywaja `find_timeline_by_name()` bez `SetCurrentTimeline()`, wysylaja `bridge_ack(req.id)` i zachowuja parytet SHA-256 fingerprintu.
  - Zachowac Decyzje 6A: w proxy nadal uzywac wylacznie `DeleteRenderJob(pid)` (nigdy `DeleteAllRenderJobs()`).
  - Nie popsuc uzytkownikow ze standardowym Resolve na macOS, gdy na dysku istnieje tez pusty/stary katalog kontenera MAS (Bridge sam publikuje aktywne `MailboxDir` w swoim `Fusion.prefs`).
- **Definition of Done:**
  - `BadWords Bridge.lua`: `fu:SavePrefs()` akceptuje `nil` (`ok and saved ~= false`), `bridge_ack` wysylane PRZED usunieciem `request.lua` (albo bez 5x petli zapisu), brak kaskadowych `disappeared without Ack` w logu.
  - `resolve_bridge.py`: retry zachowuje akceptacje zarowno oryginalnego, jak i ponowionego `req_id` (lub rozsadny `retry_grace >= 1.2s`), wspiera `cancel_event` przy zamykaniu aplikacji oraz odczytuje aktywne `Global.BadWordsBridge.MailboxDir` dla MAS.
  - `main_window.py`: wszystkie sloty tworzace watki sprawdzaja `self._is_closing`, `_RefWorker._on_done()` przekazuje `should_refresh=False` (koniec podwojnego odswiezania), `_TrackWorker` trzymany na `self._track_worker`, wszystkie watki (`_ref_worker` przed `_timeline_worker`, `_track_worker`, `_analyze_thread`, `_sbs_thread`, `_import_worker`) bezpiecznie zatrzymywane w `closeEvent()` z anulowaniem Bridge.
  - `resolve_handler.py` + `BadWords Bridge.lua`: usuniete `ReplaceExistingFilesInPlace` w `render_timeline_video_proxy` / `RenderTimelineVideoProxy`; zachowane sprawdzanie formatu wideo (bez audio) i fallback `scaled=True -> scaled=False`.
  - `osdoc.py` + `runtime_data.py`: `sync_resolve_scripts` wdraza skrypty do WSZYSTKICH istniejacych katalogow Resolve (w tym istniejacych kontenerow MAS bez ich kasowania!), nie tworzy falszywego katalogu nie-MAS gdy istnieje tylko MAS, a dla aktywnego MAS kieruje sciezki wymiany (temp render/XML/proxy) do kontenera MAS (wg `D1`).
  - Nowe testy regresyjne + pelny `python3 run_tests.py` PASS + `compileall` + offscreen GUI import.

**Mikro-prompt do wklejenia (Sesja H1):**
```text
Realizujemy Sesje H1 z docs/PRE_RELEASE_420_HOTFIX_PLAN.md: DaVinci Resolve Bridge + crash #017 (HF-02), Proxy 360p (HF-03) oraz Mac App Store Resolve po stronie aplikacji (HF-01, zgodnie z zatwierdzona Decyzja D1).

ZASADY:
- Przeczytaj najpierw: docs/DEV_STATE.md, docs/PRE_RELEASE_420_HOTFIX_PLAN.md (Sekcja H1 i Decyzja D1), docs/CEMENTED.md (Sekcje 6, 8, 11, 12), .agents/skills/davinci-resolve-current/SKILL.md, .agents/skills/crash-reports/SKILL.md oraz raport/open/2026-12-02_017_364d0b19_macos/summary.md.
- Raportu #017 NIE przenos jeszcze do raport/resolved/ (przeniesiemy go po potwierdzeniu na macOS w H6), ale opisz go w obowiazkowej polskiej sekcji bledow.
- NIE ruszaj XML Mono/Stereo (H2), odtwarzania/osi (H3), mixins.py/okien (H4) ani instalatora Rust (H5).
- Uzywaj wylacznie zwyklego myslnika ASCII `-` (zero dlugich myslnikow).

DO WDROZENIA:
1. HF-02 (Bridge Ack i brak kaskadowych retry):
   - W `setupfiles/BadWords Bridge.lua`: `fu:SavePrefs()` w Resolve zwraca `nil`, NIE `true`. Zmien warunek sukcesu z `if ok and saved then` na `if ok and saved ~= false then` we wszystkich petlach (`bridge_ack`, `bridge_respond`, `bridge_write`, start). Usun 10-krotne powtarzanie zapisu `Fusion.prefs` na jedno wywolanie. Wysylaj `bridge_ack(req.id)` przed usunieciem `request.lua` (albo usuwaj `request.lua` dopiero po potwierdzeniu Ack) i popraw `fallback_request_file` na macOS (linia 331: `/Library/Application Support/BadWords/bridge/request.lua`).
   - W `src/api/resolve_bridge.py`: poszerz bezpiecznie `retry_grace` (>= 1.2 s), w `call()` akceptuj odpowiedz/Ack dla oryginalnego LUB ponowionego `req_id`, dodaj wsparcie dla `threading.Event` anulowania (`cancel_event`) podczas zamykania aplikacji i sprawdzaj odswiezenie sciezki `Fusion.prefs` gdy plik zniknie/zmieni sie profil.
   - W `src/gui/views/welcome_view.py:1496`: napraw nazwe flagi `_is_refreshing_resolve` -> `_refreshing_connection`.
2. HF-02 (Crash #017 `QThread: Destroyed while thread '' is still running` SIGABRT):
   - W `src/gui/main_window.py`:
     * Dodaj `if getattr(self, '_is_closing', False): return` na poczatku `_RefWorker._on_done`, `_populate_timeline_track_combos`, `_refresh_davinci_connection`, `_on_timeline_selected`, `_do_debounced_bridge_refresh`.
     * Kiedy `_RefWorker._on_done()` wola `_populate_timeline_track_combos()`, przekaz flage pomijajaca drugie nadmiarowe `rh.refresh_context(silent=True)`.
     * Napraw `_TrackWorker` (`main_window.py:3201`): zapisuj go jako `self._track_worker` (retire poprzedniego przez `_retire_background_worker`), zeby GC nie niszczyl dzialajacego watku!
     * W `closeEvent()`: ustaw `_is_closing = True`, zasygnalizuj anulowanie `resolve_bridge`, odlacz sygnaly od `_ref_worker`/`_timeline_worker`/`_track_worker`, zamykaj `_ref_worker` PRZED `_timeline_worker`, i dolacz brakujace watki (`_track_worker`, `_analyze_thread`, `_sbs_thread`, `_import_worker`) oraz `_settings_dialog._stop_background_tasks()` jesli istnieje.
3. HF-03 (Resolve 360p Proxy `SetRenderSettings rejected settings`):
   - W `src/api/resolve_handler.py:1249` oraz `setupfiles/BadWords Bridge.lua:1110`: usun niepoprawny dla trybu Single Clip klucz `"ReplaceExistingFilesInPlace": True` z `render_settings` (jesli plik docelowy istnieje wczesniej, usun go z poziomu Pythona przed renderem).
   - Zachowaj wszystkie strażniki z S5: wybor prawdziwego presetu wideo, `SetCurrentRenderMode(1)`, odrzucanie formatow audio (`wav`/`mp3`/`aac`/`flac`), fallback `scaled=True -> scaled=False`, i Decyzje 6A (`DeleteRenderJob(pid)`, zero `DeleteAllRenderJobs()`).
4. HF-01 (Mac App Store Resolve po stronie aplikacji - wg Decyzji D1):
   - W `src/osdoc.py` (`get_resolve_script_utility_dirs`, `sync_resolve_scripts`, `get_resolve_api_path`) i `src/config/runtime_data.py`:
     * Nie kasuj skryptow z istniejacych katalogow kontenerow MAS! Wdrazaj `BadWords Bridge.lua` (i nieszkodliwe `BadWords.py`) do kazdego istniejacego katalogu Resolve na macOS (standardowego i istniejacych kontenerow MAS), bez tworzenia sztucznego katalogu nie-MAS jesli uzytkownik ma wylacznie MAS.
     * W `BadWords Bridge.lua`: publikuj aktywna, zapisywalna wewnatrz kontenera sciezke skrzynki w `Global.BadWordsBridge.MailboxDir` (dziala nawet przy `io == nil` w Resolve 21.1+!).
     * W `src/api/resolve_bridge.py`: odczytuj `MailboxDir` z aktywnego `Fusion.prefs` i uzywaj go przed domyslnym `install_dir/bridge`; gdy aktywny jest kontener MAS, kieruj pliki tymczasowe wymiany (audio render, XML, proxy) do zapisywalnego katalogu wewnatrz kontenera MAS (`.../Data/Library/Application Support/BadWords/temp`), z czytelnym komunikatem logu/UI o ograniczeniach sandboxa MAS.

WERYFIKACJA:
- Dodaj testy regresyjne (m.in. symulacja `fu:SavePrefs()` zwracajacego `nil`, brak podwojnego odswiezania, bezpieczne zamykanie `_ref_worker` -> `_timeline_worker` + `_TrackWorker` bez SIGABRT, brak `ReplaceExistingFilesInPlace` w proxy Native i Bridge + udany mock `SetRenderSettings`, wdrazanie skryptow i wykrywanie `MailboxDir` w MAS kontenerze w katalogu tymczasowym bez dotykania realnych sciezek systemu).
- Jesli lokalnie na maszynie Linux dostepne jest DaVinci Resolve, nie modyfikuj zadnych plikow instalacyjnych poza testami jednostkowymi; zweryfikuj `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `H1` w `docs/PRE_RELEASE_420_HOTFIX_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj krotki devlog (`reddit-devlog`), zrob commit i `git push all main`.
```

---

### H2. Eksport plikowy i Resolve XML: Mono 1ch vs Stereo 2ch, `email1` + ratowanie `.bws` i persystencja `ExportDialog` (`HF-04`, `HF-05`, `HF-18`)

- **Cel:** Czyste, bezregresyjne rozdzielenie sciezek Mono (1 kanał) vs Stereo (2 kanały) w obu sciezkach XML (eksport plikowy i skladanie osi w DaVinci Resolve), pelne wyeliminowanie problemu pustych plikow 1-2 KB z `email1` (w tym automatyczne leczenie juz zapisanych plikow `.bws` z `duration: 0.0`!) oraz zapamietywanie wyborow uzytkownika w `ExportDialog` (wg Decyzji `D7`).
- **Zakres plikow:** `src/assembler.py`, `src/api/resolve_handler.py` (`apply_ops_cuts_to_timeline_xml`, `get_audio_track_subtypes`), `src/engine/audio_engine.py` (`probe_media_files`, `_get_file_fps`), `src/osdoc.py` (`get_ffprobe_cmd`), `src/gui/widgets/file_drop_zone.py` (`_probe_duration_sec`), `src/gui/dialogs/export_dialog.py`, `src/gui/main_window.py` (leczenie `clips_info` przy wczytywaniu `.bws` i przed `ExportDialog`), `src/config/settings_defaults.py`, `tests/test_h2_xml_mono_stereo_email1_export.py` + istniejace testy XML/exportu.
- **Ryzyka regresji i niezmienniki `CEMENTED.md`:**
  - Sekcja 12 + `test_pre420_resolve_and_ui_fixes.py`: prawdziwe klipy Stereo 2.0 (zarowno w Resolve XML, jak i w File Mode z `Preserve original audio tracks = OFF`) NIE moga zostac uciete do samego lewego kanalu mono!
  - Sekcja 10: nowe klucze `export_*` w `DEFAULT_SETTINGS` musza zostac w `settings.json` (nigdy w `user.json`) i wspolpracowac z Export/Import/Reset ustawien.
  - Sekcja 12 (`#016`): kazde wywolanie `subprocess.run(..., text=True)` dla `ffprobe`/`ffmpeg` MUSI miec `encoding="utf-8", errors="replace"`.
  - Przed finalna edycja `apply_ops_cuts_to_timeline_xml` sprawdzic realna strukture FCP7 XML eksportowanego przez DaVinci Resolve dla klipow Mono (`Audio 1-L`/`Audio 1-R`) lezacych na sciezkach `2.0` vs klipow Stereo `2.0`!
- **Definition of Done:**
  - `HF-04` File Mode: `Preserve original audio tracks = ON` emituje poprawny, zgodny ze schema FCP7 XML pojedynczy element `<file><media><audio><channelcount>N</channelcount></audio>` (zero duplikatow `<audio>`), poprawne 1-kanalowe `<outputs><group><numchannels>1</numchannels>`, `<sourcetrack><trackindex>1/2</trackindex>` bez linkowania A1<->A2 na klipach A+V ani stereo `<groupindex>`; tryb `OFF` zachowuje 100% czyste Stereo 2.0.
  - `HF-04` Resolve XML assembly: nie zdejmuje slepo `<sourcetrack>` z klipow Mono (`trackindex >= 2`, mono sub-clips `-L`/`-R` lub klipy jednokanalowe na sciezkach `2.0`), nie laczy osobnych klipow Mono w pare stereo w Regule 3, a `get_audio_track_subtypes` w trybie Bridge wola `GetTimelineTracks` (z prawdziwym `subtype`).
  - `HF-05`: `os_doc.get_ffprobe_cmd()` szuka `bin/ffprobe[.exe]` -> `PATH`; `probe_media_files()`, `_get_file_fps()`, `get_media_start_timecode_info()` i `FileDropZone._probe_duration_sec()` uzywaja go z pelnym fallbackiem na `ffmpeg -i` (parsing `Duration:`, wideo, audio) - zero cichego `duration = 0.0`. Przy wczytywaniu `.bws` oraz przed otwarciem `ExportDialog` kazdy wpis w `clips_info` z `duration <= 0.0` jest automatycznie naprawiany (ponowny probe pliku zrodlowego lub fallback na `audio_duration_s` / max `word["end"]`), a `build_standalone_*` zwraca jawny blad zamiast pisac pusty 0-klipowy plik.
  - `HF-18`: wszystkie ustawienia `ExportDialog` zapisywane i odtwarzane z `settings.json` (wg `D7`), z neutralnymi jezykowo tokenami rozdzielczosci (`"original"`, `"1920x1080"`, ...) i bezpiecznym fallbackiem katalogu.
  - Testy regresyjne (w tym symulacja 1:1 `.bws` Hervansa z `clips_info[0]["duration"] == 0.0` i brakiem `ffprobe` w `PATH` -> pelny niepusty eksport XML/FCPXML/OTIO/EDL!) + `python3 run_tests.py` PASS.

**Mikro-prompt do wklejenia (Sesja H2):**
```text
Realizujemy Sesje H2 z docs/PRE_RELEASE_420_HOTFIX_PLAN.md: Rozdzielenie XML Mono 1ch vs Stereo 2ch (HF-04), naprawa pustych plikow 1-2 KB email1 + automatyczne ratowanie .bws (HF-05) oraz zapamietywanie ustawien ExportDialog (HF-18, wg Decyzji D7).

ZASADY:
- Przeczytaj najpierw: docs/DEV_STATE.md, docs/PRE_RELEASE_420_HOTFIX_PLAN.md (Sekcja H2 i Decyzja D7), docs/CEMENTED.md (Sekcje 10 i 12), .agents/skills/davinci-resolve-current/SKILL.md oraz .agents/skills/crash-reports/SKILL.md (w raport/open/ nadal jest #017 - opisz stan, nie przenos).
- NIE ruszaj instalatora Rust (pakowanie `ffprobe` w Rust zrobimy w H5; tutaj zapewniamy pelny fallback `ffmpeg -i` i `get_ffprobe_cmd()`).
- Pamietaj o `#016` (zawsze `encoding="utf-8", errors="replace"` przy `text=True` w subprocess) i wylacznie `-` (zero dlugich myslnikow).

DO WDROZENIA:
1. HF-04 (Czyste rozdzielenie XML Mono 1ch vs Stereo 2ch):
   - File Mode (`src/assembler.py` - `build_standalone_fcp7_xml`):
     * Usun niezgodna ze schema duplikacje elementu `<audio>` w `<file><media>` (`assembler.py:1387-1399`) - zawsze emituj dokladnie JEDEN blok `<audio>` odzwierciedlajacy fizyczne kanaly pliku zrodlowego (np. `<channelcount>2</channelcount>` dla pliku stereo).
     * W trybie `preserve_audio_tracks=True` (rozbicie na osobne 1-kanalowe sciezki Mono): kazdy track ma `<outputs><group><numchannels>1</numchannels>`, kazdy `<clipitem>` ma czyste `<sourcetrack><mediatype>audio</mediatype><trackindex>ch_idx</trackindex></sourcetrack>`, bez stereo `<groupindex>` i bez krzyzowego `<link>` miedzy A1 a A2 (takze dla klipow wideo+audio!). W trybie `preserve_audio_tracks=False`: czyste Stereo 2.0 na jednej sciezce (bez ucinania do lewego kanalu).
   - Resolve XML Assembly (`src/api/resolve_handler.py` - `apply_ops_cuts_to_timeline_xml` oraz `get_audio_track_subtypes`):
     * W `get_audio_track_subtypes` w trybie Bridge wolaj `"GetTimelineTracks"` (zwraca pole `subtype`) zamiast `"GetAudioTracks"`.
     * Rozdziel na poziomie pojedynczego klipu (NIE slepo na caly track `2.0`!): nie usuwaj `<sourcetrack>` z klipow, ktore na oryginalnej osi Resolve sa 1-kanalowe (np. `trackindex >= 2`, klipy rozbite `-L`/`-R` lub klipy Mono na sciezce `2.0`, albo gdy para A1+A2 posiada oddzielne `trackindex=1` i `trackindex=2` na dwoch sciezkach bez wlasciwego stereo linku). Zachowaj usuwanie `<sourcetrack>` wylacznie dla prawdziwych pojedynczych klipow Stereo 2.0 na sciezce stereo (nie regresuj testow Stereo z `test_pre420_resolve_and_ui_fixes.py`!).
     * W Regule 3 (`:3154-3186`) nie wymuszaj `<groupindex>1</groupindex>` dla niezaleznych klipow Mono rozlozonych na A1/A2.
2. HF-05 (Naprawa pustego eksportu `email1` + ratowanie `.bws` z `duration: 0.0`):
   - Dodaj `OSDoctor.get_ffprobe_cmd()` w `src/osdoc.py` (z cache, sprawdza `bin_dir/ffprobe[.exe]` obok `ffmpeg` -> `shutil.which("ffprobe")`).
   - Zaktualizuj wszystkie 4 miejsca z golym `"ffprobe"` (`src/engine/audio_engine.py:94, 152`, `src/assembler.py:1177`, `src/gui/widgets/file_drop_zone.py:356`) tak, aby uzywaly `get_ffprobe_cmd()` i zawsze mialy pelny fallback na `ffmpeg -i` (parsujacy `Duration:`, rozdzielczosc, FPS i liczbe kanalow/sample rate audio z stderr z `encoding="utf-8", errors="replace"`).
   - Dodaj helper leczacy uszkodzone `clips_info` (gdy jakikolwiek klip ma `duration <= 0.0` lub brak `clips_info`): wywoluj go przy ladowaniu `.bws` oraz w `main_window.py:4224-4231` przed otwarciem `ExportDialog` (ponowny probe istniejacego pliku zrodlowego, a jesli plik przeniesiono - fallback na `meta_audio_duration` / `audio_duration_s` / max `word["end"]` i przeliczenie offsetow).
   - W `build_standalone_fcp7_xml`, `_otio`, `_fcpxml`, `_edl`: jesli `kept_ops` nie jest puste, a wyemitowano 0 klipow, zwroc czytelny blad `(False, ...)` zamiast zapisywac pusty plik 1-2 KB.
3. HF-18 (Pelna persystencja `ExportDialog` - wg Decyzji D7):
   - Dodaj domyslne klucze `export_format`, `export_fps`, `export_resolution`, `export_preserve_audio`, `export_convert_nle_wav`, `export_dest_dir` do `DEFAULT_SETTINGS` w `src/config/settings_defaults.py` (wylacznie `settings.json`, nigdy `user.json`).
   - W `src/gui/dialogs/export_dialog.py`: odtwarzaj wszystkie kontrolki przy otwarciu (z neutralnymi jezykowo kluczami rozdzielczosci `"original"`, `"1920x1080"`, itp. oraz sprawdzeniem `os.path.isdir(saved_dir)`), zachowuj `_audio_pref` niezaleznie od wybranego formatu i zapisuj wszystkie klucze po kliknieciu `Export` (wg `D7`).

WERYFIKACJA:
- Dodaj bogate testy regresyjne w `tests/test_h2_xml_mono_stereo_email1_export.py`:
  * File Mode XML `Preserve=ON` (pojedyncze `<audio>` w `<file>`, brak krzyzowych linkow A1<->A2, poprawne `trackindex` 1/2) vs `Preserve=OFF` (czyste Stereo 2.0),
  * Resolve XML assembly: klipy Mono `Audio 1-L`/`Audio 1-R` na sciezkach `2.0` zachowuja swoje `sourcetrack`, a prawdziwe klipy Stereo 2.0 nadal nie ucinaja prawego kanalu,
  * Symulacja `email1`: brak `ffprobe` w `PATH` + plik `.m4a` + wczytanie starego `.bws` z `clips_info[0]["duration"] == 0.0` -> wszystkie 4 formaty (XML, FCPXML, OTIO, EDL) generuja pelne klipy,
  * Roundtrip persystencji `ExportDialog` we wszystkich jezykach (neutralne tokeny rozdzielczosci, nieistniejacy folder fallback, Reset ustawien).
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `H2` w `docs/PRE_RELEASE_420_HOTFIX_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj devlog (`reddit-devlog`), zrob commit i `git push all main`.
```

---

### H3. Odtwarzanie 60-144 FPS, Os czasu, Skrot `C`, `Keep centered`, Glosnosc 0-200%, Dolny pasek i `(...)` (`HF-06`, `HF-07`, `HF-08`, `HF-09`, `HF-10`, `HF-11`)

- **Cel:** Dopracowanie codziennego komfortu montazu: jedwabiscie plynny playhead 60-144 FPS bez szarpania i bez pauzy na krawedzi `Skip cuts` na Windows, natychmiastowy skrot `C` (+ ciagle sledzenie kursora podczas przytrzymania), domyslnie wlaczone i pamietane `Keep centered`, wzmocnienie glosnosci 0-200% (wg Decyzji `D2`), ergonomiczne polozenie pigulki `Video / Timeline` miedzy zoomem a predkoscia oraz scalenie wieloczesciowych blokow `(...)` na osi czasu.
- **Zakres plikow:** `src/gui/components/audio_preview.py`, `src/gui/components/waveform_timeline.py`, `src/gui/widgets/sliders.py` (opcjonalna podzialka srodka `100%` w `JumpSlider`), `src/gui/main_window.py` (`eventFilter` dla `C` + bezkolizyjny shortcut), `src/config/settings_defaults.py`, `src/osdoc.py` (migracja wg `D4`), `src/api/resolve_handler.py` (cache `start_frame` zamiast IPC w 144 Hz!), `tests/test_waveform_word_editing.py` (aktualizacja domyslnego skrotu `""` -> `"C"`), nowy `tests/test_h3_playback_timeline_ux.py`.
- **Ryzyka regresji i niezmienniki `CEMENTED.md`:**
  - Sekcja 12 (`test_s8_fixes_sync_perf_crashes.py:184-219`): zachowac wszystkie 4 testy kotwiczenia zegara (cold priming przy starcie, bounded lead po 1 tiku/stalu, freeze na `BufferingMedia` poza skokiem `skip_cuts`, seek-settling przy recznym skoku)!
  - Sekcja 9 & S2 (`test_s2_responsiveness_and_dock.py:485-496`): wycentrowanie Play/Seekbar `<= 2.5 px` w `75%`, `100%`, `150%`, `200%` i `1280x720` - suwak glosnosci nie moze przekroczyc `config.S(76)`!
  - Sekcja 12: scalanie `(...)` w `waveform_timeline.py` robi sie wylacznie w warstwie widoku (BEZ mutowania struktury `words_data`!), zachowujac Undo, kłodki, clamp `>= 20 ms`, Reset i brak wplywu na `words_data[0]`.
  - Zero natywnych `QToolTip` (zawsze `IDETooltip` / `shared_tooltip`), zero emoji.
- **Definition of Done:**
  - `HF-06`: `update_timer.setTimerType(Qt.PreciseTimer)`; adaptacyjny zegar PLL (EMA z realnego interwalu `positionChanged`, bez skokow wstecz i bez zamrazania w oknie 60-200 ms na Windows/Linux, przy zachowaniu ochrony przed stallem i przejsciu testow S8); cieply skok `Skip cuts` (`set_position_ms(..., is_skip_cut=True)`) bez `_clock_priming`, z `ceil(c_end*1000)+2` i 250 ms cooldownem przeciw podwojnemu skokowi; cache `get_timeline_start_frame()` w `resolve_handler.py`.
  - `HF-07`: domyslny skrot `C` (plus ewentualna migracja wg `D4`), obsluga tap + przytrzymania `C` w `eventFilter` + `WaveformTimelineWidget` (`begin_cursor_follow` / `end_cursor_follow` z poprawnym filtrem `isAutoRepeat()` na Linux/Win/macOS, pauza `Keep centered` w trakcie hold-`C`, throttling seekow do ~16 ms, pelne czyszczenie przy `WindowDeactivate` i w polach tekstowych).
  - `HF-08`: `preview_keep_centered: True` zapisywane i odtwarzane z `settings.json` (wg `D4`).
  - `HF-09`: suwak `0..200`, domyslnie `100` (50% paska), podpowiedz `IDETooltip`, srodkowy znacznik `100%`, i realne wzmocnienie >100% na Win/Mac/Linux (wg `D2`, z usunieciem spamu watkow `pactl` na Linux przy przesuwaniu!).
  - `HF-10`: kolejnosc w `_right_controls_widget`: `zoom_pill` -> `view_pill` -> `cb_speed` -> `lbl_vol_icon` -> `slider_vol` (z zachowaniem 0 px przesuniecia srodka).
  - `HF-11`: sasiednie wpisy `is_inaudible` scalone w jeden blok `(...)` na osi czasu (klik, hover, PPM, drag lewej/prawej krawedzi z zachowaniem monotonicznosci czlonkow, klodki, Undo, Reset, `,`/`.` oraz ciagle podswietlenie karaoke w `audio_preview.py:2658`).
  - Wygenerowane i obejrzane przez `read_file` zrzuty PNG dolnego paska (`75%`, `100%`, `150%`, `200%`, `1280px`) + test w `badwords-win11` VM + `python3 run_tests.py` PASS.

**Mikro-prompt do wklejenia (Sesja H3):**
```text
Realizujemy Sesje H3 z docs/PRE_RELEASE_420_HOTFIX_PLAN.md: Plynnosc playheada 60-144 FPS i Skip cuts bez pauzy (HF-06), skrot C z przytrzymaniem (HF-07), domyslne Keep centered (HF-08), glosnosc 0-200% (HF-09 wg Decyzji D2), uklad dolnego paska (HF-10) oraz scalanie wieloczesciowych blokow (...) na osi (HF-11).

ZASADY:
- Przeczytaj najpierw: docs/DEV_STATE.md, docs/PRE_RELEASE_420_HOTFIX_PLAN.md (Sekcja H3 oraz zatwierdzone Decyzje D2 i D4), docs/CEMENTED.md (Sekcje 9, 10, 12) oraz .agents/skills/crash-reports/SKILL.md.
- Zachowaj wszystkie testy i niezmienniki z `tests/test_s8_fixes_sync_perf_crashes.py` (kotwiczenie zegara) oraz `tests/test_s2_responsiveness_and_dock.py` (wycentrowanie Play/Seekbar <= 2.5 px w 75%-200% i 1280px).
- Zero natywnych `QToolTip` (tylko `IDETooltip`/`shared_tooltip`), zero emoji, wylacznie `-`.

DO WDROZENIA:
1. HF-06 (Plynnosc 60-144 FPS i `Skip cuts` bez przyciecia na Windows):
   - W `src/gui/components/audio_preview.py`:
     * Ustaw `self.update_timer.setTimerType(Qt.PreciseTimer)`.
     * Wprowadz adaptacyjny zegar PLL (`_vis_t` / `_vis_wall_t` + EMA rzeczywistego interwalu `positionChanged` `_pos_tick_interval_s` startujacy konserwatywnie od `0.055s` i adaptujacy sie do `0.25s` dopiero po >=2 realnych przesuwajacych sie tikach, aby wszystkie testy S8 przeszly bez zmian!). Eliminuje to "pile" freeze-jump na Windows/Linux i mikro-skoki wstecz, zachowujac twarda blokade przy realnym stallu/buforowaniu.
     * Dla skoku `Skip cuts`: dodaj `is_skip_cut=True` w `set_position_ms()`, uzyj `int(math.ceil(c_end * 1000.0)) + 2` + 250 ms cooldownu per ciecie, NIE ustawiaj `_clock_priming = True` przy rozgrzanym odtwarzaniu i ignoruj przejsciowe `BufferingMedia` podczas krotkiego okna settle (~0.35s), pozwalajac playheadowi plynnie ruszyc od `c_end`.
     * Usun zdublowane wyliczenie suwaka w `sync_playback()` (`:2602-2609`).
   - W `src/api/resolve_handler.py:426-435`: dodaj cache dla `get_timeline_start_frame()` (odswiezany przy zmianie/odswiezeniu osi), zeby 144 Hz playback tick nigdy nie wolal synchronicznego IPC `GetStartFrame()` na watku GUI.
2. HF-07 (Skrot `C` + przytrzymanie `C` podazajace za kursorem):
   - W `src/config/settings_defaults.py:116`: ustaw `"timeline_playhead_to_cursor": "C"` (zaktualizuj test `tests/test_waveform_word_editing.py:707`) + migracja w `src/osdoc.py` wg `D4`.
   - W `src/gui/main_window.py` (`eventFilter`) i `src/gui/components/waveform_timeline.py`: obsluz skonfigurowany skrot dynamicznie (tap = skok, przytrzymanie = ciagle podazanie playheada za kursorem nad osia czasu z throttlingiem `setPosition` do ~16 ms, filtrem `isAutoRepeat()` na `KeyPress`/`KeyRelease`, blokada w polach tekstowych/dialogach/poza strona edytora, zawieszeniem `Keep centered` podczas hold-`C` oraz czyszczeniem na `WindowDeactivate`/zmianie strony).
3. HF-08 (Domyslne `Keep centered = True` + persystencja):
   - Dodaj `"preview_keep_centered": True` w `settings_defaults.py`, wczytuj przed podpieciem sygnalu w `audio_preview.py:519`, zapisuj w `_on_tgl_centered_changed` i zaktualizuj `export_state_for_rebuild`/`restore_state_after_rebuild` (wg `D4`).
4. HF-09 (Suwak glosnosci 0-200%, srodek = 100% - wg Decyzji D2):
   - Zakres `0..200`, domyslna wartosc `100` (dokladny srodek paska, szerokosc `<= config.S(76)`), opcjonalna subtelna kreska srodka `100%` + `IDETooltip` z procentami podczas najechania/przeciagania.
   - Zaimplementuj realne wzmocnienie `> 100%` zgodnie z zatwierdzona Decyzja `D2` (zweryfikuj empirycznie na prawdziwym `QMediaPlayer` + `QAudioBufferOutput`/`QAudioSink`, czy dziala `playbackRate`, seek, zmiana urzadzenia i `setMuted(True)` bez podwojnego wzmocnienia na Linux!) oraz usun/zdebouncuj spam watkow `pactl` z `_force_system_volume`.
5. HF-10 (Uklad dolnego paska):
   - W `src/gui/components/audio_preview.py:638-726`: przenies odrebna pigulke `view_pill` (przyciski Video i Timeline) pomiedzy `zoom_pill` (`- / Fit / +`) a `cb_speed` (`1.0x`), zachowujac ja jako osobna pigulke i idealne wycentrowanie srodka.
6. HF-11 (Scalanie wieloczesciowych blokow `(...)` na osi czasu):
   - W `src/gui/components/waveform_timeline.py` (`_get_indexed_word_handles_cache`, `_collect_word_handles`, `_apply_handle_time`, `reset_boundary_to_original`, `jump_to_adjacent_word`): scalaj sasiednie wpisy `is_inaudible` wylacznie w warstwie widoku w jeden spojny blok `(...)` (zero mutacji `words_data`!), zachowujac pelna obsluge klikniec, PPM (`Show in transcript`), przeciagania lewej/prawej krawedzi (z monotonicznym dociskiem wewnetrznych elementow + Undo + Reset), klodek i niezaleznych blokow ciszy w srodku.
   - W `src/gui/components/audio_preview.py:2658` (`_get_cached_highlight_index`): pomijaj ukryte pod-fragmenty `is_inaudible` za `w_0`, zeby podswietlenie karaoke na transkrypcie nie gaslo w polowie bloku `(...)`.

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/test_h3_playback_timeline_ux.py` (adaptacyjny PLL + S8 niezmienniki, warm `skip_cuts` bez pauzy i bez podwojnego skoku, hold-`C` z `isAutoRepeat` i blokada w inputach, persystencja `Keep centered`, suwak 0-200%, kolejnosc kontrolek w dolnym pasku + wycentrowanie, scalanie wieloczesciowych `(...)` z dragiem/Undo/Reset/karaoke).
- Wygeneruj zrzuty PNG dolnego paska w `tests/artifacts/` dla skal `75%`, `100%`, `150%`, `200%` oraz `1280px` i obejrzyj KAZDY PNG przez `read_file`!
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen; sprawdz plynność i `Skip cuts` w VM `badwords-win11` (jesli audio/UI dostepne) i daj PO krotka checkliste reczna.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `H3` w `docs/PRE_RELEASE_420_HOTFIX_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj devlog (`reddit-devlog` z angielskimi PNG nowego doku!), zrob commit i `git push all main`.
```

---

### H4. Plynnosc okien i UI: Windows resize bez migotania, natychmiastowy `Analyze`, pre-load Ustawien, `%` pobierania modeli, macOS skala i ikona (`HF-12`, `HF-13`, `HF-14`, `HF-15`, `HF-16`, `HF-17`)

- **Cel:** Wyeliminowanie wszystkich irytujacych artefaktow i opoznien interfejsu na Windows i macOS: koniec migotania calego UI podczas zmiany rozmiaru okien na Windows (`mixins.py` Red Zone), natychmiastowe przelaczenie na pasek postepu po kliknieciu `Analyze` / `Fast Silence` (koniec 0.5-4 s freeze przez leniwy import `faster_whisper`), blyskawiczne pierwsze otwarcie Ustawien (wg Decyzji `D3`), dokladny procentowy postep pobierania modeli AI na wszystkich 4 backendach, natychmiastowe skalowanie UI na macOS poza Fullscreen Space oraz realna aktualizacja ikony `BadWords.app` na macOS (wg Decyzji `D5`).
- **Zakres plikow:** `src/gui/components/mixins.py` (Red Zone - ostroznie!), `src/gui/components/titlebar.py`, `src/gui/main_window.py`, `src/gui/dialogs/settings_dialog.py`, `src/gui/components/waveform_timeline.py` (nieblokujace wygaszanie `_worker` bez `.wait(250)`), `src/gui/utils.py` (macOS ikona `.app` bez AppKit w watku roboczym), `src/engine/transcription.py` (statyczna tabela modeli bez importu `faster_whisper` + ASCII `tqdm` / `DL_PROGRESS:`), `src/engine/wcpp_backend.py`, `src/engine/asr_v2.py`, `src/engine/audio_engine.py`, `tests/test_h4_ui_flicker_progress_macos.py`.
- **Ryzyka regresji i niezmienniki `CEMENTED.md`:**
  - **Red Zone Sekcja 4 (`mixins.py`):** Nigdy nie wywolywac `self.winId()` w `nativeEvent` (tylko `msg.hWnd`); zachowac `WM_NCCALCSIZE` (`compute_win_nccalcsize_rect`), `WM_NCPAINT=0`, `WM_NCACTIVATE=1`, `DWMWCP_DONOTROUND`, `DWMWA_BORDER_COLOR`, `DWMWA_CLOAK`, zero bialych blyskow przy rozszerzaniu okna i przy unmaximize/rip, 1 px ramke `#101010` w trybie okienkowym (ukryta po maksymalizacji), zero mikro-okienek przy starcie!
  - **Sekcja 9 (`app_icon` na Windows):** NIGDY nie wywolywac `apply_app_icon_everywhere()` ani `setWindowIcon()` na widocznych frameless oknach Windows (`app_icon` pozostaje w `RESTART_REQUIRED_KEYS` na Windows).
  - **Sekcja 11 (macOS):** Zachowac `setParent(None)` zakaz w `rebuild_ui_for_scale()`, natywne `[nsWindow close]` i odroczenie przebudowy `MainWindow` WYLACZNIE przy prawdziwym Fullscreen Space (`was_fs=True`).
  - **Sekcja 12 (`S1A`):** Nigdy nie przywracac `FakeTTY` ani surowego `tqdm` psujacego `cp1252`; strumien pobierania pozostaje w 100% ASCII/UTF-8 (`errors="replace"`).
- **Definition of Done:**
  - `HF-12`: brak pelnoekranowego GDI `FillRect` na calym obszarze w `WM_ERASEBKGND` (zwracamy `(True, 1)` przy zachowaniu ciemnego `WNDCLASS` brusha na nowe powierzchnie), `_WindowBorderOverlay` z maska 1 px obwodu (`setMask(outer - inner)` / 4 cienkie paski, zero inwalidacji wnetrza), `WS_CLIPCHILDREN` i brak `CS_HREDRAW|CS_VREDRAW`, `SetWindowRgn(..., False)`, `_record_normal_geometry` zdebouncowane/na `WM_EXITSIZEMOVE`, odchudzenie `resizeEvent` w `titlebar.py`/`settings_dialog.py`/`main_window.py`; **obowiazkowa weryfikacja w VM `badwords-win11`** (brak migotania i brak bialych paskow przy szybkim rozciaganiu obu okien!).
  - `HF-13`: `model_cache_folder()` nie importuje `faster_whisper` (0 ms, statyczny slownik repozytoriow), klikniecie `Analyze` i `Fast Silence` natychmiast po walidacji robi `go_to_page(1)` + `repaint()` + `processEvents()` i przenosi reset/zapis/start watkow do `QTimer.singleShot(0, ...)`; `WaveformTimelineWidget.reset_view_for_new_session()` nie robi `.wait(250)`.
  - `HF-14`: cichy, bezblyskowy preload `SettingsDialog` w tle (wg `D3`), z ochroną `UpdateCheck` / `closeEvent` i testem zero zdarzen `Show`/`WinIdChange`.
  - `HF-15`: wszystkie 4 sciezki pobierania (`faster-whisper`, `mlx-whisper`, `whisper.cpp` GGML, ONNX alignery + Silero VAD) emituja realny postep `%` (`DL_PROGRESS: N`) przez cichy ASCII `tqdm` + fallback byte-watcher/streaming `Content-Length`, a `ProcessingView` wyswietla deterministyczny pasek + procent w komunikacie statusu.
  - `HF-16`: po `Apply` w zwyklym oknie na macOS (`was_fs == False`) zarowno `SettingsDialog`, jak i `MainWindow` natychmiast przebudowuja sie i przerysowuja w 100% bez czekania na zamkniecie Ustawien (poprawne gniazdowanie `setUpdatesEnabled`, `layout().activate()`, odswiezenie marginesow `_CenteredPageHost` i canvasu/paneli + `repaint()`).
  - `HF-17`: na macOS zmiana `app_icon` przy `Apply` (oraz przy niezgodnosci na starcie po aktualizacji) aktualizuje `set_macos_runtime_icon()` na glownym watku i kopiuje `.icns` -> `BadWords.app/Contents/Resources/icon.icns` + `touch` + `codesign --force --deep --sign -` + `lsregister -f` + `noteFileSystemChanged` w tle (wg `D5`), bez ruszania niezmiennika Windows!
  - Testy regresyjne + `python3 run_tests.py` PASS + sprawdzenie PNG (pasek z `%` pobierania) + weryfikacja w `badwords-win11` VM.

**Mikro-prompt do wklejenia (Sesja H4):**
```text
Realizujemy Sesje H4 z docs/PRE_RELEASE_420_HOTFIX_PLAN.md: Usuniecie migotania przy resizingu na Windows (HF-12), natychmiastowy ekran postepu po Analyze (HF-13), bezpieczny pre-load SettingsDialog (HF-14 wg Decyzji D3), dokladny procent pobierania modeli (HF-15), natychmiastowa skala na macOS poza Fullscreen (HF-16) oraz aktualizacja ikony BadWords.app na macOS (HF-17 wg Decyzji D5).

ZASADY:
- Przeczytaj najpierw: docs/DEV_STATE.md, docs/PRE_RELEASE_420_HOTFIX_PLAN.md (Sekcja H4 oraz zatwierdzone Decyzje D3 i D5), docs/CEMENTED.md (OBOWIAZKOWO Sekcje 4, 9, 11 i 12 - Red Zone!) oraz .agents/skills/crash-reports/SKILL.md.
- RED ZONE (`mixins.py`): zachowaj 100% niezmiennikow Sekcji 4 (`msg.hWnd`, brak `self.winId()` w `nativeEvent`, `WM_NCCALCSIZE`, `DWMWA_CLOAK`, `DWMWCP_DONOTROUND`, `DWMWA_BORDER_COLOR`, 1 px ramka `#101010`, brak mikro-okienek przy starcie).
- Zachowaj niezmiennik Windows dla `app_icon` (Sekcja 9: na Windows `app_icon` zostaje w `RESTART_REQUIRED_KEYS`, nigdy `setWindowIcon()` na widocznym oknie frameless!).
- Zero `FakeTTY`, zero emoji, wylacznie `-`.

DO WDROZENIA:
1. HF-12 (Koniec migotania przy zmianie rozmiaru okien na Windows):
   - W `src/gui/components/mixins.py`:
     * W `WM_ERASEBKGND`: przestan robic pelnoekranowy GDI `FillRect` na calym kliencie na kazdym kroku resizingu (powoduje stroboskop DWM z `BitBlt` Qt!); zwracaj `(True, 1)` pozostawiajac ciemny `GCLP_HBRBACKGROUND` jako zabezpieczenie przed bialym tlem.
     * Zabezpiecz `_WindowBorderOverlay` maska 1 px obwodu (`QRegion(outer).subtracted(QRegion(inner))` lub 4 osobne 1 px paski krawedziowe), aby nie inwalidowal 100% widgetow pod soba przy kazdym 1 px dragu (zachowujac widoczna 1 px ramke `#101010` w trybie okienkowym i ukrywanie przy maksymalizacji).
     * Upewnij sie, ze `WS_CLIPCHILDREN` jest ustawione, wyczysc `CS_HREDRAW | CS_VREDRAW` na klasie okna jesli obecne, w `_enforce_win_dwm_attributes()` uzyj `SetWindowRgn(hwnd, None, False)` (bez wymuszania dodatkowego przerysowania), i odrocz `_record_normal_geometry()` z kazdego piksela `resizeEvent` na `WM_EXITSIZEMOVE` / debounce.
   - Odchudz per-pikselowe `resizeEvent`: zcache'uj pomiar HTML w `titlebar.py:483` (`update_dropdown_placement`), nie zmieniaj `left_panel.setFixedWidth` w `settings_dialog.py:703` gdy wynikowa szerokosc sie nie zmienila, i zdebouncuj kosztowne przeliczenia w `main_window.py:989`.
2. HF-13 (Natychmiastowe pokazanie `ProcessingView` po kliknieciu `Analyze` i `Fast Silence`):
   - W `src/engine/transcription.py:876-892` (`model_cache_folder`): zastap `from faster_whisper.utils import _MODELS` statycznym slownikiem oficjalnych repozytoriow Whisper (0 ms, ZERO importu `faster_whisper`/`ctranslate2`/`av`/`onnxruntime` na watku GUI!).
   - W `src/gui/main_window.py` (`_on_start_analysis` i `_on_fast_silence`): zaraz po lekkiej walidacji (zachowujac niezmiennik S3 - bledy walidacji nigdy nie wpadaja na spinner!) natychmiast wykonaj `go_to_page(1)` + reset paska + `self.repaint(); QApplication.processEvents()`, a dopiero w `QTimer.singleShot(0, ...)` wykonuj `_reset_session_media_state()`, `save_preferences()`, RPC Resolve i start watkow.
   - W `src/gui/components/waveform_timeline.py:441`: zastap blokujace `self._worker.wait(250)` nieblokujacym wygaszeniem (`disconnect` + `requestInterruption()` + pula wycofanych watkow).
3. HF-14 (Bezpieczny pre-loading `SettingsDialog` w tle - wg Decyzji D3):
   - W `src/gui/main_window.py` i `src/gui/dialogs/settings_dialog.py`: odpalaj cichy pre-loading na idle `QTimer` (~800-1200 ms po pierwszym wyswietleniu okna glownego, NIGDY w `BootSplash`, bez `winId()`/`show()`, bez wczesnego `UpdateCheckThread` przed `showEvent`, pauzujac przyrostowe budowanie podczas aktywnej analizy AI) i zadbaj o `_stop_background_tasks()` przy zamykaniu aplikacji.
4. HF-15 (Dokladny procentowy postep pobierania modeli AI w aplikacji):
   - Dla wszystkich 4 sciezek (`faster-whisper`, `mlx-whisper`, `whisper.cpp` GGML, ONNX alignery + Silero VAD) w `transcription.py`, `wcpp_backend.py`, `asr_v2.py` i `audio_engine.py`: podepnij cicha klase ASCII `tqdm` (lub strumieniowe pobieranie `Content-Length` + lekki fallback byte-watcher katalogu cache gdy `hf_xet` ominie `tqdm`) emitujaca `DL_PROGRESS: <pct>`.
   - W `transcription.py:762-766` oraz `audio_engine.py:1033-1050`: przekazuj deterministyczny procent `1..100` do `progress_callback(pct)` ORAZ aktualizuj komunikat statusu z procentem (np. `"Downloading model... (42%)"`), bez powrotu do `FakeTTY`.
5. HF-16 (Natychmiastowe skalowanie UI na macOS po `Apply` poza Fullscreen Space):
   - W `src/gui/dialogs/settings_dialog.py` i `src/gui/main_window.py`:
     * Odroczenie przebudowy `MainWindow` (`_pending_scale_rebuild`) stosuj WYLACZNIE gdy `SettingsDialog` lub `MainWindow` jest w prawdziwym macOS Fullscreen Space (`isFullScreen()`), nigdy w zwyklym oknie desktopowym / zmaksymalizowanym.
     * Napraw przedwczesne `setUpdatesEnabled(True)` w `_build_ui():1470` podczas `rebuild_ui_for_scale()`, wymus `layout().activate()`, odswiezenie marginesow `_CenteredPageHost` oraz pelna post-layout synchronizacje i `repaint()` na obu oknach (`SettingsDialog` + nieaktywnym w tle `MainWindow` na macOS).
6. HF-17 (Aktualizacja ikony `BadWords.app` na macOS - wg Decyzji D5):
   - W `src/gui/utils.py` (`update_macos_bundle_icon`) i `src/gui/dialogs/settings_dialog.py`:
     * Napraw blad watkowania (AppKit `set_macos_runtime_icon` WYLACZNIE na watku glownym!).
     * Rozszerz wykrywanie sciezki `.app` (biezacy bundle + `~/Applications/BadWords.app` + `/Applications/BadWords.app`).
     * Po skopiowaniu `icon_<name>.icns` -> `Contents/Resources/icon.icns` wykonaj w watku w tle: `touch` (`Info.plist` + `.app`), `codesign --force --deep --sign - <bundle>`, `lsregister -f <bundle>`, `noteFileSystemChanged` (plus `killall Dock` tylko jesli PO wybral `D5-B`).
     * Na macOS wywoluj aktualizacje natychmiast przy `Apply` (a na Windows nadal zachowaj wymog restartu bez dotykania `setWindowIcon` na widocznym oknie!).

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/test_h4_ui_flicker_progress_macos.py` (brak `FillRect` w `WM_ERASEBKGND` + maska `_WindowBorderOverlay`, 0-importowy `model_cache_folder`, brak `WaveformWorker.wait`, zero `Show`/`WinIdChange` podczas preloadu Ustawien, parsowanie i status `%` dla wszystkich 4 sciezek pobierania, macOS non-FS natychmiastowy rebuild + zachowanie `was_fs=True`, macOS `update_macos_bundle_icon` z glownowatkowym AppKit i bezpiecznym `codesign`).
- Wyrenderuj PNG `ProcessingView` z procentem pobierania do `tests/artifacts/` i obejrzyj przez `read_file`.
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen ORAZ **zweryfikuj na zywo w VM `badwords-win11`** (resizing okna glownego i Ustawien bez migotania i bez bialych paskow + brak mikro-okienek na starcie!).
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `H4` w `docs/PRE_RELEASE_420_HOTFIX_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj devlog (`reddit-devlog`), zrob commit i `git push all main`.
```

---

### H5. Instalator Rust, CLI fallback, instrukcja startu (11 jezykow), `ffprobe`, sciezki MAS i utwardzenie `pip` (`HF-19`, `HF-20`, `HF-21`, czesc instalatorowa `HF-01` i `HF-05`)

- **Cel:** Dopracowanie instalatora Rust oraz skryptow instalacyjnych/aktualizacyjnych na wszystkich 3 systemach: natywne okno bledu przy braku OpenGL/GPU + poprawna komenda dla biezacego OS + naprawione menu CLI fallback, zlokalizowana instrukcja uruchamiania aplikacji na ekranie koncowym (GUI i CLI, 11 jezykow wg `D6`), pakowanie `ffprobe` razem z `ffmpeg` (domkniecie `HF-05` w instalatorze), wdrazanie skryptow do kontenerow MAS na macOS (domkniecie `HF-01` w instalatorze) oraz wyeliminowanie ostrzezenia `FileNotFoundError` na `onnxruntime-...whl` podczas aktualizacji na Windows (`HF-21`).
- **Zakres plikow:** `installer/src/main.rs`, `installer/src/engine.rs`, `installer/src/i18n.rs`, `installer/src/os/mod.rs`, `installer/src/os/windows.rs`, `installer/src/os/linux.rs`, `installer/src/os/macos.rs`, `setupfiles/setup.py`, `setupfiles/updater.py`, `setupfiles/asr_sync.py`, `setupfiles/windows-setup.ps1`, `setupfiles/linux-setup.sh`, `setupfiles/mac-setup.sh`, testy Cargo i Python.
- **Ryzyka regresji i niezmienniki `CEMENTED.md`:**
  - `.github/workflows/installer_test.yml` oraz `setupfiles/updater.py:1615`: tryby `--cli --install ...`, `--cli --repair ...`, `--cli --uninstall ...`, `--headless --install ...` MUSZA pozostac w 100% nieinteraktywne!
  - `linux-setup.sh` i `mac-setup.sh` MUSZA eksportowac `BADWORDS_BOOTSTRAP=1` przed uruchomieniem binarki GUI, zeby przy bledzie GPU nie otworzyl sie blokujacy `kdialog`/`zenity`/`osascript` hamujacy automatyczny fallback do Pythona!
  - Zachowac `+crt-static` na Windows, BOM-free ASCII w `setupfiles/*.ps1`, zero `nvidia-*`/`torch` na maszynach bez NVIDII (Sekcja 12), i brak przepełnienia w niezmiennym oknie `650x550` (`392x415` px panel prawy) dla najdluzszych jezykow (DE, PL, RU, UK, ZH).
  - Nie zepsuc czyszczenia starych paczek `torch`/`nvidia-*` z Decyzji 2A przy przelaczeniu `engine.rs:4361` na `skip_pip = true`!
- **Definition of Done:**
  - `HF-19`: natywny dialog bledu GPU na Windows (`MessageBoxW`), Linux (`kdialog` -> `zenity` -> `xmessage`) i macOS (`osascript`) + `std::panic::set_hook` pokrywajacy `panic = "abort"` (tlumiony gdy `BADWORDS_BOOTSTRAP=1`); komenda fallback w komunikacie dopasowana do OS (`windows-setup.ps1` / `linux-setup.sh` / `mac-setup.sh`); `setup.py:4747` nie pomija menu przy samym `--version` (tylko przy `--install` / `--non-interactive`), zachowujac przypiecie wersji wewnatrz menu; samo `--cli` bez flag akcji w Rust pokazuje interaktywne menu `[1-5, 0]`; `linux-setup.sh` i `mac-setup.sh` ustawiaja `BADWORDS_BOOTSTRAP=1`.
  - `HF-20`: estetyczna karta "Jak uruchomic BadWords" (Desktop / w DaVinci Resolve / BadWords Bridge) na ekranie `Screen::Complete` (dla Install/Update/Repair/Move/Reset, NIE dla Uninstall/Error) oraz w podsumowaniu `setup.py`, przetlumaczona na 11 jezykow (wg `D6`, w tym poprawka PT w `i18n.rs:489` i runtime loader systemowej czcionki CJK dla `zh`), mieszczaca sie czysto w `650x550` bez ucinania.
  - `HF-21`: w `installer/src/engine.rs` usuniete 3-krotne powtarzanie instalacji `onnxruntime` (scalenie `core_pkgs` + `faster-whisper`/`av<19`, czyszczenie legacy przed pip, `skip_pip = true` przy kroku 10 `asr_sync.py`); izolowany krotki katalog tymczasowy `TMP`/`TEMP` per wywolanie `pip` + pojedynczy automatyczny retry (1.5 s backoff) dla przejsciowych bledow Windows (`FileNotFoundError`, `pip-unpack-`, `WinError 32`, `PermissionError`) w `engine.rs`, `asr_sync.py` i `setup.py`; w `updater.py` zamiana `venv_pip` na `[venv_py, "-m", "pip", ...]`.
  - Domkniecie `HF-05` w instalatorze: `engine.rs::ensure_ffmpeg` rozpakowuje i kopiuje `ffprobe.exe`/`ffprobe` razem z `ffmpeg` (i sprawdza jego obecnosc).
  - Domkniecie `HF-01` w instalatorze i skryptach: `installer/src/os/mod.rs:417`, `engine.rs:5460`, `setup.py:192`, `updater.py:1291` uwzgledniaja istniejace kontenery MAS na macOS i wdrazaja `BadWords Bridge.lua` do wszystkich istniejacych katalogow Resolve (bez `break` po pierwszym).
  - `cd installer && cargo check && cargo test` PASS + `python3 run_tests.py` PASS + test w VM `badwords-win11` i `badwords-linux-kde`.

**Mikro-prompt do wklejenia (Sesja H5):**
```text
Realizujemy Sesje H5 z docs/PRE_RELEASE_420_HOTFIX_PLAN.md: Instalator Rust na nieobslugiwanym GPU + poprawny komunikat OS + menu CLI fallback (HF-19), ekran koncowy z instrukcja startu (HF-20 wg Decyzji D6), utwardzenie pip/onnxruntime na Windows (HF-21) oraz domkniecie ffprobe (HF-05) i sciezek MAS (HF-01) w instalatorze i skryptach.

ZASADY:
- Przeczytaj najpierw: docs/DEV_STATE.md, docs/PRE_RELEASE_420_HOTFIX_PLAN.md (Sekcja H5 oraz zatwierdzone Decyzje D1 i D6), docs/CEMENTED.md (Sekcje 6 i 12) oraz .agents/skills/crash-reports/SKILL.md.
- NIE psuj trybow nieinteraktywnych uzywanych przez CI (`.github/workflows/installer_test.yml`: `--cli --install ...`) ani przez `updater.py` (`--headless --install`).
- Zachowaj BOM-free ASCII w `setupfiles/*.ps1`, static CRT (`+crt-static`) w Rust, zero `nvidia-*`/`torch` na maszynach bez NVIDIA i wylacznie `-` (zero dlugich myslnikow).

DO WDROZENIA:
1. HF-19 (Natywny dialog bledu GPU + komenda per-OS + menu CLI):
   - W `installer/src/os/mod.rs` (+ `linux.rs`/`macos.rs`): rozbuduj `show_fatal_error_box()` o natywne okno bledu na Linux (`kdialog --error` -> `zenity --error --no-markup` -> `xmessage`) i macOS (`osascript display dialog ... with icon stop`), obok istniejacego `MessageBoxW` na Windows.
   - W `installer/src/main.rs`: dodaj `std::panic::set_hook` przed `eframe::run_native` (log + `show_fatal_error_box` gdy brak `BADWORDS_BOOTSTRAP`), zamien zahardkodowana komende PowerShell w linii 173 na wlasciwa dla biezacego OS (`windows-setup.ps1` / `linux-setup.sh` / `mac-setup.sh`), a dla samego `--cli` bez zadnej flagi akcji (`--install`/`--dir`/`--repair`/`--reset`/`--uninstall`/`--branch`/`--dev`) wyswietl interaktywne menu CLI `[1-5, 0]`.
   - W `setupfiles/linux-setup.sh` i `setupfiles/mac-setup.sh`: ustawiaj `BADWORDS_BOOTSTRAP=1` przy uruchamianiu binarki GUI (i sprawdzaj proces nieco dluzej niz 0.4 s, np. petla do ~1.5 s), aby dialog bledu nie blokowal fallbacku.
   - W `setupfiles/setup.py:4747`: zmien `elif ARGS.install or ARGS.version:` tak, aby samo `--version <tag>` NIE omijalo interaktywnego menu `[1-5, 0]`, lecz przekazywalo przypiety tag wersji do wybranych opcji w menu (pominiecie menu wylacznie przy `--install` lub `--non-interactive`).
2. HF-20 (Ekran koncowy z instrukcja uruchamiania - wg Decyzji D6):
   - W `installer/src/i18n.rs`: dodaj zwięzle, zrozumiale teksty instrukcji uruchomienia (Desktop / w DaVinci Resolve / BadWords Bridge) dla wszystkich jezykow (w tym `zh` + lekki runtime loader systemowej czcionki CJK w `main.rs` jesli zatwierdzono `D6-A`; popraw literowke `btn_skip_predownload` w `Language::Pt` linia 489).
   - W `installer/src/main.rs` (`Screen::Complete`): dodaj estetyczna ciemna karte z 3 punktami instrukcji pod podsumowaniem (dla sukcesu InstallUpdate/Repair/Move/Reset; NIE dla Uninstall/Error), sprawdzajac mieszczenie sie w `392x415` px dla najdluzszych jezykow (DE, PL, RU, UK).
   - W `setupfiles/setup.py:3833-3856`: zaktualizuj panel podsumowania CLI o wszystkie 3 sposoby uruchomienia.
3. HF-21 (Utwardzenie `pip` / `onnxruntime` na Windows):
   - W `installer/src/engine.rs`: uniknij 3-krotnego instalowania `onnxruntime` (polacz instalacje pakietow core + `faster-whisper`/`av<19`, wykonaj czyszczenie legacy 2A przed pip lub przez dedykowany tryb i przekaz `skip_pip = true` w kroku 10 `asr_sync.py`); w `run_pip_install_streaming` uzywaj swiezego krotkiego katalogu `TMP`/`TEMP` (czyszczonego po wyjsciu) i dodaj 1 automatyczny retry (1.5 s) na przejsciowe bledy Windows (`FileNotFoundError`, `Errno 2`, `pip-unpack-`, `WinError 32`, `PermissionError`) bez straszenia uzytkownika ostrzezeniem jesli retry sie powiedzie.
   - Dodaj ten sam retry + czysty katalog temp w `setupfiles/asr_sync.py` i `setupfiles/setup.py`; w `setupfiles/updater.py` zamien bezposrednie `venv_pip` (`pip.exe`) na `[venv_py, "-m", "pip", ...]`.
4. Domkniecie `HF-05` i `HF-01` w instalatorze/skryptach:
   - `installer/src/engine.rs` (`ensure_ffmpeg`): wyciagaj i kopiuj rowniez `ffprobe.exe` / `ffprobe` z tych samych archiwow obok `ffmpeg`.
   - `installer/src/os/mod.rs:417`, `installer/src/engine.rs:5460`, `setupfiles/setup.py:192`, `setupfiles/updater.py:1291`: dolacz istniejace sciezki kontenerow MAS na macOS i wdrazaj `BadWords Bridge.lua` (oraz `BadWords.py`) do wszystkich istniejacych katalogow Resolve (bez `break` po pierwszym).

WERYFIKACJA:
- Dodaj testy jednostkowe w Rust (`installer/src/engine.rs` / `i18n.rs`) i Python (`tests/test_h5_installer_cli_pip.py`: menu `setup.py` z `--version`, retry `pip` na `FileNotFoundError`, MAS script dirs, obecność `ffprobe` w `ensure_ffmpeg`, ASCII/BOM-free check `windows-setup.ps1`).
- Uruchom `cd installer && cargo check && cargo test`, `python3 run_tests.py`, `python3 -m compileall src`.
- Zweryfikuj instalator/aktualizacje w VM `badwords-linux-kde` i `badwords-win11` (oraz sprawdz wizualnie ekran koncowy w najdluzszych jezykach) i przygotuj krotka checkliste reczna dla PO.
- Zaktualizuj `docs/DEV_STATE.md`, odhacz `H5` w `docs/PRE_RELEASE_420_HOTFIX_PLAN.md`, zsynchronizuj `/mnt/dump/BadWords FILES/`, przygotuj devlog (`reddit-devlog`), zrob commit i `git push all main`.
```

---

### H6. Finalne domkniecie `4.2.0`: szlif logow `HF-22`, opisy PPM (`HF-23`), zamkniecie `#017` i finalny check przed tagiem `v4.2.0`

- **Cel:** Domkniecie wszystkich materialow wydaniowych, lekka higiena diagnostyczna z `HF-22`, formalne zamkniecie raportu `#017` (`raport/open/` -> `raport/resolved/`) oraz koncowy przeglad jakosci calego repozytorium przed utworzeniem stabilnego wydania `v4.2.0`.
- **Zakres plikow:** `src/osdoc.py` (deduplikacja `PATH` w `setup_cuda_dll_paths`), `src/engine/asr_v2.py` (rozbicie `load=/infer=/align=` w jednej linii logu koncowego), `src/config/release_notes.json`, `CHANGELOG.md`, `devlogs/2026-12-02_badwords-4-2-0/post.md`, `docs/CEMENTED.md` (uzupelnienie nowych `# INVARIANT:` jesli dodano w `H1`-`H5`), `docs/DEV_STATE.md`, `raport/open/2026-12-02_017_364d0b19_macos` -> `raport/resolved/`.
- **Ryzyka regresji i niezmienniki `CEMENTED.md`:**
  - `src/config/release_notes.json` musi pozostac zwiezly (bez przepełnienia `UpdateNotifyDialog`), w 100% po angielsku, bez dlugich myslnikow (`-` tylko ASCII).
  - Nie modyfikowac zadnych progow/parametrow ASR v2 przy dodawaniu licznikow czasu w logu.
  - Zweryfikowac `wc -m .agents/rules/architecture.md .agents/rules/lessons_and_standards.md < 4000`.
- **Definition of Done:**
  - `HF-22`: `setup_cuda_dll_paths()` deduplikuje wpisy `PATH` (koniec powtarzajacych sie linii w logu), `asr_v2.py` loguje `load=X.Xs, infer=Y.Ys, align=Z.Zs`.
  - `HF-23`: `release_notes.json`, `CHANGELOG.md`, `devlogs/2026-12-02_badwords-4-2-0/post.md` i gotowy szkic opisu GitHub Release zawieraja czytelny opis nowych akcji pod **PPM** na transkrypcie (edycja slowa, dzielenie slowa, transkrypcja `(...)`, skok do fali, usuwanie) i na osi czasu (pokaz w transkrypcie, klodki krawedzi, reset do domyslnych, blokady/dodawanie/usuwanie blokow ciszy, Zoom to fit) oraz skrocone podsumowanie poprawek `H1`-`H5`.
  - `raport/open/` jest PUSTE (`#017` zaktualizowane w `report.json` i przeniesione do `raport/resolved/`).
  - Wszystkie bramy jakosci zielone: `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen, `cd installer && cargo check && cargo test`, czystosc `git status`, zsynchronizowane `/mnt/dump/BadWords FILES/`, commit i `git push all main`.

**Mikro-prompt do wklejenia (Sesja H6):**
```text
Realizujemy finalna Sesje H6 z docs/PRE_RELEASE_420_HOTFIX_PLAN.md: Lekka higiena logow HF-22, opisy akcji pod PPM (HF-23), zamkniecie raportu #017 i koncowy odbior jakosci przed tagiem v4.2.0.

ZASADY:
- Przeczytaj najpierw: docs/DEV_STATE.md, docs/PRE_RELEASE_420_HOTFIX_PLAN.md (Sekcja H6), docs/CEMENTED.md, .agents/skills/crash-reports/SKILL.md, .agents/skills/reddit-devlog/SKILL.md oraz .agents/skills/session-closeout/SKILL.md.
- Uzywaj wylacznie zwyklego myslnika ASCII `-` (zero dlugich myslnikow w kodzie, JSON, Markdown i odpowiedzi).
- NIE tworz jeszcze tagu git ani GitHub Release, dopoki PO nie potwierdzi (przygotuj gotowy tekst opisu GitHub Release).

DO WDROZENIA:
1. HF-22 (Opcjonalna higiena diagnostyczna bez zmiany zachowania):
   - W `src/osdoc.py` (`setup_cuda_dll_paths`): deduplikuj dodawane sciezki w `os.environ["PATH"]` i rejestruj katalogi DLL maksymalnie raz na proces.
   - W `src/engine/asr_v2.py`: dodaj w koncowej linii logu `[ASRv2] Finished ...` krotkie rozbicie `load=X.Xs, infer=Y.Ys, align=Z.Zs`.
2. HF-23 (Opisy funkcji pod PPM i odswiezenie materialow wydaniowych `4.2.0`):
   - Uzupelnij `src/config/release_notes.json` (zwiezle punkty pod `UpdateNotifyDialog`), `CHANGELOG.md` oraz `devlogs/2026-12-02_badwords-4-2-0/post.md` o wyrazny opis nowych akcji pod **PPM**:
     * Transkrypt: `Edit word`, `Transcribe (...)`, `Split word (add space)`, `Jump to waveform`, `Delete from transcript`.
     * Os czasu: `Show in transcript`, `Lock/Unlock boundary`, `Reset boundary to BadWords default`, `Lock/Keep/Restore/Add/Remove silence block`, `Zoom to fit`.
   - Uwzglednij tez najwazniejsze usprawnienia z `H1`-`H5` (m.in. skrot `C` z przytrzymaniem, glosnosc 0-200%, szybsze i plynniejsze UI/odtwarzanie, naprawione XML/Bridge/Proxy) i przygotuj gotowy tekst opisu dla GitHub Release `v4.2.0`.
3. Zamkniecie raportu `#017` (`crash-reports` skill):
   - Zaktualizuj `raport/open/2026-12-02_017_364d0b19_macos/report.json` (`status: resolved`, `resolved_in: 4.2.0`, opis naprawy z H1) i przenies folder do `raport/resolved/`, potwierdzajac ze `raport/open/` jest puste.
4. Pelny odbior przedwydaniowy:
   - Uruchom `python3 run_tests.py`, `python3 -m compileall src`, `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`, `cd installer && cargo check && cargo test`.
   - Sprawdz `wc -m .agents/rules/architecture.md .agents/rules/lessons_and_standards.md` (< 4000 znakow) oraz skan 0 dlugich myslnikow w zmienionych plikach i `src/i18n/*.json`.
   - Odhacz `H6` w `docs/PRE_RELEASE_420_HOTFIX_PLAN.md`, zaktualizuj `docs/DEV_STATE.md` (status: Ready to tag `v4.2.0`), zsynchronizuj `/mnt/dump/BadWords FILES/`, zrob commit i `git push all main`.
```
