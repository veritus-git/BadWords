# Plan wdrożenia notatki #031: Biblioteka projektów, nowy ekran powitalny i dwukierunkowy most Resolve <-> Plik

> **Status:** W trakcie realizacji (start: 2026-12-31)
> **Źródło:** `raport/notes/2026-12-17_031_sluchaj_fork_badwords_https_github_c/`
> **Charakter dokumentu:** Tymczasowy roboczy plan wdrożenia (po zakończeniu wszystkich etapów i weryfikacji końcowej zostanie zarchiwizowany po angielsku w `docs/archive/IMPLEMENTATIONS.md` i usunięty z `docs/`).

---

## Spis treści

- [Zatwierdzone decyzje PO](#zatwierdzone-decyzje-po)
- [Lista postępu](#lista-postępu)
- [Etap 1 - Wieloprojektowa biblioteka projektów i auto-save](#etap-1---wieloprojektowa-biblioteka-projektów-i-auto-save)
- [Etap 2 - Nowy minimalistyczny ekran powitalny Hub](#etap-2---nowy-minimalistyczny-ekran-powitalny-hub)
- [Etap 3 - Dwukierunkowy most DaVinci Resolve i Plik](#etap-3---dwukierunkowy-most-davinci-resolve-i-plik)
- [Prompt końcowy - weryfikacja w pierwszym czacie](#prompt-końcowy---weryfikacja-w-pierwszym-czacie)

---

## Zatwierdzone decyzje PO

Zatwierdzone przez PO na Discordzie (`wszystko A`, 2026-12-31):

- **1A - Układ ekranu powitalnego (Hub + Konfiguracja):** Czysty ekran startowy w stylu minimalizmu BadWords - logo BadWords, 3 karty akcji obok siebie (**Oś DaVinci Resolve**, **Otwórz plik**, **Kontynuuj ostatni projekt**), pod nimi pasek importu `.bws` oraz tabela **Ostatnie projekty** (nazwa, źródło / projekt Resolve, długość, liczba słów, data zapisu, menu akcji `...`). Kliknięcie karty Resolve lub Plik (lub upuszczenie pliku na kartę) płynnie przełącza do ekranu konfiguracji (Transkrypcja / Szybka cisza, język, skrypt) z przyciskiem **Wstecz**.
- **2A - Automatyczna biblioteka z limitem i przypinaniem:** Każdy projekt (z Resolve i z pliku) zapisuje się automatycznie w bibliotece (`saves/projects/`). Domyślny limit to **20 ostatnich nieprzypiętych projektów** (najstarsze same się sprzątają), z możliwością przypięcia dowolnego projektu (**Przypnij**), ręcznego usunięcia z listy oraz zmiany limitu (w tym opcja Bez limitu) i czyszczenia w **Ustawienia -> Ogólne**.
- **3A - Pełny dwukierunkowy most DaVinci Resolve <-> Plik:**
  - **Plik -> DaVinci Resolve:** W trybie plikowym użytkownik może jednym kliknięciem wysłać pocięty projekt jako nową oś czasu (wraz z kolorami klipów) prosto do otwartego DaVinci Resolve (działa w Studio oraz Free 21.1+ przez Bridge).
  - **DaVinci Resolve -> praca offline bez Resolve:** Projekt rozpoczęty w Resolve zawiera w auto-projekcie audio FLAC oraz źródłową kopię osi (`source.xml` / `source.drt`). Otwarty bez uruchomionego Resolve pozwala normalnie edytować, odsłuchiwać i zapisać zmiany na później, a także wyeksportować offline pocięty plik **FCP7 XML / DRT** lub pocięte audio.

---

## Lista postępu

- [x] **Etap 1:** Wieloprojektowa biblioteka projektów (`ProjectLibrary`), auto-save per projekt, zgodność z odzyskiwaniem po awarii i sekcja biblioteki w Ustawieniach (11 języków) - **ZWERYFIKOWANE (`8.8/10 PASS`, 93/93 testy, 11 języków / 899 kluczy, 3 PNG)**.
- [x] **Etap 2:** Nowy minimalistyczny ekran powitalny Hub (3 karty, pasek importu `.bws`, tabela ostatnich projektów, menu `...`, płynne przejście do konfiguracji z przyciskiem Wstecz, 11 języków, QA wizualne 75%-200%) + wszystkie 5 P2 utwardzeń z Etapu 1 - **ZWERYFIKOWANE (`8.8/10 PASS`, 88/88 testów, 11 języków / 939 kluczy, 8 PNG)**.
- [ ] **Etap 3:** Dwukierunkowy most DaVinci Resolve <-> Plik (przechwytywanie kopii źródłowej osi dla trybu offline, praca i eksport offline XML/DRT/audio bez Resolve, "Wyślij do DaVinci Resolve" dla projektów z plików lokalnych, 11 języków, QA wizualne) + drobne P2 szlify z Etapu 2 (`_on_hub_export_copy` komunikat błędu + refresh dla znikniętego `.bws`, reset `_active_menu` + ekranowe przycinanie pozycji menu `...`, ignorowanie kliku w paddingu kolumny akcji, zielona ramka focusu wyszukiwarki przez eventFilter zamiast `:focus-within`, krótsze elidowanie nazwy na karcie Wznów z zachowaniem `HH:MM`).
- [ ] **Weryfikacja końcowa:** Pełny audyt spójności 3 etapów, pełna paczka testów, aktualizacja dokumentacji, zamknięcie notatki `#031`, archiwizacja planu w `docs/archive/IMPLEMENTATIONS.md` i usunięcie tego pliku.

---

## Etap 1 - Wieloprojektowa biblioteka projektów i auto-save

### Cel etapu
Zastąpić pojedynczy nadpisywany plik `recovery.bws` pełną, wieloprojektową biblioteką projektów na dysku (`saves/projects/` + szybki indeks `library_index.json`), w której każdy projekt ma własne stabilne ID i automatycznie zapisuje postępy w tle, z pełnym zachowaniem odzyskiwania po awarii (Punkt 19) i bez duplikowania dużych plików `.bws`. Dodać kartę **Biblioteka projektów** w `Ustawienia -> Ogólne` (wybór limitu 10 / 20 / 50 / 100 / Bez limitu, podgląd rozmiaru na dysku i przycisk czyszczenia nieprzypiętych projektów).

### Strefy i pliki do sprawdzenia przed edycją
- **Red Zone (NIE MODYFIKOWAĆ):** `src/osdoc.py` (`saves_dir` i `get_autosave_dir()` już istnieją).
- **Yellow Zone:** `src/engine/bws_project.py` (inwarianty Punktu 19 w `docs/CEMENTED.md` Sec. 30 - zero importów Qt, atomowe zapisy, zero dekompresji `project.json` w `inspect_recovery_candidate`, kompatybilność z 4.1.x), nowy moduł `src/engine/project_library.py`.
- **Green Zone:** `src/handlers/autosave_manager.py`, `src/gui/main_window.py`, `src/gui/controllers/background_lifecycle_controller.py`, `src/gui/controllers/welcome_controller.py`, `src/config/settings_defaults.py`, `src/gui/dialogs/settings_tabs/general_tab.py`, `src/gui/dialogs/settings_tabs/state_manager.py`, `src/i18n/*.json` (11 języków).

### Kryteria akceptacji
1. Nowy moduł `src/engine/project_library.py` (czysty Python, zero importów Qt) z walidacją `project_id`, atomowym indeksem `library_index.json`, metodami: `list_projects`, `get_project`, `get_most_recent_project`, `register_or_update_project`, `rename_project`, `set_pinned`, `delete_project`, `clear_unpinned_projects`, `prune_to_limit`, `get_storage_stats`, `reconcile_index`, `compute_packet_metrics`.
2. `AutoSaveManager` w trybie biblioteki zapisuje projekt raz do `saves/projects/<id>.bws` i aktualizuje lekki `autosave/recovery_meta.json` ze wskazaniem `bws_path` + `project_id` (zero podwójnych 40 MB plików na dysku), zachowując 100% wstecznej kompatybilności z 2-argumentowym konstruktorem oraz `inspect_recovery_candidate()`.
3. Nowa analiza / Szybka cisza tworzy nowe `project_id` i wykonuje szybki zapis początkowy do biblioteki; ponowne otwarcie projektu z biblioteki wiąże aktywne `project_id`, więc kolejne edycje nadpisują ten sam projekt bez tworzenia duplikatów.
4. Przycinanie do limitu (`project_library_max_projects`, domyślnie `20`) oraz czyszczenie nigdy nie usuwają projektów przypiętych (`pinned=True`) ani aktualnie otwartego projektu.
5. Nowa karta **Biblioteka projektów** w `Ustawienia -> Ogólne` (11 języków, spójny styl BadWords, poprawny `Apply`/Reset/UnsavedChangesDialog, wyszukiwarka ustawień, brak ucinania przy 100%-150%).
6. Szybkie testy regresyjne (`tests/test_note031_stage1_project_library.py`, `< 3s`) + zielone `test_point19_bws_autosave_recovery_unsaved.py`, `test_point10c_background_lifecycle_and_shutdown.py`, `test_point4_i18n_theme_dialogs.py`, `compileall`, import GUI offscreen oraz zrzut PNG karty w Ustawieniach sprawdzony przez `read_file`.
7. Closeout: `docs/DEV_STATE.md`, odhaczenie `[x]` w tym planie, commit i `git push all main`.

---

## Etap 2 - Nowy minimalistyczny ekran powitalny Hub

### Cel etapu
Przebudować ekran startowy (`src/gui/views/welcome_view.py` + `welcome_controller.py`) na minimalistyczny Hub BadWords inspirowany `img_1.jpg` (Decyzja 1A): logo BadWords + subtelny podtytuł, 3 karty akcji obok siebie (**Oś DaVinci Resolve** z kropką statusu połączenia, **Otwórz plik z dysku** z bezpośrednim drag & drop, **Kontynuuj ostatni projekt** z nazwą i datą), poniżej pasek **Importuj plik projektu (.bws / .json)** (z obsługą drag & drop `.bws`) oraz tabela **Ostatnie projekty** (nazwa, projekt/źródło, długość, liczba słów, data zapisu, ikona przypięcia i menu `...`: Otwórz, Zmień nazwę, Przypnij/Odepnij, Eksportuj .bws, Usuń). Kliknięcie karty Resolve lub Plik płynnie przełącza do znanego widoku konfiguracji (Transkrypcja / Szybka cisza, język, Multilingual, skrypt) z przyciskiem **Wstecz** do Huba.

### Strefy i inwarianty do zachowania
- Wszystkie inwarianty Punktu 11 (`docs/CEMENTED.md` Sec. 20): ZERO selektora modelu Whisper na ekranie powitalnym, ścisła izolacja trybu plikowego (zero zapytań do Resolve w trybie plikowym), brak ucinania przycisku Szybkiej ciszy przy 75%-200%, zachowanie kolejki plików i wyboru ścieżek audio przy zmianie skali, brak systemowych emoji (wyłącznie wektorowe SVG), płynne wyciemnianie nieaktywnych elementów (np. brak projektów na karcie Kontynuuj lub brak zainstalowanego Resolve), zachowanie pigułki statystyk lokalnych (`btn_welcome_stats`) i ikony Ustawień w lewym dolnym rogu.
- Zaktualizować `scripts/capture_ui.py` tak, aby wspierał widok nowego Huba (`--view welcome`) oraz widok konfiguracji (`--view welcome_config` lub parametr), zachowując istniejące testy.

### Kryteria akceptacji
1. Minimalistyczny styl BadWords (ciemna paleta `#121212`/`#181818`/`#1e1e1e`, akcent `#1a7a3e`/`#2fd072`, bez fioletowo-neonowych gradientów forka).
2. Pełna obsługa pustego stanu (nowy użytkownik bez projektów - zgrabna karta Kontynuuj wyciemniona + czytelny komunikat w tabeli), stanu z wieloma projektami (przypięte, Resolve, Plik), wyszukiwania/filtrowania przy dużej liczbie projektów oraz akcji z menu `...` (Otwórz, Zmień nazwę, Przypnij/Odepnij, Eksportuj `.bws`, Usuń z potwierdzeniem).
3. Drag & drop wideo/audio na kartę **Otwórz plik** automatycznie przechodzi do konfiguracji z załadowanym plikiem; drag & drop `.bws` na pasek importu otwiera projekt.
4. Pełna obsługa powrotu do Huba z Edytora (odświeżenie tabeli ostatnich projektów i karty Kontynuuj) oraz poprawne skalowanie 75%-200% i 11 języków.
5. Testy regresyjne (`tests/test_note031_stage2_welcome_hub.py`, `< 3s`) + zielone `test_point11_welcome_dropzone_drawer_fast_silence.py`, `test_note029_local_usage_stats.py`, `test_multilingual_lid_mode.py`, `test_ui_scaling.py` oraz komplet zrzutów PNG (pusty Hub, Hub z projektami PL/EN 100%/150%, widok konfiguracji z przyciskiem Wstecz) sprawdzonych przez `read_file`.
6. Closeout: `docs/DEV_STATE.md`, odhaczenie `[x]` w tym planie, commit i `git push all main`.

---

## Etap 3 - Dwukierunkowy most DaVinci Resolve i Plik

### Cel etapu
Wdrożyć pełny dwukierunkowy most zatwierdzony w Decyzji 3A:
1. **Z pliku z dysku -> DaVinci Resolve:** W trybie plikowym dodać akcję **"Wyślij do DaVinci Resolve"** (w oknie Eksportu oraz jako opcja w przycisku akcji w Edytorze, gdy Resolve jest zainstalowany/połączony). Akcja generuje czysty FCP7 XML (korzystając ze zacementowanego `standalone_export.py`, w tym konwersji `.ogg -> .wav` gdy wymagana, nigdy proxy!), importuje gotową pociętą oś prosto do otwartego projektu DaVinci Resolve (`import_timeline_xml` - działa w Studio oraz Free 21.1+ przez Bridge), opcjonalnie przenosi do binu `BadWords` i nakłada kolory klipów (`reapply_clip_colors`).
2. **Z DaVinci Resolve -> praca i eksport offline (bez Resolve):**
   - Podczas sesji z Resolve w tle (poza wątkiem GUI!) zapisać w auto-projekcie źródłową kopię osi (`timeline/source.xml` oraz na Studio opcjonalnie `timeline/source.drt`), nie blokując analizy ani interfejsu.
   - Gdy użytkownik otworzy projekt z Resolve z biblioteki bez uruchomionego DaVinci Resolve: projekt otwiera się płynnie bez błędów blokujących (z pełnym audio FLAC, falą dźwiękową, transkrypcją, ciszą i edycją), a na górze / przy przycisku akcji widoczny jest czytelny status trybu offline z dwoma możliwościami: **Połącz z Resolve** (gdy użytkownik uruchomi Resolve) lub **Eksportuj offline** (eksport pociętego **FCP7 XML** z zapisanego `source.xml`, **DRT** z `source.drt` lub **pociętego audio WAV** z zapisanego FLAC; a jeśli pliki źródłowe są dostępne na dysku, jasne wsparcie lub bezpieczne komunikaty bez pustych plików).

### Strefy i inwarianty do zachowania
- Zachować wszystkie inwarianty Punktów 16, 17, 18, 19 (`docs/CEMENTED.md` Sec. 27-30): zero blokowania GUI > 15 ms, czyste ASCII w tymczasowych nazwach plików wymiany (`sanitize_exchange_basename`), poprawne klatkaże NTSC (`frame_math.py`), ochrona 2.0 Stereo vs 1ch Mono, nigdy nie linkować proxy 360p w eksportach, zachować kompatybilność z Resolve Free 21.1+ Lua Bridge i Python Bridge.

### Kryteria akceptacji
1. Testy E2E dla kierunku Plik -> Resolve (generowanie XML + wywołanie `import_timeline_xml` + `reapply_clip_colors` na mocku Native i Bridge, konwersja `.ogg`, komunikaty błędu gdy Resolve rozłączony).
2. Testy E2E dla kierunku Resolve -> Offline (otwarcie projektu Resolve bez Resolve, edycja + auto-save, offline eksport pociętego XML z `source.xml`, DRT z `source.drt`, audio WAV z `source.flac`, powrót do online Assemble po połączeniu z Resolve).
3. Pełne 11 języków (`src/i18n/*.json`), brak systemowych emoji, brak natywnego `QToolTip`.
4. Testy regresyjne (`tests/test_note031_stage3_resolve_file_bridge.py`, `< 3s`) + zielone testy Punktów 16, 17, 18, 19 + skupione zrzuty PNG (nowe opcje eksportu / przycisku akcji w obu trybach) sprawdzone przez `read_file`.
5. Closeout: `docs/DEV_STATE.md`, odhaczenie `[x]` w tym planie, commit i `git push all main`.

---

## Prompt końcowy - weryfikacja w pierwszym czacie

```text
Wszystkie 3 etapy planu docs/PLAN_NOTATKA_031_WELCOME_PROJEKTY_MOST.md zostały zakończone.
Przeprowadź pełną weryfikację końcową wdrożenia notatki #031 zgodnie ze skillem implementation-planning:
1. Zweryfikuj spójność wszystkich 3 etapów (ProjectLibrary + AutoSave, nowy Welcome Hub + konfiguracja, dwukierunkowy most Resolve <-> Plik) względem zatwierdzonych decyzji PO (1A, 2A, 3A) oraz zacementowanych inwariantów (Punkty 11, 16, 17, 18, 19).
2. Uruchom pełny zestaw testów (`python3 -u run_tests.py --workers 2`, `python3 -m compileall src`, import GUI offscreen, parzystość 11 języków i brak długich pauz) oraz sprawdź wizualnie zrzuty PNG przez `read_file`.
3. Napraw drobne usterki od ręki (przy większych decyzjach produktowych zatrzymaj się i zapytaj PO).
4. Zaktualizuj notatkę #031 w `raport/notes/2026-12-17_031_sluchaj_fork_badwords_https_github_c/note.json` (`status: "done"`), dopisz zwięzłe angielskie podsumowanie w `docs/archive/IMPLEMENTATIONS.md`, usuń tymczasowy plik `docs/PLAN_NOTATKA_031_WELCOME_PROJEKTY_MOST.md`, zaktualizuj `docs/DEV_STATE.md`, wypchnij zmiany (`git push all main`) i wyślij końcowy raport PO przez `discord_notify_po` wraz ze skupionymi zrzutami PNG i czytelną polską checklistą manualną.
```
