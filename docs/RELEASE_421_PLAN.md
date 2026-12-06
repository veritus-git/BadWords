<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# Plan Wdrozenia BadWords `4.2.1` (`RELEASE_421_PLAN.md`)

> **Cel dokumentu:** Dowiezienie stabilnej aktualizacji **BadWords `4.2.1`** w 5 niezaleznych, szybkich etapach (`E1` -> `E5`), naprawiajacych krytyczne problemy z polaczeniem DaVinci Resolve 21.1.2 / 21.2 (Issue #21, wzorce z `tmoroney/auto-subs`), wszystkie 9 otwartych raportow z `raport/open/` (`#022`-`#030`), desynchronizacje przy recznych przerwach na osi czasu (`#012`), pelny UX podgladu proxy i sprzatania dysku (`#002`, `#013`), migotanie okien na Windows (`#001`/`HF-12`) oraz zalegle dopracowania UI/instalatora z `docs/BACKLOG_421.md`.
>
> **Jak z tego korzystac:** Wybierasz kolejny otwarty etap (`[ ]`), kopiujesz jego **Mikro-prompt do wklejenia** do swiezego czatu z AI i realizujesz wylacznie ten jeden zakres. Po zakonczeniu kazdego etapu agent uruchamia testy, sprawdza wizualnie zrzuty PNG / maszyny wirtualne (`badwords-win11`, `badwords-linux-kde`), aktualizuje `docs/DEV_STATE.md`, synchronizuje `/mnt/dump/BadWords FILES/`, robi commit + `git push all` oraz odhacza etap tutaj (`[x]`).
>
> **Wazne o `raport/open/` i `raport/notes/`:** Kazdy etap zamyka przypisane mu raporty w `raport/open/` (aktualizacja `report.json` + przeniesienie do `raport/resolved/`) dopiero po realnej weryfikacji poprawki. Notatki w `raport/notes/` oznaczamy jako `"status": "done"` dopiero po potwierdzeniu przez PO lub zakonczeniu danego etapu.

---

## Zatwierdzone decyzje Product Ownera (`CONFIRM`)

1. **Decyzja 1A (Podpowiedz proxy dla plikow >1080p w trybie plikowym - Notatka `#002`):** Generowanie proxy w trybie plikowym (dla materialow `>1080p`, np. 2K/4K -> rozdzielczosc z ustawien) jest domyslnie **WYLACZONE** (aby uzytkownicy mocnych PC nie mieli narzutu). Gdy uzytkownik zaladuje plik `>1080p`, oryginal probuje sie normalnie odtwarzac, a w okienku Video Preview pojawia sie delikatny pasek z przyciskiem szybkiego wlaczenia proxy (np. `Enable proxy (360p)`) oraz przyciskiem `Hide` (ukryj).
2. **Decyzja 2A (Sprzatanie plikow proxy z dysku - Notatka `#013`):** Anulowane i zastapione pliki proxy sa usuwane **natychmiast**. Folder wymiany Mac App Store (`~/Library/Containers/.../BadWords/temp`) jest czyszczony dokladnie tak samo jak glowny `temp/`. Aktywne pliki proxy biezacej sesji sa dodatkowo usuwane przy zamknieciu aplikacji (zero zalegajacych gigabajtow po zakonczonym montazu, przy zachowaniu ochrony plikow innych jednoczesnie otwartych instancji BadWords).
3. **Decyzja 3A (Domyslne wycinanie czerwonego koloru vs stare zapisy `.bws` - Notatka `#015`):** W kazdym nowym projekcie w panelu bocznym kolorow przy czerwonym kolorze (`Violet` w DaVinci) checkbox `Remove` jest **domyslnie zaznaczony** (bez nowego przelacznika w Ustawieniach), a stan checkboxow `auto_cut_colors` jest zapisywany wewnatrz pliku projektu `.bws`. Przy otwieraniu starszych plikow `.bws` sprzed `4.2.1` (ktore nie mialy tego pola) czerwony pozostaje **odznaczony**, aby nic nie zniknelo uzytkownikowi samoczynnie.
4. **Decyzja 4A (Pelny zakres wydania `4.2.1`):** Realizujemy wszystkie 5 etapow (`E1` -> `E5`), lacznie z polerka instalatora (`HF-19`, `HF-20`, `HF-21`, `HF-22` i 11. jezykiem `zh`).
5. **Decyzja 5 (Zamkniecie raportow `#025`-`#028`):** Po wdrozeniu i zweryfikowaniu Etapu `E1` (naprawa Issue #21) zamykamy i przenosimy raporty `#025`, `#026`, `#027`, `#028` do `raport/resolved/` z adnotacja, ze byly skutkiem recznej edycji plikow przez autora Issue #21, a ich pierwotna przyczyna (polaczenie Resolve 21.2 / dysk `D:\` / Mostek) zostala naprawiona.

---

## Checklista postepu (`E1` - `E5`)

- [x] **E1** - Polaczenie z DaVinci Resolve 21.1.2 / 21.2 i przebudowa Mostka Lua (Issue #21, wzorce `auto-subs`, niestandardowe dyski Windows, sonda `fusionscript` / `#029`, asynchroniczny `RenderAudio` / `#023` occ 2, zamkniecie `#025`-`#028`)
- [x] **E2** - Poprawnosc i stabilnosc: desynchronizacja audio/transkrypcji przy przerwach miedzy klipami (`#012`), crashe `#022`, `#023` occ 1, `#024`, `#030`, oraz poprawki `%` pobierania modeli i audio/Ustawien macOS (`#009`)
- [ ] **E3** - Plynny Windows bez migotania przy resizingu (`#001` / `HF-12`), wyszarzanie wylaczonych dropdownow (`#008`), domyslne `Remove` dla czerwonego (`#015`) oraz `HF-13` (reszta), `HF-14`, `HF-16`, `HF-17`
- [ ] **E4** - Kompletny UX Video Proxy (`#002`: pasek `0-100%` + `%` + Anuluj/Ponow, domyslne `360p`, rozdzielone ustawienia DaVinci vs Pliki `>1080p` z paskiem `1A`, lekkie odpytywanie Resolve) oraz pelne sprzatanie proxy z dysku (`#013` / `2A`)
- [ ] **E5** - Polerka instalatora (`HF-19` reszta, `HF-20` launch guide + 11. jezyk `zh`, `HF-21` odpornosc `pip` na Windows Defender, `HF-22` logi) + finalna weryfikacja VM i wydanie `4.2.1`

---

## Mapa raportow (`raport/open/`), notatek (`raport/notes/`) i `BACKLOG_421.md`

| Zrodlo | Skrot problemu / wymagania | Etap |
| :--- | :--- | :--- |
| **GitHub #21** + **Note `#010`** | Brak wykrywania osi czasu i sciezek w Resolve Studio 21.2 na `D:\davinciresolve\`, Python 3.15, samobojstwo Mostka `Superseded`, brak `loadfile`/`SavePrefs` w 21.1.2+ | **E1** |
| **Crash `#025`-`#028`** | `TabError`/`IndentationError` z recznej edycji plikow przez autora Issue #21 (`D:\Kirill\BadWords`) | **E1** (zamkniecie po naprawie Issue #21 - Decyzja 5) |
| **Crash `#029`** | `SystemError: initialization of fusionscript failed` (ominieta sonda przy `BadWords.exe` + brak `except Exception`) | **E1** |
| **Crash `#023` (occ 2)** | Timeout 300 s w `RenderAudio` przez Mostek na 7-godzinnej osi czasu | **E1** |
| **Note `#012`** | Desynchronizacja audio i transkrypcji z wideo proxy przy recznych przerwach (ciszach) miedzy klipami na osi czasu | **E2** |
| **Crash `#022`** | `RuntimeError: Internal C++ object (QLabel) already deleted` w `settings_dialog.py:4260` po zamknieciu Ustawien < 4.5 s po wyslaniu Support | **E2** |
| **Crash `#023` (occ 1)** | Uszkodzony/niezgodny przenosny `bin/ffmpeg` na Linux bez logu przyczyny -> crash `Analysis pipeline failed` zamiast komunikatu | **E2** |
| **Crash `#024`** | `RuntimeError: Internal C++ object (_DurationProbeWorker) already deleted` w `file_drop_zone.py:527` przy ponownym upuszczeniu pliku | **E2** |
| **Crash `#030`** | `DLL load failed while importing QtWidgets` + `SelfHeal: pythonw.exe: No module named pip.__main__` | **E2** |
| **Note `#009`** | Brak `%` dla FA, Whisper `base` utknal na 40% (MLX/rozmiar), zawieszenie/crash na macOS po zmianie urzadzenia audio i ponownym otwarciu Ustawien | **E2** |
| **Note `#001`** = **`HF-12`** | Silne migotanie (flashowanie) calego UI przy zmianie rozmiaru okna glownego i Ustawien na Windows | **E3** |
| **Note `#008`** | Na Windowsie w Ustawieniach wyszarza sie tylko tekst, a wylaczone dropdowny (`CustomDropdown`) zostaja jaskrawo biale | **E3** |
| **Note `#015`** | Domyslnie zaznaczone `Remove` przy czerwonym kolorze (`Violet`) w nowych projektach + zapis w `.bws` (Decyzja 3A) | **E3** |
| **`HF-13` (reszta), `HF-14`, `HF-16`, `HF-17`** | Natychmiastowe malowanie strony 1 przy Analyze/Fast Silence, cichy preload Ustawien, skala UI macOS, zywa ikona `BadWords.app` | **E3** |
| **Note `#002`** | Jednolity pasek `0-100%` + `%` + "Inicjalizowanie renderu" + Anuluj/Ponow w Video Preview, domyslne `360p`, rozdzielone ustawienia DaVinci vs Pliki `>1080p` (Decyzja 1A), lekkie odpytywanie Resolve | **E4** |
| **Note `#013`** | Natychmiastowe kasowanie anulowanych/zastapionych proxy, sprzatanie folderu kontenera MAS, usuwanie aktywnych proxy przy zamknieciu aplikacji (Decyzja 2A) | **E4** |
| **`HF-19` (reszta), `HF-20`, `HF-21`, `HF-22`** | Natywne okna bledow Linux/macOS + `--cli` menu Rust, ekran koncowy instalatora + 11. jezyk `zh` + PT typo, odpornosc `pip` na Windows Defender, logi PATH i timingow | **E5** |

---

## Szczegolowy plan etapow i gotowe mikro-prompty

### E1. Polaczenie z DaVinci Resolve 21.1.2 / 21.2 i przebudowa Mostka Lua (Issue #21, `#029`, `#023` occ 2, `#025`-`#028`)

- **Cel:** Przywrocenie 100% niezawodnego polaczenia z DaVinci Resolve (Free 21.1.2 / 21.2, Free < 21.1, Studio na dowolnym dysku np. `D:\davinciresolve\`, MAS macOS) w oparciu o sprawdzone rozwiazania z `tmoroney/auto-subs`, naprawa sondy `fusionscript.dll` (`#029`) oraz asynchroniczne renderowanie dlugich sciezek audio przez Mostek (`#023` occ 2).
- **Zakres plikow:** `setupfiles/BadWords Bridge.lua`, `src/api/resolve_bridge.py` (Red Zone - ostroznie!), `src/api/resolve_handler.py`, `src/osdoc.py` (Red Zone - ostroznie!), `setupfiles/resolve_wrapper_template.py`, `tests/test_e1_resolve_212_bridge_and_discovery.py` (nowy) + aktualizacja `tests/test_h1_resolve_bridge_proxy_mas.py` / `tests/test_s5_resolve_proxy_and_bridge.py` / `tests/test_pre420_stabilization_hotfix.py`.
- **Przypisane raporty i notatki:** GitHub Issue #21, Note `#010`, Crash `#029`, Crash `#023` (occ 2), Crash `#025`-`#028` (zamkniecie po weryfikacji - Decyzja 5).
- **Ryzyka regresji:** Naruszenie istniejacych niezmiennikow Red Zone (MAS sandbox macOS, `FILE_SHARE_READ|WRITE|DELETE` na Windows, brak zapisu do katalogow Resolve w trybie `DEV`, `DeleteRenderJob(job_id)` zamiast `DeleteAllRenderJobs()`).
- **Definition of Done:**
  - `BadWords Bridge.lua` dziala bez `loadfile` i bez `fu:SavePrefs` (uzywa `fu:OpenFile(..., 1)` + `ReadLine()` + `load()`, `fu:OpenFile(..., 2)` + `WriteLine()` oraz fallback `fu:SetPrefs` + `fu:SetData`), a Python dzieli dlugie zadania `< 60 KB` na linie przez `table.concat`.
  - Handshake instancji Mostka (`Stop` snapshot + `Owner` + `Probe`/`ProbeAck`) nigdy nie zabija swiezo uruchomionego Mostka i nie robi ciaglych zapisow `SavePrefs` w petli idle.
  - `osdoc.py` wykrywa Resolve na niestandardowych dyskach Windows (np. `D:\davinciresolve\`) z Rejestru (`InstallLocation`/`DisplayIcon`/`App Paths`) oraz z dzialajacego procesu `Resolve.exe`, poprawnie rozpoznaje Studio (`fraunhofer_aac.dll` w realnym folderze) i ustawia `RESOLVE_SCRIPT_LIB`.
  - `_probe_resolve_script_import()` zawsze znajduje realne `venv\Scripts\python.exe` (nie pomija sondy dla `BadWords.exe`), a `_load_resolve_script_module()` lapie `Exception` (w tym `SystemError`).
  - `RenderAudio` przez Mostek dziala asynchronicznie (`StartAudioRender` / `PollAudioRender` / `CancelAudioRender`), z zachowaniem wstecznej kompatybilnosci ze starym `RenderAudio`, dzieki czemu wielogodzinne osi czasu nie wpadaja w sztywny limit 300 s.
  - Nowe testy jednostkowe + `python3 run_tests.py` PASS + test na `badwords-win11` i `badwords-linux-kde`.

**Mikro-prompt do wklejenia (Etap E1):**
```text
Realizujemy Etap E1 z docs/RELEASE_421_PLAN.md: Naprawa polaczenia z DaVinci Resolve 21.1.2 / 21.2, przebudowa Mostka Lua wg wzorcow z tmoroney/auto-subs, niestandardowe sciezki instalacji na Windows (Issue #21), sonda fusionscript (#029) i asynchroniczny RenderAudio (#023 occ 2).

ZASADY:
- Przeczytaj najpierw docs/DEV_STATE.md, docs/RELEASE_421_PLAN.md (Sekcja E1 i Decyzje), docs/CEMENTED.md (Sekcje 2 i 11) oraz zaladuj skille: .agents/skills/davinci-resolve-current/SKILL.md, .agents/skills/crash-reports/SKILL.md, .agents/skills/session-closeout/SKILL.md.
- Przeczytaj raport/open/ (#023, #025-#029) i raport/notes/2026-12-06_010_*.
- Pracujesz w Red Zone (src/osdoc.py, src/api/resolve_bridge.py) - zachowaj wszystkie istniejace # INVARIANT:, MAS sandbox macOS, FILE_SHARE_READ|WRITE|DELETE na Windows oraz zakaz zapisu do realnych katalogow Resolve w trybie DEV.
- NIE ruszaj tematow z E2-E5 (desync przerw, Windows flicker, proxy UI, instalator).
- Uzywaj wylacznie zwyklego myslnika ASCII `-` (zero dlugich myslnikow w kodzie, komentarzach, dokumentach i odpowiedzi).

DO WDROZENIA:
1. `setupfiles/BadWords Bridge.lua` + `src/api/resolve_bridge.py` (kompatybilnosc DaVinci Resolve 21.1.2 / 21.2 na wzor tmoroney/auto-subs):
   - W Resolve 21.1.2+ usunieto `loadfile`, `dofile`, `bmd.readfile`, `fu:SavePrefs` i `fu:LoadPrefs`.
   - Dodaj w Lua bezpieczny odczyt `request.lua`: jesli `loadfile` istnieje -> uzyj go; w przeciwnym razie czytaj plik przez `fu:OpenFile(path, rawget(_G, "FILE_MODE_READ") or 1)` w petli `file:ReadLine()` + `file:Close()` + `load(source, "@" .. path)`.
   - W `ResolveBridgeClient._encode_request()` dziel dlugie ciala JSON na kawalki `<= 58000` bajtow (bez rozrywania UTF-8 i bez falszywego zamkniecia `]==]`) i skladaj w `table.concat({ ... })`, bo `ReadLine()` w Resolve ucina linie przy 65535 bajtach.
   - Dodaj w Lua bezpieczny zapis odpowiedzi (`bridge_write`):
     a) gdy `io and io.open` dziala -> atomowy plik w skrzynce (jak dotychczas);
     b) gdy `type(fu.SavePrefs) == "function"` -> `fu:SetPrefs` + `fu:SavePrefs()`;
     c) w 21.1.2+ (brak `io` i brak `fu.SavePrefs`) -> zapisuj przez `fu:OpenFile(path, rawget(_G, "FILE_MODE_WRITE") or 2)` + `file:WriteLine(value)` + `file:Close()` (uzyj `WriteLine`, bo `Write` dla stringow nie zapisuje nic!), a w razie bledu pliku uzyj fallbacku `fu:SetPrefs(key, value)` + `fu:SetData("BadWordsBridge.Flush", tostring(os.time()))` (co wymusza flush `Fusion.prefs` na dysk).
   - Upewnij sie, ze `ResolveBridgeClient.call()` w Pythonie czyta zarowno pliki `ack_<id>.txt`/`response_<id>.json` (oraz stałe pliki reply z `fu:OpenFile` jesli uzyte), jak i `Fusion.prefs` (z `FILE_SHARE_*` na Windows), poprawnie rozpoznajac biezace `req_id` i `valid_req_ids`.
   - Przebuduj handshake instancji Mostka (koniec samobojstwa `Superseded by newer Bridge instance` z Issue #21):
     * Znormalizuj ukosniki sciezek skrzynki na Windows (`/` -> `\\`) i NIE czytaj starego `bridge_instance.txt` z drugiego katalogu zapasowego.
     * Zastosuj wzorzec z `auto-subs`: przy starcie Mostka zapisz unikalny `Stop` (zeby stara petla wyszla), poczekaj krotko jesli stara petla odpowie na `Probe`/`ProbeAck`, przejmij `Owner` po oknie settle (`~0.25s`), zapisz migawke `Stop` na wejsciu do petli. Petla idle sprawdza `Stop`/`Owner`/`Probe` rzadko (~co 0.5s) wylacznie przez lekkie `GetPrefs` w pamieci (ZERO `SavePrefs` w petli idle!).
2. `src/osdoc.py` (wykrywanie DaVinci Resolve na dowolnym dysku Windows - Issue #21 `d:\davinciresolve\`):
   - Dodaj helper wykrywajacy realny katalog instalacji DaVinci Resolve na Windows w kolejnosci:
     1) sciezka dzialajacego procesu `Resolve.exe` (przez Win32 `OpenProcess` + `QueryFullProcessImageNameW` w `ctypes`, bez zewnetrznych zaleznosci);
     2) Rejestr Windows: `InstallLocation` i katalog z `DisplayIcon` w kluczach `Uninstall`, `HKLM\SOFTWARE\Blackmagic Design\DaVinci Resolve`, `App Paths\Resolve.exe`;
     3) domyslne `C:\Program Files\Blackmagic Design\DaVinci Resolve`.
   - Uzyj realnego katalogu instalacji zarowno w `get_resolve_installation_info()` (sprawdzanie `Resolve.exe`, `fraunhofer_aac.dll` -> Studio, wersja z `GetFileVersionInfoW`), jak i w `get_resolve_api_path()` (ustawienie `RESOLVE_SCRIPT_LIB` na `<real_dir>\fusionscript.dll` oraz sprawdzenie `Developer\Scripting\Modules`).
   - Dzieki temu Studio na `D:\davinciresolve\` nie bedzie juz mylone z Free i nie dostanie niepotrzebnego `BadWords Bridge.lua` ani blokady External Scripting.
3. `src/api/resolve_handler.py` & `setupfiles/resolve_wrapper_template.py` (`#029` i Python 3.15):
   - W `_probe_resolve_script_import()` na Windows: jesli `py_exe` to `BadWords.exe` lub `pythonw.exe`, znajdz prawdziwy `venv\Scripts\python.exe` (z `os_doc.get_venv_python_path()` / obok `py_exe`) zamiast pomijac sonde i zwracac `True`!
   - W `_load_resolve_script_module()`: lap `(ImportError, SystemError, OSError, RuntimeError)` zamiast samego `ImportError`, logujac czytelne ostrzezenie i przechodzac czysto na Mostek / tryb plikowy (zamyka `#029`).
   - W `resolve_wrapper_template.py`: popraw komunikat przy niezgodnosci wersji Pythona (np. 3.15 vs 3.12), zeby nie sugerowal mylnie, ze Lua Bridge zostal uruchomiony automatycznie, jesli uzytkownik musi go odpalic albo wlaczyc External Scripting (Local).
4. Asynchroniczny `RenderAudio` w Mostku (`#023` occ 2 - 7-godzinna os czasu):
   - Dodaj w `BadWords Bridge.lua` pary `StartAudioRender`, `PollAudioRender`, `CancelAudioRender` (analogicznie do `StartVideoProxyRender`/`PollVideoProxyRender`, z uzyciem `DeleteRenderJob(job_id)` - NIGDY `DeleteAllRenderJobs()`).
   - W `resolve_handler.py::render_audio()` (tryb `bridge`) uzyj `StartAudioRender` + lekkiego odpytywania `PollAudioRender` co `0.5s` z wykrywaniem postepu (reset timera bezczynnosci przy wzroscie `%`, brak sztywnego timeoutu 300s dopoki Resolve aktywnie renderuje!), z czystym fallbackiem na starszy `RenderAudio` przy `Unknown function`.
5. Zamkniecie raportow po weryfikacji:
   - Zamknij i przenies do `raport/resolved/`: `#029` oraz zgodnie z Decyzja 5 PO raporty `#025`, `#026`, `#027`, `#028` (adnotacja o recznej edycji przez autora Issue #21 + naprawie zrodla). Raport `#023` zostaw jeszcze otwarty do czasu naprawy wystapienia 1 (Linux FFmpeg) w Etapie E2, ale dopisz w odpowiedzi co juz rozwiazano dla occ 2.

WERYFIKACJA:
- Napisz testy w `tests/test_e1_resolve_212_bridge_and_discovery.py` obejmujace: kodowanie/dzielenie `request.lua` > 65 KB, symulacje Lua bez `loadfile` i bez `SavePrefs` (`OpenFile` read/write + `SetData` fallback), nowy handshake `Stop`/`Owner`/`Probe`, wykrywanie Resolve na `D:\davinciresolve\` (Studio vs Free + `RESOLVE_SCRIPT_LIB`), sonde `fusionscript` przy `BadWords.exe` i obsluge `SystemError`, oraz asynchroniczny `StartAudioRender`/`PollAudioRender`.
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, `_BW_AUTO_HEAL_ATTEMPTED=1 PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -c "import gui; print('GUI OK')"`.
- Zweryfikuj kluczowe sciezki na `badwords-win11` i `badwords-linux-kde` (daj PO krotka polska checkliste reczna, w tym test na realnym Resolve 21.2).
- Wykonaj pelny `session-closeout`: zaktualizuj `docs/DEV_STATE.md`, odhacz `E1` w `docs/RELEASE_421_PLAN.md`, zaktualizuj `raport/notes/2026-12-06_010_*` (zostaw `open` az PO potwierdzi albo zaznacz postep), dodaj devlog (`reddit-devlog`), zsynchronizuj `/mnt/dump/BadWords FILES/`, commit + `git push all`.
```

---

### E2. Poprawnosc i stabilnosc: desynchronizacja przy przerwach (`#012`), crashe `#022`/`#023`/`#024`/`#030` i poprawki `%`/audio (`#009`)

- **Cel:** Wyeliminowanie krytycznego rozjazdu audio i transkrypcji przy recznych przerwach miedzy klipami na osi czasu (`#012`), zamkniecie wszystkich pozostalych realnych crashy z `raport/open/` (`#022`, `#023`, `#024`, `#030`) oraz naprawa 3 usterek wykrytych przez PO w 4.2.0 (`#009`: brak `%` FA, Whisper `base` na 40%, zawieszenie Ustawien na macOS po zmianie urzadzenia audio).
- **Zakres plikow:** `src/api/resolve_handler.py` (`get_direct_audio_info`), `setupfiles/BadWords Bridge.lua` (`GetDirectAudioInfo` - zwrot `tl_start_frame`), `src/engine/audio_extraction.py` (`_extract_audio_direct`), `src/gui/dialogs/settings_dialog.py`, `src/gui/widgets/file_drop_zone.py`, `src/osdoc.py` (`_test_executable`), `src/startup/self_heal.py`, `src/handlers/analysis_worker.py`, `src/engine/asr_v2.py`, `src/engine/transcription.py`, `src/gui/components/audio_preview.py`, `src/i18n/*.json` (jesli dodane klucze bledow FFmpeg/aligner - wszystkie 11 jezykow!), `tests/test_e2_gaps_crashes_and_progress.py` (nowy).
- **Przypisane raporty i notatki:** Note `#012`, Note `#009`, Crash `#022`, `#023` (occ 1 + zamkniecie calego `#023`), `#024`, `#030`.
- **Ryzyka regresji:** Przesuniecie klatek/czasu przy standardowym pojedynczym klipie bez przerw (musi zostac idealnie 0.000 s roznicy!), bledy przy nieparzystej liczbie kluczy i18n, nieobsluzony `QMediaDevices` na macOS.
- **Definition of Done:**
  - `get_direct_audio_info` (Native + Bridge) przekazuje wzgledna pozycje startowa kazdego klipu na osi (`tl_start_s`), a `_extract_audio_direct` wstawia dokladna cisze 48 kHz mono (`anullsrc`) dla przesuniecia poczatkowego (`tl_start_s > 0`) oraz kazdej przerwy miedzy klipami (`gap_s > 0`), dzieki czemu dlugosc i pozycje slow w WAV sa w 100% zsynchronizowane z wideo proxy i osia czasu Resolve (zweryfikowane testem z realnym FFmpeg na wygenerowanym pliku WAV!).
  - Wszystkie opoznione `QTimer.singleShot` w `settings_dialog.py` i `_dur_probe_worker` w `file_drop_zone.py` maja strazniki `shiboken6.isValid(...)` (zamyka `#022`, `#024`).
  - `_test_executable()` loguje realny powod bledu przenosnego `bin/ffmpeg`, `self_heal.py` potrafi naprawic uszkodzony/brakujacy FFmpeg oraz brak `pip.__main__` (`python.exe` + `ensurepip` + detekcja braku DLL `QtWidgets`/VC++), a brak FFmpeg/nieudany render pokazuje uzytkownikowi czytelny komunikat bez generowania falszywego crash raportu (zamyka `#023` i `#030`).
  - Pobieranie modelu FA emituje realne `DL_PROGRESS: 0..100` (`snapshot_download` + fallback pomiaru rozmiaru na dysku), Whisper `base` (w tym MLX) dochodzi plynnie do 100% zamiast zatrzymywac sie na 40%, a zmiana urzadzenia audio w Ustawieniach na macOS stosuje sie po zamknieciu okna bez blokowania drugiego otwarcia Ustawien (`#009`).
  - Wszystkie 9 raportow w `raport/open/` sa zamkniete i przeniesione do `raport/resolved/` (`raport/open/` pusty!).

**Mikro-prompt do wklejenia (Etap E2):**
```text
Realizujemy Etap E2 z docs/RELEASE_421_PLAN.md: Naprawa desynchronizacji przy recznych przerwach miedzy klipami (#012), zamkniecie raportow crashy (#022, #023, #024, #030) oraz poprawki postepu pobierania modeli i urzadzen audio macOS (#009).

ZASADY:
- Przeczytaj najpierw docs/DEV_STATE.md, docs/RELEASE_421_PLAN.md (Sekcja E2) oraz zaladuj skille: .agents/skills/crash-reports/SKILL.md, .agents/skills/session-closeout/SKILL.md.
- Przeczytaj otwarte raporty #022, #023, #024, #030 w raport/open/ oraz notatki #012 i #009 w raport/notes/.
- NIE ruszaj tematow z E3-E5 (Windows resize flicker, dropdown dimming, proxy UI, instalator).
- Jesli dodajesz klucze tekstowe w src/i18n/*.json -> obowiazkowo wszystkie 11 jezykow z identycznymi kluczami i bez emoji!
- Uzywaj wylacznie zwyklego myslnika ASCII `-` (zero dlugich myslnikow).

DO WDROZENIA:
1. Desynchronizacja przy recznych przerwach miedzy klipami (Notatka `#012` - KRYTYCZNE):
   - W `setupfiles/BadWords Bridge.lua` (`handlers.GetDirectAudioInfo`) upewnij sie, ze kazdy zwrocony klip ma `start_frame` liczony wzgledem `tl_start_frame` (lub zwroc `tl_start_frame` obok listy klipow) - zweryfikuj to dokladnie!
   - W `src/api/resolve_handler.py::get_direct_audio_info()` (ZAROWNO sciezka `bridge`, jak i `native`): zapisz w kazdym elemencie `clips_seconds` pole `"tl_start_s": float(rel_start_frame) / fps`.
   - W `src/engine/audio_extraction.py::_extract_audio_direct()`:
     * Jesli pojedynczy klip ma `tl_start_s > 0.001` (przesuniety od poczatku osi) LUB jesli miedzy kolejnymi klipami wystepuje przerwa (`gap_s = next_tl_start_s - cursor_s > 0.001`), wstaw w `filter_complex` dokladne odcinki ciszy 48 kHz mono (`anullsrc=r=48000:cl=mono,atrim=duration={gap_s:.6f},asetpts=PTS-STARTPTS`) przed pierwszym klipem oraz pomiedzy rozsunietymi klipami!
     * Gdy `len(clips) == 1` i `tl_start_s <= 0.001`, zachowaj dotychczasowa ultraszybka sciezke bez zmian (zero narzutu dla zwyklych ciaglych klipow).
     * Zweryfikuj tez za pomoca realnego wywolania FFmpeg w tescie jednostkowym, ze 2 klipy po 1.0 s rozdzielone przerwa 2.5 s (i np. poczatkowa cisza 0.5 s) daja wynikowy WAV o dlugosci 5.0 s z cisza dokladnie w odpowiednich sekundach!
2. Zamkniecie crashy `#022` i `#024` (`libshiboken already deleted`):
   - `src/gui/dialogs/settings_dialog.py`: zaudytuj WSZYSTKIE wywolania `QTimer.singleShot` (m.in. linie 2219, 4260, 5636, 5868) i zabezpiecz lambdy przez `shiboken6.isValid(widget)` (w tym `self.lbl_support_status` z `#022`).
   - `src/gui/widgets/file_drop_zone.py`: przy sprawdzaniu `old_w = getattr(self, "_dur_probe_worker", None)` (linia 527 z `#024`) sprawdz `shiboken6.isValid(old_w)` przed `old_w.isRunning()`, a przy zakonczeniu watku wyzeruj `self._dur_probe_worker` jesli to nadal ten sam obiekt.
3. Zamkniecie crashy `#023` (Linux FFmpeg) i `#030` (Windows `QtWidgets` DLL + `SelfHeal pip.__main__`):
   - `src/osdoc.py::_test_executable()`: zaloguj konkretny powod bledu (`returncode`, obciety `stderr`, `OSError`) przy niepowodzeniu przenosnego `bin/ffmpeg` zamiast po cichu polykac `stderr=DEVNULL`.
   - `src/handlers/analysis_worker.py` + `src/gui/main_window.py`: gdy brakuje FFmpeg albo render/ekstrakcja nie wyprodukuje WAV z jasnego powodu srodowiskowego, pokaz uzytkownikowi czytelny komunikat bledu zamiast generowac auto-crash `RuntimeError("Analysis pipeline failed to produce results.")`.
   - `src/startup/self_heal.py`:
     * Na Windows preferuj `venv\Scripts\python.exe` zamiast `pythonw.exe` do wywolan `-m pip` / `-m ensurepip`.
     * Jesli `-m pip` zwroci brak `pip.__main__` (raport `#030`), uruchom najpierw `[py, "-m", "ensurepip", "--upgrade"]` i ponow naprawe.
     * Przy `ImportError: DLL load failed while importing QtWidgets` wykryj problem VC++ Redistributable (`msvcp140.dll < 14.40` / brak `vcruntime140_1.dll`) i pokaz czytelny, zlokalizowany komunikat z instrukcja/naprawa VC++ 2015-2022 zamiast kraszowac w petli.
     * Dodaj w `self_heal.py` kontrole, czy przenosny `bin/ffmpeg` na Linux/macOS jest uszkodzony (nieprzechodzacy `-version`), gdy brakuje tez systemowego `ffmpeg`.
4. Poprawki z Notatki `#009` (FA `%`, Whisper `base` 40%, macOS Ustawienia + audio):
   - `src/engine/asr_v2.py::ensure_onnx_aligner_model()`: `hf_hub_download()` w nowszym `huggingface_hub` rzuca `TypeError` dla `tqdm_class` i cicho pobiera bez paska `%`! Przejdz na `snapshot_download(..., allow_patterns=spec["required_files"], tqdm_class=_OnnxSilentTqdm)` + lekki watek zapasowy mierzacy przyrost bajtow w `target_dir` na wypadek `hf_xet`, oraz emituj wyrazny status pobierania alignera (nie tylko ogolny napis).
   - `src/engine/transcription.py` (`_BwSilentTqdm`): nie zawyzaj mianownika `denom` sztywnym `expected_dl_bytes`, gdy `sum_tot` jest juz znany z `huggingface_hub` i pobierany jest mniejszy model (np. `mlx-community/whisper-base-mlx` / kwantyzowany model powodujacy zatrzymanie na ~40% dla `base`)! Uzywaj `expected_dl_bytes` (z poprawnymi rozmiarami per backend) tylko zanim wszystkie pliki zglosza `total`, lub gdy `sum_tot <= 0`.
   - `src/gui/dialogs/settings_dialog.py` + `src/gui/components/audio_preview.py`: przy zapisie zmienionego `audio_output_device` odrocz `apply_audio_output_device(..., force_rebind=True)` przez `QTimer.singleShot(0, ...)` PO zamknieciu okna Ustawien, a w `_reload_preferences()` / `showEvent()` nigdy nie skanuj synchronicznie CoreAudio (`QMediaDevices.audioOutputs()`) na watku GUI (korzystaj z cache + bezpieczny straznik na macOS).
5. Zamkniecie raportow:
   - Zaktualizuj `report.json` i przenies `#022`, `#023`, `#024`, `#030` do `raport/resolved/` (po E1+E2 `raport/open/` powinien byc calkowicie pusty!).

WERYFIKACJA:
- Dodaj testy regresyjne w `tests/test_e2_gaps_crashes_and_progress.py` (w tym realny roundtrip FFmpeg dla przerw miedzy klipami + przesuniecia poczatkowego, test zamkniecia `SettingsDialog` z aktywnym timerem Support, test skasowanego `_DurationProbeWorker`, test `self_heal` fallback `ensurepip` i `python.exe`, test FA `DL_PROGRESS` i Whisper `base` 0->100%, test ponownego otwarcia Ustawien po zmianie `audio_output_device`).
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zweryfikuj na `badwords-linux-kde` i `badwords-win11` (daj PO krotka polska checkliste reczna, w tym test ponownego otwarcia Ustawien na macOS po zmianie urzadzenia audio).
- Wykonaj pelny `session-closeout`: zaktualizuj `docs/DEV_STATE.md`, odhacz `E2` w `docs/RELEASE_421_PLAN.md`, dodaj devlog (`reddit-devlog`), zsynchronizuj `/mnt/dump/BadWords FILES/`, commit + `git push all`.
```

---

### E3. Plynny Windows bez migotania (`#001`/`HF-12`), dropdowny (`#008`), domyslny czerwony (`#015`) i polerka UI/macOS (`HF-13`, `HF-14`, `HF-16`, `HF-17`)

- **Cel:** Usuniecie epileptycznego migotania przy zmianie rozmiaru okna glownego i Ustawien na Windows (`#001`/`HF-12`), naprawienie wyszarzania wylaczonych dropdownow (`#008`), ustawienie domyslnego `Remove` dla czerwonego koloru z zachowaniem starych zapisow `.bws` (`#015` / Decyzja 3A) oraz domkniecie szybkiej polerki UX/macOS z `docs/BACKLOG_421.md` (`HF-13` reszta, `HF-14`, `HF-16`, `HF-17`).
- **Zakres plikow:** `src/gui/components/mixins.py` (Red Zone - ostroznie!), `src/gui/widgets/buttons.py` (`CustomDropdown`), `src/gui/dialogs/settings_dialog.py`, `src/gui/main_window.py`, `src/gui/components/titlebar.py`, `src/gui/components/waveform_timeline.py`, `src/engine/preferences.py`, `src/config/settings_defaults.py`, `src/gui/utils.py`, `tests/test_e3_win_resize_ui_and_red_remove.py` (nowy).
- **Przypisane notatki i backlog:** Note `#001` (`HF-12`), Note `#008`, Note `#015`, `HF-13` (reszta), `HF-14`, `HF-16`, `HF-17`.
- **Ryzyka regresji:** Regresje bezramkowego okna na Windows (bialy blysk przy starcie, znikniecie ramki 1 px `#101010`, mikro-okno, problemy Snap/maksymalizacji), uszkodzenie starszych plikow `.bws` przy wczytywaniu `auto_cut_colors`, nadpisanie podpisu Apple Developer ID w `HF-17`.
- **Definition of Done:**
  - Zero migotania / bialych blyskow podczas przeciagania krawedzi okna glownego i Ustawien na zywo w VM `badwords-win11`, przy zachowaniu ramki 1 px `#101010` i braku mikro-okna na starcie.
  - Wylaczone `CustomDropdown` w Ustawieniach (np. rozdzielczosc i kodek proxy) plynnie przygasaja razem z tekstem wiersza (potwierdzone wizualnie na zrzucie PNG przez `read_file`!).
  - Nowy projekt ma domyslnie zaznaczone `Remove` przy czerwonym (`Violet`), stan `auto_cut_colors` zapisuje sie i wczytuje z `.bws`, a stare `.bws` bez tego pola zachowuja stan odznaczony (Decyzja 3A).
  - Klikniecie Analyze / Fast Silence natychmiast maluje strone 1 (`HF-13`), Ustawienia podladowuja sie po cichu w tle ~1 s po starcie (`HF-14`, bez kolizji z CoreAudio/analiza), skala macOS dziala natychmiast poza pelnym ekranem (`HF-16`), a zmiana ikony `BadWords.app` na macOS nie psuje podpisu Apple Developer ID (`HF-17`).

**Mikro-prompt do wklejenia (Etap E3):**
```text
Realizujemy Etap E3 z docs/RELEASE_421_PLAN.md: Likwidacja migotania przy zmianie rozmiaru okien na Windows (#001 / HF-12), wyszarzanie wylaczonych dropdownow (#008), domyslne Remove dla czerwonego koloru (#015 / Decyzja 3A) oraz polerka UI/macOS (HF-13 reszta, HF-14, HF-16, HF-17).

ZASADY:
- Przeczytaj najpierw docs/DEV_STATE.md, docs/RELEASE_421_PLAN.md (Sekcja E3 i Decyzja 3A), docs/BACKLOG_421.md (Sesja 421-A), docs/CEMENTED.md (Sekcje 4, 9, 10) oraz zaladuj skille: .agents/skills/crash-reports/SKILL.md, .agents/skills/session-closeout/SKILL.md.
- Przeczytaj notatki #001, #008 (obejrzyj tez raport/notes/2026-12-06_008_*/img_1.jpg przez read_file!) oraz #015 w raport/notes/.
- Pracujesz w Red Zone (src/gui/components/mixins.py): zachowaj wszystkie # INVARIANT: (zero QGraphicsOpacityEffect w oknach bezramkowych, ciemna ramka 1 px #101010, brak bialych blyskow, poprawne WS_CAPTION/Snap/maksymalizacja).
- NIE ruszaj jeszcze logiki Video Proxy z E4 ani instalatora z E5.
- Uzywaj wylacznie zwyklego myslnika ASCII `-` (zero dlugich myslnikow).

DO WDROZENIA:
1. Likwidacja migotania okien na Windows (`#001` / `HF-12` - `src/gui/components/mixins.py`, `titlebar.py`, `settings_dialog.py`, `main_window.py`):
   - W `WM_ERASEBKGND` usun pelnoekranowe GDI `FillRect` (zwracaj `(True, 1)`, zachowujac ciemny `GCLP_HBRBACKGROUND` klasy okna przed pierwszym paintem).
   - Zamaskuj `_WindowBorderOverlay` do 1-pikselowego obwodu (`QRegion(outer).subtracted(QRegion(inner))`), zeby zmiana rozmiaru nie uniewazniala 100% widgetow potomnych przy kazdym pikselu!
   - Upewnij sie, ze okno ma `WS_CLIPCHILDREN`, wyczysc `CS_HREDRAW | CS_VREDRAW`, wywolaj `SetWindowRgn(hwnd, None, False)`, przenies `_record_normal_geometry()` na `WM_EXITSIZEMOVE` (zamiast kazdego piksela w `resizeEvent`) i odchudz `resizeEvent` w `titlebar.py`, `settings_dialog.py` i `main_window.py`.
2. Wyszarzanie wylaczonych dropdownow (`#008` - `src/gui/widgets/buttons.py`, `src/gui/dialogs/settings_dialog.py`):
   - W `CustomDropdown` dodaj metode `set_opacity(val: float)` (płynne mieszanie kolorow tła/tekstu/ramki przez `_blend_hex`, ZERO `QGraphicsOpacityEffect`!) oraz styl `QPushButton:disabled` (przygaszony tekst, tlo i ramka, kursor domyslny).
   - Podlacz `dd_w.set_opacity(val)` w `_apply_proxy_options_opacity()` oraz sprawdz wszystkie inne miejsca przygaszania wierszy w `settings_dialog.py`, zeby zaden wygaszony `CustomDropdown` nie zostawal jaskrawo bialy.
3. Domyslne wycinanie czerwonego koloru (`#015` - Decyzja 3A):
   - W nowych projektach w panelu kolorow (`_render_color_legend` / stan edycji) czerwony kolor (`Violet` w DaVinci) ma domyslnie zaznaczone `Remove` (`auto_cut_colors` zawiera `"Violet"`), bez zadnego nowego przelacznika w Ustawieniach.
   - Zapisuj projektowy stan `auto_cut_colors` w `project.json` w ramach `save_bws()` i odtwarzaj go w `load_bws()` / `_apply_imported_project()`.
   - Dla starych plikow `.bws` sprzed `4.2.1`, ktore NIE maja klucza `auto_cut_colors` w `project.json`, ustaw bezpieczny pusty stan `[]` (czerwony ODZNACZONY - zgodnie z Decyzja 3A), tak aby stare zapisy nigdy nie wyciely uzytkownikowi klipow, ktorych nie chcial wycinac.
   - Upewnij sie, ze po zakonczeniu nowej analizy / Fast Silence (nowy projekt) aktywny stan projektu startuje z domyslnym `["Violet"]` i prawidlowo odswieza legende kolorow oraz podglad ciec na osi czasu!
4. Pozostala polerka z `BACKLOG_421.md` Sesji `421-A`:
   - `HF-13` (reszta): w `_on_start_analysis` i `_on_fast_silence` namaluj `go_to_page(1)` + `repaint()` przed odroczeniem `_reset_session_media_state()`, zapisu preferencji i zapytan Resolve przez `QTimer.singleShot(0, ...)`; w `waveform_timeline.py` zamien blokujace `self._worker.wait(250)` na nieblokujace wycofanie watku.
   - `HF-14`: ciche podladowanie `SettingsDialog` ~1 s po pokazaniu okna glownego (NIGDY podczas `BootSplash`, bez `winId()`/`show()`, wstrzymywane podczas aktywnej analizy AI, `UpdateCheckThread` dopiero w `showEvent`, czyste zatrzymanie w `closeEvent`, ZERO synchronicznego skanu CoreAudio).
   - `HF-16`: na macOS odraczaj przebudowe skali `MainWindow` (`_pending_scale_rebuild`) TYLKO gdy `isFullScreen()` jest True; napraw zagniezdzone `setUpdatesEnabled(True)` w `SettingsDialog._build_ui()` i wymus `layout().activate()` + `repaint()` na tle.
   - `HF-17`: `set_macos_runtime_icon()` wywoluj wylacznie w glownym watku Qt; kopiowanie `.icns` atomowo w tle (timeouty `<= 5 s`), podpis ad-hoc TYLKO gdy `Signature=adhoc` lub brak podpisu (NIGDY nie nadpisuj Apple Developer ID!), `lsregister -f` + `noteFileSystemChanged` (nigdy `killall Dock`). Zachowaj niezmiennik `RESTART_REQUIRED_KEYS` na Windows.

WERYFIKACJA:
- Dodaj testy w `tests/test_e3_win_resize_ui_and_red_remove.py` (maska 1 px + `WM_ERASEBKGND` + `WS_CLIPCHILDREN`, `CustomDropdown.set_opacity` i `:disabled`, nowy projekt -> czerwony `Remove` ON, zapis i odczyt `.bws` z zachowaniem stanu, stary `.bws` bez `auto_cut_colors` -> czerwony OFF, `HF-13`/`HF-14`/`HF-16`/`HF-17`).
- Wygeneruj zrzuty PNG w `tests/artifacts/` (w tym wylaczone dropdowny w Ustawieniach `#008` oraz panel kolorow z domyslnie zaznaczonym `Remove` dla czerwonego `#015`) i OBEJRZYJ KAZDY PNG przez `read_file`!
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- OBOWIAZKOWY TEST W VM `badwords-win11`: sprawdz na zywo zmiane rozmiaru okna glownego i Ustawien (zero migotania, zero bialych blyskow, ramka 1 px, brak mikro-okna) oraz `badwords-linux-kde`. Daj PO krotka polska checkliste reczna.
- Wykonaj pelny `session-closeout`: zaktualizuj `docs/DEV_STATE.md`, odhacz `E3` w `docs/RELEASE_421_PLAN.md`, dodaj devlog (`reddit-devlog` z angielskimi PNG!), zsynchronizuj `/mnt/dump/BadWords FILES/`, commit + `git push all`.
```

---

### E4. Kompletny system Video Proxy i sprzatanie dysku (`#002` / Decyzja 1A + `#013` / Decyzja 2A)

- **Cel:** Dostarczenie pelnego, przyjaznego UX renderowania podgladu wideo proxy: jednolity pasek postepu `0-100%` + `%` + "Inicjalizowanie renderu" + przycisk Anuluj (z opcja Ponow render po anulowaniu, bez ukrywania okna i bez przelaczania na surowy plik), powrot domyslnej rozdzielczosci na `360p`, czytelny podzial ustawien proxy na DaVinci Resolve i Pliki z dysku (`>1080p`, domyslnie wylaczone z delikatnym paskiem podpowiedzi `1A`), lekkie odpytywanie Resolve bez freezowania UI/Resolve/systemu oraz pewne sprzatanie plikow proxy z dysku (`#013` / Decyzja 2A).
- **Zakres plikow:** `src/gui/components/video_preview.py`, `src/handlers/analysis_worker.py`, `src/engine/audio_engine.py`, `src/api/resolve_handler.py`, `setupfiles/BadWords Bridge.lua`, `src/gui/dialogs/settings_dialog.py`, `src/gui/main_window.py`, `src/config/settings_defaults.py`, `src/config/runtime_data.py`, `src/osdoc.py`, `src/i18n/*.json` (wszystkie 11 jezykow!), `tests/test_e4_proxy_progress_split_settings_and_cleanup.py` (nowy).
- **Przypisane notatki:** Note `#002`, Note `#013`.
- **Ryzyka regresji:** Zacinanie DaVinci Resolve przy zbyt czestym odpytywaniu o `%`, utrata blokady przycisku `Assemble` w trakcie renderu proxy w Resolve (`2A` z 4.2.0), usuwanie proxy innej otwartej instancji BadWords, brak parzystosci 11 jezykow `src/i18n/*.json`.
- **Definition of Done:**
  - `VideoLoadingWidget` pokazuje: stan poczatkowy `"Initializing render..."` (zlokalizowany), jeden ciagly pasek postepu `0-100%` + wartosc procentowa (bez podzialu na klipy przy wielu plikach!) oraz przycisk `Cancel`.
  - Po kliknieciu `Cancel` render FFmpeg lub zadanie w Resolve jest realnie przerywane, plik czesciowy jest natychmiast kasowany, a okno Video Preview pozostaje otwarte i pokazuje przycisk `Retry render` (nie chowa sie i nie probuje odtwarzac surowego 4K).
  - Domyslna rozdzielczosc proxy to `360p`. Ustawienia proxy sa czytelnie rozdzielone na DaVinci Resolve i Pliki z dysku (dla plikow: `<=1080p` zawsze oryginal, `>1080p` np. 2K/4K renderowane do wybranej rozdzielczosci, przelacznik domyslnie WYLACZONY; przy zaladowaniu pliku `>1080p` pojawia sie subtelny pasek w Video Preview z przyciskiem wlaczenia proxy i `Hide` - Decyzja 1A).
  - Odpytywanie postepu w Resolve (Bridge oraz uruchomienie ze srodka Resolve) dziala w osobnym watku z bezpiecznym interwalem (`>= 0.6s-0.75s`) i nigdy nie zamraza Resolve ani GUI BadWords.
  - Sprzatanie proxy (`2A`): anulowane/zastapione proxy usuwane natychmiast, katalog wymiany MAS czyszczony razem z `temp/`, aktywne proxy biezacej sesji usuwane przy zamknieciu aplikacji (z pelna ochrona innych zyjacych instancji).
  - Zrzuty PNG (Video Preview podczas renderu 42%, stan po anulowaniu z przyciskiem Ponow, baner 4K w File Mode, rozdzielone ustawienia proxy) obejrzane przez `read_file`, 11 jezykow i18n z 100% parzystoscia kluczy, testy + VM `badwords-win11` i `badwords-linux-kde` PASS.

**Mikro-prompt do wklejenia (Etap E4):**
```text
Realizujemy Etap E4 z docs/RELEASE_421_PLAN.md: Kompletny system Video Proxy (Notatka #002 + Decyzja 1A) oraz niezawodne sprzatanie plikow proxy z dysku (Notatka #013 + Decyzja 2A).

ZASADY:
- Przeczytaj najpierw docs/DEV_STATE.md, docs/RELEASE_421_PLAN.md (Sekcja E4 i Decyzje 1A, 2A), docs/CEMENTED.md (Sekcje 7, 9, 10) oraz zaladuj skille: .agents/skills/davinci-resolve-current/SKILL.md, .agents/skills/crash-reports/SKILL.md, .agents/skills/session-closeout/SKILL.md.
- Przeczytaj notatki #002 i #013 w raport/notes/.
- Wszystkie nowe napisy UI dodaj do WSZYSTKICH 11 plikow src/i18n/*.json (100% parzystosci kluczy, ZERO emoji - tylko SVG/wektory, wylacznie `-`, zero dlugich myslnikow).
- Zachowaj blokade przycisku `Assemble` podczas renderowania proxy w DaVinci Resolve oraz `DeleteRenderJob(job_id)` (NIGDY `DeleteAllRenderJobs()`).

DO WDROZENIA:
1. Video Preview: jednolity postep 0-100%, stan inicjalizacji, Anuluj i Ponow (`#002` - `src/gui/components/video_preview.py`, `src/gui/main_window.py`):
   - Rozbuduj `VideoLoadingWidget`:
     * Zdejmij `WA_TransparentForMouseEvents` tak, aby przyciski `Cancel` i `Retry` byly klikalne.
     * Stan poczatkowy (zanim splynie pierwszy `%`): spinner + komunikat `"Initializing render..."` (zlokalizowany) + przycisk `Cancel`.
     * Stan aktywnego renderu (`0-100%`): jeden ciagly pasek postepu + czytelny procent (np. `42%`) + przycisk `Cancel` (BEZ rozbijania na "Clip 2/4" - zawsze jeden laczny postep 0-100% dla calego zadania!).
     * Stan po anulowaniu: okno Video Preview POZOSTAJE widoczne (nie chowa sie i nie probuje odtwarzac ciezkiego oryginalu), wyswietla komunikat o anulowaniu i przycisk `Retry render` (uruchamiajacy renderowanie proxy od nowa dla biezacej sesji).
2. Jednolity raport postepu 0-100% i lekkie odpytywanie (`src/engine/audio_engine.py`, `src/handlers/analysis_worker.py`, `src/api/resolve_handler.py`):
   - `AudioEngine.generate_preview_proxy()`: dodaj parametr `target_height` (z ustawien: `360`/`480`/`720`/`1080`) i `progress_callback(int)` parsujacy realny postep FFmpeg (`-progress pipe:1` / `out_time_us`) podzielony przez laczny czas wszystkich klipow -> jeden plynny, monotoniczny postep `0-100%` (i natychmiastowe `terminate()` procesu FFmpeg po kliknieciu `Cancel`!).
   - `BackgroundProxyWorker`: wyemituj `progress = Signal(int)` i obsluz pojedynczy plik `>1080p` (dotychczas dla `len(clips) == 1` zwracalo `False` - teraz dla `>1080p` generuj proxy do docelowej wysokosci z ustawien, np. 4K -> 360p/720p).
   - `ResolveTimelineProxyWorker` + `resolve_handler.py::render_timeline_video_proxy()`:
     * Zadbaj, aby odpytywanie postepu w Resolve ZAROWNO przez Bridge, jak i w trybie Native (uruchomienie ze srodka Resolve / External Scripting) bylo lekkie i asynchroniczne (odpytywanie co `0.65-0.75s` zamiast agresywnego bombardowania kolejki zdarzen UI Resolve, bez zadnych wywolan na watku GUI Qt!).
     * Podlacz sygnal `progress` do `VideoPreviewWidget` + realne anulowanie (`CancelVideoProxyRender` / `StopRendering` + `DeleteRenderJob(job_id)`).
     * W trybie DaVinci: zlozone ("complex") timeline'y zawsze moga renderowac proxy (jesli wlaczone), natomiast dla prostego pojedynczego klipu `<=1080p` uzywaj bezposrednio oryginalu bez zbednego renderu w Resolve!
3. Rozdzielone, czytelne ustawienia proxy i powrot na domyslne `360p` (`#002` + Decyzja 1A):
   - W `src/config/settings_defaults.py`: zmien domyslne `resolve_proxy_resolution` z `"720p"` na **`"360p"`**; dodaj osobne ustawienia dla trybu plikowego: `file_mode_proxy_enabled: False` (domyslnie WYLACZONE, z mozliwoscia wlaczenia dla plikow `>1080p`), `file_mode_proxy_resolution: "360p"`.
   - W `src/gui/dialogs/settings_dialog.py`: czytelnie rozdziel sekcje/karty ustawien proxy na **DaVinci Resolve** (render proxy osi czasu, rozdzielczosc, kodek) oraz **File Mode / Local Files** (generowanie proxy dla plikow `>1080p` - z jasnym opisem, ze `<=1080p` zawsze uzywa oryginalu, a dla mocnych PC mozna zostawic wylaczone). Upewnij sie, ze przygaszanie wylaczonych dropdownow dziala identycznie czysto (`#008`).
   - W `VideoPreviewWidget` (Decyzja 1A): gdy w trybie plikowym zaladowany zostaje plik wideo o wysokosci `> 1080` (np. 2K/4K), a `file_mode_proxy_enabled` jest OFF, odtwarzaj oryginal jak dotychczas, ale pokaz na gorze/dole Video Preview subtelny, nienachalny pasek z przyciskiem `"Enable proxy (360p)"` (wlaczajacym i od razu uruchamiajacym render proxy z paskiem postepu) oraz przyciskiem `"Hide"` (ukrywajacym pasek na te sesje).
4. Pelne sprzatanie plikow proxy z dysku (`#013` + Decyzja 2A):
   - Przy kliknieciu `Cancel`, bledzie renderu albo zastapieniu starego proxy nowym (np. nowa analiza / zmiana projektu / ponowny render) natychmiast usun poprzedni plik proxy i wyrejestruj go z `SessionTempManager`.
   - W `src/config/runtime_data.py` (`SessionTempManager.cleanup(..., close_session=True)`) i `src/gui/main_window.py` (`closeEvent`): przy zamykaniu aplikacji usuwaj aktywne pliki proxy biezacej sesji (po uprzednim zatrzymaniu/odpieciu `QMediaPlayer`, zeby na Windows plik nie byl zablokowany!), zachowujac 100% ochrony plikow uzywanych przez inne jednoczesnie uruchomione instancje BadWords.
   - Rozszerz sprzatanie `SessionTempManager` o katalog wymiany Mac App Store (`get_mas_exchange_temp_dir`), zeby pliki proxy/WAV z MAS Resolve nigdy nie zalegaly na dysku w nieskonczonosc.

WERYFIKACJA:
- Dodaj testy w `tests/test_e4_proxy_progress_split_settings_and_cleanup.py`: parsowanie lacznego `%` 0-100% przy wielu klipach (bez zerowania na klip!), anulowanie i ponowienie w `VideoLoadingWidget`, brak chowania podgladu po anulowaniu, reguly `<=1080p` vs `>1080p`, domyslne `360p`, baner `1A` dla 4K, natychmiastowe kasowanie anulowanego/zastapionego proxy, usuwanie proxy przy zamknieciu sesji (`2A`) z ochrona drugiej instancji, sprzatanie katalogu MAS, parzystosc 11 jezykow i18n.
- Wygeneruj zrzuty PNG w `tests/artifacts/` (Video Preview w trakcie renderu 42% z przyciskiem Cancel, stan po anulowaniu z przyciskiem Retry, baner 4K w trybie plikowym, rozdzielone ustawienia Proxy w Settings) i OBEJRZYJ KAZDY PNG przez `read_file`!
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen.
- Zweryfikuj na `badwords-win11` (w tym czy plik proxy nie jest zablokowany przy usuwaniu w `closeEvent` na Windows!) i `badwords-linux-kde`. Daj PO krotka polska checkliste reczna.
- Wykonaj pelny `session-closeout`: zaktualizuj `docs/DEV_STATE.md`, odhacz `E4` w `docs/RELEASE_421_PLAN.md`, dodaj devlog (`reddit-devlog` z angielskimi PNG!), zsynchronizuj `/mnt/dump/BadWords FILES/`, commit + `git push all`.
```

---

### E5. Polerka instalatora (`HF-19`, `HF-20`, `HF-21`, `HF-22`) + finalna weryfikacja i wydanie `4.2.1`

- **Cel:** Domkniecie wszystkich pozostalych pozycji z `docs/BACKLOG_421.md` Sesji `421-B` (natywne okna bledow Linux/macOS + `--cli` menu Rust, ekran koncowy "Jak uruchomic BadWords" + 11. jezyk chinski `zh` + literowka PT, odpornosc `pip`/`onnxruntime` na blokady Windows Defendera, porzadek logow `PATH` i czasow `load/infer/align`) oraz podbicie wersji i finalna walidacja wydania **BadWords `4.2.1`**.
- **Zakres plikow:** `installer/src/os/mod.rs`, `installer/src/main.rs`, `installer/src/engine.rs`, `installer/src/i18n.rs`, `installer/Cargo.toml`, `setupfiles/linux-setup.sh`, `setupfiles/mac-setup.sh`, `setupfiles/setup.py`, `setupfiles/updater.py`, `setupfiles/asr_sync.py`, `src/osdoc.py`, `src/engine/asr_v2.py`, `src/config/app_constants.py`, `src/config/release_notes.json`, `CHANGELOG.md`, `tests/test_e5_installer_pip_and_release421.py` (nowy).
- **Przypisane pozycje:** `HF-19` (reszta), `HF-20`, `HF-21`, `HF-22` + finalne domkniecie `4.2.1`.
- **Ryzyka regresji:** Zepsucie trybu nieinteraktywnego `--cli --install/--repair/--uninstall` lub `--headless` w CI, brak czcionki CJK psujacy polskie/angielskie glify w instalatorze, przekroczenie rozmiaru okna instalatora `392x415` px, naruszenie `+crt-static` na Windows.
- **Definition of Done:**
  - `cargo check && cargo test` w `installer/` 100% PASS (w tym testy dla `zh`, menu `--cli` vs flagi CI, ekranu `Screen::Complete`, deduplikacji `onnxruntime` i retry `pip`).
  - `python3 run_tests.py` 100% PASS, `compileall` PASS, import GUI offscreen PASS, `raport/open/` pusty, wersja `4.2.1` spójna w `app_constants.py`, `Cargo.toml`, `release_notes.json`, `CHANGELOG.md`.
  - Zweryfikowane na zywo na `badwords-win11` i `badwords-linux-kde`.

**Mikro-prompt do wklejenia (Etap E5):**
```text
Realizujemy Etap E5 z docs/RELEASE_421_PLAN.md: Polerka instalatora, odpornosc pip/onnxruntime na Windows Defender, higiena logow (HF-19 reszta, HF-20, HF-21, HF-22) oraz finalne wydanie BadWords 4.2.1.

ZASADY:
- Przeczytaj najpierw docs/DEV_STATE.md, docs/RELEASE_421_PLAN.md (Sekcja E5), docs/BACKLOG_421.md (Sesja 421-B) oraz zaladuj skille: .agents/skills/crash-reports/SKILL.md, .agents/skills/session-closeout/SKILL.md.
- Zachowaj wszystkie niezmienniki instalatora: static CRT (`+crt-static`), skrypty `setupfiles/*.ps1` czyste ASCII bez BOM, tryby `--cli --install/--repair/--uninstall` i `--headless` w 100% nieinteraktywne dla CI, okno instalatora miesci sie w `392x415` px.
- Uzywaj wylacznie zwyklego myslnika ASCII `-` (zero dlugich myslnikow).

DO WDROZENIA:
1. `HF-19` (reszta) - natywne okna bledow Linux/macOS i menu `--cli`:
   - Rozszerz `installer/src/os/mod.rs::show_fatal_error_box()` dla Linux (`kdialog` -> `zenity` -> `xmessage`) i macOS (`osascript`) oraz dodaj `std::panic::set_hook` (wyciszany przy `BADWORDS_BOOTSTRAP=1`).
   - Wyeksportuj `BADWORDS_BOOTSTRAP=1` w `setupfiles/linux-setup.sh` i `setupfiles/mac-setup.sh`.
   - Spraw, aby samo `--cli` (bez flag akcji) otwieralo interaktywne menu `[1-5, 0]` w Rust, zachowujac 100% nieinteraktywnosci dla `--cli --install/--repair/--uninstall` oraz `--headless`.
2. `HF-20` - ekran koncowy instalatora "Jak uruchomic BadWords" i 11. jezyk `zh`:
   - Dodaj czysta, zwiezla karte "How to launch BadWords" (Desktop / DaVinci Resolve / BadWords Bridge) na `Screen::Complete` (sprawdz, czy miesci sie bez ucinania w `392x415` px dla DE/PL/RU/UK/ZH!) oraz w podsumowaniu `setupfiles/setup.py`.
   - Dodaj jezyk `zh` do `installer/src/i18n.rs` z ladowaniem systemowej czcionki CJK w runtime (`msyh.ttc` / `PingFang.ttc` / `NotoSansCJK`, fallback na EN jesli brak czcionki CJK na maszynie) + popraw literowke w PT dla `btn_skip_predownload`.
3. `HF-21` - odpornosc Windows `pip` / `onnxruntime` na blokady Defendera:
   - Zdeduplikuj instalacje `onnxruntime` w `installer/src/engine.rs` (`skip_pip = true` w `asr_sync.py` po czyszczeniu starych paczek).
   - Uzywaj izolowanego krotkiego katalogu `TMP`/`TEMP` dla wywolan `pip` + 1 automatyczny retry (odstep 1.5 s) przy przejsciowych bledach `FileNotFoundError`/`WinError 32`/`PermissionError`.
   - W `setupfiles/updater.py` wywoluj `pip` zawsze przez `[venv_py, "-m", "pip", ...]`.
4. `HF-22` - higiena logow diagnostycznych:
   - Zdeduplikuj wpisy `PATH` w `src/osdoc.py::setup_cuda_dll_paths()`.
   - Dodaj podzial czasow `load=X.Xs, infer=Y.Ys, align=Z.Zs` w koncowej linii logu `[ASRv2] Finished ...` w `src/engine/asr_v2.py`.
5. Finalne przygotowanie wydania `4.2.1`:
   - Podbij wersje z `4.2.0` na `4.2.1` w `src/config/app_constants.py`, `installer/Cargo.toml`, `src/config/release_notes.json` (uzupelnij czytelne notatki wydania dla uzytkownikow po angielsku i w strukturze pliku) oraz `CHANGELOG.md`.
   - Sprawdz, czy `raport/open/` jest pusty, a w `docs/DEV_STATE.md` zaktualizuj status na gotowy do tagu `v4.2.1`.

WERYFIKACJA:
- Dodaj testy w `tests/test_e5_installer_pip_and_release421.py` oraz testy jednostkowe w `installer/src/`.
- Uruchom `python3 run_tests.py`, `python3 -m compileall src`, import GUI offscreen oraz `cd installer && cargo check && cargo test`.
- Zweryfikuj instalator i aktualizacje na zywo w VM `badwords-win11` i `badwords-linux-kde` (daj PO krotka polska checkliste reczna przed tagiem `v4.2.1`).
- Wykonaj pelny `session-closeout`: zaktualizuj `docs/DEV_STATE.md`, odhacz `E5` w `docs/RELEASE_421_PLAN.md`, przygotuj finalny devlog wydania `4.2.1` (`reddit-devlog`), zsynchronizuj `/mnt/dump/BadWords FILES/`, commit + `git push all`.
```

---

## Mikro-prompt powrotny (do wklejenia w TYM czacie po zrobieniu pierwszych 2-3 etapow)

Kiedy skonczysz pierwsze 2-3 etapy w osobnych czatach i wrocisz do tego czatu, wklej ponizszy krotki prompt:

```text
Wrocilem po realizacji pierwszych etapow z docs/RELEASE_421_PLAN.md.
1. Przeprowadz najpierw gleboki audyt i weryfikacje wszystkiego, co zostalo wdrozone w ukonczonych etapach (sprawdz git log/diff, niezmienniki, testy, raport/open/, brak dlugich myslnikow i ewentualne niedociagniecia lub regresje).
2. Nastepnie dokończ pozostale nieodhaczone etapy z docs/RELEASE_421_PLAN.md az do pelnej gotowosci wydania 4.2.1 (z pelna weryfikacja testow, PNG, VM badwords-win11 i badwords-linux-kde oraz session-closeout).
```
