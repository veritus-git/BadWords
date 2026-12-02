<!--
Copyright (c) 2026 Szymon Wolarz
Licensed under the MIT License. See LICENSE file in the project root for full license information.
-->

# BadWords `4.2.0` Pre-Release Hotfix Intake (`HF-01` - `HF-23`)

> **Cel dokumentu (Etap 1 z 3):** Uporządkowane zgłoszenia z ręcznej weryfikacji przed wydaniem `4.2.0` + wskazówki dowodowe z logów i zrzutów ekranu.
> - **Etap 1 (ten plik):** Zebranie, oczyszczenie i pogrupowanie wszystkich 23 punktów + gotowy prompt do Etapu 2.
> - **Etap 2 (następny czat - read-only analiza i plan):** Głęboki audyt kodu dla `HF-01`..`HF-23`, weryfikacja ryzyk i podział na małe sesje naprawcze (`docs/PRE_RELEASE_420_HOTFIX_PLAN.md`, na wzór `STABILIZATION_420_PLAN.md`) z mikro-promptami.
> - **Etap 3:** Realizacja kolejnych mikro-sesji, testy automatyczne + VM (`badwords-win11`, `badwords-linux-kde`) i finalne wydanie `v4.2.0`.

---

## Załączone materiały dowodowe (lokalne, gitignored)

1. **Zrzuty i logi PO z ręcznych testów `4.2.0`** (`.dev_workspace/raports/pre420_hotfix_media/`):
   - `01_model_download_indeterminate.jpg` - ekran `"Downloading model..."` z nieokreślonym paskiem postępu (`HF-15`).
   - `02_resolve_proxy_black_placeholder.png` - czarny podgląd `"DaVinci Resolve Timeline"` po nieudanym renderze proxy (`HF-03`).
   - `03_macos_sigabrt_crash_dialog.jpg` - systemowe okno Apple `Raport problemu (BadWords)` (`EXC_CRASH (SIGABRT)`, `abort() called`, `main-thread`) (`HF-02`).
   - `04_davinci_original_mono_tracks.png` - oryginalna oś czasu DaVinci (`A1`: `eng.wav`, `TESTOWY VOICEOVER.mov`, `eng.wav - Audio 1-L`; `A2`: `eng.wav - Audio 1-R` - jednokanałowe klipy Mono, które po złożeniu XML w DaVinci zamieniają się w 2-kanałowe Stereo, a w File Mode z `Preserve original audio tracks` tworzą 2 tracki Stereo) (`HF-04`).
   - `linux_local_badwords_debug.log` (kopia z `/mnt/dump/BadWords FILES/badwords_debug.log`) - **kluczowy dowód dla `HF-03`**: zarówno w ścieżce Native (linie 386-411), jak i Bridge (linia 618) `SetRenderSettings` odrzuca słownik ustawień dla **każdego** kodeka (`DNxHRLB`, `KJP2K_*`, `scaled=True` i `scaled=False`), mimo że wcześniej na obu systemach (Linux i macOS) render proxy działał - podejrzany jeden z nowych kluczy w `render_settings` (np. `ReplaceExistingFilesInPlace` lub kombinacja kluczy w `SetRenderSettings` dodana w S5).
2. **Otwarty raport crasha `#017` (macOS 15.5 / Resolve 20.3.2.9 / BadWords 4.2.0)**:
   - `raport/open/2026-12-02_017_364d0b19_macos/{summary.md,report.json,files/badwords_debug.log}`
   - W logu (17:51:23): `QThread: Destroyed while thread '' is still running` w `main_window.py:3074` (`_TimelineWorker.run` -> `resolve_handler.py:310` -> `resolve_bridge.py:502`) oraz powtarzające się `Bridge request 'Ping'/'GetTimelineInfo' disappeared without Ack; performing single clean retry`.
3. **E-mail użytkownika `email1` (Hervans Pierre, Win11, Resolve 21 Free, BadWords `4.1.2`)**:
   - `.dev_workspace/raports/email1/email1.txt` + 6 zrzutów ekranu w `attached-files/`.
   - Kluczowy dowód: plik `.xml` ma niezerowe `<duration>10016</duration>`, ale puste `<track>` (zero `<clipitem>`). Wstępna hipoteza do weryfikacji w `src/assembler.py:1285` i `1519`: gdy `clips_info[i]["duration"]` wynosi `0.0` (np. po wczytaniu `.bws` z `4.1.2` bez `clips_info` lub nieudanym `ffprobe` dla `.m4a`), `rel_end` wynosi `1` klatkę i żaden fragment `op` nie przechodzi testu `ov_end > ov_start`. Zapis `.bws` użytkownika (15 MB) jest bezpieczny (zawiera audio i zaznaczenia).
4. **Zagadka wydajności `self-raport` (Win11, GTX/NVIDIA `cuda_fw`, `Nowe nagranie 8.m4a`)**:
   - `.dev_workspace/raports/self-raport/{raport,logs/badwords_debug.log,logs/settings.json,logs/system_info.txt,logs/screenshot_1.jpg}`.
   - Zmierzone czasy w logu na tym samym pliku i tych samych ustawieniach (`cuda_fw`, `large-v3`, `int8_float16`, `mms_fa_onnx_int8`, 4 chunki Silero VAD):
     - Przebieg 1 (`10:27`, tuż po pobraniu modelu): `61.70s`
     - Przebieg 2 (`10:43`, w trakcie otwierane Settings/CUDA reg): `67.18s`
     - Przebieg 3 (`10:45`, ręcznie wymuszone `CPU`): `150.28s`
     - Przebieg 4 (`11:25`, ponownie `Auto` -> `cuda_fw`): `32.83s`

---

## Pełna lista uporządkowanych zadań (`HF-01` - `HF-23`)

### Grupa A: DaVinci Resolve, Bridge, Proxy 360p i XML/Eksport

- **`HF-01` (Krytyczny - macOS App Store Resolve):** Naprawić wykrywanie, uruchamianie BadWords oraz Bridge w **DaVinci Resolve pobranym z Mac App Store** (obecnie skrypt w ogóle się nie pojawia i nie działa). W Etapie 2 dokładnie zbadać granice sandboxa MAS (`~/Library/Containers/com.blackmagic-design.DaVinciResolveAppStore/...`) i określić, co jest technicznie możliwe, a gdzie potrzebny jest czytelny komunikat dla użytkownika.
- **`HF-02` (Krytyczny - macOS Bridge + crash `#017`):**
  1. Bridge na macOS nadal zrywa i nie dostaje `Ack` mimo że `request.lua` jest konsumowane (`disappeared without Ack` w `#017` przy Resolve `20.3.2.9`). Zbadać dokładną ścieżkę `Fusion.prefs`, synchronizację zapisu `fu:SavePrefs()` oraz ewentualne równoległe instancje / kolizje mailboxów.
  2. Naprawić crash `EXC_CRASH (SIGABRT)` przy zamykaniu lub przełączaniu kontekstu (`QThread: Destroyed while thread '' is still running` w `_TimelineWorker` -> `resolve_bridge.py:502`), który wywołuje okno Apple `Raport problemu (BadWords)`.
- **`HF-03` (Wysoki - Resolve Proxy 360p):** Przy używaniu DaVinci Resolve render proxy testuje kilkanaście konfiguracji kodeków, ale końcowo nie generuje pliku i podgląd zostaje na czarnym tle `"DaVinci Resolve Timeline"`. Zbadać, dlaczego kolejne próby w `resolve_handler.py` / `BadWords Bridge.lua` kończą się porażką (format/kodek/ustawienia renderu/ścieżka wyjściowa/wykrywanie pliku) i czy błąd jest jasno logowany.
- **`HF-04` (Krytyczny - XML Mono vs Stereo):**
  1. Eksport plikowy z włączonym `Preserve original audio tracks` nadal daje po imporcie w NLE 2 ścieżki z **STEREO audio (2 kanały na track)** zamiast 2 niezależnych ścieżek Mono.
  2. Składanie osi czasu w DaVinci przez XML (w przeciwieństwie do DRT) zamienia nawet źródłowe klipy będące na osi DaVinci jako **1-kanałowe Mono** na **Stereo**.
  3. Wymóg PO: rozdzielić czysto logikę generowania XML dla (a) pojedynczej ścieżki Stereo (2 kanały bez przycinania do lewego mono) oraz (b) ścieżek Mono (1 kanał) / rozbijania wielościeżkowego, tak aby obie działały poprawnie jednocześnie bez wzajemnych regresji.
- **`HF-05` (Wysoki - `email1` pusty eksport 1-2 KB w File Mode):** Zbadać zgłoszenie Hervansa Pierre'a (`4.1.2`, Win11, `.m4a`, File Mode -> 1-2 KB puste pliki XML/FCPXML/OTIO/EDL mimo poprawnego `<duration>`). Sprawdzić ścieżkę `.m4a` + wczytanie `.bws` bez `clips_info`/`duration` w `assembler.py` i `export_dialog.py`, dodać twardy fallback długości klipu + testy regresyjne oraz przygotować zwięzłą odpowiedź dla użytkownika z potwierdzeniem, że jego `.bws` (15 MB) można odzyskać w 4.2.0.

### Grupa B: Odtwarzanie, Oś czasu, Edytor i Skróty

- **`HF-06` (Wysoki - Płynność playheada i przycięcie na `Skip cuts`):**
  1. Na Windows i Linux playhead porusza się niepłynnie / lekko skacze (na macOS mniej widoczne). Zbadać interakcję naszego nowego zakotwiczenia `QMediaPlayer.position()` (rzadkie ticki `positionChanged` vs `max_lead` / timer VSync) i przywrócić gładki ruch 60-144 FPS bez ponownego rozjazdu dźwięku.
  2. Na Windows przy włączonym `Skip cuts` playhead na moment zatrzymuje się ("stoi") przy końcowej krawędzi wycinanego fragmentu zanim ruszy dalej (prawdopodobnie nadmiernie rygorystyczne `_seek_settling` / `_clock_priming` po skoku `setPosition`!).
- **`HF-07` (Średni - Skrót `C` dla `Go to mouse pointer` + przytrzymanie):**
  1. Ustawić domyślny skrót akcji `timeline_playhead_to_cursor` (`Go to mouse pointer`) na **`C`** (zamiast pustego/`None`, uwzględniając czystą migrację lub brak kolizji z innymi skrótami).
  2. Gdy użytkownik **trzyma wciśnięty klawisz `C`** i przesuwa kursor myszy nad osią czasu, playhead ma płynnie podążać za kursorem (nie tylko pojedynczy skok przy wciśnięciu).
- **`HF-08` (Niski - Domyślne `Keep centered`):** Zmienić wartość domyślną `Keep centered` na **włączoną (`True`)** dla nowych instalacji, bez nadpisywania zapisanego wcześniej wyboru użytkownika, który w poprzedniej wersji miał tę opcję wyłączoną.
- **`HF-09` (Średni - Suwak głośności 0-200% z domyślnym 50% = 100%):** Przerobić skalę suwaka głośności tak, aby maksymalne położenie (`100%` paska) odpowiadało `200%` wzmocnienia głośności (`QAudioOutput.setVolume` lub filtr/skala - zweryfikować realne wsparcie > 1.0 w Qt Multimedia na Win/Mac/Linux!), przy domyślnym ustawieniu suwaka w połowie (`50%` paska = `100%` normalnej głośności).
- **`HF-10` (Niski - Układ dolnego paska odtwarzania):** Przenieść osobną pigułkę przycisków `Video` i `Timeline preview` z prawej strony suwaka głośności **pomiędzy przyciski powiększania/pomniejszania osi (`- / Fit / +`) a mnożnik prędkości (`1.0x`)** - zachowując ją jako osobną pigułkę (nie łącząc z przyciskami zoomu).
- **`HF-11` (Średni - Scalanie wieloczęściowych bloków `(...)` na osi czasu):** Gdy długi fragment `inaudible` w danych składa się z kilku sąsiadujących wycinków (np. 3 fragmenty z 2 znacznikami w środku), ale w tekście UI jest spłaszczony do jednego tokena `(...)`, na osi czasu również rysować go jako **jeden złączony blok `(...)`** (z zachowaniem spójności zaznaczania/cięcia/kłódek).

### Grupa C: Płynność UI, Okna, Skalowanie i Okno Eksportu

- **`HF-12` (Krytyczny - Migotanie całego UI podczas zmiany rozmiaru okna na Windows):** Podczas powiększania/pomniejszania (resizingu) okna głównego ORAZ okna Ustawień na Windows cały interfejs mocno migocze/flashuje (zbadać `mixins.py` / `WM_NCCALCSIZE` / `WM_ERASEBKGND` / `DWM` / `QVideoWidget` / `UpdateLayeredWindow` / `setUpdatesEnabled` / `QSurfaceFormat` - z pełnym poszanowaniem niezmienników Red Zone Sekcji 4 `CEMENTED.md`, sprawdzić również zachowanie na Linux i macOS).
- **`HF-13` (Wysoki - Natychmiastowe pokazanie paska postępu po kliknięciu `Analyze`):** Kliknięcie `Analyze` nadal na moment zamraża UI zamiast w pierwszej kolejności (przed jakimkolwiek cięższym przygotowaniem/zapisem/resetem) przełączyć ekran i narysować pasek postępu. Zmierzyć dokładnie co blokuje klatkę między kliknięciem przycisku a pierwszym malowaniem `ProcessingView`.
- **`HF-14` (Średni - Pre-loading `SettingsDialog` w tle przy starcie):** Pierwsze kliknięcie w zębatkę wciąż otwiera Ustawienia za długo na wolniejszych maszynach. Przeanalizować bezpieczne wstępne utworzenie/rozgrzanie `SettingsDialog` w tle po wyświetleniu ekranu powitalnego/głównego (lub w czasie `BootSplash` bez naruszania reguły zero mikro-okienek/flashy na Win11 z Sekcji 4 `CEMENTED.md`!).
- **`HF-15` (Średni - Dokładny procentowy postęp pobierania modelu w aplikacji):** Zamiast nieskończonego zielonego paska na ekranie `"Downloading model..."` (zdjęcie 1), podpiąć realny procentowy postęp pobierania (z `huggingface_hub` / `asr_sync.py` / `fw_downloader` dla `faster-whisper`, `whisper.cpp`, `mlx`, alignerów ONNX) zarówno w pasku `ProcessingView`, jak i w komunikacie statusu.
- **`HF-16` (Średni - Natychmiastowe skalowanie UI na macOS po `Apply`):** Po zmianie skali interfejsu w Ustawieniach i kliknięciu `Apply` na macOS tylko część elementów zmienia rozmiar, a reszta przerysowuje się poprawnie dopiero po zamknięciu Ustawień. Zbadać warunek odroczonej przebudowy z Sekcji 11 `CEMENTED.md` (powinien odraczać WYŁĄCZNIE gdy `SettingsDialog` jest w macOS Fullscreen Space, a nie w zwykłym oknie desktopowym!).
- **`HF-17` (Średni - Ikona `BadWords.app` i przypięta ikona na macOS):** Zmiana ikony aplikacji w Ustawieniach na macOS zmienia ją tylko w uruchomionej instancji, ale nie aktualizuje ikony paczki `BadWords.app` (w Finderze / przypiętej w Docku). Zbadać aktualizację `.icns` wewnątrz `BadWords.app/Contents/Resources/` + odświeżenie cache ikon macOS (`NSWorkspace.setIcon:forFile:` / `touch BadWords.app` / `Dock` refresh) bez psucia podpisu/uprawnień.
- **`HF-18` (Wysoki - Zapamiętywanie ustawień w `ExportDialog`):** Okno eksportu nie zapamiętuje wyborów użytkownika (ścieżki docelowej, formatu, rozdzielczości, FPS i pozostałych przełączników poza `Preserve original audio tracks`). Dodać spójną persystencję ustawień `ExportDialog` w `settings.json`.

### Grupa D: Instalator Rust, CLI fallback, Aktualizacja Windows i Wydajność ASR

- **`HF-19` (Wysoki - Instalator Rust na nieobsługiwanym GPU + CLI fallback):**
  1. Przy uruchomieniu binarki instalatora z kliknięcia (bez terminala) na PC, gdzie nie da się zainicjować OpenGL/GPU (`eframe` crash/error), program zamyka się bez żadnego okna komunikatu. Dodać natywny dialog błędu (Win32 `MessageBoxW` / Linux `zenity`/`kdialog` / macOS `osascript`) z czytelną instrukcją.
  2. Komunikat w terminalu po błędzie startu GUI na **Linuxie** wypisuje komendę instalatora dla **Windowsa** zamiast odpowiedniej dla bieżącego OS!
  3. Fallback do trybu CLI (np. z onelinera) nie daje użytkownikowi wyboru z menu, tylko od razu przechodzi do opcji 1 (instalacja/aktualizacja) - umożliwić normalny wybór w menu CLI.
- **`HF-20` (Średni - Ekran końcowy instalatora Rust i CLI we wszystkich językach):** Na ekranie podsumowania instalacji (tam gdzie checkbox uruchomienia) dodać krótką, estetyczną i zlokalizowaną w 11 językach instrukcję, jak uruchomić BadWords: jako zwykłą aplikację desktopową, z wnętrza DaVinci Resolve albo przez BadWords Bridge.
- **`HF-21` (Średni - Ostrzeżenie `pip` `FileNotFoundError` na `onnxruntime-...whl` podczas aktualizacji Windows):** Zbadać log z Windows (`OSError: [Errno 2] No such file or directory: '...\\Temp\\pip-unpack-...\\onnxruntime-1.32.0-...whl'`), który wywołał ostrzeżenie podczas aktualizacji z wcześniejszej wersji (mimo że krok weryfikacji potem przeszedł). Sprawdzić przyczyny (np. równoległe czyszczenie, długość ścieżki, Defender, flagi `pip --no-cache-dir` / kolejność instalacji w `engine.rs` i `asr_sync.py`).
- **`HF-22` (Niski/Diagnostyczny - Różnica czasu transkrypcji `self-raport`):** Wyjaśnić ostatecznie w Etapie 2 przyczynę różnicy `61.7s` / `67.2s` vs `32.8s` na tym samym pliku i konfiguracji `cuda_fw` (`Nowe nagranie 8.m4a`) - sprawdzić w kodzie m.in. wielokrotne wywołania `setup_cuda_dll_paths`, `save_all_prefs`, ładowanie modelu/ONNX i wpływ buforów systemowych/zasilania laptopa.

### Grupa E: Materiały wydaniowe

- **`HF-23` (Niski - Rozszerzenie opisów o funkcje pod PPM):** Po wdrożeniu powyższych hotfixów uzupełnić `src/config/release_notes.json`, `CHANGELOG.md`, `devlogs/2026-12-02_badwords-4-2-0/post.md` i szablon GitHub Release o wyraźniejszy opis nowych akcji pod **PPM** na transkrypcie (edycja słowa, dzielenie słowa, ponowna transkrypcja `(...)`, skok do fali) oraz na osi czasu (kłódki, precyzyjne cięcie/edycja krawędzi).

---

## Gotowy prompt do wklejenia w Etapie 2 (Analiza + Podział na małe sesje)

```text
Przechodzimy do Etapu 2 przed stabilnym wydaniem BadWords 4.2.0: dokładna analiza techniczna (TYLKO ODCZYT - BEZ EDYCJI KODU APLIKACJI!) oraz przygotowanie planu naprawy podzielonego na małe, niezależne sesje z mikro-promptami (na wzór docs/STABILIZATION_420_PLAN.md).

ZASADY:
- Przeczytaj najpierw:
  1. docs/DEV_STATE.md
  2. docs/PRE_RELEASE_420_HOTFIX_INTAKE.md (pełna lista HF-01..HF-23)
  3. docs/CEMENTED.md (szczególnie Sekcje 4, 8, 9, 11, 12 - pamiętaj o Red Zone i niezmiennikach!)
  4. .agents/skills/davinci-resolve-current/SKILL.md
  5. Materiały dowodowe:
     - raport/open/2026-12-02_017_364d0b19_macos/{summary.md,report.json,files/badwords_debug.log}
     - .dev_workspace/raports/email1/email1.txt + screenshoty w attached-files/
     - .dev_workspace/raports/self-raport/{raport,logs/badwords_debug.log,logs/settings.json}
     - .dev_workspace/raports/pre420_hotfix_media/ (4 zrzuty ekranu + linux_local_badwords_debug.log z błędami `SetRenderSettings rejected settings` dla proxy 360p)
- NIE edytuj kodu źródłowego ani testów w tej sesji! Jedynym plikiem wynikowym ma być nowy plan: docs/PRE_RELEASE_420_HOTFIX_PLAN.md (plus ewentualna krótka wzmianka w docs/DEV_STATE.md).
- Pamiętaj: zero długich myślników (tylko `-`), odpowiadaj po polsku prostym językiem (scenariusze użytkownika zamiast ścian kodu).

ZADANIE:
1. Zbadaj w kodzie rzeczywistą przyczynę źródłową każdego z 23 punktów (HF-01..HF-23), wskazując konkretne pliki i mechanizmy.
   - Zwróć szczególną uwagę na:
     * HF-01 (Mac App Store Resolve sandbox - oceń realistycznie co się da zrobić, a czego sandbox Apple nie przepuści),
     * HF-02 (#017 macOS Bridge `disappeared without Ack` + `QThread: Destroyed while thread is still running` SIGABRT),
     * HF-03 (Resolve 360p Proxy - `SetRenderSettings rejected settings` na każdym kodeku zarówno w Native, jak i Bridge na Linux i macOS - zobacz `linux_local_badwords_debug.log` linie 385-411 i 617-619!),
     * HF-04 (rozdzielenie XML Mono 1ch vs Stereo 2ch w obu ścieżkach: standalone export oraz Resolve XML assembly),
     * HF-05 (email1 - puste XML/FCPXML/OTIO/EDL 1-2 KB, potwierdź przyczynę i jak odzyskać projekt .bws użytkownika),
     * HF-06 (płynność playheada 60-144 FPS + pauza na krawędzi `Skip cuts` na Windows),
     * HF-12 (migotanie całego UI przy resizingu okien na Windows w frameless mixins.py),
     * HF-22 (zagadka 61s vs 32s z self-raport).
2. Wyłap wszelkie punkty wymagające decyzji Product Ownera (np. ograniczenia Mac App Store, wzmocnienie głośności >100% w Qt, zakres pre-loadingu Ustawień vs zasada zero mikro-okienek) i wypisz je jako numerowane decyzje do zatwierdzenia przed startem Etapu 3.
3. Ułóż plan w docs/PRE_RELEASE_420_HOTFIX_PLAN.md podzielony na 4-6 małych, logicznych, bezpiecznych sesji (np. H1..H5/H6) z checklistą `[ ]`, zakresem plików, ryzykami regresji, Definition of Done oraz gotowymi mikro-promptami do wklejenia w osobnych czatach Etapu 3.
4. Na końcu zapisz plan, zrób commit dokumentacyjny i push (`git push all main`), a w odpowiedzi przedstaw mi:
   - krótką odpowiedź dla użytkownika z email1 (czy jego .bws jest bezpieczny i jak mu pomóc),
   - wyjaśnienie zagadki z self-raport (61s vs 32s),
   - listę decyzji PO do zatwierdzenia (numerowane),
   - podgląd proponowanych sesji H1..Hn.
```
