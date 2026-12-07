// Copyright (c) 2026 Szymon Wolarz
// Licensed under the MIT License. See LICENSE file in the project root for full license information.

//! Internationalization (i18n) module supporting 11 languages
//! English, Polish, German, Spanish, French, Italian, Dutch, Portuguese, Russian, Ukrainian, Chinese (Simplified)

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Language {
    En,
    Pl,
    De,
    Es,
    Fr,
    It,
    Nl,
    Pt,
    Ru,
    Uk,
    Zh,
}

impl Language {
    pub const ALL: [Language; 11] = [
        Language::En,
        Language::Pl,
        Language::De,
        Language::Es,
        Language::Fr,
        Language::It,
        Language::Nl,
        Language::Pt,
        Language::Ru,
        Language::Uk,
        Language::Zh,
    ];

    #[allow(dead_code)]
    pub fn code(&self) -> &'static str {
        match self {
            Language::En => "en",
            Language::Pl => "pl",
            Language::De => "de",
            Language::Es => "es",
            Language::Fr => "fr",
            Language::It => "it",
            Language::Nl => "nl",
            Language::Pt => "pt",
            Language::Ru => "ru",
            Language::Uk => "uk",
            Language::Zh => "zh",
        }
    }

    pub fn display_name(&self) -> &'static str {
        match self {
            Language::En => "English",
            Language::Pl => "Polski",
            Language::De => "Deutsch",
            Language::Es => "Español",
            Language::Fr => "Français",
            Language::It => "Italiano",
            Language::Nl => "Nederlands",
            Language::Pt => "Português",
            Language::Ru => "Русский",
            Language::Uk => "Українська",
            Language::Zh => "中文",
        }
    }

    pub fn auto_detect() -> Self {
        // Check standard locale environment variables
        for var in ["LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"] {
            if let Ok(val) = std::env::var(var) {
                let lower = val.to_lowercase();
                if lower.starts_with("pl") {
                    return Language::Pl;
                } else if lower.starts_with("de") {
                    return Language::De;
                } else if lower.starts_with("es") {
                    return Language::Es;
                } else if lower.starts_with("fr") {
                    return Language::Fr;
                } else if lower.starts_with("it") {
                    return Language::It;
                } else if lower.starts_with("nl") {
                    return Language::Nl;
                } else if lower.starts_with("pt") {
                    return Language::Pt;
                } else if lower.starts_with("ru") {
                    return Language::Ru;
                } else if lower.starts_with("uk") || lower.starts_with("ua") {
                    return Language::Uk;
                } else if lower.starts_with("zh") {
                    return Language::Zh;
                } else if lower.starts_with("en") {
                    return Language::En;
                }
            }
        }

        #[cfg(target_os = "windows")]
        {
            #[link(name = "kernel32")]
            extern "system" {
                fn GetUserDefaultLocaleName(lp_locale_name: *mut u16, cch_locale_name: i32) -> i32;
            }
            let mut buf = [0u16; 85];
            let len = unsafe { GetUserDefaultLocaleName(buf.as_mut_ptr(), buf.len() as i32) };
            if len > 0 {
                let s = String::from_utf16_lossy(&buf[..(len as usize - 1)]).to_lowercase();
                if s.starts_with("pl") { return Language::Pl; }
                if s.starts_with("de") { return Language::De; }
                if s.starts_with("es") { return Language::Es; }
                if s.starts_with("fr") { return Language::Fr; }
                if s.starts_with("it") { return Language::It; }
                if s.starts_with("nl") { return Language::Nl; }
                if s.starts_with("pt") { return Language::Pt; }
                if s.starts_with("ru") { return Language::Ru; }
                if s.starts_with("uk") { return Language::Uk; }
                if s.starts_with("zh") { return Language::Zh; }
            }
        }

        Language::En
    }

    pub fn t(&self) -> Translations {
        match self {
            Language::Pl => Translations {
                welcome_title: "Witamy w instalatorze BadWords",
                welcome_intro_prefix: "Ten kreator przeprowadzi Cię przez proces instalacji lub zarządzania BadWords w wersji",
                welcome_close_apps: "Zaleca się zamknięcie innych aplikacji przed kontynuowaniem.",
                welcome_prompt: "Kliknij Dalej, aby wybrać działanie, lub Anuluj, aby wyjść.",
                
                menu_title: "Opcje instalacji",
                menu_prompt: "Wybierz opcję za pomocą myszy, strzałek lub klawiszy numerycznych [1-5]:",
                opt_install_title: "Nowa instalacja / Aktualizacja",
                opt_install_desc: "Wdróż pliki, skonfiguruj środowisko Python venv, portable FFmpeg i utwórz skróty.",
                opt_repair_title: "Naprawa instalacji",
                opt_repair_desc: "Sprawdź integralność plików, zainstaluj brakujące zależności i napraw skróty.",
                opt_move_title: "Przenieś instalację",
                opt_move_desc: "Przenieś pliki BadWords oraz środowisko wirtualne do innego folderu.",
                opt_reset_title: "Reset aplikacji",
                opt_reset_desc: "Wyczyść istniejącą instalację, pamięć podręczną i zainstaluj czystą wersję.",
                opt_uninstall_title: "Odinstaluj BadWords",
                opt_uninstall_desc: "Usuń pliki aplikacji, izolowane środowisko venv, skróty i integracje.",
                
                select_path_title: "Wybierz folder instalacji",
                select_path_label: "Zainstaluj BadWords w następującym katalogu:",
                browse_btn: "Przeglądaj...",
                shortcut_desktop: "Utwórz skrót na Pulpicie",
                shortcut_menu: "Utwórz skrót w Menu Start / Aplikacjach",
                required_disk_space_fmt: "Wymagane jest co najmniej {size} wolnego miejsca na dysku.",
                
                confirm_title: "Potwierdzenie operacji",
                confirm_uninstall_warn: "Ta operacja całkowicie usunie BadWords z systemu, w tym venv i integracje DaVinci Resolve.",
                checkbox_uninstall_python: "Odinstaluj również systemowego Pythona pobranego dla BadWords",
                confirm_reset_warn: "Ta operacja wyczyści obecną instalację i pobierze/zainstaluje czystą wersję aplikacji.",
                confirm_repair_info: "Instalator zweryfikuje wszystkie pliki aplikacji, zależności i naprawi uszkodzone elementy.",
                
                complete_title: "Operacja zakończona",
                launch_checkbox: "Uruchom BadWords teraz",
                
                btn_next: "Dalej >",
                btn_back: "< Wstecz",
                btn_cancel: "Anuluj",
                btn_finish: "Zakończ",
                btn_reset: "Resetuj i instaluj",
                btn_uninstall: "Odinstaluj",
                btn_repair: "Napraw",
                btn_move: "Przenieś",
                btn_skip_predownload: "Pomiń (pobierz później)",
                
                terminal_tooltip: "Otwórz/Zamknij konsolę logów na żywo (T)",
                minimize_tooltip: "Minimalizuj",
                close_tooltip: "Zamknij",
                legacy_version_disabled_notice: "Tylko wersje v4+ są możliwe do instalacji ze względu na zmiany w strukturze plików.",
                legacy_version_suffix: "Wersja 3.x - wymagana v4+",
                reset_path_title: "Folder Nowej Instalacji",
                reset_path_label: "Wybierz folder docelowy dla nowej instalacji. Domyślnie pozostaje obecny folder.",
                launch_guide_title: "Jak uruchomić BadWords:",
                launch_guide_desktop_title: "Aplikacja samodzielna",
                launch_guide_desktop_desc: "Uruchom z Pulpitu lub Menu Start (tryb plików lub DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "W Resolve: Workspace -> Scripts -> BadWords. Otwiera program i łączy automatycznie.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. W Resolve otwórz Workspace -> Scripts -> BadWords Bridge i zostaw włączony.",
                launch_guide_bridge_step2: "2. Uruchom BadWords z Pulpitu lub Menu Start - połączy się automatycznie.",
            },

            Language::De => Translations {
                welcome_title: "Willkommen beim BadWords Setup",
                welcome_intro_prefix: "Dieser Assistent führt Sie durch die Installation oder Verwaltung von BadWords Version",
                welcome_close_apps: "Es wird empfohlen, vor dem Fortfahren alle anderen Anwendungen zu schließen.",
                welcome_prompt: "Klicken Sie auf Weiter, um eine Aktion zu wählen, oder auf Abbrechen zum Beenden.",
                
                menu_title: "Installationsoptionen",
                menu_prompt: "Wählen Sie eine Option mit Maus, Pfeiltasten oder Ziffern [1-5]:",
                opt_install_title: "Neuinstallation / Aktualisierung",
                opt_install_desc: "Anwendungsdateien bereitstellen, Python venv, portables FFmpeg einrichten & Verknüpfungen erstellen.",
                opt_repair_title: "Installation reparieren",
                opt_repair_desc: "Dateintegrität prüfen, fehlende Abhängigkeiten neu installieren & Verknüpfungen reparieren.",
                opt_move_title: "Installation verschieben",
                opt_move_desc: "BadWords-Dateien und die virtuelle Umgebung in einen anderen Ordner verschieben.",
                opt_reset_title: "Anwendung zurücksetzen",
                opt_reset_desc: "Bestehende Installation & Cache löschen und frische Version installieren.",
                opt_uninstall_title: "BadWords deinstallieren",
                opt_uninstall_desc: "Anwendungsdateien, venv-Umgebung, Verknüpfungen und Integrationen entfernen.",
                
                select_path_title: "Installationsordner wählen",
                select_path_label: "BadWords in folgendes Verzeichnis installieren:",
                browse_btn: "Durchsuchen...",
                shortcut_desktop: "Desktop-Verknüpfung erstellen",
                shortcut_menu: "Startmenü / Anwendungsmenü-Verknüpfung erstellen",
                required_disk_space_fmt: "Es sind mindestens {size} freier Speicherplatz erforderlich.",
                
                confirm_title: "Aktion bestätigen",
                confirm_uninstall_warn: "Dieser Vorgang entfernt BadWords, venv und DaVinci Resolve Integrationen vollständig vom System.",
                checkbox_uninstall_python: "Auch die für BadWords installierte System-Python-Umgebung deinstallieren",
                confirm_reset_warn: "Dieser Vorgang löscht die aktuelle Installation und installiert eine saubere Version der Anwendung neu.",
                confirm_repair_info: "Das Setup überprüft alle Anwendungsdateien und repariert beschädigte Komponenten.",
                
                complete_title: "Vorgang abgeschlossen",
                launch_checkbox: "BadWords jetzt starten",
                
                btn_next: "Weiter >",
                btn_back: "< Zurück",
                btn_cancel: "Abbrechen",
                btn_finish: "Fertigstellen",
                btn_reset: "Zurücksetzen & Installieren",
                btn_uninstall: "Deinstallieren",
                btn_repair: "Reparieren",
                btn_move: "Verschieben",
                btn_skip_predownload: "Überspringen (später laden)",
                
                terminal_tooltip: "Live-Terminalkonsole öffnen/schließen (T)",
                minimize_tooltip: "Minimieren",
                close_tooltip: "Schließen",
                legacy_version_disabled_notice: "Nur v4+-Versionen können aufgrund von Änderungen in der Dateistruktur installiert werden.",
                legacy_version_suffix: "Legacy - v4+ erforderlich",
                reset_path_title: "Zielordner für Neuinstallation",
                reset_path_label: "Wählen Sie den Zielordner für die Neuinstallation. Standardmäßig bleibt der aktuelle Ordner.",
                launch_guide_title: "So starten Sie BadWords:",
                launch_guide_desktop_title: "Eigenständige App",
                launch_guide_desktop_desc: "Über Desktop oder Startmenü öffnen (Dateimodus oder DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "In Resolve: Workspace -> Scripts -> BadWords. Startet die App und verbindet direkt.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. In Resolve Workspace -> Scripts -> BadWords Bridge starten und offen lassen.",
                launch_guide_bridge_step2: "2. BadWords über Desktop oder Startmenü öffnen - verbindet automatisch.",
            },

            Language::Es => Translations {
                welcome_title: "Bienvenido al Instalador de BadWords",
                welcome_intro_prefix: "Este asistente le guiará a través de la instalación o gestión de BadWords versión",
                welcome_close_apps: "Se recomienda cerrar todas las demás aplicaciones antes de continuar.",
                welcome_prompt: "Haga clic en Siguiente para elegir una acción, o en Cancelar para salir.",
                
                menu_title: "Opciones de instalación",
                menu_prompt: "Seleccione una opción con el ratón, flechas o teclas numéricas [1-5]:",
                opt_install_title: "Instalación limpia / Actualización",
                opt_install_desc: "Desplegar archivos, configurar Python venv, FFmpeg portable y accesos directos.",
                opt_repair_title: "Reparar instalación",
                opt_repair_desc: "Verificar integridad de archivos, reinstalar dependencias y reparar accesos directos.",
                opt_move_title: "Mover instalación",
                opt_move_desc: "Mover los archivos de BadWords y el entorno virtual a otra carpeta.",
                opt_reset_title: "Restablecer aplicación",
                opt_reset_desc: "Borrar instalación existente, caché e instalar una versión limpia.",
                opt_uninstall_title: "Desinstalar BadWords",
                opt_uninstall_desc: "Eliminar archivos de la aplicación, venv aislado, accesos directos e integraciones.",
                
                select_path_title: "Seleccionar carpeta de instalación",
                select_path_label: "Instalar BadWords en el siguiente directorio:",
                browse_btn: "Examinar...",
                shortcut_desktop: "Crear acceso directo en el Escritorio",
                shortcut_menu: "Crear acceso directo en el Menú Inicio",
                required_disk_space_fmt: "Se requieren al menos {size} de espacio libre en disco.",
                
                confirm_title: "Confirmar acción",
                confirm_uninstall_warn: "Esta operación eliminará completamente BadWords, el venv y las integraciones de DaVinci Resolve.",
                checkbox_uninstall_python: "Desinstalar también el entorno de Python instalado para BadWords",
                confirm_reset_warn: "Esta operación borrará la instalación actual e instalará una copia limpia de la aplicación.",
                confirm_repair_info: "El instalador verificará los archivos de la aplicación y reparará los componentes dañados.",
                
                complete_title: "Operación completada",
                launch_checkbox: "Iniciar BadWords ahora",
                
                btn_next: "Siguiente >",
                btn_back: "< Atrás",
                btn_cancel: "Cancelar",
                btn_finish: "Finalizar",
                btn_reset: "Restablecer e instalar",
                btn_uninstall: "Desinstalar",
                btn_repair: "Reparar",
                btn_move: "Mover",
                btn_skip_predownload: "Omitir (descargar después)",
                
                terminal_tooltip: "Abrir/Cerrar consola de terminal en vivo (T)",
                minimize_tooltip: "Minimizar",
                close_tooltip: "Cerrar",
                legacy_version_disabled_notice: "Solo se pueden instalar versiones v4+ debido a cambios en la estructura de archivos.",
                legacy_version_suffix: "Legacy - se requiere v4+",
                reset_path_title: "Carpeta para Nueva Instalación",
                reset_path_label: "Elija la carpeta de destino para la nueva instalación. Por defecto permanece la actual.",
                launch_guide_title: "Cómo abrir BadWords:",
                launch_guide_desktop_title: "Aplicación independiente",
                launch_guide_desktop_desc: "Abre desde Escritorio o Menú Inicio (archivos locales o DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "En Resolve: Workspace -> Scripts -> BadWords. Abre la app y conecta solo.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. En Resolve abre Workspace -> Scripts -> BadWords Bridge y déjalo abierto.",
                launch_guide_bridge_step2: "2. Abre BadWords desde Escritorio o Inicio - se conectará automáticamente.",
            },

            Language::Fr => Translations {
                welcome_title: "Bienvenue dans l'assistant BadWords",
                welcome_intro_prefix: "Cet assistant vous guidera dans l'installation ou la gestion de BadWords version",
                welcome_close_apps: "Il est recommandé de fermer toutes les autres applications avant de continuer.",
                welcome_prompt: "Cliquez sur Suivant pour choisir une action, ou sur Annuler pour quitter.",
                
                menu_title: "Options d'installation",
                menu_prompt: "Sélectionnez une option à la souris, aux flèches ou touches numériques [1-5] :",
                opt_install_title: "Nouvelle installation / Mise à jour",
                opt_install_desc: "Déployer les fichiers, configurer Python venv, FFmpeg portable & créer les raccourcis.",
                opt_repair_title: "Réparer l'installation",
                opt_repair_desc: "Vérifier l'intégrité des fichiers, réinstaller les dépendances et réparer les raccourcis.",
                opt_move_title: "Déplacer l'installation",
                opt_move_desc: "Déplacer les fichiers BadWords et l'environnement virtuel vers un autre dossier.",
                opt_reset_title: "Réinitialiser l'application",
                opt_reset_desc: "Effacer l'installation actuelle, le cache et installer une version propre.",
                opt_uninstall_title: "Désinstaller BadWords",
                opt_uninstall_desc: "Supprimer les fichiers de l'application, le venv, les raccourcis et intégrations.",
                
                select_path_title: "Choisir le dossier d'installation",
                select_path_label: "Installer BadWords dans le répertoire suivant :",
                browse_btn: "Parcourir...",
                shortcut_desktop: "Créer un raccourci sur le Bureau",
                shortcut_menu: "Créer un raccourci dans le Menu Démarrer / Applications",
                required_disk_space_fmt: "Au moins {size} d'espace disque libre sont requis.",
                
                confirm_title: "Confirmer l'action",
                confirm_uninstall_warn: "Cette action supprimera complètement BadWords, le venv et les intégrations DaVinci Resolve.",
                checkbox_uninstall_python: "Désinstaller également l'environnement Python installé pour BadWords",
                confirm_reset_warn: "Cette action effacera l'installation actuelle et réinstallera une version propre de l'application.",
                confirm_repair_info: "L'assistant vérifiera tous les fichiers de l'application et réparera les composants endommagés.",
                
                complete_title: "Opération terminée",
                launch_checkbox: "Lancer BadWords maintenant",
                
                btn_next: "Suivant >",
                btn_back: "< Retour",
                btn_cancel: "Annuler",
                btn_finish: "Terminer",
                btn_reset: "Réinitialiser & Installer",
                btn_uninstall: "Désinstaller",
                btn_repair: "Réparer",
                btn_move: "Déplacer",
                btn_skip_predownload: "Ignorer (télécharger plus tard)",
                
                terminal_tooltip: "Ouvrir/Fermer la console de terminal en direct (T)",
                minimize_tooltip: "Réduire",
                close_tooltip: "Fermer",
                legacy_version_disabled_notice: "Seules les versions v4+ peuvent être installées en raison des changements de structure de fichiers.",
                legacy_version_suffix: "Legacy - v4+ requis",
                reset_path_title: "Dossier de Nouvelle Installation",
                reset_path_label: "Choisissez le dossier de destination pour la nouvelle installation. Par défaut, le dossier actuel reste.",
                launch_guide_title: "Comment lancer BadWords :",
                launch_guide_desktop_title: "Application autonome",
                launch_guide_desktop_desc: "Ouvrir depuis le Bureau ou Menu Démarrer (fichiers ou DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "Dans Resolve : Workspace -> Scripts -> BadWords. Ouvre et connecte l'app.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. Dans Resolve, lancez Workspace -> Scripts -> BadWords Bridge sans le fermer.",
                launch_guide_bridge_step2: "2. Lancez BadWords depuis le Bureau ou Menu Démarrer - connexion auto.",
            },

            Language::It => Translations {
                welcome_title: "Benvenuti nell'installazione di BadWords",
                welcome_intro_prefix: "Questa procedura guidata vi aiuterà a installare o gestire BadWords versione",
                welcome_close_apps: "Si consiglia di chiudere tutte le altre applicazioni prima di continuare.",
                welcome_prompt: "Fare clic su Avanti per scegliere un'azione, o Annulla per uscire.",
                
                menu_title: "Opzioni di installazione",
                menu_prompt: "Seleziona un'opzione con mouse, frecce o tasti numerici [1-5]:",
                opt_install_title: "Nuova installazione / Aggiornamento",
                opt_install_desc: "Distribuisci file, configura Python venv, FFmpeg portatile e crea collegamenti.",
                opt_repair_title: "Ripara installazione",
                opt_repair_desc: "Verifica l'integrità dei file, reinstalla le dipendenze e ripara i collegamenti.",
                opt_move_title: "Sposta installazione",
                opt_move_desc: "Sposta i file di BadWords e l'ambiente virtuale in un'altra cartella.",
                opt_reset_title: "Ripristina applicazione",
                opt_reset_desc: "Cancella l'installazione esistente, la cache e installa una versione pulita.",
                opt_uninstall_title: "Disinstalla BadWords",
                opt_uninstall_desc: "Rimuovi file dell'applicazione, venv isolato, collegamenti e integrazioni.",
                
                select_path_title: "Seleziona cartella di installazione",
                select_path_label: "Installa BadWords nella seguente cartella:",
                browse_btn: "Sfoglia...",
                shortcut_desktop: "Crea collegamento sul Desktop",
                shortcut_menu: "Crea collegamento nel Menu Start",
                required_disk_space_fmt: "Sono richiesti almeno {size} di spazio libero su disco.",
                
                confirm_title: "Conferma azione",
                confirm_uninstall_warn: "Questa operazione rimuoverà completamente BadWords, il venv e le integrazioni DaVinci Resolve.",
                checkbox_uninstall_python: "Disinstalla anche l'ambiente Python installato per BadWords",
                confirm_reset_warn: "Questa operazione cancellerà l'installatione corrente e installerà una versione pulita dell'applicazione.",
                confirm_repair_info: "Il programma di installazione verificherà i file e riparerà i componenti danneggiati.",
                
                complete_title: "Operazione completata",
                launch_checkbox: "Avvia BadWords adesso",
                
                btn_next: "Avanti >",
                btn_back: "< Indietro",
                btn_cancel: "Annulla",
                btn_finish: "Fine",
                btn_reset: "Ripristina e Installa",
                btn_uninstall: "Disinstalla",
                btn_repair: "Ripara",
                btn_move: "Sposta",
                btn_skip_predownload: "Salta (scarica dopo)",
                
                terminal_tooltip: "Apri/Chiudi console terminale live (T)",
                minimize_tooltip: "Riduci a icona",
                close_tooltip: "Chiudi",
                legacy_version_disabled_notice: "Solo le versioni v4+ possono essere installate a causa di modifiche alla struttura dei file.",
                legacy_version_suffix: "Legacy - richiesta v4+",
                reset_path_title: "Cartella Nuova Installazione",
                reset_path_label: "Scegli la cartella di destinazione per la nuova installazione. Per impostazione predefinita rimane quella corrente.",
                launch_guide_title: "Come avviare BadWords:",
                launch_guide_desktop_title: "App standalone",
                launch_guide_desktop_desc: "Apri da Desktop o Menu Start (file locali o DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "In Resolve: Workspace -> Scripts -> BadWords. Avvia e collega l'app.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. In Resolve apri Workspace -> Scripts -> BadWords Bridge e lascialo attivo.",
                launch_guide_bridge_step2: "2. Avvia BadWords dal Desktop o Menu Start - si collega automaticamente.",
            },

            Language::Nl => Translations {
                welcome_title: "Welkom bij BadWords Setup",
                welcome_intro_prefix: "Deze wizard leidt u door de installatie of het beheer van BadWords versie",
                welcome_close_apps: "Het wordt aanbevolen om alle andere toepassingen te sluiten alvorens door te gaan.",
                welcome_prompt: "Klik op Volgende om een actie te kiezen, of op Annuleren om af te sluiten.",
                
                menu_title: "Installatie-opties",
                menu_prompt: "Kies een optie met muis, pijltjestoetsen of cijfers [1-5]:",
                opt_install_title: "Schone installatie / Update",
                opt_install_desc: "Bestanden implementeren, Python venv, draagbare FFmpeg instellen & snelkoppelingen maken.",
                opt_repair_title: "Installatie herstellen",
                opt_repair_desc: "Bestandsintegriteit controleren, ontbrekende pakketten herinstalleren & snelkoppelingen herstellen.",
                opt_move_title: "Installatie verplaatsen",
                opt_move_desc: "BadWords-bestanden en de virtuele omgeving naar een andere map verplaatsen.",
                opt_reset_title: "Applicatie resetten",
                opt_reset_desc: "Bestaande installatie & cache wissen en een schone versie installeren.",
                opt_uninstall_title: "BadWords verwijderen",
                opt_uninstall_desc: "Applicatiebestanden, venv-omgeving, snelkoppelingen en integraties verwijderen.",
                
                select_path_title: "Installatiemap selecteren",
                select_path_label: "Installeer BadWords in de volgende map:",
                browse_btn: "Bladeren...",
                shortcut_desktop: "Bureaublad-snelkoppeling maken",
                shortcut_menu: "Startmenu / Toepassingsmenu snelkoppeling maken",
                required_disk_space_fmt: "Er is minimaal {size} vrije schijfruimte vereist.",
                
                confirm_title: "Actie bevestigen",
                confirm_uninstall_warn: "Hiermee verwijdert u BadWords, venv en DaVinci Resolve integraties volledig van het systeem.",
                checkbox_uninstall_python: "Verwijder ook de Python-runtime die voor BadWords is geïnstalleerd",
                confirm_reset_warn: "Hiermee wist u de huidige installatie en installeert u een schone versie van de applicatie.",
                confirm_repair_info: "Setup controleert de bestanden en herstelt beschadigde componenten.",
                
                complete_title: "Bewerking voltooid",
                launch_checkbox: "BadWords nu starten",
                
                btn_next: "Volgende >",
                btn_back: "< Terug",
                btn_cancel: "Annuleren",
                btn_finish: "Voltooien",
                btn_reset: "Resetten & Installeren",
                btn_uninstall: "Verwijderen",
                btn_repair: "Herstellen",
                btn_move: "Verplaatsen",
                btn_skip_predownload: "Overslaan (later downloaden)",
                
                terminal_tooltip: "Live terminalconsole openen/sluiten (T)",
                minimize_tooltip: "Minimaliseren",
                close_tooltip: "Sluiten",
                legacy_version_disabled_notice: "Alleen v4+-versies kunnen worden geïnstalleerd vanwege wijzigingen in de bestandsstructuur.",
                legacy_version_suffix: "Legacy - v4+ vereist",
                reset_path_title: "Doelmap voor Schone Installatie",
                reset_path_label: "Kies de doelmap voor de nieuwe installatie. Standaard blijft de huidige map.",
                launch_guide_title: "BadWords starten:",
                launch_guide_desktop_title: "Losstaande app",
                launch_guide_desktop_desc: "Open via Bureaublad of Startmenu (bestanden of DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "In Resolve: Workspace -> Scripts -> BadWords. Opent en verbindt direct.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. Start in Resolve Workspace -> Scripts -> BadWords Bridge en laat open.",
                launch_guide_bridge_step2: "2. Open BadWords vanaf Bureaublad of Startmenu - verbindt automatisch.",
            },

            Language::Pt => Translations {
                welcome_title: "Bem-vindo ao Instalador BadWords",
                welcome_intro_prefix: "Este assistente irá guiá-lo na instalação ou gestão do BadWords versão",
                welcome_close_apps: "Recomenda-se fechar todas as outras aplicações antes de continuar.",
                welcome_prompt: "Clique em Avançar para escolher uma ação, ou Cancelar para sair.",
                
                menu_title: "Opções de Instalação",
                menu_prompt: "Selecione uma opção com o rato, setas ou teclas numéricas [1-5]:",
                opt_install_title: "Instalação Limpa / Atualização",
                opt_install_desc: "Implementar ficheiros, configurar Python venv, FFmpeg portátil e criar atalhos.",
                opt_repair_title: "Reparar Instalação",
                opt_repair_desc: "Verificar integridade dos ficheiros, reinstalar dependências e reparar atalhos.",
                opt_move_title: "Mover Instalação",
                opt_move_desc: "Mover os ficheiros do BadWords e o ambiente virtual para outra pasta.",
                opt_reset_title: "Repor Aplicação",
                opt_reset_desc: "Limpar instalação existente, cache e instalar uma versão limpa.",
                opt_uninstall_title: "Desinstalar BadWords",
                opt_uninstall_desc: "Remover ficheiros da aplicação, venv isolado, atalhos e integrações.",
                
                select_path_title: "Selecionar Pasta de Instalação",
                select_path_label: "Instalar o BadWords no seguinte diretório:",
                browse_btn: "Procurar...",
                shortcut_desktop: "Criar atalho no Ambiente de Trabalho",
                shortcut_menu: "Criar atalho no Menu Iniciar",
                required_disk_space_fmt: "É necessário pelo menos {size} de espaço livre em disco.",
                
                confirm_title: "Confirmar Ação",
                confirm_uninstall_warn: "Esta operação irá remover completamente o BadWords, venv e integrações do DaVinci Resolve.",
                checkbox_uninstall_python: "Desinstalar também o ambiente Python instalado para o BadWords",
                confirm_reset_warn: "Esta operação irá limpar a instalação atual e instalar uma cópia limpa da aplicação.",
                confirm_repair_info: "O instalador verificará os ficheiros e reparará os componentes danificados.",
                
                complete_title: "Operação Concluída",
                launch_checkbox: "Iniciar o BadWords agora",
                
                btn_next: "Avançar >",
                btn_back: "< Voltar",
                btn_cancel: "Cancelar",
                btn_finish: "Concluir",
                btn_reset: "Repor & Instalar",
                btn_uninstall: "Desinstalar",
                btn_repair: "Reparar",
                btn_move: "Mover",
                btn_skip_predownload: "Pular (baixar depois)",
                
                terminal_tooltip: "Abrir/Fechar consola de terminal em direto (T)",
                minimize_tooltip: "Minimizar",
                close_tooltip: "Fechar",
                legacy_version_disabled_notice: "Apenas versões v4+ podem ser instaladas devido a mudanças na estrutura de arquivos.",
                legacy_version_suffix: "Legacy - v4+ necessário",
                reset_path_title: "Pasta de Nova Instalação",
                reset_path_label: "Escolha a pasta de destino para a nova instalação. Por padrão, a pasta atual é mantida.",
                launch_guide_title: "Como iniciar o BadWords:",
                launch_guide_desktop_title: "App independente",
                launch_guide_desktop_desc: "Abra pelo Ambiente de Trabalho ou Iniciar (ficheiros ou DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "No Resolve: Workspace -> Scripts -> BadWords. Abre e liga automaticamente.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. No Resolve abra Workspace -> Scripts -> BadWords Bridge e deixe ativo.",
                launch_guide_bridge_step2: "2. Inicie o BadWords pelo atalho normal - ele liga-se automaticamente.",
            },

            Language::Ru => Translations {
                welcome_title: "Добро пожаловать в установщик BadWords",
                welcome_intro_prefix: "Этот мастер поможет вам установить или управлять BadWords версии",
                welcome_close_apps: "Перед продолжением рекомендуется закрыть все другие приложения.",
                welcome_prompt: "Нажмите Далее, чтобы выбрать действие, или Отмена для выхода.",
                
                menu_title: "Параметры установки",
                menu_prompt: "Выберите вариант мышью, стрелками или цифрами [1-5]:",
                opt_install_title: "Чистая установка / Обновление",
                opt_install_desc: "Развернуть файлы, настроить Python venv, портативный FFmpeg и создать ярлыки.",
                opt_repair_title: "Восстановление установки",
                opt_repair_desc: "Проверить целостность файлов, переустановить зависимости и восстановить ярлыки.",
                opt_move_title: "Перемещение установки",
                opt_move_desc: "Переместить файлы BadWords и виртуальное окружение в другую папку.",
                opt_reset_title: "Сброс приложения",
                opt_reset_desc: "Очистить текущую установку, кэш и установить чистую версию.",
                opt_uninstall_title: "Удалить BadWords",
                opt_uninstall_desc: "Удалить файлы приложения, изолированный venv, ярлыки и интеграции.",
                
                select_path_title: "Выбор папки установки",
                select_path_label: "Установить BadWords в следующий каталог:",
                browse_btn: "Обзор...",
                shortcut_desktop: "Создать ярлык на Рабочем столе",
                shortcut_menu: "Создать ярлык в Меню Пуск / Приложениях",
                required_disk_space_fmt: "Требуется не менее {size} свободного места на диске.",
                
                confirm_title: "Подтверждение действия",
                confirm_uninstall_warn: "Эта операция полностью удалит BadWords, venv и интеграции с DaVinci Resolve.",
                checkbox_uninstall_python: "Также удалить среду Python, установленную для BadWords",
                confirm_reset_warn: "Эта операция очистит текущую установку и установит чистую версию приложения.",
                confirm_repair_info: "Установщик проверит файлы приложения и восстановит поврежденные компоненты.",
                
                complete_title: "Операция завершена",
                launch_checkbox: "Запустить BadWords сейчас",
                
                btn_next: "Далее >",
                btn_back: "< Назад",
                btn_cancel: "Отмена",
                btn_finish: "Готово",
                btn_reset: "Сбросить и установить",
                btn_uninstall: "Удалить",
                btn_repair: "Восстановить",
                btn_move: "Переместить",
                btn_skip_predownload: "Пропустить (скачать позже)",
                
                terminal_tooltip: "Открыть/Закрыть консоль логов в реальном времени (T)",
                minimize_tooltip: "Свернуть",
                close_tooltip: "Закрыть",
                legacy_version_disabled_notice: "Возможна установка только версий v4+ из-за изменений в структуре файлов.",
                legacy_version_suffix: "Legacy - требуется v4+",
                reset_path_title: "Папка для чистой установки",
                reset_path_label: "Выберите целевую папку для чистой установки. По умолчанию остается текущая.",
                launch_guide_title: "Как запустить BadWords:",
                launch_guide_desktop_title: "Отдельное приложение",
                launch_guide_desktop_desc: "Откройте с Рабочего стола или Пуска (файлы или DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "В Resolve: Workspace -> Scripts -> BadWords. Откроет и подключит сразу.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. В Resolve запустите Workspace -> Scripts -> BadWords Bridge (не закрывая).",
                launch_guide_bridge_step2: "2. Откройте BadWords с Рабочего стола или Пуска - подключится само.",
            },

            Language::Uk => Translations {
                welcome_title: "Ласкаво просимо до установника BadWords",
                welcome_intro_prefix: "Цей майстер допоможе вам встановити або керувати BadWords версії",
                welcome_close_apps: "Перед продовженням рекомендується закрити всі інші програми.",
                welcome_prompt: "Натисніть Далі, щоб вибрати дію, або Скасувати для виходу.",
                
                menu_title: "Параметри встановлення",
                menu_prompt: "Виберіть варіант мишею, стрілками або цифрами [1-5]:",
                opt_install_title: "Чисте встановлення / Оновлення",
                opt_install_desc: "Розгорнути файли, налаштувати Python venv, портативний FFmpeg та створити ярлики.",
                opt_repair_title: "Відновлення встановлення",
                opt_repair_desc: "Перевірити цілісність файлів, перевстановити залежності та відновити ярлики.",
                opt_move_title: "Переміщення встановлення",
                opt_move_desc: "Перемістити файли BadWords та віртуальне середовище в іншу папку.",
                opt_reset_title: "Скидання програми",
                opt_reset_desc: "Очистити поточне встановлення, кеш та встановити чисту версію.",
                opt_uninstall_title: "Видалити BadWords",
                opt_uninstall_desc: "Видалити файли програми, ізольований venv, ярлики та інтеграції.",
                
                select_path_title: "Вибір папки встановлення",
                select_path_label: "Встановити BadWords у наступний каталог:",
                browse_btn: "Огляд...",
                shortcut_desktop: "Створити ярлик на Робочому столі",
                shortcut_menu: "Створити ярлик у Меню Пуск / Програмах",
                required_disk_space_fmt: "Потрібно щонайменше {size} вільного місця на диску.",
                
                confirm_title: "Підтвердження дії",
                confirm_uninstall_warn: "Ця дія повністю видалить BadWords, venv та інтеграції з DaVinci Resolve.",
                checkbox_uninstall_python: "Також видалити середовище Python, встановлене для BadWords",
                confirm_reset_warn: "Ця дія очистить поточне встановлення та встановить чисту копію програми.",
                confirm_repair_info: "Установник перевірить файли програми та відновить пошкоджені компоненти.",
                
                complete_title: "Операцію завершено",
                launch_checkbox: "Запустити BadWords зараз",
                
                btn_next: "Далі >",
                btn_back: "< Назад",
                btn_cancel: "Скасувати",
                btn_finish: "Готово",
                btn_reset: "Скинути та встановити",
                btn_uninstall: "Видалити",
                btn_repair: "Відновити",
                btn_move: "Перемістити",
                btn_skip_predownload: "Пропустити (завантажити пізніше)",
                
                terminal_tooltip: "Відкрити/Закрити консоль логів у реальному часі (T)",
                minimize_tooltip: "Згорнути",
                close_tooltip: "Закрити",
                legacy_version_disabled_notice: "Можливе встановлення лише версій v4+ через зміни у структурі файлів.",
                legacy_version_suffix: "Legacy - потрібна v4+",
                reset_path_title: "Папка для чистого встановлення",
                reset_path_label: "Оберіть цільову папку для нового встановлення. За замовчуванням залишається поточна.",
                launch_guide_title: "Як запустити BadWords:",
                launch_guide_desktop_title: "Окрема програма",
                launch_guide_desktop_desc: "Відкрийте з Робочого столу або Пуску (файли чи DaVinci Studio).",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "У Resolve: Workspace -> Scripts -> BadWords. Запустить і підключить саме.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. У Resolve запустіть Workspace -> Scripts -> BadWords Bridge і лишіть відкритим.",
                launch_guide_bridge_step2: "2. Відкрийте BadWords з Робочого столу або Пуску - підключиться саме.",
            },

            Language::En => Translations {
                welcome_title: "Welcome to BadWords Setup",
                welcome_intro_prefix: "This wizard will guide you through the installation or management of BadWords version",
                welcome_close_apps: "It is recommended that you close all other applications before continuing.",
                welcome_prompt: "Click Next to choose an action, or Cancel to exit Setup.",
                
                menu_title: "Installation Options",
                menu_prompt: "Select an option with mouse, arrow keys or numbers [1-5]:",
                opt_install_title: "Fresh Install / Update",
                opt_install_desc: "Deploy application files, set up Python venv, portable FFmpeg & create shortcuts.",
                opt_repair_title: "Repair Installation",
                opt_repair_desc: "Verify application integrity, reinstall corrupted dependencies & repair shortcuts.",
                opt_move_title: "Move Installation",
                opt_move_desc: "Relocate BadWords files and virtual environment to a different folder.",
                opt_reset_title: "Reset Application",
                opt_reset_desc: "Wipe existing installation, cache & clean install fresh release.",
                opt_uninstall_title: "Uninstall BadWords",
                opt_uninstall_desc: "Remove application files, isolated virtual environment, shortcuts & integrations.",
                
                select_path_title: "Select Installation Folder",
                select_path_label: "Install BadWords to the following directory:",
                browse_btn: "Browse...",
                shortcut_desktop: "Create Desktop Shortcut",
                shortcut_menu: "Create Start Menu / Application Menu Shortcut",
                required_disk_space_fmt: "At least {size} of free disk space is required.",
                
                confirm_title: "Confirm Action",
                confirm_uninstall_warn: "This operation will completely remove BadWords from your system, including its venv and DaVinci Resolve integrations.",
                checkbox_uninstall_python: "Also uninstall Python runtime installed for BadWords",
                confirm_reset_warn: "This operation will wipe your current installation and download/install a fresh copy of the application.",
                confirm_repair_info: "Setup will verify all application files, dependencies, and repair any damaged components.",
                
                complete_title: "Operation Completed",
                launch_checkbox: "Launch BadWords now",
                
                btn_next: "Next >",
                btn_back: "< Back",
                btn_cancel: "Cancel",
                btn_finish: "Finish",
                btn_reset: "Reset & Install",
                btn_uninstall: "Uninstall",
                btn_repair: "Repair",
                btn_move: "Move",
                btn_skip_predownload: "Skip (download later)",
                
                terminal_tooltip: "Open/Close Live Terminal Logs (T)",
                minimize_tooltip: "Minimize",
                close_tooltip: "Close",
                legacy_version_disabled_notice: "Only v4+ versions are installable due to file structure changes.",
                legacy_version_suffix: "Legacy - v4+ required",
                reset_path_title: "Fresh Installation Folder",
                reset_path_label: "Choose destination folder for the fresh installation. Defaults to current path.",
                launch_guide_title: "How to launch BadWords:",
                launch_guide_desktop_title: "Standalone app",
                launch_guide_desktop_desc: "Open from Desktop or Start Menu for File Mode or DaVinci Studio.",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "In Resolve: Workspace -> Scripts -> BadWords. Opens app and connects directly.",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. In Resolve open Workspace -> Scripts -> BadWords Bridge and keep running.",
                launch_guide_bridge_step2: "2. Launch BadWords from Desktop or Start Menu - connects automatically.",
            },

            Language::Zh => Translations {
                welcome_title: "欢迎使用 BadWords 安装程序",
                welcome_intro_prefix: "此向导将引导您安装或管理 BadWords 版本",
                welcome_close_apps: "建议在继续前关闭其他应用程序。",
                welcome_prompt: "点击“下一步”选择操作，或点击“取消”退出。",

                menu_title: "安装选项",
                menu_prompt: "请使用鼠标、方向键或数字键 [1-5] 选择：",
                opt_install_title: "全新安装 / 更新",
                opt_install_desc: "部署文件、配置 Python 虚拟环境、FFmpeg 及系统快捷方式。",
                opt_repair_title: "修复安装",
                opt_repair_desc: "校验文件完整性、补装缺失依赖并修复快捷方式。",
                opt_move_title: "迁移安装目录",
                opt_move_desc: "将 BadWords 程序与隔离环境移动到新文件夹。",
                opt_reset_title: "重置应用",
                opt_reset_desc: "清除现有安装与缓存，重新执行纯净安装。",
                opt_uninstall_title: "卸载 BadWords",
                opt_uninstall_desc: "移除应用文件、隔离虚拟环境、快捷方式与集成组件。",

                select_path_title: "选择安装文件夹",
                select_path_label: "将 BadWords 安装到以下目录：",
                browse_btn: "浏览...",
                shortcut_desktop: "创建桌面快捷方式",
                shortcut_menu: "创建开始菜单 / 应用快捷方式",
                required_disk_space_fmt: "至少需要 {size} 可用磁盘空间。",

                confirm_title: "确认操作",
                confirm_uninstall_warn: "此操作将彻底删除 BadWords、虚拟环境及 DaVinci Resolve 集成。",
                checkbox_uninstall_python: "同时卸载 BadWords 专用 Python 环境",
                confirm_reset_warn: "此操作将清空当前安装并重新部署纯净版本。",
                confirm_repair_info: "安装程序将检查文件完整性并修复损坏的组件。",

                complete_title: "操作完成",
                launch_checkbox: "立即启动 BadWords",

                btn_next: "下一步 >",
                btn_back: "< 返回",
                btn_cancel: "取消",
                btn_finish: "完成",
                btn_reset: "重置并安装",
                btn_uninstall: "卸载",
                btn_repair: "修复",
                btn_move: "迁移",
                btn_skip_predownload: "跳过 (稍后下载)",

                terminal_tooltip: "打开/关闭实时终端日志 (T)",
                minimize_tooltip: "最小化",
                close_tooltip: "关闭",
                legacy_version_disabled_notice: "由于文件结构变更，仅支持安装 v4+ 版本。",
                legacy_version_suffix: "旧版 - 需要 v4+",
                reset_path_title: "全新安装目录",
                reset_path_label: "选择全新安装的目标文件夹，默认保持当前路径。",
                launch_guide_title: "如何启动 BadWords:",
                launch_guide_desktop_title: "独立应用模式",
                launch_guide_desktop_desc: "通过桌面或开始菜单启动 (本地文件或 DaVinci Studio)。",
                launch_guide_resolve_title: "DaVinci Resolve (Studio / Free <21.1)",
                launch_guide_resolve_desc: "在 Resolve 中打开 Workspace -> Scripts -> BadWords 即可自动连接。",
                launch_guide_bridge_title: "DaVinci Resolve Free 21.1+ (Bridge)",
                launch_guide_bridge_step1: "1. 在 Resolve 中打开 Workspace -> Scripts -> BadWords Bridge 并保持运行。",
                launch_guide_bridge_step2: "2. 从桌面或开始菜单打开 BadWords - 将自动连接。",
            },
        }
    }
}

/// Formats a disk size in GB according to language conventions (e.g. "~2,5 GB" or "~2,5 Go")
pub fn format_disk_size(size_gb: f32, lang: Language) -> String {
    let formatted_num = match lang {
        Language::En | Language::Zh => format!("{:.1}", size_gb),
        _ => format!("{:.1}", size_gb).replace('.', ","),
    };

    let unit = match lang {
        Language::Fr => "Go",
        Language::Ru | Language::Uk => "ГБ",
        _ => "GB",
    };

    format!("~{} {}", formatted_num, unit)
}

#[allow(dead_code)]
pub struct Translations {
    pub welcome_title: &'static str,
    pub welcome_intro_prefix: &'static str,
    pub welcome_close_apps: &'static str,
    pub welcome_prompt: &'static str,
    
    pub menu_title: &'static str,
    pub menu_prompt: &'static str,
    pub opt_install_title: &'static str,
    pub opt_install_desc: &'static str,
    pub opt_repair_title: &'static str,
    pub opt_repair_desc: &'static str,
    pub opt_move_title: &'static str,
    pub opt_move_desc: &'static str,
    pub opt_reset_title: &'static str,
    pub opt_reset_desc: &'static str,
    pub opt_uninstall_title: &'static str,
    pub opt_uninstall_desc: &'static str,
    
    pub select_path_title: &'static str,
    pub select_path_label: &'static str,
    pub browse_btn: &'static str,
    pub shortcut_desktop: &'static str,
    pub shortcut_menu: &'static str,
    pub required_disk_space_fmt: &'static str,
    
    pub confirm_title: &'static str,
    pub confirm_uninstall_warn: &'static str,
    pub checkbox_uninstall_python: &'static str,
    pub confirm_reset_warn: &'static str,
    pub confirm_repair_info: &'static str,
    
    pub complete_title: &'static str,
    pub launch_checkbox: &'static str,
    
    pub btn_next: &'static str,
    pub btn_back: &'static str,
    pub btn_cancel: &'static str,
    pub btn_finish: &'static str,
    pub btn_reset: &'static str,
    pub btn_uninstall: &'static str,
    pub btn_repair: &'static str,
    pub btn_move: &'static str,
    pub btn_skip_predownload: &'static str,
    
    pub terminal_tooltip: &'static str,
    pub minimize_tooltip: &'static str,
    pub close_tooltip: &'static str,
    pub legacy_version_disabled_notice: &'static str,
    pub legacy_version_suffix: &'static str,
    pub reset_path_title: &'static str,
    pub reset_path_label: &'static str,
    pub launch_guide_title: &'static str,
    pub launch_guide_desktop_title: &'static str,
    pub launch_guide_desktop_desc: &'static str,
    pub launch_guide_resolve_title: &'static str,
    pub launch_guide_resolve_desc: &'static str,
    pub launch_guide_bridge_title: &'static str,
    pub launch_guide_bridge_step1: &'static str,
    pub launch_guide_bridge_step2: &'static str,
}

impl Translations {
    /// Formats the required disk space message with the calculated realistic size string
    pub fn required_disk_space(&self, size: &str) -> String {
        self.required_disk_space_fmt.replace("{size}", size)
    }
}

/// Translates engine progress status titles and details into the chosen language in real time
pub fn translate_phrase(text: &str, lang: Language) -> String {
    if text.is_empty() {
        return String::new();
    }

    // Exact matches for status titles and fixed details
    let exact_match: Option<&'static str> = match (text, lang) {
        ("Ready to begin.", Language::Pl) => Some("Gotowy do rozpoczęcia."),
        ("Ready to begin.", Language::De) => Some("Bereit zum Start."),
        ("Ready to begin.", Language::Es) => Some("Listo para comenzar."),
        ("Ready to begin.", Language::Fr) => Some("Prêt à commencer."),
        ("Ready to begin.", Language::It) => Some("Pronto per iniziare."),
        ("Ready to begin.", Language::Nl) => Some("Klaar om te beginnen."),
        ("Ready to begin.", Language::Pt) => Some("Pronto para começar."),
        ("Ready to begin.", Language::Ru) => Some("Готов к началу."),
        ("Ready to begin.", Language::Uk) => Some("Готовий до початку."),

        ("Click Next to choose an action.", Language::Pl) => Some("Kliknij Dalej, aby wybrać działanie."),
        ("Click Next to choose an action.", Language::De) => Some("Klicken Sie auf Weiter, um eine Aktion auszuwählen."),
        ("Click Next to choose an action.", Language::Es) => Some("Haga clic en Siguiente para elegir una acción."),
        ("Click Next to choose an action.", Language::Fr) => Some("Cliquez sur Suivant pour choisir une action."),
        ("Click Next to choose an action.", Language::It) => Some("Fai clic su Avanti per scegliere un'azione."),
        ("Click Next to choose an action.", Language::Nl) => Some("Klik op Volgende om een actie te kiezen."),
        ("Click Next to choose an action.", Language::Pt) => Some("Clique em Avançar para escolher uma ação."),
        ("Click Next to choose an action.", Language::Ru) => Some("Нажмите Далее, чтобы выбрать действие."),
        ("Click Next to choose an action.", Language::Uk) => Some("Натисніть Далі, щоб вибрати дію."),

        ("Checking environment...", Language::Pl) => Some("Sprawdzanie środowiska..."),
        ("Checking environment...", Language::De) => Some("Umgebung wird überprüft..."),
        ("Checking environment...", Language::Es) => Some("Comprobando entorno..."),
        ("Checking environment...", Language::Fr) => Some("Vérification de l'environnement..."),
        ("Checking environment...", Language::It) => Some("Controllo dell'ambiente..."),
        ("Checking environment...", Language::Nl) => Some("Omgeving controleren..."),
        ("Checking environment...", Language::Pt) => Some("Verificando ambiente..."),
        ("Checking environment...", Language::Ru) => Some("Проверка окружения..."),
        ("Checking environment...", Language::Uk) => Some("Перевірка оточення..."),

        ("Detecting Python runtime & GPU hardware", Language::Pl) => Some("Wykrywanie środowiska Python i GPU"),
        ("Detecting Python runtime & GPU hardware", Language::De) => Some("Erkennung von Python & GPU-Hardware"),
        ("Detecting Python runtime & GPU hardware", Language::Es) => Some("Detectando entorno Python y GPU"),
        ("Detecting Python runtime & GPU hardware", Language::Fr) => Some("Détection du runtime Python et du GPU"),
        ("Detecting Python runtime & GPU hardware", Language::It) => Some("Rilevamento runtime Python e GPU"),
        ("Detecting Python runtime & GPU hardware", Language::Nl) => Some("Python-runtime en GPU detecteren"),
        ("Detecting Python runtime & GPU hardware", Language::Pt) => Some("Detectando runtime Python e GPU"),
        ("Detecting Python runtime & GPU hardware", Language::Ru) => Some("Обнаружение Python и оборудования GPU"),
        ("Detecting Python runtime & GPU hardware", Language::Uk) => Some("Виявлення середовища Python та GPU"),

        ("Installing System Python...", Language::Pl) => Some("Instalowanie środowiska Python..."),
        ("Installing System Python...", Language::De) => Some("System-Python installieren..."),
        ("Installing System Python...", Language::Es) => Some("Instalando entorno Python..."),
        ("Installing System Python...", Language::Fr) => Some("Installation de Python..."),
        ("Installing System Python...", Language::It) => Some("Installazione di Python..."),
        ("Installing System Python...", Language::Nl) => Some("Python installeren..."),
        ("Installing System Python...", Language::Pt) => Some("Instalando o Python..."),
        ("Installing System Python...", Language::Ru) => Some("Установка среды Python..."),
        ("Installing System Python...", Language::Uk) => Some("Встановлення середовища Python..."),

        ("Downloading and setting up official Python 3.12", Language::Pl) => Some("Pobieranie i konfiguracja oficjalnego Pythona 3.12"),
        ("Downloading and setting up official Python 3.12", Language::De) => Some("Herunterladen und Einrichten von offiziellem Python 3.12"),
        ("Downloading and setting up official Python 3.12", Language::Es) => Some("Descargando y configurando Python 3.12 oficial"),
        ("Downloading and setting up official Python 3.12", Language::Fr) => Some("Téléchargement et configuration de Python 3.12"),
        ("Downloading and setting up official Python 3.12", Language::It) => Some("Download e configurazione di Python 3.12"),
        ("Downloading and setting up official Python 3.12", Language::Nl) => Some("Officiële Python 3.12 downloaden en instellen"),
        ("Downloading and setting up official Python 3.12", Language::Pt) => Some("Baixando e configurando o Python 3.12 oficial"),
        ("Downloading and setting up official Python 3.12", Language::Ru) => Some("Загрузка и настройка официального Python 3.12"),
        ("Downloading and setting up official Python 3.12", Language::Uk) => Some("Завантаження та налаштування офіційного Python 3.12"),

        ("Creating directories...", Language::Pl) => Some("Tworzenie katalogów..."),
        ("Creating directories...", Language::De) => Some("Verzeichnisse erstellen..."),
        ("Creating directories...", Language::Es) => Some("Creando directorios..."),
        ("Creating directories...", Language::Fr) => Some("Création des dossiers..."),
        ("Creating directories...", Language::It) => Some("Creazione cartelle..."),
        ("Creating directories...", Language::Nl) => Some("Mappen aanmaken..."),
        ("Creating directories...", Language::Pt) => Some("Criando diretórios..."),
        ("Creating directories...", Language::Ru) => Some("Создание папок..."),
        ("Creating directories...", Language::Uk) => Some("Створення папок..."),

        ("Setting up application folders", Language::Pl) => Some("Konfigurowanie folderów aplikacji"),
        ("Setting up application folders", Language::De) => Some("Anwendungsordner einrichten"),
        ("Setting up application folders", Language::Es) => Some("Configurando carpetas de la aplicación"),
        ("Setting up application folders", Language::Fr) => Some("Configuration des dossiers d'application"),
        ("Setting up application folders", Language::It) => Some("Configurazione cartelle dell'applicazione"),
        ("Setting up application folders", Language::Nl) => Some("Toepassingsmappen instellen"),
        ("Setting up application folders", Language::Pt) => Some("Configurando pastas do aplicativo"),
        ("Setting up application folders", Language::Ru) => Some("Настройка папок приложения"),
        ("Setting up application folders", Language::Uk) => Some("Налаштування папок програми"),

        ("Deploying application files...", Language::Pl) => Some("Wdrażanie plików aplikacji..."),
        ("Deploying application files...", Language::De) => Some("Anwendungsdateien bereitstellen..."),
        ("Deploying application files...", Language::Es) => Some("Implementando archivos de la aplicación..."),
        ("Deploying application files...", Language::Fr) => Some("Déploiement des fichiers de l'application..."),
        ("Deploying application files...", Language::It) => Some("Distribuzione dei file dell'applicazione..."),
        ("Deploying application files...", Language::Nl) => Some("Toepassingsbestanden implementeren..."),
        ("Deploying application files...", Language::Pt) => Some("Implantando arquivos do aplicativo..."),
        ("Deploying application files...", Language::Ru) => Some("Развертывание файлов приложения..."),
        ("Deploying application files...", Language::Uk) => Some("Розгортання файлів програми..."),

        ("Copying BadWords source and assets", Language::Pl) => Some("Kopiowanie kodu źródłowego i zasobów BadWords"),
        ("Copying BadWords source and assets", Language::De) => Some("Kopieren von BadWords-Quellcode und Assets"),
        ("Copying BadWords source and assets", Language::Es) => Some("Copiando código fuente y recursos de BadWords"),
        ("Copying BadWords source and assets", Language::Fr) => Some("Copie du code source et des ressources de BadWords"),
        ("Copying BadWords source and assets", Language::It) => Some("Copia del codice sorgente e delle risorse"),
        ("Copying BadWords source and assets", Language::Nl) => Some("BadWords-broncode en assets kopiëren"),
        ("Copying BadWords source and assets", Language::Pt) => Some("Copiando código-fonte e recursos do BadWords"),
        ("Copying BadWords source and assets", Language::Ru) => Some("Копирование исходного кода и ресурсов BadWords"),
        ("Copying BadWords source and assets", Language::Uk) => Some("Копіювання вихідного коду та ресурсів BadWords"),

        ("Checking FFmpeg...", Language::Pl) => Some("Sprawdzanie FFmpeg..."),
        ("Checking FFmpeg...", Language::De) => Some("FFmpeg überprüfen..."),
        ("Checking FFmpeg...", Language::Es) => Some("Comprobando FFmpeg..."),
        ("Checking FFmpeg...", Language::Fr) => Some("Vérification de FFmpeg..."),
        ("Checking FFmpeg...", Language::It) => Some("Controllo di FFmpeg..."),
        ("Checking FFmpeg...", Language::Nl) => Some("FFmpeg controleren..."),
        ("Checking FFmpeg...", Language::Pt) => Some("Verificando FFmpeg..."),
        ("Checking FFmpeg...", Language::Ru) => Some("Проверка FFmpeg..."),
        ("Checking FFmpeg...", Language::Uk) => Some("Перевірка FFmpeg..."),

        ("Configuring portable media engine", Language::Pl) => Some("Konfigurowanie przenośnego silnika multimediów"),
        ("Configuring portable media engine", Language::De) => Some("Portables Medien-Engine konfigurieren"),
        ("Configuring portable media engine", Language::Es) => Some("Configurando motor multimedia portátil"),
        ("Configuring portable media engine", Language::Fr) => Some("Configuration du moteur multimédia portable"),
        ("Configuring portable media engine", Language::It) => Some("Configurazione del motore multimediale"),
        ("Configuring portable media engine", Language::Nl) => Some("Draagbare media-engine configureren"),
        ("Configuring portable media engine", Language::Pt) => Some("Configurando mecanismo de mídia portátil"),
        ("Configuring portable media engine", Language::Ru) => Some("Настройка портативного медиа-движка"),
        ("Configuring portable media engine", Language::Uk) => Some("Налаштування портативного медіа-рушія"),

        ("Configuring Python environment...", Language::Pl) => Some("Konfigurowanie środowiska Python..."),
        ("Configuring Python environment...", Language::De) => Some("Python-Umgebung konfigurieren..."),
        ("Configuring Python environment...", Language::Es) => Some("Configurando entorno Python..."),
        ("Configuring Python environment...", Language::Fr) => Some("Configuration de l'environnement Python..."),
        ("Configuring Python environment...", Language::It) => Some("Configurazione dell'ambiente Python..."),
        ("Configuring Python environment...", Language::Nl) => Some("Python-omgeving configureren..."),
        ("Configuring Python environment...", Language::Pt) => Some("Configurando ambiente Python..."),
        ("Configuring Python environment...", Language::Ru) => Some("Настройка окружения Python..."),
        ("Configuring Python environment...", Language::Uk) => Some("Налаштування середовища Python..."),

        ("Setting up isolated virtual environment", Language::Pl) => Some("Tworzenie izolowanego środowiska wirtualnego"),
        ("Setting up isolated virtual environment", Language::De) => Some("Isolierte virtuelle Umgebung einrichten"),
        ("Setting up isolated virtual environment", Language::Es) => Some("Configurando entorno virtual aislado"),
        ("Setting up isolated virtual environment", Language::Fr) => Some("Configuration d'un environnement virtuel"),
        ("Setting up isolated virtual environment", Language::It) => Some("Configurazione dell'ambiente virtuale"),
        ("Setting up isolated virtual environment", Language::Nl) => Some("Geïsoleerde virtuele omgeving instellen"),
        ("Setting up isolated virtual environment", Language::Pt) => Some("Configurando ambiente virtual isolado"),
        ("Setting up isolated virtual environment", Language::Ru) => Some("Настройка изолированного виртуального окружения"),
        ("Setting up isolated virtual environment", Language::Uk) => Some("Налаштування ізольованого віртуального середовища"),

        ("Configuring Python packages...", Language::Pl) => Some("Konfigurowanie pakietów Python..."),
        ("Configuring Python packages...", Language::De) => Some("Python-Pakete konfigurieren..."),
        ("Configuring Python packages...", Language::Es) => Some("Configurando paquetes de Python..."),
        ("Configuring Python packages...", Language::Fr) => Some("Configuration des paquets Python..."),
        ("Configuring Python packages...", Language::It) => Some("Configurazione dei pacchetti Python..."),
        ("Configuring Python packages...", Language::Nl) => Some("Python-pakketten configureren..."),
        ("Configuring Python packages...", Language::Pt) => Some("Configurando pacotes Python..."),
        ("Configuring Python packages...", Language::Ru) => Some("Настройка пакетов Python..."),
        ("Configuring Python packages...", Language::Uk) => Some("Налаштування пакетів Python..."),

        ("Upgrading pip, setuptools & wheel", Language::Pl) => Some("Aktualizowanie pip, setuptools i wheel"),
        ("Upgrading pip, setuptools & wheel", Language::De) => Some("Pip, setuptools & wheel aktualisieren"),
        ("Upgrading pip, setuptools & wheel", Language::Es) => Some("Actualizando pip, setuptools y wheel"),
        ("Upgrading pip, setuptools & wheel", Language::Fr) => Some("Mise à jour de pip, setuptools et wheel"),
        ("Upgrading pip, setuptools & wheel", Language::It) => Some("Aggiornamento di pip, setuptools e wheel"),
        ("Upgrading pip, setuptools & wheel", Language::Nl) => Some("Pip, setuptools & wheel bijwerken"),
        ("Upgrading pip, setuptools & wheel", Language::Pt) => Some("Atualizando pip, setuptools e wheel"),
        ("Upgrading pip, setuptools & wheel", Language::Ru) => Some("Обновление pip, setuptools и wheel"),
        ("Upgrading pip, setuptools & wheel", Language::Uk) => Some("Оновлення pip, setuptools та wheel"),

        ("Installing GUI framework...", Language::Pl) => Some("Instalowanie interfejsu graficznego..."),
        ("Installing GUI framework...", Language::De) => Some("GUI-Framework installieren..."),
        ("Installing GUI framework...", Language::Es) => Some("Instalando interfaz gráfica GUI..."),
        ("Installing GUI framework...", Language::Fr) => Some("Installation du framework GUI..."),
        ("Installing GUI framework...", Language::It) => Some("Installazione del framework GUI..."),
        ("Installing GUI framework...", Language::Nl) => Some("GUI-framework installeren..."),
        ("Installing GUI framework...", Language::Pt) => Some("Instalando framework GUI..."),
        ("Installing GUI framework...", Language::Ru) => Some("Установка графического интерфейса GUI..."),
        ("Installing GUI framework...", Language::Uk) => Some("Встановлення графічного інтерфейсу GUI..."),

        ("Downloading and installing PySide6 Qt framework", Language::Pl) => Some("Pobieranie i instalowanie biblioteki PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::De) => Some("Herunterladen und Installieren von PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::Es) => Some("Descargando e instalando PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::Fr) => Some("Téléchargement et installation de PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::It) => Some("Download e installazione di PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::Nl) => Some("Downloaden en installeren van PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::Pt) => Some("Baixando e instalando PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::Ru) => Some("Скачивание и установка PySide6 Qt"),
        ("Downloading and installing PySide6 Qt framework", Language::Uk) => Some("Завантаження та встановлення PySide6 Qt"),

        ("Installing AI speech engine...", Language::Pl) => Some("Instalowanie silnika mowy AI..."),
        ("Installing AI speech engine...", Language::De) => Some("KI-Sprach-Engine installieren..."),
        ("Installing AI speech engine...", Language::Es) => Some("Instalando motor de voz IA..."),
        ("Installing AI speech engine...", Language::Fr) => Some("Installation du moteur vocal IA..."),
        ("Installing AI speech engine...", Language::It) => Some("Installazione del motore vocale IA..."),
        ("Installing AI speech engine...", Language::Nl) => Some("AI-spraakengine installeren..."),
        ("Installing AI speech engine...", Language::Pt) => Some("Instalando mecanismo de voz de IA..."),
        ("Installing AI speech engine...", Language::Ru) => Some("Установка речевого движка ИИ..."),
        ("Installing AI speech engine...", Language::Uk) => Some("Встановлення мовного рушія ШІ..."),

        ("Downloading Faster-Whisper AI engine & PyPDF", Language::Pl) => Some("Pobieranie silnika Faster-Whisper i biblioteki PyPDF"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::De) => Some("Herunterladen der Faster-Whisper KI-Engine & PyPDF"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::Es) => Some("Descargando motor Faster-Whisper IA y PyPDF"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::Fr) => Some("Téléchargement du moteur Faster-Whisper IA et PyPDF"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::It) => Some("Download del motore Faster-Whisper IA e PyPDF"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::Nl) => Some("Faster-Whisper AI-engine & PyPDF downloaden"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::Pt) => Some("Baixando mecanismo Faster-Whisper IA e PyPDF"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::Ru) => Some("Скачивание движка Faster-Whisper ИИ и PyPDF"),
        ("Downloading Faster-Whisper AI engine & PyPDF", Language::Uk) => Some("Завантаження рушія Faster-Whisper ШІ та PyPDF"),

        ("Installing GPU acceleration...", Language::Pl) => Some("Instalowanie akceleracji GPU..."),
        ("Installing GPU acceleration...", Language::De) => Some("GPU-Beschleunigung installieren..."),
        ("Installing GPU acceleration...", Language::Es) => Some("Instalando aceleración GPU..."),
        ("Installing GPU acceleration...", Language::Fr) => Some("Installation de l'accélération GPU..."),
        ("Installing GPU acceleration...", Language::It) => Some("Installazione dell'accelerazione GPU..."),
        ("Installing GPU acceleration...", Language::Nl) => Some("GPU-versnelling installeren..."),
        ("Installing GPU acceleration...", Language::Pt) => Some("Instalando aceleração por GPU..."),
        ("Installing GPU acceleration...", Language::Ru) => Some("Установка ускорения GPU..."),
        ("Installing GPU acceleration...", Language::Uk) => Some("Встановлення прискорення GPU..."),

        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::Pl) => Some("Pobieranie bibliotek NVIDIA CUDA 12 (cuBLAS, cuDNN)"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::De) => Some("Herunterladen von NVIDIA CUDA 12 Bibliotheken"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::Es) => Some("Descargando bibliotecas NVIDIA CUDA 12 (cuBLAS, cuDNN)"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::Fr) => Some("Téléchargement des bibliothèques NVIDIA CUDA 12"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::It) => Some("Download delle librerie NVIDIA CUDA 12"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::Nl) => Some("NVIDIA CUDA 12-bibliotheken downloaden"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::Pt) => Some("Baixando bibliotecas NVIDIA CUDA 12"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::Ru) => Some("Скачивание библиотек NVIDIA CUDA 12 (cuBLAS, cuDNN)"),
        ("Downloading NVIDIA CUDA 12 libraries (cuBLAS, cuDNN)", Language::Uk) => Some("Завантаження бібліотек NVIDIA CUDA 12 (cuBLAS, cuDNN)"),

        ("Creating library links...", Language::Pl) => Some("Tworzenie dowiązań bibliotek..."),
        ("Creating library links...", Language::De) => Some("Bibliotheksverknüpfungen erstellen..."),
        ("Creating library links...", Language::Es) => Some("Creando enlaces de bibliotecas..."),
        ("Creating library links...", Language::Fr) => Some("Création des liens de bibliothèques..."),
        ("Creating library links...", Language::It) => Some("Creazione dei collegamenti alle librerie..."),
        ("Creating library links...", Language::Nl) => Some("Bibliotheekkoppelingen maken..."),
        ("Creating library links...", Language::Pt) => Some("Criando links de bibliotecas..."),
        ("Creating library links...", Language::Ru) => Some("Создание ссылок на библиотеки..."),
        ("Creating library links...", Language::Uk) => Some("Створення посилань на бібліотеки..."),

        ("Linking site-packages for DaVinci Resolve integration", Language::Pl) => Some("Łączenie pakietów dla integracji z DaVinci Resolve"),
        ("Linking site-packages for DaVinci Resolve integration", Language::De) => Some("Site-packages für DaVinci Resolve verknüpfen"),
        ("Linking site-packages for DaVinci Resolve integration", Language::Es) => Some("Enlazando site-packages para DaVinci Resolve"),
        ("Linking site-packages for DaVinci Resolve integration", Language::Fr) => Some("Liaison des site-packages pour DaVinci Resolve"),
        ("Linking site-packages for DaVinci Resolve integration", Language::It) => Some("Collegamento site-packages per DaVinci"),
        ("Linking site-packages for DaVinci Resolve integration", Language::Nl) => Some("Site-packages koppelen voor DaVinci Resolve"),
        ("Linking site-packages for DaVinci Resolve integration", Language::Pt) => Some("Vinculando site-packages para DaVinci Resolve"),
        ("Linking site-packages for DaVinci Resolve integration", Language::Ru) => Some("Привязка site-packages для DaVinci Resolve"),
        ("Linking site-packages for DaVinci Resolve integration", Language::Uk) => Some("Прив'язка site-packages для DaVinci Resolve"),

        ("Configuring DaVinci Resolve...", Language::Pl) => Some("Konfigurowanie DaVinci Resolve..."),
        ("Configuring DaVinci Resolve...", Language::De) => Some("DaVinci Resolve konfigurieren..."),
        ("Configuring DaVinci Resolve...", Language::Es) => Some("Configurando DaVinci Resolve..."),
        ("Configuring DaVinci Resolve...", Language::Fr) => Some("Configuration de DaVinci Resolve..."),
        ("Configuring DaVinci Resolve...", Language::It) => Some("Configurazione di DaVinci Resolve..."),
        ("Configuring DaVinci Resolve...", Language::Nl) => Some("DaVinci Resolve configureren..."),
        ("Configuring DaVinci Resolve...", Language::Pt) => Some("Configurando DaVinci Resolve..."),
        ("Configuring DaVinci Resolve...", Language::Ru) => Some("Настройка DaVinci Resolve..."),
        ("Configuring DaVinci Resolve...", Language::Uk) => Some("Налаштування DaVinci Resolve..."),

        ("Writing Fusion utility script wrappers", Language::Pl) => Some("Zapisywanie skryptów integracji dla Fusion"),
        ("Writing Fusion utility script wrappers", Language::De) => Some("Fusion-Utility-Skript-Wrapper schreiben"),
        ("Writing Fusion utility script wrappers", Language::Es) => Some("Escribiendo scripts de integración para Fusion"),
        ("Writing Fusion utility script wrappers", Language::Fr) => Some("Écriture des wrappers de script Fusion"),
        ("Writing Fusion utility script wrappers", Language::It) => Some("Scrittura dei wrapper di script per Fusion"),
        ("Writing Fusion utility script wrappers", Language::Nl) => Some("Fusion-hulpscriptwrappers schrijven"),
        ("Writing Fusion utility script wrappers", Language::Pt) => Some("Escrevendo wrappers para o Fusion"),
        ("Writing Fusion utility script wrappers", Language::Ru) => Some("Запись скриптов интеграции для Fusion"),
        ("Writing Fusion utility script wrappers", Language::Uk) => Some("Запис скриптів інтеграції для Fusion"),

        ("Creating shortcuts...", Language::Pl) => Some("Tworzenie skrótów..."),
        ("Creating shortcuts...", Language::De) => Some("Verknüpfungen erstellen..."),
        ("Creating shortcuts...", Language::Es) => Some("Creando accesos directos..."),
        ("Creating shortcuts...", Language::Fr) => Some("Création des raccourcis..."),
        ("Creating shortcuts...", Language::It) => Some("Creazione collegamenti..."),
        ("Creating shortcuts...", Language::Nl) => Some("Snelkoppelingen maken..."),
        ("Creating shortcuts...", Language::Pt) => Some("Criando atalhos..."),
        ("Creating shortcuts...", Language::Ru) => Some("Создание ярлыков..."),
        ("Creating shortcuts...", Language::Uk) => Some("Створення ярликів..."),

        ("Registering application in OS", Language::Pl) => Some("Rejestrowanie aplikacji w systemie"),
        ("Registering application in OS", Language::De) => Some("Anwendung im Betriebssystem registrieren"),
        ("Registering application in OS", Language::Es) => Some("Registrando aplicación en el sistema"),
        ("Registering application in OS", Language::Fr) => Some("Enregistrement de l'application dans le système"),
        ("Registering application in OS", Language::It) => Some("Registrazione dell'applicazione nel sistema"),
        ("Registering application in OS", Language::Nl) => Some("Applicatie registreren in besturingssysteem"),
        ("Registering application in OS", Language::Pt) => Some("Registrando aplicativo no sistema"),
        ("Registering application in OS", Language::Ru) => Some("Регистрация приложения в системе"),
        ("Registering application in OS", Language::Uk) => Some("Реєстрація програми в системі"),

        ("Transferring files...", Language::Pl) => Some("Przenoszenie plików..."),
        ("Transferring files...", Language::De) => Some("Dateien übertragen..."),
        ("Transferring files...", Language::Es) => Some("Transfiriendo archivos..."),
        ("Transferring files...", Language::Fr) => Some("Transfert des fichiers..."),
        ("Transferring files...", Language::It) => Some("Trasferimento dei file..."),
        ("Transferring files...", Language::Nl) => Some("Bestanden overdragen..."),
        ("Transferring files...", Language::Pt) => Some("Transferindo arquivos..."),
        ("Transferring files...", Language::Ru) => Some("Перенос файлов..."),
        ("Transferring files...", Language::Uk) => Some("Перенесення файлів..."),

        ("Reconfiguring Python environment...", Language::Pl) => Some("Aktualizowanie ścieżek środowiska Python..."),
        ("Reconfiguring Python environment...", Language::De) => Some("Python-Umgebungspfad anpassen..."),
        ("Reconfiguring Python environment...", Language::Es) => Some("Reconfigurando rutas de Python..."),
        ("Reconfiguring Python environment...", Language::Fr) => Some("Reconfiguration des chemins Python..."),
        ("Reconfiguring Python environment...", Language::It) => Some("Riconfigurazione dei percorsi Python..."),
        ("Reconfiguring Python environment...", Language::Nl) => Some("Python-omgevingspaden bijwerken..."),
        ("Reconfiguring Python environment...", Language::Pt) => Some("Reconfigurando caminhos do Python..."),
        ("Reconfiguring Python environment...", Language::Ru) => Some("Обновление путей среды Python..."),
        ("Reconfiguring Python environment...", Language::Uk) => Some("Оновлення шляхів середовища Python..."),

        ("Updating virtual environment paths", Language::Pl) => Some("Aktualizowanie ścieżek środowiska wirtualnego"),
        ("Updating virtual environment paths", Language::De) => Some("Pfade der virtuellen Umgebung aktualisieren"),
        ("Updating virtual environment paths", Language::Es) => Some("Actualizando rutas del entorno virtual"),
        ("Updating virtual environment paths", Language::Fr) => Some("Mise à jour des chemins d'environnement virtuel"),
        ("Updating virtual environment paths", Language::It) => Some("Aggiornamento percorsi ambiente virtuale"),
        ("Updating virtual environment paths", Language::Nl) => Some("Paden van virtuele omgeving bijwerken"),
        ("Updating virtual environment paths", Language::Pt) => Some("Atualizando caminhos do ambiente virtual"),
        ("Updating virtual environment paths", Language::Ru) => Some("Обновление путей виртуального окружения"),
        ("Updating virtual environment paths", Language::Uk) => Some("Оновлення шляхів віртуального середовища"),

        ("Updating wrappers...", Language::Pl) => Some("Aktualizowanie skryptów DaVinci..."),
        ("Updating wrappers...", Language::De) => Some("DaVinci-Wrapper aktualisieren..."),
        ("Updating wrappers...", Language::Es) => Some("Actualizando wrappers de DaVinci..."),
        ("Updating wrappers...", Language::Fr) => Some("Mise à jour des wrappers DaVinci..."),
        ("Updating wrappers...", Language::It) => Some("Aggiornamento wrapper DaVinci..."),
        ("Updating wrappers...", Language::Nl) => Some("DaVinci-wrappers bijwerken..."),
        ("Updating wrappers...", Language::Pt) => Some("Atualizando wrappers do DaVinci..."),
        ("Updating wrappers...", Language::Ru) => Some("Обновление скриптов DaVinci..."),
        ("Updating wrappers...", Language::Uk) => Some("Оновлення скриптів DaVinci..."),

        ("Updating DaVinci Resolve script paths", Language::Pl) => Some("Aktualizowanie ścieżek integracji z DaVinci"),
        ("Updating DaVinci Resolve script paths", Language::De) => Some("Skriptpfade für DaVinci Resolve aktualisieren"),
        ("Updating DaVinci Resolve script paths", Language::Es) => Some("Actualizando rutas de script de DaVinci"),
        ("Updating DaVinci Resolve script paths", Language::Fr) => Some("Mise à jour des chemins DaVinci Resolve"),
        ("Updating DaVinci Resolve script paths", Language::It) => Some("Aggiornamento percorsi script DaVinci"),
        ("Updating DaVinci Resolve script paths", Language::Nl) => Some("DaVinci Resolve-scriptpaden bijwerken"),
        ("Updating DaVinci Resolve script paths", Language::Pt) => Some("Atualizando caminhos de script do DaVinci"),
        ("Updating DaVinci Resolve script paths", Language::Ru) => Some("Обновление путей скриптов DaVinci"),
        ("Updating DaVinci Resolve script paths", Language::Uk) => Some("Оновлення шляхів скриптів DaVinci"),

        ("Cleaning old directory...", Language::Pl) => Some("Czyszczenie starej lokalizacji..."),
        ("Cleaning old directory...", Language::De) => Some("Altes Verzeichnis bereinigen..."),
        ("Cleaning old directory...", Language::Es) => Some("Limpiando directorio antiguo..."),
        ("Cleaning old directory...", Language::Fr) => Some("Nettoyage de l'ancien dossier..."),
        ("Cleaning old directory...", Language::It) => Some("Pulizia della vecchia cartella..."),
        ("Cleaning old directory...", Language::Nl) => Some("Oude map opschonen..."),
        ("Cleaning old directory...", Language::Pt) => Some("Limpando diretório antigo..."),
        ("Cleaning old directory...", Language::Ru) => Some("Очистка старого каталога..."),
        ("Cleaning old directory...", Language::Uk) => Some("Очищення старого каталогу..."),

        ("Removing old installation files", Language::Pl) => Some("Usuwanie plików ze starej lokalizacji"),
        ("Removing old installation files", Language::De) => Some("Alte Installationsdateien entfernen"),
        ("Removing old installation files", Language::Es) => Some("Eliminando archivos de la instalación anterior"),
        ("Removing old installation files", Language::Fr) => Some("Suppression des anciens fichiers d'installation"),
        ("Removing old installation files", Language::It) => Some("Rimozione dei vecchi file di installazione"),
        ("Removing old installation files", Language::Nl) => Some("Oude installatiebestanden verwijderen"),
        ("Removing old installation files", Language::Pt) => Some("Removendo arquivos da instalação antiga"),
        ("Removing old installation files", Language::Ru) => Some("Удаление файлов старой установки"),
        ("Removing old installation files", Language::Uk) => Some("Видалення файлів старої установки"),

        ("Removing files...", Language::Pl) => Some("Usuwanie plików..."),
        ("Removing files...", Language::De) => Some("Dateien entfernen..."),
        ("Removing files...", Language::Es) => Some("Eliminando archivos..."),
        ("Removing files...", Language::Fr) => Some("Suppression des fichiers..."),
        ("Removing files...", Language::It) => Some("Rimozione dei file..."),
        ("Removing files...", Language::Nl) => Some("Bestanden verwijderen..."),
        ("Removing files...", Language::Pt) => Some("Removendo arquivos..."),
        ("Removing files...", Language::Ru) => Some("Удаление файлов..."),
        ("Removing files...", Language::Uk) => Some("Видалення файлів..."),

        ("Deleting installation folder", Language::Pl) => Some("Usuwanie folderu instalacji"),
        ("Deleting installation folder", Language::De) => Some("Installationsordner löschen"),
        ("Deleting installation folder", Language::Es) => Some("Eliminando carpeta de instalación"),
        ("Deleting installation folder", Language::Fr) => Some("Suppression du dossier d'installation"),
        ("Deleting installation folder", Language::It) => Some("Eliminazione della cartella di installazione"),
        ("Deleting installation folder", Language::Nl) => Some("Installatiemap verwijderen"),
        ("Deleting installation folder", Language::Pt) => Some("Excluindo pasta de instalação"),
        ("Deleting installation folder", Language::Ru) => Some("Удаление папки установки"),
        ("Deleting installation folder", Language::Uk) => Some("Видалення папки встановлення"),

        ("Removing integrations...", Language::Pl) => Some("Usuwanie integracji..."),
        ("Removing integrations...", Language::De) => Some("Integrationen entfernen..."),
        ("Removing integrations...", Language::Es) => Some("Eliminando integraciones..."),
        ("Removing integrations...", Language::Fr) => Some("Suppression des intégrations..."),
        ("Removing integrations...", Language::It) => Some("Rimozione delle integrazioni..."),
        ("Removing integrations...", Language::Nl) => Some("Integraties verwijderen..."),
        ("Removing integrations...", Language::Pt) => Some("Removendo integrações..."),
        ("Removing integrations...", Language::Ru) => Some("Удаление интеграций..."),
        ("Removing integrations...", Language::Uk) => Some("Видалення інтеграцій..."),

        ("Deleting DaVinci Resolve wrappers", Language::Pl) => Some("Usuwanie skryptów z DaVinci Resolve"),
        ("Deleting DaVinci Resolve wrappers", Language::De) => Some("DaVinci Resolve-Wrapper löschen"),
        ("Deleting DaVinci Resolve wrappers", Language::Es) => Some("Eliminando scripts de DaVinci Resolve"),
        ("Deleting DaVinci Resolve wrappers", Language::Fr) => Some("Suppression des wrappers DaVinci"),
        ("Deleting DaVinci Resolve wrappers", Language::It) => Some("Eliminazione dei wrapper DaVinci"),
        ("Deleting DaVinci Resolve wrappers", Language::Nl) => Some("DaVinci Resolve-wrappers verwijderen"),
        ("Deleting DaVinci Resolve wrappers", Language::Pt) => Some("Excluindo wrappers do DaVinci Resolve"),
        ("Deleting DaVinci Resolve wrappers", Language::Ru) => Some("Удаление скриптов DaVinci Resolve"),
        ("Deleting DaVinci Resolve wrappers", Language::Uk) => Some("Видалення скриптів DaVinci Resolve"),

        ("Downloading AI models...", Language::Pl) => Some("Pobieranie modeli AI..."),
        ("Downloading AI models...", Language::De) => Some("KI-Modelle herunterladen..."),
        ("Downloading AI models...", Language::Es) => Some("Descargando modelos de IA..."),
        ("Downloading AI models...", Language::Fr) => Some("Téléchargement des modèles IA..."),
        ("Downloading AI models...", Language::It) => Some("Download dei modelli IA..."),
        ("Downloading AI models...", Language::Nl) => Some("AI-modellen downloaden..."),
        ("Downloading AI models...", Language::Pt) => Some("Baixando modelos de IA..."),
        ("Downloading AI models...", Language::Ru) => Some("Скачивание моделей ИИ..."),
        ("Downloading AI models...", Language::Uk) => Some("Завантаження моделей ШІ..."),

        ("AI models ready", Language::Pl) => Some("Modele AI gotowe"),
        ("AI models ready", Language::De) => Some("KI-Modelle bereit"),
        ("AI models ready", Language::Es) => Some("Modelos de IA listos"),
        ("AI models ready", Language::Fr) => Some("Modèles IA prêts"),
        ("AI models ready", Language::It) => Some("Modelli IA pronti"),
        ("AI models ready", Language::Nl) => Some("AI-modellen gereed"),
        ("AI models ready", Language::Pt) => Some("Modelos de IA prontos"),
        ("AI models ready", Language::Ru) => Some("Модели ИИ готовы"),
        ("AI models ready", Language::Uk) => Some("Моделі ШІ готові"),

        ("Cleaning system entries...", Language::Pl) => Some("Czyszczenie wpisów systemowych..."),
        ("Cleaning system entries...", Language::De) => Some("Systemeinträge bereinigen..."),
        ("Cleaning system entries...", Language::Es) => Some("Limpiando entradas del sistema..."),
        ("Cleaning system entries...", Language::Fr) => Some("Nettoyage des entrées système..."),
        ("Cleaning system entries...", Language::It) => Some("Pulizia delle voci di sistema..."),
        ("Cleaning system entries...", Language::Nl) => Some("Systeemvermeldingen opschonen..."),
        ("Cleaning system entries...", Language::Pt) => Some("Limpando entradas do sistema..."),
        ("Cleaning system entries...", Language::Ru) => Some("Очистка записей в системе..."),
        ("Cleaning system entries...", Language::Uk) => Some("Очищення системних записів..."),

        ("Removing desktop launchers and shortcuts", Language::Pl) => Some("Usuwanie skrótów pulpitu i menu start"),
        ("Removing desktop launchers and shortcuts", Language::De) => Some("Desktop-Starter & Verknüpfungen entfernen"),
        ("Removing desktop launchers and shortcuts", Language::Es) => Some("Eliminando accesos directos del escritorio"),
        ("Removing desktop launchers and shortcuts", Language::Fr) => Some("Suppression des raccourcis du bureau"),
        ("Removing desktop launchers and shortcuts", Language::It) => Some("Rimozione collegamenti sul desktop"),
        ("Removing desktop launchers and shortcuts", Language::Nl) => Some("Bureaubladsnelkoppelingen verwijderen"),
        ("Removing desktop launchers and shortcuts", Language::Pt) => Some("Removendo atalhos da área de trabalho"),
        ("Removing desktop launchers and shortcuts", Language::Ru) => Some("Удаление ярлыков с рабочего стола"),
        ("Removing desktop launchers and shortcuts", Language::Uk) => Some("Видалення ярликів із робочого столу"),

        _ => None,
    };

    if let Some(m) = exact_match {
        return m.to_string();
    }

    // Dynamic prefix translations (e.g. "Copying: ...", "Removing: ...", "Downloading ...")
    if let Some(rest) = text.strip_prefix("Copying: ") {
        let prefix = match lang {
            Language::Pl => "Kopiowanie: ",
            Language::De => "Kopieren: ",
            Language::Es => "Copiando: ",
            Language::Fr => "Copie : ",
            Language::It => "Copia: ",
            Language::Nl => "Kopiëren: ",
            Language::Pt => "Copiando: ",
            Language::Ru => "Копирование: ",
            Language::Uk => "Копіювання: ",
            _ => "Copying: ",
        };
        return format!("{}{}", prefix, rest);
    }

    if let Some(rest) = text.strip_prefix("Removing: ") {
        let prefix = match lang {
            Language::Pl => "Usuwanie: ",
            Language::De => "Entfernen: ",
            Language::Es => "Eliminando: ",
            Language::Fr => "Suppression : ",
            Language::It => "Rimozione: ",
            Language::Nl => "Verwijderen: ",
            Language::Pt => "Removendo: ",
            Language::Ru => "Удаление: ",
            Language::Uk => "Видалення: ",
            _ => "Removing: ",
        };
        return format!("{}{}", prefix, rest);
    }

    if let Some(rest) = text.strip_prefix("Downloading ") {
        let prefix = match lang {
            Language::Pl => "Pobieranie ",
            Language::De => "Herunterladen ",
            Language::Es => "Descargando ",
            Language::Fr => "Téléchargement ",
            Language::It => "Download ",
            Language::Nl => "Downloaden ",
            Language::Pt => "Baixando ",
            Language::Ru => "Скачивание ",
            Language::Uk => "Завантаження ",
            _ => "Downloading ",
        };
        return format!("{}{}", prefix, rest);
    }

    text.to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_format_disk_size() {
        assert_eq!(format_disk_size(2.5, Language::En), "~2.5 GB");
        assert_eq!(format_disk_size(2.5, Language::Pl), "~2,5 GB");
        assert_eq!(format_disk_size(2.5, Language::De), "~2,5 GB");
        assert_eq!(format_disk_size(2.5, Language::Es), "~2,5 GB");
        assert_eq!(format_disk_size(2.5, Language::Fr), "~2,5 Go");
        assert_eq!(format_disk_size(2.5, Language::It), "~2,5 GB");
        assert_eq!(format_disk_size(2.5, Language::Nl), "~2,5 GB");
        assert_eq!(format_disk_size(2.5, Language::Pt), "~2,5 GB");
        assert_eq!(format_disk_size(2.0, Language::Ru), "~2,0 ГБ");
        assert_eq!(format_disk_size(1.2, Language::Uk), "~1,2 ГБ");
    }

    #[test]
    fn test_required_disk_space_all_languages() {
        for lang in Language::ALL {
            let t = lang.t();
            let size_str = format_disk_size(2.5, lang);
            let msg = t.required_disk_space(&size_str);
            assert!(msg.contains(&size_str), "Language {:?} failed to contain {}: {}", lang, size_str, msg);
            assert!(!msg.contains("{size}"), "Language {:?} left raw {{size}} template: {}", lang, msg);
            let trimmed = msg.trim_end_matches('.');
            let with_badge = format!("{} (NVIDIA CUDA).", trimmed);
            assert!(with_badge.ends_with(")."));
            assert!(!with_badge.contains(".."));
        }
    }

    #[test]
    fn test_hf20_11_languages_zh_pt_and_compact_launch_guide() {
        assert_eq!(Language::ALL.len(), 11);
        assert_eq!(Language::Zh.code(), "zh");
        assert_eq!(Language::Pt.t().btn_skip_predownload, "Pular (baixar depois)");
        for lang in Language::ALL {
            let t = lang.t();
            let fields = [
                t.launch_guide_title,
                t.launch_guide_desktop_title,
                t.launch_guide_desktop_desc,
                t.launch_guide_resolve_title,
                t.launch_guide_resolve_desc,
                t.launch_guide_bridge_title,
                t.launch_guide_bridge_step1,
                t.launch_guide_bridge_step2,
            ];
            for val in fields {
                assert!(!val.trim().is_empty(), "{:?} has empty launch guide field", lang);
                assert!(!val.contains('\u{2014}') && !val.contains('\u{2013}'), "{:?} contains long dash: {}", lang, val);
            }
            assert!(t.launch_guide_desktop_desc.chars().count() <= 92, "{:?} desktop_desc too long", lang);
            assert!(t.launch_guide_resolve_desc.chars().count() <= 102, "{:?} resolve_desc too long", lang);
            assert!(t.launch_guide_bridge_step1.contains("BadWords Bridge"), "{:?} step1 missing BadWords Bridge", lang);
            assert!(!t.launch_guide_bridge_step1.contains("Comp ->"), "{:?} step1 must not say Comp ->", lang);
            assert!(t.launch_guide_bridge_step1.chars().count() <= 98, "{:?} step1 too long", lang);
            assert!(t.launch_guide_bridge_step2.chars().count() <= 96, "{:?} step2 too long", lang);
        }
    }
}
