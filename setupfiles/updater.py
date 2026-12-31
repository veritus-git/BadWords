#!/usr/bin/env python3
#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

# --- BADWORDS AUTO-UPDATE (Cross-Platform) ---
# Called by the BadWords GUI when the user clicks "Update Now", or runs background update.
# Implements full clean installation/update matching installer Option 1.
# Detects 3.x -> 4.x migration, displaying an informative one-time dialog directing to GitHub.

import os
import sys
import shutil
import hashlib
import tempfile
import argparse
import subprocess
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import ssl
import webbrowser
import re

def _sp_hidden_kwargs():
    """Returns kwargs to ensure child processes never flash console windows on Windows."""
    kwargs = {}
    if os.name == 'nt':
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 1)
        si.wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
        kwargs['startupinfo'] = si
    return kwargs


def load_app_version(install_dir=None):
    """
    Dynamically loads the application version from src/config/app_constants.py
    as the single source of truth across the entire BadWords backend.
    """
    candidates = []
    if install_dir:
        candidates.extend([
            os.path.join(install_dir, "config", "app_constants.py"),
            os.path.join(install_dir, "src", "config", "app_constants.py"),
        ])
    cur = os.path.abspath(__file__)
    cur_dir = os.path.dirname(cur)
    candidates.extend([
        os.path.join(cur_dir, "..", "src", "config", "app_constants.py"),
        os.path.join(cur_dir, "..", "config", "app_constants.py"),
        os.path.join(cur_dir, "config", "app_constants.py"),
        os.path.join(cur_dir, "src", "config", "app_constants.py"),
        os.path.join(os.getcwd(), "src", "config", "app_constants.py"),
        os.path.join(os.getcwd(), "config", "app_constants.py"),
    ])
    for c in candidates:
        if os.path.isfile(c):
            try:
                with open(c, "r", encoding="utf-8") as f:
                    m = re.search(r'VERSION\s*=\s*["\']([^"\']+)["\']', f.read())
                    if m:
                        return m.group(1).strip()
            except Exception:
                pass
    return "4.0.0"

UPDATER_VERSION = load_app_version()
UPDATER_BUILD   = 2026123101

PENDING_UPDATE_FILENAME = "pending_update.json"
PENDING_UPDATE_LOCK_FILENAME = "pending_update.lock"

WHITELIST_APP_SUBDIRS = (
    "api", "config", "engine", "gui", "handlers", "i18n",
    "startup", "assets", "setupfiles", "__pycache__", "bridge",
)

WHITELIST_APP_ROOT_FILES = (
    "main.py", "algorithms.py", "assembler.py", "osdoc.py", "updater.py", ".version",
    "BadWords.py", "config.py", "gui.py", "resolve_handler.py", "audio_engine.py",
    "BadWords_Launcher.py", "transcribe.py", "timeline.py", "silence.py",
    "audio.py", "BadWords.lua", "Badwords.py", "BadWords (Linux).py",
    "BadWords (Mac).py", "BadWords (macOS).py", "BadWords (Windows).py",
    "interface.py", "whisper_net.py",
)


def is_dev_git_repo(install_dir: str) -> bool:
    """Returns True if install_dir or its direct parent contains a .git repository."""
    if not install_dir:
        return False
    abs_dir = os.path.abspath(install_dir)
    parent_dir = os.path.dirname(abs_dir)
    return os.path.exists(os.path.join(abs_dir, ".git")) or os.path.exists(os.path.join(parent_dir, ".git"))


def is_verified_badwords_install_dir(install_dir: str) -> bool:
    """
    Strictly verifies that install_dir is a real BadWords installation directory
    and never a filesystem root or unrelated folder.
    """
    if not install_dir or not os.path.isdir(install_dir):
        return False
    abs_dir = os.path.abspath(install_dir)
    if os.path.dirname(abs_dir) == abs_dir:
        return False
    has_main = os.path.isfile(os.path.join(abs_dir, "main.py")) or os.path.isfile(os.path.join(abs_dir, "src", "main.py"))
    has_core = (
        os.path.isfile(os.path.join(abs_dir, "osdoc.py"))
        or os.path.isdir(os.path.join(abs_dir, "gui"))
        or os.path.isfile(os.path.join(abs_dir, "src", "osdoc.py"))
    )
    return bool(has_main and has_core)


def build_candidate_tag_urls(rel_tag: str) -> list:
    """Builds candidate source zip URLs supporting both bare (4.1.0) and v-prefixed (v4.1.0) tags."""
    raw = str(rel_tag or "").strip()
    if not raw:
        return []
    clean = raw.lstrip("vV")
    variants = []
    for cand in (raw, clean, f"v{clean}"):
        if cand and cand not in variants:
            variants.append(cand)
    urls = []
    for t in variants:
        urls.append(f"https://github.com/veritus-git/BadWords/archive/refs/tags/{t}.zip")
    for t in variants:
        urls.append(f"https://gitlab.com/badwords/BadWords/-/archive/{t}/BadWords-{t}.zip")
    return urls


def clean_badwords_code_whitelist(install_dir: str, cur_script: str = None, allow_git_for_test: bool = False) -> dict:
    """
    Safely removes ONLY whitelisted BadWords application code/asset entries directly
    inside install_dir. Never uses a blacklist, never deletes parent directories, and
    100% preserves user data (settings, models, saves, temp, venv, launchers, personal files).
    """
    abs_dir = os.path.abspath(install_dir)
    cur_abs = os.path.abspath(cur_script) if cur_script else os.path.abspath(__file__)

    if not allow_git_for_test and is_dev_git_repo(abs_dir):
        return {"cleaned": False, "reason": "git_repo", "removed": []}
    if not is_verified_badwords_install_dir(abs_dir):
        return {"cleaned": False, "reason": "unverified_dir", "removed": []}

    removed = []

    # 1. Whitelisted subdirectories directly inside install_dir (never symlinks)
    for subdir in WHITELIST_APP_SUBDIRS:
        sub_path = os.path.join(abs_dir, subdir)
        if os.path.dirname(os.path.abspath(sub_path)) != abs_dir:
            continue
        if not os.path.exists(sub_path) and not os.path.islink(sub_path):
            continue
        if os.path.islink(sub_path) or not os.path.isdir(sub_path):
            continue
        if cur_abs.startswith(os.path.abspath(sub_path) + os.sep):
            # Updater is running from inside this subdir (e.g., setupfiles/updater.py)
            for root, dirs, files in os.walk(sub_path, topdown=False):
                for fname in files:
                    fpath = os.path.join(root, fname)
                    if os.path.abspath(fpath) == cur_abs:
                        continue
                    try:
                        os.remove(fpath)
                        removed.append(fpath)
                    except PermissionError:
                        pass
                    except Exception:
                        pass
                for dname in dirs:
                    dpath = os.path.join(root, dname)
                    try:
                        if not os.listdir(dpath):
                            os.rmdir(dpath)
                    except Exception:
                        pass
        else:
            try:
                shutil.rmtree(sub_path, ignore_errors=False)
                removed.append(sub_path)
            except PermissionError:
                pass
            except Exception:
                shutil.rmtree(sub_path, ignore_errors=True)
                removed.append(sub_path)

    # 2. Whitelisted root files directly inside install_dir
    for fname in WHITELIST_APP_ROOT_FILES:
        fpath = os.path.join(abs_dir, fname)
        if os.path.dirname(os.path.abspath(fpath)) != abs_dir:
            continue
        if os.path.abspath(fpath) == cur_abs:
            continue
        if os.path.isfile(fpath) or os.path.islink(fpath):
            try:
                os.remove(fpath)
                removed.append(fpath)
            except PermissionError:
                pass
            except Exception:
                pass

    return {"cleaned": True, "reason": "ok", "removed": removed}


def _load_asr_sync(install_dir: str = None):
    """Loads shared setupfiles/asr_sync.py helper if present."""
    import importlib.util
    cands = []
    if install_dir:
        cands.append(os.path.join(install_dir, "setupfiles", "asr_sync.py"))
    cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "asr_sync.py"))
    for cand in cands:
        if os.path.isfile(cand):
            try:
                spec = importlib.util.spec_from_file_location("bw_asr_sync", cand)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                pass
    return None


def _pyside6_pkg_spec(sys_plat=None, darwin_release=None, mac_ver=None) -> str:
    sync_mod = _load_asr_sync()
    if sync_mod is not None:
        return sync_mod.pyside6_requirement_for_host(
            sys_plat=sys_plat, darwin_release=darwin_release, mac_ver=mac_ver
        )
    plat_v = sys.platform if sys_plat is None else str(sys_plat)
    if plat_v != "darwin":
        return "PySide6"
    import platform as _plat
    mv = mac_ver if mac_ver is not None else (_plat.mac_ver()[0] or "")
    if mv:
        nums = [int(x) for x in re.findall(r"\d+", str(mv))[:2]]
        if nums:
            return "PySide6<6.10" if (nums[0], nums[1] if len(nums) > 1 else 0) < (14, 4) else "PySide6"
    dr = darwin_release if darwin_release is not None else _plat.release()
    nums = [int(x) for x in re.findall(r"\d+", str(dr))[:2]]
    if nums and (nums[0], nums[1] if len(nums) > 1 else 0) < (23, 4):
        return "PySide6<6.10"
    return "PySide6"


def is_apple_silicon_host(sys_plat=None, machine=None, check_rosetta=True) -> bool:
    """True only on Apple Silicon Macs (arm64/aarch64 or Rosetta 2), False on Intel Mac x86_64."""
    plat_v = (sys.platform if sys_plat is None else str(sys_plat)).lower()
    if plat_v != "darwin":
        return False
    import platform as _plat
    mach = (machine if machine is not None else _plat.machine()).strip().lower()
    if mach in ("arm64", "aarch64"):
        return True
    if check_rosetta and machine is None and sys_plat is None:
        try:
            r = subprocess.run(
                ["sysctl", "-n", "sysctl.proc_translated"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, **_sp_hidden_kwargs()
            )
            if r.returncode == 0 and r.stdout.strip() == "1":
                return True
        except Exception:
            pass
        try:
            r2 = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, **_sp_hidden_kwargs()
            )
            if r2.returncode == 0 and "apple" in (r2.stdout or "").lower():
                return True
        except Exception:
            pass
    return False


def _probe_venv_imports(venv_py: str, include_nvidia: bool = False, include_faster_whisper: bool = None) -> dict:
    """Probes live importability of core packages in venv without failing on headless Linux."""
    if include_faster_whisper is None:
        _is_arm_mac = is_apple_silicon_host()
        include_faster_whisper = bool(include_nvidia or not _is_arm_mac)
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    results = {}
    probes = {
        "PySide6": "import PySide6.QtCore, PySide6.QtWidgets",
        "numpy": "import numpy",
        "onnxruntime": "import onnxruntime",
        "anyascii": "import anyascii",
        "num2words": "import num2words",
        "huggingface_hub": "import huggingface_hub",
        "pypdf": "import pypdf",
        "certifi": "import certifi",
    }
    if include_faster_whisper:
        probes["faster-whisper"] = "import faster_whisper, ctranslate2"
        probes["av<19"] = "import av; assert int(av.__version__.split('.')[0]) < 19"
    if include_nvidia:
        probes["nvidia-cublas-cu12"] = "import nvidia.cublas"
        probes["nvidia-cudnn-cu12"] = "import nvidia.cudnn"
    for pkg, stmt in probes.items():
        try:
            r = subprocess.run(
                [venv_py, "-c", stmt],
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=20,
                **_sp_hidden_kwargs()
            )
            results[pkg] = (r.returncode == 0)
        except Exception:
            results[pkg] = False
    return results


def _resolve_updater_packages(
    is_v4_to_v4: bool,
    pyside_already_ok: bool,
    has_nvidia_cuda: bool,
    is_apple_silicon: bool = None,
    pyside_spec: str = None,
) -> dict:
    """
    S2B 4-tier updater package plan (Decision 2A Option 1):
      - NvidiaCuda: upgrade core + faster-whisper + av<19 (CUDA wheels upgraded separately)
      - VulkanGpu & StandardCpu (non-NVIDIA, non-Apple-Silicon): upgrade core + lightweight
        faster-whisper + av<19 (ZERO nvidia-*); uninstall ONLY legacy nvidia-cublas/cudnn
      - AppleSilicon: upgrade core (MLX upgraded separately); remove faster-whisper/ctranslate2/av/nvidia-*
    """
    if is_apple_silicon is None:
        is_apple_silicon = is_apple_silicon_host()

    upgrade = ["numpy", "onnxruntime", "anyascii", "num2words", "huggingface_hub", "pypdf", "certifi"]
    remove = []
    if has_nvidia_cuda:
        upgrade.extend(["faster-whisper", "av<19"])
    elif is_apple_silicon:
        remove.extend(["faster-whisper", "ctranslate2", "av", "nvidia-cublas-cu12", "nvidia-cudnn-cu12"])
    else:
        upgrade.extend(["faster-whisper", "av<19"])
        remove.extend(["nvidia-cublas-cu12", "nvidia-cudnn-cu12"])
    if not (is_v4_to_v4 and pyside_already_ok):
        upgrade.append(pyside_spec or _pyside6_pkg_spec())
    return {"upgrade": upgrade, "remove": remove}

def is_no_self_upgrade_configured(install_dir: str = None, args_no_self_upgrade: bool = False) -> bool:
    """
    Checks if updater self-upgrade should be disabled.
    Honors:
    - --no-self-upgrade CLI flag
    - BW_NO_SELF_UPGRADE environment variable
    - .no_self_upgrade marker file in install_dir or updater directory
    - settings.json["no_self_upgrade"] == True in install_dir or updater directory
    """
    if args_no_self_upgrade:
        return True
    if os.environ.get("BW_NO_SELF_UPGRADE") == "1":
        return True
    
    probe_dirs = []
    if install_dir and os.path.isdir(install_dir):
        probe_dirs.append(os.path.abspath(install_dir))
    
    cur_dir = os.path.dirname(os.path.abspath(__file__))
    probe_dirs.extend([cur_dir, os.path.dirname(cur_dir), os.getcwd()])

    for d in probe_dirs:
        if not os.path.isdir(d):
            continue
        marker = os.path.join(d, ".no_self_upgrade")
        if os.path.isfile(marker):
            return True
        for st_candidate in (os.path.join(d, "settings.json"), os.path.join(d, "config", "settings.json")):
            if os.path.isfile(st_candidate):
                try:
                    with open(st_candidate, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if data.get("no_self_upgrade") is True:
                            return True
                except Exception:
                    pass
    return False

# Auxiliary files required by updater for custom dialogs, assets, or helpers
# pulled on-demand from the latest git tag prior to running the update.
UPDATER_AUXILIARY_FILES = [
    "src/gui/dialogs/v4_migration_dialog.py",
]

def log(msg): print(f"[UPDATE] {msg}")
def info(msg): print(f"[INFO]   {msg}")
def warn(msg): print(f"[WARN]   {msg}")
def err(msg): print(f"[ERROR]  {msg}", file=sys.stderr)

MIGRATION_TEXTS = {
    "pl": {
        "title": f"BadWords {UPDATER_VERSION} - Zaktualizowano pomyślnie",
        "badge": f"Wersja {UPDATER_VERSION} • Nowa era BadWords",
        "heading": f"Zaktualizowano do BadWords {UPDATER_VERSION}!",
        "body": (
            f"Twoja instalacja została pomyślnie zaktualizowana do wersji {UPDATER_VERSION}.\n\n"
            f"Od wersji {UPDATER_VERSION} BadWords stało się nie tylko znacznie szybszym i bardziej zaawansowanym "
            "pluginem dla DaVinci Resolve, ale także w pełni niezależną, samostojącą aplikacją desktopową.\n\n"
            "Zalecamy pobranie i uruchomienie nowego oficjalnego instalatora ze strony GitHub Releases, "
            "aby utworzyć dedykowane skróty na pulpicie, wpis w menu aplikacji oraz zainstalować natywny launcher."
        ),
        "btn_github": "Pobierz nowy instalator (GitHub)",
        "btn_close": "Rozumiem / Zamknij",
    },
    "en": {
        "title": f"BadWords {UPDATER_VERSION} - Update Complete",
        "badge": f"Version {UPDATER_VERSION} • A New Era of BadWords",
        "heading": f"Updated to BadWords {UPDATER_VERSION}!",
        "body": (
            f"Your installation has been successfully updated to version {UPDATER_VERSION}.\n\n"
            f"Starting with version {UPDATER_VERSION}, BadWords is not only an advanced DaVinci Resolve plugin, "
            "but also a full standalone desktop application with dedicated native launchers and system integration.\n\n"
            "We recommend downloading and running the official installer from GitHub Releases "
            "to set up native launchers, desktop shortcuts, and full system integration."
        ),
        "btn_github": "Download New Installer (GitHub)",
        "btn_close": "Got it / Close",
    },
    "de": {
        "title": f"BadWords {UPDATER_VERSION} - Update abgeschlossen",
        "badge": f"Version {UPDATER_VERSION} • Eine neue Ära",
        "heading": f"Auf BadWords {UPDATER_VERSION} aktualisiert!",
        "body": (
            f"Ihre Installation wurde erfolgreich auf Version {UPDATER_VERSION} aktualisiert.\n\n"
            f"Ab Version {UPDATER_VERSION} ist BadWords nicht nur ein DaVinci Resolve-Plugin, "
            "sondern auch eine vollwertige, eigenständige Desktop-Anwendung mit nativen Launchern.\n\n"
            "Wir empfehlen, das offizielle Installationsprogramm von GitHub Releases herunterzuladen, "
            "um Desktop-Verknüpfungen und die Systemintegration einzurichten."
        ),
        "btn_github": "Neuen Installer herunterladen (GitHub)",
        "btn_close": "Verstanden / Schließen",
    },
    "es": {
        "title": f"BadWords {UPDATER_VERSION} - Actualización completada",
        "badge": f"Versión {UPDATER_VERSION} • Nueva era de BadWords",
        "heading": f"¡Actualizado a BadWords {UPDATER_VERSION}!",
        "body": (
            f"Tu instalación se ha actualizado correctamente a la versión {UPDATER_VERSION}.\n\n"
            f"A partir de la versión {UPDATER_VERSION}, BadWords no es solo un complemento para DaVinci Resolve, "
            "sino también una aplicación de escritorio independiente con lanzadores nativos.\n\n"
            "Recomendamos descargar el instalador oficial desde GitHub Releases "
            "para configurar los accesos directos y la integración en el sistema."
        ),
        "btn_github": "Descargar nuevo instalador (GitHub)",
        "btn_close": "Entendido / Cerrar",
    },
    "fr": {
        "title": f"BadWords {UPDATER_VERSION} - Mise à jour terminée",
        "badge": f"Version {UPDATER_VERSION} • Une nouvelle ère",
        "heading": f"Mis à jour vers BadWords {UPDATER_VERSION} !",
        "body": (
            f"Votre installation a été mise à jour avec succès vers la version {UPDATER_VERSION}.\n\n"
            f"À partir de la version {UPDATER_VERSION}, BadWords n'est plus seulement un plugin DaVinci Resolve, "
            "mais aussi une application de bureau autonome avec lanceurs natifs.\n\n"
            "Nous vous recommandons de télécharger le programme d'installation officiel sur GitHub Releases "
            "pour configurer les raccourcis et l'intégration système."
        ),
        "btn_github": "Télécharger le nouvel installateur (GitHub)",
        "btn_close": "Compris / Fermer",
    },
    "it": {
        "title": f"BadWords {UPDATER_VERSION} - Aggiornamento completato",
        "badge": f"Versione {UPDATER_VERSION} • Una nuova era",
        "heading": f"Aggiornato a BadWords {UPDATER_VERSION}!",
        "body": (
            f"La tua installazione è stata aggiornata con successo alla versione {UPDATER_VERSION}.\n\n"
            f"A partire dalla versione {UPDATER_VERSION}, BadWords non è solo un plugin per DaVinci Resolve, "
            "ma anche un'applicazione desktop autonoma completa con launcher nativi.\n\n"
            "Ti consigliamo di scaricare l'installer ufficiale da GitHub Releases "
            "per configurare i collegamenti sul desktop e l'integrazione di sistema."
        ),
        "btn_github": "Scarica nuovo installer (GitHub)",
        "btn_close": "Ho capito / Chiudi",
    },
    "nl": {
        "title": f"BadWords {UPDATER_VERSION} - Update voltooid",
        "badge": f"Versie {UPDATER_VERSION} • Een nieuw tijdperk",
        "heading": f"Bijgewerkt naar BadWords {UPDATER_VERSION}!",
        "body": (
            f"Uw installatie is succesvol bijgewerkt naar versie {UPDATER_VERSION}.\n\n"
            f"Vanaf versie {UPDATER_VERSION} is BadWords niet alleen een DaVinci Resolve-plug-in, "
            "maar ook een volwaardige standalone desktop-applicatie met native launchers.\n\n"
            "We raden aan het officiële installatieprogramma van GitHub Releases te downloaden "
            "om snelkoppelingen en systeemintegratie in te stellen."
        ),
        "btn_github": "Nieuwe installer downloaden (GitHub)",
        "btn_close": "Begrepen / Sluiten",
    },
    "pt": {
        "title": f"BadWords {UPDATER_VERSION} - Atualização concluída",
        "badge": f"Versão {UPDATER_VERSION} • Nova era do BadWords",
        "heading": f"Atualizado para BadWords {UPDATER_VERSION}!",
        "body": (
            f"Sua instalação foi atualizada com sucesso para a versão {UPDATER_VERSION}.\n\n"
            f"A partir da versão {UPDATER_VERSION}, o BadWords é não apenas um plugin para DaVinci Resolve, "
            "mas também um aplicativo desktop independente com inicializadores nativos.\n\n"
            "Recomendamos baixar o instalador oficial no GitHub Releases "
            "para configurar atalhos na área de trabalho e integração ao sistema."
        ),
        "btn_github": "Baixar novo instalador (GitHub)",
        "btn_close": "Entendi / Fechar",
    },
    "ru": {
        "title": f"BadWords {UPDATER_VERSION} - Обновление завершено",
        "badge": f"Версия {UPDATER_VERSION} • Новая эра BadWords",
        "heading": f"Обновлено до BadWords {UPDATER_VERSION}!",
        "body": (
            f"Ваша установка была успешно обновлена до версии {UPDATER_VERSION}.\n\n"
            f"Начиная с версии {UPDATER_VERSION}, BadWords - это не только плагин для DaVinci Resolve, "
            "но и полноценное автономное приложение с нативными лаунчерами.\n\n"
            "Мы рекомендуем скачать официальный установщик со страницы GitHub Releases, "
            "чтобы настроить ярлыки на рабочем столе и интеграцию с системой."
        ),
        "btn_github": "Скачать новый установщик (GitHub)",
        "btn_close": "Понятно / Закрыть",
    },
    "uk": {
        "title": f"BadWords {UPDATER_VERSION} - Оновлення завершено",
        "badge": f"Версія {UPDATER_VERSION} • Нова ера BadWords",
        "heading": f"Оновлено до BadWords {UPDATER_VERSION}!",
        "body": (
            f"Вашу установку успішно оновлено до версії {UPDATER_VERSION}.\n\n"
            f"Починаючи з версії {UPDATER_VERSION}, BadWords - це не лише плагін для DaVinci Resolve, "
            "але й повноцінний автономний застосунок із нативними лаунчерами.\n\n"
            "Ми рекомендуємо завантажити офіційний інсталятор зі сторінки GitHub Releases, "
            "щоб налаштувати ярлики на робочому столі та інтеграцію із системою."
        ),
        "btn_github": "Завантажити новий інсталятор (GitHub)",
        "btn_close": "Зрозуміло / Закрити",
    },
    "zh": {
        "title": f"BadWords {UPDATER_VERSION} - 更新完成",
        "badge": f"版本 {UPDATER_VERSION} • BadWords 新纪元",
        "heading": f"已更新至 BadWords {UPDATER_VERSION}！",
        "body": (
            f"您的安装已成功更新至版本 {UPDATER_VERSION}。\n\n"
            f"自版本 {UPDATER_VERSION} 起，BadWords 不仅是 DaVinci Resolve 插件，"
            "还是具备原生启动器和完整系统集成的独立桌面应用程序。\n\n"
            "建议您从 GitHub Releases 下载并运行官方安装程序，"
            "以设置桌面快捷方式和完整的系统集成。"
        ),
        "btn_github": "下载新安装程序 (GitHub)",
        "btn_close": "知道了 / 关闭",
    },
}

def md5(path):
    try:
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except Exception:
        return None


def _build_ssl_context(allow_insecure_fallback: bool = False):
    """Builds a verified TLS context (certifi when available), or unverified only on explicit fallback."""
    if allow_insecure_fallback:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _is_ssl_cert_error(exc: BaseException) -> bool:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError):
            return True
        if isinstance(reason, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(reason).upper():
            return True
    msg = str(exc).upper()
    return "CERTIFICATE_VERIFY_FAILED" in msg or "SSL: CERTIFICATE" in msg


def _urlopen_with_verified_ssl(req_or_url, timeout: int = 15):
    """
    Opens URL with verified TLS first. Retries ONCE with unverified context ONLY
    if certificate verification fails (e.g. legacy OS with outdated CA store).
    """
    ctx = _build_ssl_context(allow_insecure_fallback=False)
    try:
        return urllib.request.urlopen(req_or_url, timeout=timeout, context=ctx)
    except Exception as exc:
        if not _is_ssl_cert_error(exc):
            raise
        warn(f"TLS certificate verification failed ({exc}); retrying once without verification.")
        fallback_ctx = _build_ssl_context(allow_insecure_fallback=True)
        return urllib.request.urlopen(req_or_url, timeout=timeout, context=fallback_ctx)


def fetch_json(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "BadWords-Updater/1.0"})
    with _urlopen_with_verified_ssl(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))

def is_prerelease_tag(tag) -> bool:
    """Returns True when tag carries a prerelease suffix (-beta, -alpha, -rc, -pre, -dev)."""
    clean = str(tag or "").strip().lstrip("vV")
    if "-" not in clean:
        return False
    suffix = clean.split("-", 1)[1].strip().lower()
    if not suffix:
        return False
    return (
        suffix.startswith(("beta", "alpha", "rc", "pre", "dev"))
        or "beta" in suffix
        or "alpha" in suffix
        or "rc" in suffix
    )


def parse_version(tag):
    """
    Parses a version tag into a comparable SemVer tuple so:
      4.1.2 < 4.2.0-alpha < 4.2.0-beta < 4.2.0-beta.2 < 4.2.0-rc.1 < 4.2.0
    """
    if not tag:
        return (0, 0, 0, 0, ())
    clean = str(tag).strip().lstrip("vV")
    if not clean:
        return (0, 0, 0, 0, ())
    m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-_.+]?([A-Za-z0-9._-]+))?$", clean)
    if not m:
        return (0, 0, 0, 0, ())
    nums = (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))
    pre_raw = (m.group(4) or "").strip()
    if not pre_raw:
        return nums + (1, ())
    stage_rank = {
        "dev": "0dev",
        "a": "1alpha",
        "alpha": "1alpha",
        "b": "2beta",
        "beta": "2beta",
        "pre": "3pre",
        "rc": "4rc",
    }
    tokens = []
    for tok in re.findall(r"\d+|[a-z]+", pre_raw.lower()):
        if tok.isdigit():
            tokens.append((0, int(tok), ""))
        else:
            tokens.append((1, 0, stage_rank.get(tok, f"5{tok}")))
    return nums + (0, tuple(tokens))


def parse_tag_tuple(t):
    """
    Parses a git tag into a comparable tuple ordering pre-releases cleanly below stable releases.
    """
    if not t:
        return (0, 0, 0, -10, ())
    return parse_version(t)


def get_latest_release():
    # 1. Try GitHub (latest stable release)
    try:
        data = fetch_json("https://api.github.com/repos/veritus-git/BadWords/releases/latest")
        tag = data.get("tag_name", "").strip()
        if tag:
            zip_url = f"https://github.com/veritus-git/BadWords/archive/refs/tags/{tag}.zip"
            return tag, zip_url, "GitHub"
    except Exception as e:
        warn(f"GitHub API failed: {e}")

    # 2. Try GitLab fallback (prefer latest stable release, skip -beta/-alpha/-rc)
    try:
        data = fetch_json("https://gitlab.com/api/v4/projects/badwords%2FBadWords/releases")
        tag = ""
        if isinstance(data, list) and data:
            stable = [
                rel for rel in data
                if isinstance(rel, dict) and rel.get("tag_name") and not is_prerelease_tag(rel.get("tag_name"))
            ]
            chosen = max(stable, key=lambda rel: parse_version(rel.get("tag_name")), default=None) if stable else data[0]
            if isinstance(chosen, dict):
                tag = str(chosen.get("tag_name", "")).strip()
        elif isinstance(data, dict):
            tag = str(data.get("tag_name", "")).strip()

        if tag:
            zip_url = f"https://gitlab.com/badwords/BadWords/-/archive/{tag}/BadWords-{tag}.zip"
            return tag, zip_url, "GitLab"
    except Exception as e:
        warn(f"GitLab API failed: {e}")

    return None, None, None


def get_latest_tag(include_beta: bool = False):
    """
    Specifically queries git tags from GitHub API (with GitLab fallback).
    Selects the highest semver tag (skipping prereleases unless include_beta=True)
    and returns (tag, zip_url, source_name).
    """
    # 1. GitHub tags
    try:
        data = fetch_json("https://api.github.com/repos/veritus-git/BadWords/tags")
        if isinstance(data, list) and data:
            valid_tags = [t.get("name", "").strip() for t in data if t.get("name")]
            if not include_beta:
                stable_tags = [t for t in valid_tags if not is_prerelease_tag(t)]
                if stable_tags:
                    valid_tags = stable_tags
            if valid_tags:
                sorted_tags = sorted(valid_tags, key=parse_tag_tuple, reverse=True)
                tag = sorted_tags[0]
                zip_url = f"https://github.com/veritus-git/BadWords/archive/refs/tags/{tag}.zip"
                return tag, zip_url, "GitHub"
    except Exception as e:
        warn(f"GitHub tags API failed: {e}")

    # 2. GitLab tags
    try:
        data = fetch_json("https://gitlab.com/api/v4/projects/badwords%2FBadWords/repository/tags")
        if isinstance(data, list) and data:
            valid_tags = [t.get("name", "").strip() for t in data if t.get("name")]
            if not include_beta:
                stable_tags = [t for t in valid_tags if not is_prerelease_tag(t)]
                if stable_tags:
                    valid_tags = stable_tags
            if valid_tags:
                sorted_tags = sorted(valid_tags, key=parse_tag_tuple, reverse=True)
                tag = sorted_tags[0]
                zip_url = f"https://gitlab.com/badwords/BadWords/-/archive/{tag}/BadWords-{tag}.zip"
                return tag, zip_url, "GitLab"
    except Exception as e:
        warn(f"GitLab tags API failed: {e}")

    # Fallback to releases if tags API failed
    return get_latest_release()

def fetch_raw_file_from_tag(tag: str, rel_path: str):
    """
    Fetches raw bytes of a file from GitHub or GitLab at the specified git tag.
    """
    rel_clean = rel_path.lstrip("/").replace("\\", "/")
    gh_url = f"https://raw.githubusercontent.com/veritus-git/BadWords/{tag}/{rel_clean}"
    gl_url = f"https://gitlab.com/badwords/BadWords/-/raw/{tag}/{rel_clean}"
    headers = {"User-Agent": "BadWords-Updater/1.0"}

    for url in (gh_url, gl_url):
        try:
            req = urllib.request.Request(url, headers=headers)
            with _urlopen_with_verified_ssl(req, timeout=15) as resp:
                if resp.status == 200:
                    return resp.read()
        except Exception:
            continue
    return None

def sync_auxiliary_files(tag: str, install_dir: str):
    """
    Downloads any auxiliary files required by the updater from the latest git tag
    before full repository extraction (e.g. custom migration dialogs).
    """
    if not install_dir or not os.path.isdir(install_dir):
        return

    for rel_path in UPDATER_AUXILIARY_FILES:
        target_path = os.path.join(install_dir, rel_path)
        content = fetch_raw_file_from_tag(tag, rel_path)
        if content:
            try:
                os.makedirs(os.path.dirname(target_path), exist_ok=True)
                with open(target_path, "wb") as f:
                    f.write(content)
                info(f"Pulled auxiliary dependency from tag '{tag}': {rel_path}")
            except Exception as e:
                warn(f"Could not write auxiliary file {rel_path}: {e}")

def extract_updater_meta(code_str: str) -> tuple:
    """Extracts (version_tuple, build_int) from an updater.py file content."""
    ver = (0, 0, 0)
    bld = 0
    m_ver = re.search(r'UPDATER_VERSION\s*=\s*(?:load_app_version\(\)|["\']([^"\']+)["\'])', code_str)
    if m_ver and m_ver.group(1):
        ver = parse_version(m_ver.group(1))
    else:
        m_v2 = re.search(r'VERSION\s*=\s*["\']([^"\']+)["\']', code_str)
        if m_v2:
            ver = parse_version(m_v2.group(1))
    m_bld = re.search(r'UPDATER_BUILD\s*=\s*(\d+)', code_str)
    if m_bld:
        try:
            bld = int(m_bld.group(1))
        except Exception:
            bld = 0
    return ver, bld

def self_upgrade_if_needed(tag: str, install_dir: str = None) -> bool:
    """
    Compares the running updater.py with updater.py from the latest git tag.
    If the remote updater is strictly newer or different, replaces itself, pulls auxiliary files,
    and relaunches into the updated script.
    """
    if os.environ.get("_BW_UPDATER_SELF_UPGRADED") == "1":
        return False

    current_script = os.path.abspath(__file__)
    current_content = b""
    if os.path.isfile(current_script):
        try:
            with open(current_script, "rb") as f:
                current_content = f.read()
        except Exception:
            pass

    remote_code = fetch_raw_file_from_tag(tag, "setupfiles/updater.py")
    if not remote_code or len(remote_code) < 200:
        return False

    # Validate syntax before considering
    try:
        compile(remote_code, "<updater_upgrade>", "exec")
    except Exception as e:
        warn(f"Remote updater from tag '{tag}' failed syntax check: {e}")
        return False

    remote_hash = hashlib.sha256(remote_code).hexdigest()
    local_hash = hashlib.sha256(current_content).hexdigest() if current_content else ""

    if remote_hash == local_hash:
        return False

    # Check version & build metadata to guarantee we never downgrade
    local_text = current_content.decode("utf-8", errors="replace")
    remote_text = remote_code.decode("utf-8", errors="replace")

    local_ver, local_bld = extract_updater_meta(local_text)
    remote_ver, remote_bld = extract_updater_meta(remote_text)

    # If local has a strictly higher build, skip self-upgrade
    if remote_bld > 0 and local_bld > 0 and remote_bld < local_bld:
        return False

    log(f"Newer or updated updater detected on tag '{tag}' (remote build: {remote_bld}, local build: {local_bld}). Self-upgrading...")

    # Overwrite running script
    try:
        with open(current_script, "wb") as f:
            f.write(remote_code)
    except Exception as e:
        warn(f"Could not overwrite running script ({current_script}): {e}")
        return False

    # Also sync into install_dir (both setupfiles/updater.py and root updater.py)
    if install_dir and os.path.isdir(install_dir):
        inst_updater = os.path.join(install_dir, "setupfiles", "updater.py")
        root_updater = os.path.join(install_dir, "updater.py")
        for u_dest in (inst_updater, root_updater):
            if os.path.abspath(u_dest) != current_script:
                try:
                    os.makedirs(os.path.dirname(u_dest), exist_ok=True)
                    with open(u_dest, "wb") as f:
                        f.write(remote_code)
                except Exception:
                    pass

    # Pull auxiliary files required by the new updater
    sync_auxiliary_files(tag, install_dir)

    log("Updater successfully self-upgraded! Relaunching...")
    new_env = os.environ.copy()
    new_env["_BW_UPDATER_SELF_UPGRADED"] = "1"

    if os.name == "nt":
        r = subprocess.run([sys.executable, current_script] + sys.argv[1:], env=new_env, **_sp_hidden_kwargs())
        sys.exit(r.returncode)
    else:
        os.execve(sys.executable, [sys.executable, current_script] + sys.argv[1:], new_env)

    return True

def download(url, dest):
    # Handle local file:// URLs cleanly without relying on external curl/wget flags.
    if isinstance(url, str) and url.startswith("file://"):
        try:
            parsed = urllib.parse.urlparse(url)
            local_path = urllib.request.url2pathname(parsed.path)
            if os.path.isfile(local_path):
                shutil.copy2(local_path, dest)
                return os.path.isfile(dest)
            return False
        except Exception as e:
            err(f"Local file copy failed: {e}")
            return False

    if shutil.which("curl"):
        r = subprocess.run(["curl", "-fsSL", "--retry", "3", url, "-o", dest], capture_output=True, **_sp_hidden_kwargs())
        if r.returncode == 0 and os.path.isfile(dest):
            return True
    if shutil.which("wget"):
        r = subprocess.run(["wget", "-qO", dest, url], capture_output=True, **_sp_hidden_kwargs())
        if r.returncode == 0 and os.path.isfile(dest):
            return True
    if os.name == "nt":
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"Invoke-WebRequest -Uri '{url}' -OutFile '{dest}' -UseBasicParsing"],
            capture_output=True,
            **_sp_hidden_kwargs()
        )
        if r.returncode == 0 and os.path.isfile(dest):
            return True

    # Python fallback (verified TLS first, single unverified retry only on cert failure)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BadWords-Updater/1.0"})
        with _urlopen_with_verified_ssl(req, timeout=30) as resp, open(dest, 'wb') as out:
            shutil.copyfileobj(resp, out)
        return os.path.isfile(dest)
    except Exception as e:
        err(f"Python download failed: {e}")
        return False

def detect_installed_version(install_dir):
    """Detects the currently installed semantic version string, ignoring dynamic helper calls."""
    ver_re = re.compile(r"^\d+\.\d+(?:\.\d+)*[a-zA-Z0-9.\-]*$")

    # Prefer explicit .version marker files shipped by modern v4+ builds
    ver_files = [
        os.path.join(install_dir, ".version"),
        os.path.join(os.path.dirname(os.path.abspath(install_dir)), ".version"),
        os.path.join(install_dir, "config", ".version"),
    ]
    for vf in ver_files:
        if os.path.isfile(vf):
            try:
                with open(vf, "r", encoding="utf-8") as f:
                    val = f.read().strip()
                    if val and ver_re.match(val):
                        return val
            except Exception:
                pass

    candidates = [
        os.path.join(install_dir, "config", "app_constants.py"),
        os.path.join(install_dir, "src", "config", "app_constants.py"),
        os.path.join(install_dir, "config.py"),
        os.path.join(install_dir, "src", "config.py"),
    ]
    assign_re = re.compile(r'^(?:VERSION|APP_VERSION|_DEFAULT_VERSION)\s*=\s*["\']([^"\']+)["\']')
    for c in candidates:
        if os.path.isfile(c):
            try:
                fallback_default = None
                with open(c, "r", encoding="utf-8") as f:
                    for raw_line in f:
                        line = raw_line.strip()
                        m = assign_re.match(line)
                        if m and ver_re.match(m.group(1)):
                            if line.startswith("_DEFAULT_VERSION"):
                                fallback_default = m.group(1)
                            else:
                                return m.group(1)
                if fallback_default:
                    return fallback_default
            except Exception:
                pass

    for fn in ["settings.json", "user.json", "pref.json"]:
        p = os.path.join(install_dir, fn)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                    val = d.get("settings_version") or d.get("version") or d.get("badwords_version")
                    if val and ver_re.match(str(val)):
                        return str(val)
            except Exception:
                pass
    return "3.2.4"

def get_ui_language(install_dir):
    for fn in ["settings.json", "user.json", "pref.json"]:
        p = os.path.join(install_dir, fn)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                    lang = d.get("lang") or d.get("gui_lang")
                    if lang and isinstance(lang, str):
                        code = lang.lower().strip()
                        if code in MIGRATION_TEXTS:
                            return code
            except Exception:
                pass
    try:
        import locale
        loc = locale.getdefaultlocale()[0]
        if loc:
            code = loc[:2].lower()
            if code in MIGRATION_TEXTS:
                return code
    except Exception:
        pass
    return "en"

def is_v4_migration_already_notified(install_dir):
    marker = os.path.join(install_dir, ".v4_migration_notified")
    if os.path.isfile(marker):
        return True
    for fn in ["settings.json", "user.json", "pref.json"]:
        p = os.path.join(install_dir, fn)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                    if d.get("v4_migration_notified") is True:
                        return True
            except Exception:
                pass
    return False

def mark_v4_migration_notified(install_dir):
    try:
        marker = os.path.join(install_dir, ".v4_migration_notified")
        with open(marker, "w", encoding="utf-8") as f:
            f.write("1\n")
    except Exception:
        pass
    for fn in ["settings.json", "user.json"]:
        p = os.path.join(install_dir, fn)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                d["v4_migration_notified"] = True
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(d, f, indent=4)
            except Exception:
                pass

def build_migration_dialog_class():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame
    )

    class V4MigrationDialog(QDialog):
        def __init__(self, lang="en", parent=None):
            super().__init__(parent)
            self.user_choice = "close"
            self.lang = lang if lang in MIGRATION_TEXTS else "en"
            t = MIGRATION_TEXTS[self.lang]

            self.setWindowTitle(t["title"])
            self.setFixedWidth(680)
            self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint | Qt.Dialog)

            self.setStyleSheet("""
                QDialog {
                    background-color: #121212;
                    color: #e6e6e6;
                    font-family: 'Segoe UI', 'Ubuntu', 'Helvetica Neue', sans-serif;
                }
                #MainCard {
                    background-color: #181818;
                    border: 1px solid #282828;
                    border-radius: 12px;
                }
                #BadgeLabel {
                    background-color: #0d2e18;
                    color: #39ff7a;
                    border: 1px solid #1a572d;
                    border-radius: 4px;
                    padding: 4px 10px;
                    font-size: 9pt;
                    font-weight: bold;
                }
                #HeadingLabel {
                    color: #ffffff;
                    font-size: 13.5pt;
                    font-weight: bold;
                }
                #BodyLabel {
                    color: #cccccc;
                    font-size: 10pt;
                    line-height: 1.5;
                }
                QPushButton {
                    border-radius: 6px;
                    padding: 8px 16px;
                    font-size: 9.5pt;
                    font-weight: bold;
                }
                #PrimaryBtn {
                    background-color: #238636;
                    color: #ffffff;
                    border: 1px solid #2ea043;
                }
                #PrimaryBtn:hover {
                    background-color: #2ea043;
                }
                #SecondaryBtn {
                    background-color: #21262d;
                    color: #c9d1d9;
                    border: 1px solid #30363d;
                }
                #SecondaryBtn:hover {
                    background-color: #30363d;
                    color: #ffffff;
                }
                #CloseBtn {
                    background-color: transparent;
                    color: #8b949e;
                    border: none;
                }
                #CloseBtn:hover {
                    color: #ffffff;
                }
            """)

            outer = QVBoxLayout(self)
            outer.setSizeConstraint(QVBoxLayout.SetFixedSize)
            outer.setContentsMargins(20, 20, 20, 20)

            card = QFrame(self)
            card.setObjectName("MainCard")
            card_layout = QVBoxLayout(card)
            card_layout.setSizeConstraint(QVBoxLayout.SetFixedSize)
            card_layout.setContentsMargins(24, 24, 24, 24)
            card_layout.setSpacing(14)

            top_row = QHBoxLayout()
            badge = QLabel(t["badge"])
            badge.setObjectName("BadgeLabel")
            top_row.addWidget(badge)
            top_row.addStretch()

            close_x = QPushButton("X")
            close_x.setObjectName("CloseBtn")
            close_x.setCursor(Qt.PointingHandCursor)
            close_x.clicked.connect(self._on_close)
            top_row.addWidget(close_x)
            card_layout.addLayout(top_row)

            heading = QLabel(t["heading"])
            heading.setObjectName("HeadingLabel")
            heading.setWordWrap(True)
            card_layout.addWidget(heading)

            body = QLabel(t["body"])
            body.setObjectName("BodyLabel")
            body.setWordWrap(True)
            card_layout.addWidget(body)

            card_layout.addSpacing(6)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(10)
            btn_row.addStretch()

            btn_close = QPushButton(t["btn_close"])
            btn_close.setObjectName("SecondaryBtn")
            btn_close.setCursor(Qt.PointingHandCursor)
            btn_close.clicked.connect(self._on_close)
            btn_row.addWidget(btn_close)

            btn_github = QPushButton(t["btn_github"])
            btn_github.setObjectName("PrimaryBtn")
            btn_github.setCursor(Qt.PointingHandCursor)
            btn_github.clicked.connect(self._on_github)
            btn_row.addWidget(btn_github)

            card_layout.addLayout(btn_row)
            outer.addWidget(card)

        def _on_github(self):
            self.user_choice = "github"
            try:
                webbrowser.open("https://github.com/veritus-git/BadWords/releases/latest")
            except Exception:
                pass
            self.accept()

        def _on_close(self):
            self.user_choice = "close"
            self.reject()

    return V4MigrationDialog

def get_migration_dialog_class(install_dir=None):
    """
    Attempts to load V4MigrationDialog from the pulled auxiliary module.
    Falls back to the self-contained build_migration_dialog_class().
    """
    if install_dir:
        src_path = os.path.join(install_dir, "src")
        if os.path.isdir(src_path) and src_path not in sys.path:
            sys.path.insert(0, src_path)
        try:
            from gui.dialogs.v4_migration_dialog import V4MigrationDialog
            return V4MigrationDialog
        except Exception:
            pass
    return build_migration_dialog_class()

def prompt_v4_migration_notice(install_dir, lang="en"):
    """
    Shows the custom PySide6 window informing the user about BadWords 4.0.0.
    Returns: 'github', 'continue', or 'close' (fallback to 'continue' if no GUI).
    """
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        created_app = False
        if app is None:
            app = QApplication([sys.argv[0]])
            created_app = True

        DialogClass = get_migration_dialog_class(install_dir)
        dlg = DialogClass(lang=lang)
        dlg.exec()
        choice = getattr(dlg, "user_choice", "continue")
        if created_app:
            pass
        return choice
    except Exception as e:
        warn(f"Could not display migration window (headless/no display): {e}")
        return "continue"

def detect_nvidia_gpu():
    if os.name == "nt":
        for p in [r"C:\Windows\System32\nvcuda.dll", r"C:\Windows\System32\nvapi64.dll"]:
            if os.path.isfile(p):
                return True
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "try{$g=Get-WmiObject Win32_VideoController -EA Stop "
                 "| Where-Object {$_.Name -like '*NVIDIA*'} "
                 "| Select-Object -First 1; if($g){'1'}else{'0'}}catch{'0'}"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                **_sp_hidden_kwargs()
            )
            return r.stdout.strip() == "1"
        except Exception:
            return False
    else:
        if shutil.which("lspci"):
            try:
                r = subprocess.run(["lspci"], capture_output=True, text=True, encoding="utf-8", errors="replace")
                if "nvidia" in r.stdout.lower():
                    return True
            except Exception:
                pass
        if shutil.which("lshw"):
            try:
                r = subprocess.run(["lshw", "-C", "display"], capture_output=True, text=True, encoding="utf-8", errors="replace")
                if "nvidia" in r.stdout.lower():
                    return True
            except Exception:
                pass
    return False


def _nvidia_driver_major():
    """Returns NVIDIA driver major version int when nvidia-smi responds cleanly, else None."""
    if sys.platform == "darwin":
        return None
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi and os.name == "nt":
        for cand in (
            os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"),
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ):
            if os.path.isfile(cand):
                nvsmi = cand
                break
    if not nvsmi:
        return None
    try:
        r = subprocess.run(
            [nvsmi, "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
            **_sp_hidden_kwargs()
        )
        if r.returncode == 0 and r.stdout:
            first = r.stdout.strip().splitlines()[0].strip()
            m = re.search(r"(\d+)(?:\.\d+)?", first)
            if m:
                return int(m.group(1))
    except Exception:
        pass
    if os.name != "nt" and os.path.isfile("/proc/driver/nvidia/version"):
        try:
            with open("/proc/driver/nvidia/version", "r", encoding="utf-8", errors="ignore") as vf:
                m = re.search(r"Kernel Module\s+(\d+)\.", vf.read())
                if m:
                    return int(m.group(1))
        except Exception:
            pass
    return None


def is_nvidia_cuda_capable() -> bool:
    """Returns True only on non-macOS NVIDIA GPUs with a CUDA-12 compatible driver (>= 525)."""
    if sys.platform == "darwin" or not detect_nvidia_gpu():
        return False
    drv = _nvidia_driver_major()
    if drv is not None:
        return drv >= 525
    if os.name == "nt":
        return os.path.isfile(r"C:\Windows\System32\nvcuda.dll")
    return os.path.exists("/dev/nvidia0") or os.path.exists("/proc/driver/nvidia")


def ensure_windows_vc_redist(install_dir: str = None) -> None:
    """Ensures Microsoft VC++ Runtime has msvcp140.dll >= 14.40.33810.0 on Windows (#011)."""
    if os.name != "nt":
        return
    sync_mod = _load_asr_sync(install_dir)
    if sync_mod is not None and sync_mod.is_windows_vcpp_ready():
        return
    if sync_mod is None:
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        if os.path.isfile(os.path.join(sys32, "vcruntime140.dll")) and os.path.isfile(os.path.join(sys32, "msvcp140.dll")):
            return
    info("Microsoft Visual C++ Runtime is missing or outdated (< 14.40.33810.0); downloading vc_redist.x64.exe...")
    vc_exe = os.path.join(tempfile.gettempdir(), "bw_vc_redist.x64.exe")
    try:
        if download("https://aka.ms/vs/17/release/vc_redist.x64.exe", vc_exe) and os.path.getsize(vc_exe) > 10_000_000:
            res = subprocess.run([vc_exe, "/install", "/passive", "/norestart"], **_sp_hidden_kwargs())
            if res.returncode in (0, 1638, 3010):
                info("Microsoft Visual C++ Runtime updated successfully.")
            else:
                warn(f"VC++ Runtime installer exited with code {res.returncode} (continuing).")
    except Exception as exc:
        warn(f"Non-fatal VC++ Runtime update notice: {exc}")
    finally:
        try:
            if os.path.isfile(vc_exe):
                os.remove(vc_exe)
        except Exception:
            pass


def get_resolve_script_dirs():
    paths = []
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            paths.append(os.path.join(appdata, "Blackmagic Design", "DaVinci Resolve", "Support", "Fusion", "Scripts", "Utility"))
            paths.append(os.path.join(appdata, "Blackmagic Design", "DaVinci Resolve", "Fusion", "Scripts", "Utility"))
        progdata = os.environ.get("PROGRAMDATA", "")
        if progdata:
            paths.append(os.path.join(progdata, "Blackmagic Design", "DaVinci Resolve", "Support", "Fusion", "Scripts", "Utility"))
            paths.append(os.path.join(progdata, "Blackmagic Design", "DaVinci Resolve", "Fusion", "Scripts", "Utility"))
    elif sys.platform == "darwin":
        home = os.path.expanduser("~")
        paths.append(os.path.join(home, "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve", "Fusion", "Scripts", "Utility"))
        std_app_exists = (
            os.path.isdir("/Applications/DaVinci Resolve/DaVinci Resolve.app")
            or os.path.isdir("/Applications/DaVinci Resolve Studio/DaVinci Resolve.app")
        )
        has_mas_receipt = os.path.isdir("/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/_MASReceipt")
        if (not std_app_exists) or has_mas_receipt:
            for bid in (
                "com.blackmagic-design.DaVinciResolveAppStore",
                "com.blackmagic-design.DaVinciResolveLite",
                "com.blackmagic-design.DaVinciResolve",
            ):
                c_base = os.path.join(
                    home, "Library", "Containers", bid,
                    "Data", "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve",
                )
                if os.path.isdir(c_base):
                    paths.append(os.path.join(c_base, "Fusion", "Scripts", "Utility"))
        paths.append("/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility")
    else:
        home = os.path.expanduser("~")
        paths.append(os.path.join(home, ".local", "share", "DaVinciResolve", "Fusion", "Scripts", "Utility"))
        paths.append(os.path.join(home, ".var", "app", "com.blackmagicdesign.resolve", "data", "DaVinciResolve", "Fusion", "Scripts", "Utility"))

    unique = []
    for p in paths:
        if p and p not in unique:
            unique.append(p)
    return unique

def deploy_davinci_wrappers(install_dir):
    tmpl_path = None
    for cand in (
        os.path.join(install_dir, "setupfiles", "resolve_wrapper_template.py"),
        os.path.join(os.path.dirname(install_dir), "setupfiles", "resolve_wrapper_template.py"),
        os.path.join(install_dir, "resolve_wrapper_template.py"),
    ):
        if os.path.isfile(cand):
            tmpl_path = cand
            break

    bridge_lua_path = None
    for cand in (
        os.path.join(install_dir, "setupfiles", "BadWords Bridge.lua"),
        os.path.join(os.path.dirname(install_dir), "setupfiles", "BadWords Bridge.lua"),
        os.path.join(install_dir, "BadWords Bridge.lua"),
    ):
        if os.path.isfile(cand):
            bridge_lua_path = cand
            break

    script_dirs = get_resolve_script_dirs()

    if not tmpl_path:
        warn("resolve_wrapper_template.py not found; DaVinci wrapper will be synced on next launch.")
    else:
        try:
            with open(tmpl_path, "r", encoding="utf-8") as f:
                tmpl = f.read()
            wrapper_content = tmpl.replace("__BADWORDS_INSTALL_DIR__", install_dir.replace("\\", "/"))
            count = 0
            for sd in script_dirs:
                w_path = os.path.join(sd, "BadWords.py")
                if not os.path.isfile(w_path):
                    continue
                try:
                    with open(w_path, "w", encoding="utf-8") as f:
                        f.write(wrapper_content)
                    if os.name != "nt":
                        os.chmod(w_path, 0o755)
                    count += 1
                except Exception as e:
                    warn(f"Could not update DaVinci wrapper at {w_path}: {e}")
            if count > 0:
                info(f"DaVinci Resolve script wrapper updated in {count} locations.")
        except Exception as e:
            warn(f"Failed to read resolve_wrapper_template.py: {e}")

    # Refresh BadWords Bridge.lua ONLY where it already exists (DaVinci Resolve Free 21.1+);
    # never plant it on Studio setups where it was not installed.
    if bridge_lua_path:
        lua_count = 0
        for sd in script_dirs:
            b_dest = os.path.join(sd, "BadWords Bridge.lua")
            if not os.path.isfile(b_dest):
                continue
            try:
                shutil.copy2(bridge_lua_path, b_dest)
                lua_count += 1
            except Exception as e:
                warn(f"Could not update BadWords Bridge.lua at {b_dest}: {e}")
        if lua_count > 0:
            info(f"DaVinci Resolve BadWords Bridge.lua updated in {lua_count} locations.")

def ensure_ffmpeg(bin_dir):
    ffmpeg_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    ffmpeg_path = os.path.join(bin_dir, ffmpeg_name)
    if os.path.isfile(ffmpeg_path):
        return True

    sys_ff = shutil.which("ffmpeg")
    if sys_ff and os.path.isfile(sys_ff):
        try:
            shutil.copy2(sys_ff, ffmpeg_path)
            if os.name != "nt":
                os.chmod(ffmpeg_path, 0o755)
            info(f"Copied system FFmpeg from {sys_ff}")
            return True
        except Exception as e:
            warn(f"Failed to copy system FFmpeg: {e}")

    info("Downloading portable FFmpeg...")
    try:
        if os.name == "nt":
            url = "https://github.com/GyanD/codexffmpeg/releases/download/7.1.1/ffmpeg-7.1.1-essentials_build.zip"
            zip_tmp = os.path.join(bin_dir, "ff_tmp.zip")
            if download(url, zip_tmp):
                import zipfile
                with zipfile.ZipFile(zip_tmp, 'r') as zf:
                    for m in zf.namelist():
                        if os.path.basename(m) in ("ffmpeg.exe", "ffprobe.exe"):
                            data = zf.read(m)
                            with open(os.path.join(bin_dir, os.path.basename(m)), "wb") as out:
                                out.write(data)
                try: os.remove(zip_tmp)
                except Exception: pass
                return os.path.isfile(ffmpeg_path)
    except Exception as e:
        warn(f"Portable FFmpeg download notice: {e}")
    return False

def build_badwords_exe_candidate_urls(rel_tag: str = "") -> list:
    """Builds ordered candidate download URLs for BadWords.exe (bare tag, v-prefixed, latest)."""
    urls = []
    clean = str(rel_tag or "").strip().lstrip("vV")
    if clean and clean[0].isdigit():
        urls.append(f"https://github.com/veritus-git/BadWords/releases/download/{clean}/BadWords.exe")
        urls.append(f"https://github.com/veritus-git/BadWords/releases/download/v{clean}/BadWords.exe")
    urls.append("https://github.com/veritus-git/BadWords/releases/latest/download/BadWords.exe")
    return urls


def ensure_windows_launcher_exe(install_dir: str, rel_tag: str = "") -> bool:
    """Atomically refreshes BadWords.exe on Windows without deleting the existing binary on failure/lock."""
    if os.name != "nt":
        return False
    launcher_exe = os.path.join(install_dir, "BadWords.exe")
    setup_cand = os.path.join(install_dir, "setupfiles", "windows", "BadWords.exe")
    if os.path.isfile(setup_cand) and os.path.getsize(setup_cand) > 10000:
        try:
            shutil.copy2(setup_cand, launcher_exe)
            return True
        except Exception:
            pass

    tmp_exe = os.path.join(install_dir, "BadWords.exe.tmp")
    for dl_url in build_badwords_exe_candidate_urls(rel_tag):
        try:
            if os.path.isfile(tmp_exe):
                os.remove(tmp_exe)
            if download(dl_url, tmp_exe) and os.path.isfile(tmp_exe) and os.path.getsize(tmp_exe) > 10000:
                os.replace(tmp_exe, launcher_exe)
                info(f"Updated native Windows launcher BadWords.exe from {dl_url}")
                return True
        except PermissionError:
            warn("BadWords.exe is currently in use by running process; keeping existing launcher.")
            break
        except Exception:
            pass
        finally:
            if os.path.isfile(tmp_exe):
                try:
                    os.remove(tmp_exe)
                except Exception:
                    pass
    return os.path.isfile(launcher_exe)


def ensure_linux_local_bin_entry(install_dir: str, local_bin_dir: str = None) -> bool:
    """
    Ensures ~/.local/bin/badwords is never a dangling symlink after an in-place update:
    symlinks to install_dir/BadWords if present, otherwise writes a clean POSIX #!/bin/sh wrapper.
    """
    if local_bin_dir is None:
        local_bin_dir = os.path.join(os.path.expanduser("~"), ".local", "bin")
    if not os.path.isdir(local_bin_dir):
        return False

    bin_entry = os.path.join(local_bin_dir, "badwords")
    if os.path.islink(bin_entry) or os.path.exists(bin_entry):
        try:
            os.unlink(bin_entry)
        except Exception:
            pass

    launcher_bin = os.path.join(install_dir, "BadWords")
    if os.path.isfile(launcher_bin) and os.path.getsize(launcher_bin) > 0:
        try:
            os.symlink(launcher_bin, bin_entry)
            return True
        except Exception:
            return False

    py_bin = os.path.join(install_dir, "venv", "bin", "python3")
    if not os.path.isfile(py_bin):
        py_bin = os.path.join(install_dir, "venv", "bin", "python")
    main_py = os.path.join(install_dir, "src", "main.py")
    if not os.path.isfile(main_py):
        main_py = os.path.join(install_dir, "main.py")

    py_esc = py_bin.replace('"', '\\"')
    main_esc = main_py.replace('"', '\\"')
    wrapper = f'#!/bin/sh\nexec "{py_esc}" "{main_esc}" "$@"\n'
    try:
        with open(bin_entry, "w", encoding="utf-8") as f:
            f.write(wrapper)
        os.chmod(bin_entry, 0o755)
        return True
    except Exception:
        return False


def _is_windows_smart_app_control_enabled() -> bool:
    """Returns True if Windows 11 Smart App Control is enforced (VerifiedAndReputablePolicyState == 1)."""
    if os.name != "nt":
        return False
    if os.environ.get("BADWORDS_NO_NATIVE_LAUNCHER", "").strip().lower() in ("1", "true", "yes"):
        return True
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\CI\Policy",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")
            return int(val) == 1
    except Exception:
        return False


def refresh_os_launchers_and_shortcuts(install_dir, rel_tag: str = ""):
    info("Refreshing native launchers and system shortcuts...")
    if os.name == "nt":
        if _is_windows_smart_app_control_enabled():
            info("Smart App Control detected: skipping unsigned BadWords.exe refresh.")
        else:
            ensure_windows_launcher_exe(install_dir, rel_tag=rel_tag)
    try:
        sys.path.insert(0, install_dir)
        sys.path.insert(0, os.path.join(install_dir, "setupfiles"))

        try:
            from setupfiles.setup import _create_os_shortcuts
            _create_os_shortcuts(install_dir, create_desktop=True, create_menu=True)
            info("OS shortcuts refreshed successfully.")
        except Exception as e:
            warn(f"Shortcuts refresh notice: {e}")
    except Exception as e:
        warn(f"Integration refresh notice: {e}")
    if sys.platform.startswith("linux"):
        ensure_linux_local_bin_entry(install_dir)

def get_pending_update_dir(install_dir: str) -> str:
    """Returns pending update directory inside install_dir (isolated under .dev_workspace for git repos)."""
    base = os.path.abspath(install_dir)
    if is_dev_git_repo(base):
        return os.path.join(base, ".dev_workspace", "temp", "pending_update")
    return os.path.join(base, "temp", "pending_update")


def write_json_atomic(path: str, payload: dict) -> None:
    """Atomically writes JSON using temp file + fsync + os.replace."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def cleanup_stale_pip_temp_dirs(venv_dir: str) -> list:
    """
    Removes orphaned Windows/pip '~*' temp directories and files (e.g. ~umpy, ~umpy.libs
    left behind by crash #035) inside venv site-packages before running pip upgrades.
    """
    removed = []
    if not venv_dir or not os.path.isdir(venv_dir):
        return removed

    site_pkg_dirs = []
    win_sp = os.path.join(venv_dir, "Lib", "site-packages")
    if os.path.isdir(win_sp):
        site_pkg_dirs.append(win_sp)
    posix_lib = os.path.join(venv_dir, "lib")
    if os.path.isdir(posix_lib):
        try:
            for entry in os.listdir(posix_lib):
                if entry.startswith("python"):
                    cand = os.path.join(posix_lib, entry, "site-packages")
                    if os.path.isdir(cand):
                        site_pkg_dirs.append(cand)
        except Exception:
            pass

    for sp_dir in site_pkg_dirs:
        try:
            entries = list(os.listdir(sp_dir))
        except Exception:
            continue
        for name in entries:
            if not name.startswith("~"):
                continue
            target = os.path.join(sp_dir, name)
            try:
                if os.path.islink(target) or os.path.isfile(target):
                    os.remove(target)
                    removed.append(target)
                elif os.path.isdir(target):
                    shutil.rmtree(target, ignore_errors=False)
                    removed.append(target)
            except Exception as exc:
                warn(f"Could not remove stale pip temp entry {target}: {exc}")
    if removed:
        info(f"Cleaned {len(removed)} orphaned pip temp entries (e.g. ~umpy) from site-packages.")
    return removed


def is_pid_alive(pid: int) -> bool:
    """Cross-platform check whether process PID is currently alive."""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False
    # Treat Linux zombie/dead processes (not yet reaped by parent) as exited.
    stat_path = f"/proc/{pid}/stat"
    if os.path.isfile(stat_path):
        try:
            with open(stat_path, "r", encoding="utf-8", errors="ignore") as sf:
                raw = sf.read()
            rparen = raw.rfind(")")
            if rparen != -1:
                rest = raw[rparen + 1:].lstrip()
                if rest and rest[0] in ("Z", "X"):
                    return False
        except Exception:
            pass
    elif sys.platform == "darwin" or not os.path.isdir("/proc"):
        # On macOS/BSD (no /proc), an exited child not yet reaped is a zombie ('Z')
        # and os.kill(pid, 0) still returns 0.
        try:
            res = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(pid)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2.0,
            )
            st = (res.stdout or "").strip()
            if res.returncode == 0 and (not st or st.startswith("Z")):
                return False
            if res.returncode == 1 and not st and not (res.stderr or "").strip():
                return False
        except Exception:
            pass
    return True


def wait_for_pid_exit(pid: int, timeout_s: float = 30.0) -> bool:
    """
    Waits until process `pid` exits, returning True once exited or False on timeout.
    # INVARIANT (Point 21): Never swap live files or run pip while main BadWords PID is alive.
    """
    try:
        pid = int(pid)
    except Exception:
        return True
    if pid <= 0 or pid == os.getpid():
        return True

    timeout_f = max(0.0, float(timeout_s))
    if os.name == "nt":
        try:
            import ctypes
            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            WAIT_OBJECT_0 = 0
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return True
            try:
                rc = kernel32.WaitForSingleObject(handle, int(timeout_f * 1000))
                if rc == WAIT_OBJECT_0:
                    return True
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) != STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            pass

    deadline = time.monotonic() + timeout_f
    while True:
        if not is_pid_alive(pid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def acquire_update_lock(pending_dir: str):
    """Acquires an exclusive PID-aware lockfile inside pending_dir; returns lock_path or None."""
    os.makedirs(pending_dir, exist_ok=True)
    lock_path = os.path.join(pending_dir, PENDING_UPDATE_LOCK_FILENAME)
    payload = json.dumps({"pid": os.getpid(), "created_at": time.time()}).encode("utf-8")

    for _ in range(2):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            return lock_path
        except FileExistsError:
            holder_pid = 0
            try:
                with open(lock_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict):
                    holder_pid = int(data.get("pid") or 0)
            except Exception:
                holder_pid = 0
            if holder_pid > 0 and holder_pid != os.getpid() and is_pid_alive(holder_pid):
                return None
            # Stale lock from a dead process; remove and retry once.
            try:
                os.remove(lock_path)
            except Exception:
                return None
        except Exception:
            return None
    return None


def release_update_lock(lock_path: str) -> None:
    if lock_path and os.path.isfile(lock_path):
        try:
            os.remove(lock_path)
        except Exception:
            pass


def backup_whitelisted_code(install_dir: str, backup_dir: str) -> list:
    """
    Copies existing whitelisted BadWords code/asset entries into backup_dir before
    cleaning/replacing live files so failures can roll back cleanly.
    """
    abs_dir = os.path.abspath(install_dir)
    if os.path.isdir(backup_dir):
        shutil.rmtree(backup_dir, ignore_errors=True)
    os.makedirs(backup_dir, exist_ok=True)
    backed_up = []

    for subdir in WHITELIST_APP_SUBDIRS:
        if subdir == "__pycache__":
            continue
        src_p = os.path.join(abs_dir, subdir)
        if os.path.isdir(src_p) and not os.path.islink(src_p):
            dst_p = os.path.join(backup_dir, subdir)
            shutil.copytree(
                src_p,
                dst_p,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                dirs_exist_ok=True,
            )
            backed_up.append(("dir", subdir))

    for fname in WHITELIST_APP_ROOT_FILES:
        src_p = os.path.join(abs_dir, fname)
        if os.path.isfile(src_p) and not os.path.islink(src_p):
            shutil.copy2(src_p, os.path.join(backup_dir, fname))
            backed_up.append(("file", fname))

    return backed_up


def restore_whitelisted_code(install_dir: str, backup_dir: str, backed_up: list) -> bool:
    """Restores previously backed-up whitelisted dirs/files into install_dir on rollback."""
    # INVARIANT (Point 21): Best-effort rollback restores every backed-up entry so a failed
    # deploy never leaves the user with a half-deleted BadWords installation.
    abs_dir = os.path.abspath(install_dir)
    if not backup_dir or not os.path.isdir(backup_dir):
        return False
    ok = True
    for kind, rel_name in (backed_up or ()):
        bak_p = os.path.join(backup_dir, rel_name)
        dst_p = os.path.join(abs_dir, rel_name)
        try:
            if kind == "dir" and os.path.isdir(bak_p):
                if os.path.isdir(dst_p) and not os.path.islink(dst_p):
                    shutil.rmtree(dst_p, ignore_errors=True)
                shutil.copytree(bak_p, dst_p, dirs_exist_ok=True)
            elif kind == "file" and os.path.isfile(bak_p):
                shutil.copy2(bak_p, dst_p)
        except Exception as exc:
            warn(f"Rollback notice for {rel_name}: {exc}")
            ok = False
    return ok


def _find_extracted_root(extract_dir: str):
    if not extract_dir or not os.path.isdir(extract_dir):
        return None
    top_dirs = [
        d for d in os.listdir(extract_dir)
        if os.path.isdir(os.path.join(extract_dir, d)) and d not in ("__MACOSX",)
    ]
    for r in [extract_dir] + [os.path.join(extract_dir, d) for d in top_dirs]:
        if os.path.isdir(os.path.join(r, "src")) and os.path.isfile(os.path.join(r, "src", "main.py")):
            return r
    return None


def _deploy_extracted_tree(install_dir: str, extracted_root: str, cur_script: str, backup_dir: str = None):
    """
    Cleans whitelisted live code and deploys src/, assets/, setupfiles/ from extracted_root.
    If backup_dir is provided, backs up existing code first and rolls back automatically on error.
    Returns (ok, error_message).
    """
    source_path = os.path.join(extracted_root, "src")
    assets_path = os.path.join(extracted_root, "assets")
    setupfiles_path = os.path.join(extracted_root, "setupfiles")

    if not os.path.isfile(os.path.join(source_path, "main.py")):
        return (False, "src/main.py not found in extracted update payload.")

    backed_up = []
    if backup_dir:
        try:
            backed_up = backup_whitelisted_code(install_dir, backup_dir)
        except Exception as exc:
            return (False, f"Backup before deploy failed: {exc}")

    info("Cleaning whitelisted application code (preserving launchers, settings, models, saves, temp & user files)...")
    clean_res = clean_badwords_code_whitelist(install_dir, cur_script=cur_script)
    if not clean_res.get("cleaned"):
        if backup_dir and backed_up:
            restore_whitelisted_code(install_dir, backup_dir, backed_up)
        return (False, f"Safety abort during cleanup ({clean_res.get('reason')}); preserving existing files.")

    # Clean previous logs on every update so logs start fresh (gracefully ignore locked open logs on Windows)
    for _log_name in ["badwords_debug.log", "badwords.log", "badwords_setup.log", "setup.log"]:
        _lf = os.path.join(install_dir, _log_name)
        if os.path.isfile(_lf):
            try:
                os.remove(_lf)
            except PermissionError:
                pass
            except Exception:
                pass

    info("Deploying fresh application files...")
    try:
        if os.path.isdir(source_path):
            shutil.copytree(source_path, install_dir, dirs_exist_ok=True)
        if os.path.isdir(assets_path):
            dest_assets = os.path.join(install_dir, "assets")
            shutil.copytree(assets_path, dest_assets, dirs_exist_ok=True)
        if os.path.isdir(setupfiles_path):
            dst_setupfiles = os.path.join(install_dir, "setupfiles")
            shutil.copytree(setupfiles_path, dst_setupfiles, dirs_exist_ok=True)
            up_py = os.path.join(setupfiles_path, "updater.py")
            if os.path.isfile(up_py):
                try:
                    shutil.copy2(up_py, os.path.join(install_dir, "updater.py"))
                except Exception as e:
                    warn(f"Could not overwrite root updater.py while running: {e}")
    except Exception as exc:
        err(f"Deployment failed ({exc}); rolling back previous application files...")
        if backup_dir and backed_up:
            restore_whitelisted_code(install_dir, backup_dir, backed_up)
        return (False, str(exc))

    log("Application files deployed cleanly.")
    return (True, "")


def _relaunch_badwords(install_dir: str) -> bool:
    """Spawns BadWords standalone detached after --apply-staged completes."""
    if os.environ.get("BADWORDS_EMBEDDED") == "1":
        return False
    abs_dir = os.path.abspath(install_dir)
    main_py = os.path.join(abs_dir, "main.py")
    if not os.path.isfile(main_py):
        main_py = os.path.join(abs_dir, "src", "main.py")

    popen_kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "cwd": abs_dir,
    }
    cmd = None
    if os.name == "nt":
        exe_path = os.path.join(abs_dir, "BadWords.exe")
        if os.path.isfile(exe_path) and not _is_windows_smart_app_control_enabled():
            cmd = [exe_path]
        else:
            pyw = os.path.join(abs_dir, "venv", "Scripts", "pythonw.exe")
            if not os.path.isfile(pyw):
                pyw = os.path.join(abs_dir, "venv", "Scripts", "python.exe")
            if os.path.isfile(pyw) and os.path.isfile(main_py):
                cmd = [pyw, main_py]
        detached_flag = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        new_group_flag = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        no_win_flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        popen_kwargs["creationflags"] = detached_flag | new_group_flag | no_win_flag
    elif sys.platform == "darwin":
        app_bundle = os.path.join(abs_dir, "BadWords.app")
        if os.path.isdir(app_bundle):
            cmd = ["open", "-n", app_bundle]
        else:
            py_bin = os.path.join(abs_dir, "venv", "bin", "python3")
            if os.path.isfile(py_bin) and os.path.isfile(main_py):
                cmd = [py_bin, main_py]
        popen_kwargs["start_new_session"] = True
    else:
        launcher_bin = os.path.join(abs_dir, "BadWords")
        if os.path.isfile(launcher_bin) and os.access(launcher_bin, os.X_OK):
            cmd = [launcher_bin]
        else:
            py_bin = os.path.join(abs_dir, "venv", "bin", "python3")
            if not os.path.isfile(py_bin):
                py_bin = os.path.join(abs_dir, "venv", "bin", "python")
            if os.path.isfile(py_bin) and os.path.isfile(main_py):
                cmd = [py_bin, main_py]
        popen_kwargs["start_new_session"] = True

    if not cmd:
        return False
    try:
        subprocess.Popen(cmd, **popen_kwargs)
        info(f"Relaunched BadWords: {cmd[0]}")
        return True
    except Exception as exc:
        warn(f"Could not relaunch BadWords automatically: {exc}")
        return False


def _resolve_target_release(args):
    if getattr(args, "version", None) and args.version.strip():
        rel_tag = args.version.strip()
        zip_url = f"https://github.com/veritus-git/BadWords/archive/refs/tags/{rel_tag}.zip"
        source_repo = "GitHub Tag"
        info(f"Target version explicitly requested: {rel_tag}")
        return rel_tag, zip_url, source_repo
    info("Checking latest release for BadWords update...")
    rel_tag, zip_url, source_repo = get_latest_release()
    if not rel_tag or not zip_url:
        warn("Could not determine latest release from GitHub/GitLab releases, falling back to latest tag...")
        rel_tag, zip_url, source_repo = get_latest_tag()
    return rel_tag, zip_url, source_repo


def _download_and_extract_release(rel_tag: str, zip_url: str, source_repo: str, extract_dir: str):
    os.makedirs(extract_dir, exist_ok=True)
    zip_path = os.path.join(extract_dir, "repo.zip")
    info(f"Downloading source release from {source_repo}...")
    dl_ok = download(zip_url, zip_path)
    if not dl_ok:
        for a_url in build_candidate_tag_urls(rel_tag):
            if a_url == zip_url:
                continue
            info(f"Retrying download using candidate URL: {a_url}")
            if download(a_url, zip_path):
                dl_ok = True
                break
    if not dl_ok:
        err("Download failed.")
        return None

    info("Extracting...")
    import zipfile
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)
    except Exception as e:
        err(f"Extraction failed: {e}")
        return None

    extracted_root = _find_extracted_root(extract_dir)
    if not extracted_root:
        err("Extraction failed - src/main.py not found in archive.")
        return None
    return extracted_root


def _run_post_deploy_tasks(install_dir: str, rel_tag: str, current_ver_str: str, curr_tuple, target_tuple, args) -> None:
    clean_tag = rel_tag.lstrip("vV")
    try:
        with open(os.path.join(install_dir, ".version"), "w", encoding="utf-8") as f:
            f.write(f"{clean_tag}\n")
    except Exception as e:
        warn(f"Could not stamp .version file: {e}")

    # Remove stale bytecode caches
    info("Cleaning stale bytecode caches...")
    for root, dirs, files in os.walk(install_dir):
        if "venv" in root:
            continue
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)
        for f in files:
            if f.endswith(".pyc") or f.endswith(".pyo"):
                try:
                    os.remove(os.path.join(root, f))
                except Exception:
                    pass

    # Clean legacy v3 root files
    legacy_v3_files = [
        "BadWords_Launcher.py", "transcribe.py", "timeline.py", "silence.py",
        "audio.py", "BadWords.lua", "Badwords.py", "BadWords (Linux).py",
        "BadWords (Mac).py", "BadWords (macOS).py", "BadWords (Windows).py",
        "config.py", "gui.py", "interface.py", "whisper_net.py"
    ]
    for leg in legacy_v3_files:
        leg_p = os.path.join(install_dir, leg)
        if os.path.isfile(leg_p):
            try:
                os.remove(leg_p)
            except Exception:
                pass

    # Pip upgrades & venv integrity check
    venv_dir = os.path.join(install_dir, "venv")
    if os.name == "nt":
        venv_py = os.path.join(venv_dir, "Scripts", "python.exe")
    else:
        venv_py = os.path.join(venv_dir, "bin", "python3")
        if not os.path.isfile(venv_py):
            venv_py = os.path.join(venv_dir, "bin", "python")

    # Clean orphaned Windows pip ~* temp dirs (e.g. ~umpy, ~umpy.libs from #035) before pip runs
    cleanup_stale_pip_temp_dirs(venv_dir)

    is_apple_silicon = is_apple_silicon_host()
    has_nvidia_cuda = is_nvidia_cuda_capable()
    include_fw = bool(has_nvidia_cuda or not is_apple_silicon)

    if os.name == "nt":
        ensure_windows_vc_redist(install_dir)

    if os.path.isfile(venv_py):
        is_v4_to_v4 = (curr_tuple[0] >= 4 and target_tuple[0] >= 4)
        probe_before = (
            _probe_venv_imports(venv_py, include_nvidia=has_nvidia_cuda, include_faster_whisper=include_fw)
            if os.path.isfile(venv_py)
            else {}
        )
        pyside_already_ok = bool(probe_before.get("PySide6"))
        pyside_spec = _pyside6_pkg_spec()

        info("Upgrading pip, setuptools & wheel...")
        subprocess.run([venv_py, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel", "--quiet"], capture_output=True, **_sp_hidden_kwargs())

        info("Checking for legacy PyTorch installation...")
        torch_check = subprocess.run([venv_py, "-m", "pip", "show", "torch"], capture_output=True, **_sp_hidden_kwargs())
        if torch_check.returncode == 0:
            info("Uninstalling legacy PyTorch to save disk space...")
            subprocess.run([venv_py, "-m", "pip", "uninstall", "-y", "torch", "torchaudio"], capture_output=True, **_sp_hidden_kwargs())

        pkg_plan = _resolve_updater_packages(
            is_v4_to_v4,
            pyside_already_ok,
            has_nvidia_cuda,
            is_apple_silicon=is_apple_silicon,
            pyside_spec=pyside_spec,
        )
        remove_pkgs = pkg_plan["remove"]
        upgrade_pkgs = pkg_plan["upgrade"]

        if remove_pkgs:
            info("No CUDA-capable NVIDIA GPU detected; removing legacy NVIDIA CUDA packages if present...")
            un = subprocess.run(
                [venv_py, "-m", "pip", "uninstall", "-y"] + remove_pkgs,
                capture_output=True, text=True, encoding="utf-8", errors="replace", **_sp_hidden_kwargs()
            )
            if un.returncode != 0 and un.stderr:
                warn(f"Non-fatal cleanup notice while removing legacy packages: {un.stderr.strip()[-240:]}")

        if is_v4_to_v4 and pyside_already_ok:
            info("PySide6 is already working in venv; skipping live PySide6 upgrade to prevent Windows DLL locks.")

        info(f"Checking/upgrading ASR v2 and core dependencies ({', '.join(upgrade_pkgs)})...")
        r = subprocess.run([venv_py, "-m", "pip", "install", "--upgrade"] + upgrade_pkgs,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", **_sp_hidden_kwargs())
        for line in r.stdout.splitlines():
            if "Requirement already" not in line:
                info(line)
        if r.stderr:
            for line in r.stderr.splitlines():
                lower_line = line.lower()
                if "access is denied" in lower_line or "permissionerror" in lower_line or "used by another process" in lower_line:
                    warn(f"Live file lock notice during pip upgrade (non-fatal): {line}")
                elif "WARNING" in line or "ERROR" in line:
                    warn(line)

        if has_nvidia_cuda:
            info("NVIDIA CUDA-capable GPU detected. Installing/upgrading CUDA 12 packages...")
            subprocess.run([venv_py, "-m", "pip", "install", "--upgrade", "nvidia-cublas-cu12", "nvidia-cudnn-cu12"], capture_output=True, **_sp_hidden_kwargs())
            info("CUDA 12 acceleration libraries ready.")

        if is_apple_silicon:
            info("Apple Silicon detected. Installing/upgrading the Apple GPU engine (MLX)...")
            r1 = subprocess.run([venv_py, "-m", "pip", "install", "--upgrade", "--no-deps", "mlx-whisper"], capture_output=True, **_sp_hidden_kwargs())
            r2 = subprocess.run([venv_py, "-m", "pip", "install", "--upgrade", "mlx", "numba", "scipy", "tiktoken",
                                 "more-itertools", "tqdm", "huggingface_hub"], capture_output=True, **_sp_hidden_kwargs())
            if r1.returncode == 0 and r2.returncode == 0:
                info("Apple GPU engine ready.")
            else:
                warn("Apple GPU engine could not be installed. Transcription will use the CPU.")

        info("Verifying Python packages integrity...")
        probe_after = (
            _probe_venv_imports(venv_py, include_nvidia=has_nvidia_cuda, include_faster_whisper=include_fw)
            if os.path.isfile(venv_py)
            else {}
        )
        failed_pkgs = [pkg for pkg, ok in probe_after.items() if not ok]
        if failed_pkgs:
            warn(f"Integrity check notice for {failed_pkgs}. Attempting targeted repair...")
            if "PySide6" in failed_pkgs and sys.platform == "darwin":
                qt_probe = subprocess.run(
                    [venv_py, "-c", "import PySide6.QtCore, PySide6.QtWidgets"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", **_sp_hidden_kwargs()
                )
                qt_err = (qt_probe.stderr or qt_probe.stdout or "").lower()
                if "symbol not found" in qt_err or "_os_sync_wait_on_address" in qt_err or "built for macos" in qt_err:
                    subprocess.run(
                        [venv_py, "-m", "pip", "uninstall", "-y", "PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6"],
                        capture_output=True, text=True, encoding="utf-8", errors="replace", **_sp_hidden_kwargs()
                    )
                    pyside_spec = "PySide6<6.10"
            pip_retry = [
                "faster-whisper" if p == "faster-whisper"
                else ("av<19" if p == "av<19"
                      else (pyside_spec if p == "PySide6" else p))
                for p in failed_pkgs
            ]
            rep = subprocess.run(
                [venv_py, "-m", "pip", "install", "--upgrade", "--force-reinstall"] + pip_retry,
                capture_output=True, text=True, encoding="utf-8", errors="replace", **_sp_hidden_kwargs()
            )
            if rep.returncode != 0:
                warn(f"Targeted repair notice (non-fatal if locked by running app): {rep.stderr.strip()[-300:] if rep.stderr else 'unknown'}")
            else:
                info("Auto-repair completed.")

        log("Python packages verified and ready.")
    else:
        warn("venv pip not found - skipping package upgrade.")

    # FFmpeg + external whisper.cpp Vulkan runtime (VulkanGpu ONLY, NEVER StandardCpu)
    bin_dir = os.path.join(install_dir, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    ensure_ffmpeg(bin_dir)

    has_vulkan = False
    if not has_nvidia_cuda and sys.platform != "darwin":
        try:
            if install_dir not in sys.path:
                sys.path.insert(0, install_dir)
            from startup.self_heal import _has_vulkan_adapter, ensure_whisper_server_binary
            if _has_vulkan_adapter():
                has_vulkan = True
                info("Modern dedicated Vulkan GPU (>= 6 GB VRAM) detected. Ensuring whisper-server Vulkan runtime...")
                if ensure_whisper_server_binary(install_dir):
                    info("External whisper-server Vulkan runtime ready.")
                else:
                    warn("Could not download external whisper-server during update (startup guard will retry if needed).")
            else:
                info("StandardCpu / integrated GPU detected; using lightweight Faster-Whisper CPU int8 (skipping whisper-server Vulkan).")
        except Exception as wcpp_exc:
            warn(f"Non-fatal whisper-server update notice: {wcpp_exc}")

    hw_tier = (
        "NvidiaCuda" if has_nvidia_cuda
        else ("AppleSilicon" if is_apple_silicon
              else ("VulkanGpu" if has_vulkan else "StandardCpu"))
    )

    # Refresh libs symlink
    info("Refreshing libs symlink...")
    libs_link = os.path.join(install_dir, "libs")
    lib_root = os.path.join(venv_dir, "Lib" if os.name == "nt" else "lib")
    site_pkgs = None
    if os.path.isdir(lib_root):
        for root, dirs, _ in os.walk(lib_root):
            if "site-packages" in dirs:
                site_pkgs = os.path.join(root, "site-packages")
                break

    if site_pkgs:
        if os.path.islink(libs_link) or os.path.isdir(libs_link):
            try:
                os.remove(libs_link)
            except Exception:
                shutil.rmtree(libs_link, ignore_errors=True)

        if os.name == "nt":
            subprocess.run(f'mklink /J "{libs_link}" "{site_pkgs}"', shell=True, capture_output=True, **_sp_hidden_kwargs())
        else:
            try:
                os.symlink(site_pkgs, libs_link, target_is_directory=True)
            except Exception:
                pass

    # Update DaVinci Resolve wrappers (BadWords.py + existing BadWords Bridge.lua)
    deploy_davinci_wrappers(install_dir)

    # ASR v2 orphaned model cleanup & pre-download
    asr_sync_py = os.path.join(install_dir, "setupfiles", "asr_sync.py")
    if os.path.isfile(asr_sync_py) and os.path.isfile(venv_py):
        sync_env = os.environ.copy()
        sync_env["PYTHONUTF8"] = "1"
        sync_env["PYTHONIOENCODING"] = "utf-8"
        sync_env["PYTHONUNBUFFERED"] = "1"
        try:
            sync_r = subprocess.run(
                [venv_py, asr_sync_py, "--install-dir", install_dir, "--tier", hw_tier, "--prev-version", current_ver_str or "", "--mode", "sync", "--skip-pip"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=sync_env, timeout=120, **_sp_hidden_kwargs()
            )
            for ln in (sync_r.stdout or "").splitlines():
                if ln.strip():
                    info(ln.strip())
        except Exception as exc:
            warn(f"ASR v2 cleanup notice: {exc}")

        if not getattr(args, "skip_models", False):
            info("Checking / pre-downloading default AI models (large-v3 + ONNX aligners + Silero VAD)...")
            try:
                dl_r = subprocess.run(
                    [venv_py, asr_sync_py, "--install-dir", install_dir, "--tier", hw_tier, "--mode", "predownload"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    env=sync_env, timeout=420, **_sp_hidden_kwargs()
                )
                for ln in (dl_r.stdout or "").splitlines():
                    ls = ln.strip()
                    if ls and not ls.startswith("BW_DL_PROGRESS:"):
                        info(ls)
            except subprocess.TimeoutExpired:
                warn("AI model pre-download timed out (remaining files will download automatically on first analysis).")
            except Exception as exc:
                warn(f"Non-fatal AI model pre-download notice: {exc}")

    # Refresh OS launchers and shortcuts
    refresh_os_launchers_and_shortcuts(install_dir, rel_tag=rel_tag)


def _stage_update(install_dir: str, args) -> int:
    """
    Phase 1 (Point 21): Downloads and extracts target release into a staging folder
    and atomically writes pending_update.json WITHOUT modifying any live file or venv.
    """
    rel_tag, zip_url, source_repo = _resolve_target_release(args)
    if not rel_tag or not zip_url:
        err("Could not determine target version from GitHub or GitLab.")
        return 1

    clean_tag = rel_tag.lstrip("vV")
    current_ver_str = detect_installed_version(install_dir)
    pending_dir = get_pending_update_dir(install_dir)
    os.makedirs(pending_dir, exist_ok=True)

    stage_dir = os.path.abspath(args.stage_dir) if getattr(args, "stage_dir", "") else os.path.join(pending_dir, f"stage_{clean_tag}")
    if os.path.isdir(stage_dir):
        shutil.rmtree(stage_dir, ignore_errors=True)
    extract_dir = os.path.join(stage_dir, "extracted")
    os.makedirs(extract_dir, exist_ok=True)

    log(f"Staging release {rel_tag} into {stage_dir} (zero live files modified)...")
    extracted_root = _download_and_extract_release(rel_tag, zip_url, source_repo, extract_dir)
    if not extracted_root:
        shutil.rmtree(stage_dir, ignore_errors=True)
        return 1

    staged_updater_path = os.path.join(stage_dir, "updater.py")
    ext_updater = os.path.join(extracted_root, "setupfiles", "updater.py")
    ext_updater_ok = False
    if os.path.isfile(ext_updater):
        try:
            with open(ext_updater, "rb") as _ufh:
                ext_updater_ok = b"--apply-staged" in _ufh.read()
        except Exception:
            ext_updater_ok = False
    try:
        if ext_updater_ok:
            shutil.copy2(ext_updater, staged_updater_path)
        else:
            shutil.copy2(os.path.abspath(__file__), staged_updater_path)
    except Exception as exc:
        err(f"Could not stage updater.py: {exc}")
        shutil.rmtree(stage_dir, ignore_errors=True)
        return 1

    manifest_path = os.path.join(pending_dir, PENDING_UPDATE_FILENAME)
    manifest = {
        "version": clean_tag,
        "rel_tag": rel_tag,
        "prev_version": current_ver_str,
        "install_dir": install_dir,
        "stage_dir": stage_dir,
        "extracted_root": extracted_root,
        "updater_script": staged_updater_path,
        "created_at": time.time(),
    }
    write_json_atomic(manifest_path, manifest)
    log(f"Update {clean_tag} staged cleanly! Manifest: {manifest_path}")
    log("It will finish installing automatically on exit/restart.")
    return 0


def _apply_staged_update(install_dir: str, args) -> int:
    """
    Phase 2 (Point 21): Waits for main BadWords PID to exit, acquires lockfile,
    backs up live code, deploys staged files (rolling back on error), cleans ~* pip dirs,
    runs post-deploy tasks, removes pending_update.json, and optionally relaunches.
    """
    manifest_path = os.path.abspath(args.apply_staged)
    if not os.path.isfile(manifest_path):
        err(f"Staged update manifest not found: {manifest_path}")
        return 1

    pending_dir = os.path.dirname(manifest_path)
    lock_path = acquire_update_lock(pending_dir)
    if not lock_path:
        err("Another staged update apply process is already running.")
        return 1

    try:
        wait_pid = int(getattr(args, "wait_pid", 0) or 0)
        wait_timeout = float(getattr(args, "wait_timeout", 30.0) or 30.0)
        if wait_pid > 0:
            info(f"Waiting for BadWords process (PID {wait_pid}) to exit (timeout {wait_timeout:.1f}s)...")
            exited = wait_for_pid_exit(wait_pid, timeout_s=wait_timeout)
            if not exited:
                warn(
                    f"Process PID {wait_pid} is still alive after {wait_timeout:.1f}s; "
                    "aborting apply and keeping pending_update.json for next cold start."
                )
                return 2

        try:
            with open(manifest_path, "r", encoding="utf-8") as fh:
                manifest = json.load(fh)
        except Exception as exc:
            err(f"Failed to read staged update manifest: {exc}")
            return 1

        rel_tag = str(manifest.get("rel_tag") or manifest.get("version") or "").strip()
        clean_tag = str(manifest.get("version") or rel_tag).lstrip("vV")
        prev_ver = str(manifest.get("prev_version") or detect_installed_version(install_dir)).strip()
        stage_dir = str(manifest.get("stage_dir") or "").strip()
        extracted_root = str(manifest.get("extracted_root") or "").strip()

        if not extracted_root or not os.path.isdir(extracted_root):
            extracted_root = _find_extracted_root(os.path.join(stage_dir, "extracted")) if stage_dir else None
        if not extracted_root or not os.path.isfile(os.path.join(extracted_root, "src", "main.py")):
            err("Staged update payload is missing src/main.py.")
            return 1

        backup_dir = os.path.join(stage_dir, "rollback_backup") if stage_dir else tempfile.mkdtemp(prefix="bw_bak_")
        ok, deploy_err = _deploy_extracted_tree(
            install_dir,
            extracted_root,
            cur_script=os.path.abspath(__file__),
            backup_dir=backup_dir,
        )
        if not ok:
            err(f"Staged update deployment failed: {deploy_err}")
            return 1

        curr_tuple = parse_version(prev_ver)
        target_tuple = parse_version(rel_tag or clean_tag)
        _run_post_deploy_tasks(install_dir, rel_tag or clean_tag, prev_ver, curr_tuple, target_tuple, args)

        # Remove manifest and stage directory on success
        try:
            if os.path.isfile(manifest_path):
                os.remove(manifest_path)
        except Exception:
            pass
        if stage_dir and os.path.isdir(stage_dir):
            abs_pending = os.path.abspath(pending_dir)
            abs_stage = os.path.abspath(stage_dir)
            # INVARIANT (Point 21): Strict containment inside pending_dir before shutil.rmtree;
            # never delete arbitrary external --stage-dir paths.
            if abs_stage and abs_stage != abs_pending and abs_stage.startswith(abs_pending + os.sep):
                shutil.rmtree(abs_stage, ignore_errors=True)

        log(f"BadWords updated to {rel_tag or clean_tag} successfully (two-phase staged apply)!")

        if getattr(args, "relaunch", False):
            _relaunch_badwords(install_dir)
        return 0
    finally:
        release_update_lock(lock_path)


def main():
    parser = argparse.ArgumentParser(description="BadWords Auto-Updater")
    parser.add_argument("--install-dir", required=False, help="Path to BadWords installation directory")
    parser.add_argument("--version", default="", help="Specific git tag/version to install (e.g. 4.0.0, v4.0.0)")
    parser.add_argument("--test-screenshot", default="", help="Save migration window screenshot to file and exit")
    parser.add_argument("--lang", default="", help="Language override for screenshot or test")
    parser.add_argument("--no-self-upgrade", action="store_true", help="Disable automatic updater self-upgrade")
    parser.add_argument("--skip-models", action="store_true", help="Skip pre-downloading default AI models")
    parser.add_argument("--stage-only", action="store_true", help="Download and stage update without modifying live files")
    parser.add_argument("--stage-dir", default="", help="Optional custom staging directory for --stage-only")
    parser.add_argument("--apply-staged", default="", help="Path to pending_update.json manifest to apply")
    parser.add_argument("--wait-pid", type=int, default=0, help="Wait for this PID to exit before applying staged update")
    parser.add_argument("--wait-timeout", type=float, default=30.0, help="Seconds to wait for --wait-pid before aborting safely")
    parser.add_argument("--relaunch", action="store_true", help="Relaunch BadWords standalone after --apply-staged succeeds")
    args = parser.parse_args()

    # Offscreen screenshot test helper
    if args.test_screenshot:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([sys.argv[0]])
        lang = args.lang if args.lang in MIGRATION_TEXTS else "pl"
        DialogClass = build_migration_dialog_class()
        dlg = DialogClass(lang=lang)
        dlg.show()
        app.processEvents()
        pix = dlg.grab()
        os.makedirs(os.path.dirname(os.path.abspath(args.test_screenshot)), exist_ok=True)
        ok = pix.save(args.test_screenshot)
        if ok:
            print(f"[TEST] Screenshot saved to: {args.test_screenshot}")
            sys.exit(0)
        else:
            print(f"[ERROR] Failed to save screenshot to: {args.test_screenshot}", file=sys.stderr)
            sys.exit(1)

    if not args.install_dir:
        err("--install-dir is required")
        sys.exit(1)

    install_dir = os.path.abspath(args.install_dir)
    if is_dev_git_repo(install_dir):
        err(f"Safety block: Refusing to run updater against a development .git repository: {install_dir}")
        sys.exit(1)

    if not is_verified_badwords_install_dir(install_dir):
        err(f"Valid BadWords installation not found at: {install_dir}")
        sys.exit(1)

    info(f"Target installation directory: {install_dir}")

    # Phase 2: Apply a previously staged update manifest
    if getattr(args, "apply_staged", ""):
        sys.exit(_apply_staged_update(install_dir, args))

    # Phase 1: Stage update without touching live code/DLLs/venv
    if getattr(args, "stage_only", False):
        sys.exit(_stage_update(install_dir, args))

    # Direct CLI mode (headless / manual): still hardened with verified SSL, backup/rollback, ~* cleanup, Bridge.lua sync
    req_ver = getattr(args, "version", "") or ""
    should_self_upgrade = not is_no_self_upgrade_configured(install_dir, getattr(args, 'no_self_upgrade', False))
    if should_self_upgrade:
        info("Checking latest git tag from repository for updater self-upgrade...")
        tag, _, source_repo = get_latest_tag(include_beta=is_prerelease_tag(req_ver))
        if tag:
            self_upgrade_if_needed(tag, install_dir=install_dir)
            sync_auxiliary_files(tag, install_dir)
    else:
        info("Updater self-upgrade skipped (--no-self-upgrade or developer configuration active).")

    rel_tag, zip_url, source_repo = _resolve_target_release(args)
    if not rel_tag or not zip_url:
        err("Could not determine target version from GitHub or GitLab.")
        sys.exit(1)

    log(f"Target release: {rel_tag} (source: {source_repo})")

    current_ver_str = detect_installed_version(install_dir)
    curr_tuple = parse_version(current_ver_str)
    target_tuple = parse_version(rel_tag)
    info(f"Current version: {current_ver_str} -> Target version: {rel_tag}")

    is_v4_migration = (curr_tuple[0] < 4 and target_tuple[0] >= 4)
    if is_v4_migration:
        info("Detected migration from 3.x to 4.x. Attempting native installer upgrade...")
        tmp_inst_dir = tempfile.mkdtemp(prefix="bw_upd_inst_")
        if os.name == "nt":
            bin_name = "badwords-setup-windows.exe"
        elif sys.platform == "darwin":
            bin_name = "badwords-setup-macos"
        else:
            bin_name = "badwords-setup-linux"

        clean_tag = rel_tag.lstrip("vV")
        installer_candidates = [
            f"https://github.com/veritus-git/BadWords/releases/download/{clean_tag}/{bin_name}",
            f"https://github.com/veritus-git/BadWords/releases/download/v{clean_tag}/{bin_name}",
            f"https://github.com/veritus-git/BadWords/releases/latest/download/{bin_name}",
        ]
        inst_path = os.path.join(tmp_inst_dir, bin_name)
        inst_downloaded = False
        for i_url in installer_candidates:
            info(f"Downloading native installer for seamless migration: {i_url}")
            if download(i_url, inst_path):
                inst_downloaded = True
                break

        if inst_downloaded and os.path.isfile(inst_path):
            if os.name != "nt":
                os.chmod(inst_path, 0o755)
            info(f"Executing native installer in headless mode for {install_dir}...")
            r_inst = subprocess.run([inst_path, "--headless", "--install", install_dir], **_sp_hidden_kwargs())
            if r_inst.returncode == 0:
                log(f"BadWords updated to {rel_tag} successfully via native installer!")
                log("Please restart BadWords (close and relaunch from DaVinci Resolve or Desktop shortcut).")
                shutil.rmtree(tmp_inst_dir, ignore_errors=True)
                sys.exit(0)
            else:
                warn(f"Native installer headless returned code {r_inst.returncode}. Falling back to python source sync...")
        shutil.rmtree(tmp_inst_dir, ignore_errors=True)

    tmp_dir = tempfile.mkdtemp(prefix="bw_update_")
    backup_dir = os.path.join(tmp_dir, "rollback_backup")
    try:
        extracted_root = _download_and_extract_release(rel_tag, zip_url, source_repo, tmp_dir)
        if not extracted_root:
            sys.exit(1)

        ok, deploy_err = _deploy_extracted_tree(
            install_dir,
            extracted_root,
            cur_script=os.path.abspath(__file__),
            backup_dir=backup_dir,
        )
        if not ok:
            err(deploy_err)
            sys.exit(1)

        _run_post_deploy_tasks(install_dir, rel_tag, current_ver_str, curr_tuple, target_tuple, args)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    log(f"BadWords updated to {rel_tag} successfully!")
    log("Please restart BadWords (close and relaunch from DaVinci Resolve or Desktop shortcut).")

    if is_v4_migration and not is_v4_migration_already_notified(install_dir):
        user_lang = args.lang or get_ui_language(install_dir)
        info(f"Migration from 3.x to 4.x complete. Displaying milestone notice ({user_lang})...")
        prompt_v4_migration_notice(install_dir, lang=user_lang)
        mark_v4_migration_notified(install_dir)


if __name__ == "__main__":
    main()
