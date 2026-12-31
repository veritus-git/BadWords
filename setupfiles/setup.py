#!/usr/bin/env python3
#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

# ============================================================
#  BadWords Official Safe-Mode / Fallback Terminal Installer
#  ----------------------------------------------------------
#  Role: Automatically invoked by bootstrap scripts under
#  Windows 11 Smart App Control, strict macOS Gatekeeper, or
#  ARM64/headless Linux. The Rust installer (installer/) is
#  the primary GUI/CLI installer, and setupfiles/asr_sync.py
#  is the shared ASR v2 sync/pre-download module.
# ============================================================
import argparse, hashlib, os, re, shutil, subprocess, sys, tempfile, threading, time

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ── Lazy rich bootstrap (never pip install on module import!) ──
class _FallbackText:
    def __init__(self, text="", style=None, no_wrap=False):
        self._buf = [str(text)] if text else []

    def append(self, text, style=None):
        self._buf.append(str(text))
        return self

    def __str__(self):
        return "".join(self._buf)


class _FallbackConsole:
    def __init__(self, width=88, highlight=False):
        self.width = width

    def print(self, *args, **kwargs):
        end = kwargs.get("end", "\n")
        if not args:
            sys.stdout.write(end)
        else:
            sys.stdout.write(" ".join(str(a) for a in args) + end)
        sys.stdout.flush()


_HAS_RICH = False
try:
    from rich.console import Console
    from rich.text import Text
    _HAS_RICH = True
except ImportError:
    Console = _FallbackConsole
    Text = _FallbackText

# ── Terminal dimensions & layout ──────────────────────────────
TERM_W = 88
TERM_H = 30
PAD    = "    "   # 4-space left margin

console = Console(width=TERM_W, highlight=False)


def _ensure_rich():
    global Console, Text, console, _HAS_RICH
    if _HAS_RICH:
        return True
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "rich", "--quiet"])
        from rich.console import Console as _RC
        from rich.text import Text as _RT
        Console = _RC
        Text = _RT
        console = Console(width=TERM_W, highlight=False)
        _HAS_RICH = True
        return True
    except Exception:
        return False


def _load_asr_sync():
    """Loads shared setupfiles/asr_sync.py helper if present alongside setup.py or install_dir."""
    import importlib.util
    cur_dir = os.path.dirname(os.path.abspath(__file__))
    cand = os.path.join(cur_dir, "asr_sync.py")
    if os.path.isfile(cand):
        try:
            spec = importlib.util.spec_from_file_location("bw_asr_sync", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception:
            pass
    return None

# ── Parse args ───────────────────────────────────────────────
parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--platform", default=sys.platform)
parser.add_argument("--bootstrap-python", default=sys.executable)
parser.add_argument("--local-repo", default="")
parser.add_argument("--install", default=None, help="Install to target path")
parser.add_argument("--version", default=None, help="Install specific release tag (e.g. v4.0.0)")
parser.add_argument("--repair", action="store_true", help="Run repair")
parser.add_argument("--move", default=None, help="Move installation")
parser.add_argument("--reset", action="store_true", help="Run complete reset")
parser.add_argument("--uninstall", action="store_true", help="Run complete uninstall")
parser.add_argument("--non-interactive", action="store_true", help="Run without prompts")
parser.add_argument("--no-launch", action="store_true", help="Do not launch app at end")
parser.add_argument("--skip-models", action="store_true", help="Skip pre-downloading default AI models")
parser.add_argument("--no-native-launcher", action="store_true", help="Use signed pythonw.exe for Windows shortcuts instead of unsigned BadWords.exe (Smart App Control safe mode)")
ARGS, _ = parser.parse_known_args()
PLAT = ARGS.platform.lower()

# Detect Windows Terminal (ConPTY) — Win32 console API calls break its pipe
_IS_WINDOWS_TERMINAL = bool(os.environ.get("WT_SESSION", ""))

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

# ── Platform helpers ─────────────────────────────────────────
APP_NAME = "BadWords"

def _get_app_version():
    candidates = [
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "config", "app_constants.py"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "src", "config", "app_constants.py"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "app_constants.py"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "app_constants.py"),
        os.path.join(os.getcwd(), "src", "config", "app_constants.py"),
        os.path.join(os.getcwd(), "config", "app_constants.py"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            try:
                with open(c, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip().startswith("VERSION"):
                            parts = line.split("=")
                            if len(parts) >= 2:
                                ver = parts[1].strip().strip('"').strip("'")
                                if ver:
                                    return ver
            except Exception:
                pass
    return "4.0.0"

APP_VERSION = _get_app_version()

def _default_install_dir():
    if PLAT.startswith("win"):
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_NAME)
    if "mac" in PLAT or "darwin" in PLAT:
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", APP_NAME)
    return os.path.join(os.path.expanduser("~"), ".local", "share", APP_NAME)

def _resolve_script_dirs():
    """Return all plausible DaVinci Resolve Scripts/Utility dirs on this system.
    Windows has many installation variants; we probe all of them."""
    results = []

    if PLAT.startswith("win"):
        appdata      = os.environ.get("APPDATA", "")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        progdata     = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        bmd_base     = os.path.join("Blackmagic Design", "DaVinci Resolve")

        bases = []
        if appdata:
            bases.append(os.path.join(appdata, bmd_base, "Support"))
            bases.append(os.path.join(appdata, bmd_base))
        if progdata:
            bases.append(os.path.join(progdata, bmd_base, "Support"))
            bases.append(os.path.join(progdata, bmd_base))
        if localappdata:
            pkg_root = os.path.join(localappdata, "Packages")
            if os.path.isdir(pkg_root):
                for pkg in os.listdir(pkg_root):
                    if pkg.lower().startswith("blackmagicdesign.davinciresolve"):
                        store_base = os.path.join(pkg_root, pkg, "LocalState", "AppDataRoaming", "Blackmagic Design", "DaVinci Resolve")
                        bases.append(os.path.join(store_base, "Support"))
                        bases.append(store_base)
        
        subs = ["Utility"]
        for b in bases:
            for s in subs:
                p = os.path.join(b, "Fusion", "Scripts", s)
                results.append(p)

    elif "mac" in PLAT or "darwin" in PLAT:
        home = os.path.expanduser("~")
        bases = [
            os.path.join(home, "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve"),
        ]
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
                    bases.append(c_base)
        bases.append(os.path.join("/", "Library", "Application Support", "Blackmagic Design", "DaVinci Resolve"))
        subs = ["Utility"]
        for b in bases:
            for s in subs:
                p = os.path.join(b, "Fusion", "Scripts", s)
                results.append(p)

    else:
        # Linux
        bases = [
            os.path.join(os.path.expanduser("~"), ".local", "share", "DaVinciResolve"),
            os.path.join(os.path.expanduser("~"), ".var", "app", "com.blackmagicdesign.resolve", "data", "DaVinciResolve"),
            os.path.join("/", "opt", "resolve", "libs"),
            os.path.join("/", "opt", "resolve")
        ]
        subs = ["Utility"]
        for b in bases:
            for s in subs:
                p = os.path.join(b, "Fusion", "Scripts", s)
                results.append(p)

    # Remove duplicates while preserving order
    seen, unique = set(), []
    for d in results:
        if d not in seen:
            seen.add(d)
            unique.append(d)
    return unique

_LOG_MESSAGES = []
_DEBUG_LOG_FILE = None

def debug_log(msg):
    import datetime
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{now}] {msg}"
    _LOG_MESSAGES.append(entry)
    if _DEBUG_LOG_FILE:
        try:
            with open(_DEBUG_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(entry + "\n")
        except: pass

def _broadcast_setting_change():
    """Broadcast WM_SETTINGCHANGE so Explorer, cmd, and other apps pick up PATH changes."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x001A
        SMTO_ABORTIFHUNG = 0x0002
        result = wintypes.DWORD()
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
            SMTO_ABORTIFHUNG, 5000, ctypes.byref(result)
        )
    except Exception as e:
        debug_log(f"Failed to broadcast WM_SETTINGCHANGE: {e}")

def _add_to_windows_user_path(new_dir):
    """Add directory to HKCU\\Environment\\Path without requiring administrator privileges."""
    if os.name != "nt" or not new_dir:
        return
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                cur_path, val_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                cur_path, val_type = "", winreg.REG_EXPAND_SZ
            parts = [p.strip() for p in cur_path.split(";") if p.strip()]
            norm_new = os.path.normcase(os.path.abspath(new_dir))
            if not any(os.path.normcase(os.path.abspath(p)) == norm_new for p in parts):
                parts.insert(0, new_dir)
                new_path = ";".join(parts)
                winreg.SetValueEx(key, "Path", 0, val_type, new_path)
                debug_log(f"Added {new_dir} to HKCU\\Environment\\Path")
                _broadcast_setting_change()
    except Exception as e:
        debug_log(f"Failed to add {new_dir} to user PATH: {e}")

def _remove_from_windows_user_path(old_dir):
    """Remove directory from HKCU\\Environment\\Path without requiring administrator privileges."""
    if os.name != "nt" or not old_dir:
        return
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                cur_path, val_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return
            parts = [p.strip() for p in cur_path.split(";") if p.strip()]
            norm_old = os.path.normcase(os.path.abspath(old_dir))
            filtered = [p for p in parts if os.path.normcase(os.path.abspath(p)) != norm_old]
            if len(filtered) != len(parts):
                new_path = ";".join(filtered)
                winreg.SetValueEx(key, "Path", 0, val_type, new_path)
                debug_log(f"Removed {old_dir} from HKCU\\Environment\\Path")
                _broadcast_setting_change()
    except Exception as e:
        debug_log(f"Failed to remove {old_dir} from user PATH: {e}")

def _is_py_compatible(exe):
    """Check if Python binary is valid, in version range 3.10 <= v < 3.13, and has the venv module."""
    if not exe:
        return False
    try:
        r = subprocess.run(
            [exe, "-c", "import sys, importlib; importlib.import_module('venv'); exit(0 if (3, 10) <= sys.version_info < (3, 13) else 1)"],
            capture_output=True, timeout=4
        )
        return r.returncode == 0
    except Exception:
        return False

def _find_compatible_system_python():
    """Find a Python executable compatible with DaVinci Resolve (3.10 <= v < 3.13).
    Ignores Windows Store dummy stubs and verifies venv module availability."""
    if os.name == "nt":
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if localappdata:
            for vf in ["Python312", "Python311", "Python310"]:
                cand = os.path.join(localappdata, "Programs", "Python", vf, "python.exe")
                if os.path.isfile(cand) and _is_py_compatible(cand):
                    return cand

        # Check registry
        try:
            import winreg
            for hkey in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hkey, r"SOFTWARE\Python\PythonCore") as key:
                        num_subkeys = winreg.QueryInfoKey(key)[0]
                        for i in range(num_subkeys):
                            subkey_name = winreg.EnumKey(key, i)
                            if subkey_name in ("3.12", "3.11", "3.10") or subkey_name.startswith(("3.12-", "3.11-", "3.10-")):
                                try:
                                    with winreg.OpenKey(key, rf"{subkey_name}\InstallPath") as ip_key:
                                        val, _ = winreg.QueryValueEx(ip_key, "ExecutablePath")
                                        if val and os.path.isfile(val) and _is_py_compatible(val):
                                            return val
                                except OSError:
                                    pass
                except OSError:
                    pass
        except Exception:
            pass

        # Check PATH excluding WindowsApps stubs
        path_dirs = os.environ.get("PATH", "").split(os.pathsep)
        for d in path_dirs:
            if not d.strip() or "windowsapps" in d.lower():
                continue
            cand = os.path.join(d, "python.exe")
            if os.path.isfile(cand) and _is_py_compatible(cand):
                return cand

        # Try py launcher
        py_launcher = shutil.which("py")
        if py_launcher:
            for ver_flag in ["-3.12", "-3.11", "-3.10"]:
                try:
                    r = subprocess.run([py_launcher, ver_flag, "-c", "import sys; print(sys.executable)"],
                                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3)
                    if r.returncode == 0:
                        cand = r.stdout.strip()
                        if cand and os.path.isfile(cand) and _is_py_compatible(cand):
                            return cand
                except Exception:
                    pass

    elif "mac" in PLAT or "darwin" in PLAT:
        framework_base = "/Library/Frameworks/Python.framework/Versions"
        for ver in ["3.12", "3.11", "3.10"]:
            cand = os.path.join(framework_base, ver, "bin", "python3")
            if os.path.isfile(cand) and _is_py_compatible(cand):
                return cand

        for cmd in ["python3.12", "python3.11", "python3.10", "python3"]:
            cand = shutil.which(cmd)
            if cand and _is_py_compatible(cand):
                return cand

    else:
        # Linux
        for cmd in ["python3.12", "python3.11", "python3.10", "python3"]:
            cand = shutil.which(cmd)
            if cand and _is_py_compatible(cand):
                return cand

    return None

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


def _is_unsafe_dir_to_delete(path: str) -> bool:
    """Returns True for empty, root, system, or top-level user directories."""
    if not path or not str(path).strip():
        return True
    raw = str(path).strip()
    if raw in (".", ".."):
        return True
    abs_p = os.path.normpath(os.path.abspath(raw))
    # Filesystem root (e.g. "/" or "C:\\")
    if os.path.dirname(abs_p) == abs_p:
        return True
    low = abs_p.replace("\\", "/").rstrip("/").lower()
    protected_exact = {
        "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib64", "/mnt", "/opt",
        "/proc", "/root", "/run", "/sbin", "/srv", "/sys", "/tmp", "/usr", "/var",
        "/applications", "/library", "/system", "/users", "/volumes",
        "/library/application support",
        "c:/windows", "c:/program files", "c:/program files (x86)", "c:/programdata", "c:/users",
    }
    if low in protected_exact:
        return True
    try:
        home = os.path.normpath(os.path.abspath(os.path.expanduser("~")))
        home_low = home.replace("\\", "/").rstrip("/").lower()
        if low == home_low:
            return True
        for sub in ("desktop", "documents", "downloads", "pictures", "videos", "music",
                    ".config", ".local", ".local/share", "appdata", "appdata/local", "appdata/roaming"):
            if low == f"{home_low}/{sub}":
                return True
    except Exception:
        pass
    return False


def _find_linux_desktop_dirs(home: str = None):
    """Discovers existing desktop directories across XDG configs and localized Linux folder names."""
    if home is None:
        home = os.path.expanduser("~")
    found = []

    def _add(p):
        if p and os.path.isdir(p) and p not in found:
            found.append(p)

    # 1. xdg-user-dir DESKTOP
    if shutil.which("xdg-user-dir"):
        try:
            res = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3)
            if res.returncode == 0:
                val = (res.stdout or "").strip()
                if val:
                    _add(val)
        except Exception:
            pass

    # 2. ~/.config/user-dirs.dirs
    user_dirs = os.path.join(home, ".config", "user-dirs.dirs")
    if os.path.isfile(user_dirs):
        try:
            with open(user_dirs, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("XDG_DESKTOP_DIR="):
                        val = line.split("=", 1)[1].strip().strip('"')
                        if val.startswith("$HOME/"):
                            val = os.path.join(home, val[len("$HOME/"):])
                        _add(val)
        except Exception:
            pass

    # 3. Localized standard desktop folder names
    for name in (
        "Desktop", "Pulpit", "Schreibtisch", "Bureau", "Escritorio",
        "Scrivania", "Рабочий стол", "Bureaublad", "Skrivbord",
        "Skrivebord", "Työpöytä", "Área de Trabalho",
    ):
        _add(os.path.join(home, name))

    return found


def is_verified_badwords_install_dir(install_dir: str) -> bool:
    """Strictly verifies install_dir is a real BadWords install folder (never a root/unrelated folder)."""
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


def clean_badwords_code_whitelist(install_dir: str, cur_script: str = None, allow_git_for_test: bool = False) -> dict:
    """
    Strictly removes ONLY whitelisted BadWords application code/asset entries directly inside
    install_dir, matching engine.rs and updater.py 1:1. Never deletes BadWords.exe, uninstall.exe,
    temp/, .bws, settings.json, user.json, models/, saves/, venv/, bin/, libs/, or personal files.
    """
    abs_dir = os.path.abspath(install_dir)
    cur_abs = os.path.abspath(cur_script) if cur_script else os.path.abspath(__file__)

    if not allow_git_for_test and is_dev_git_repo(abs_dir):
        return {"cleaned": False, "reason": "git_repo", "removed": []}
    if not is_verified_badwords_install_dir(abs_dir):
        return {"cleaned": False, "reason": "unverified_dir", "removed": []}

    removed = []
    for subdir in WHITELIST_APP_SUBDIRS:
        sub_path = os.path.join(abs_dir, subdir)
        if os.path.dirname(os.path.abspath(sub_path)) != abs_dir:
            continue
        if not os.path.exists(sub_path) and not os.path.islink(sub_path):
            continue
        if os.path.islink(sub_path) or not os.path.isdir(sub_path):
            continue
        if cur_abs.startswith(os.path.abspath(sub_path) + os.sep):
            for root, dirs, files in os.walk(sub_path, topdown=False):
                for fname in files:
                    fpath = os.path.join(root, fname)
                    if os.path.abspath(fpath) == cur_abs:
                        continue
                    try:
                        os.remove(fpath)
                        removed.append(fpath)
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
            except Exception:
                pass

    return {"cleaned": True, "reason": "ok", "removed": removed}


def detect_installed_version(install_dir: str) -> str:
    """Detects installed BadWords semantic version before code files are refreshed."""
    ver_re = re.compile(r"^\d+\.\d+(?:\.\d+)*[a-zA-Z0-9.\-]*$")
    for vf in (
        os.path.join(install_dir, ".version"),
        os.path.join(install_dir, "config", ".version"),
    ):
        if os.path.isfile(vf):
            try:
                with open(vf, "r", encoding="utf-8") as f:
                    val = f.read().strip().lstrip("vV")
                    if val and ver_re.match(val):
                        return val
            except Exception:
                pass
    for cand in (
        os.path.join(install_dir, "config", "app_constants.py"),
        os.path.join(install_dir, "src", "config", "app_constants.py"),
    ):
        if os.path.isfile(cand):
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    for raw_line in f:
                        m = re.match(r'^(?:VERSION|APP_VERSION|_DEFAULT_VERSION)\s*=\s*["\']([^"\']+)["\']', raw_line.strip())
                        if m and ver_re.match(m.group(1)):
                            return m.group(1)
            except Exception:
                pass
    return ""


def _nvidia_driver_major_cli():
    """Returns NVIDIA driver major version int when driver is active, else None."""
    if "mac" in PLAT or "darwin" in PLAT or sys.platform == "darwin":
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
    if nvsmi:
        try:
            r = subprocess.run(
                [nvsmi, "--query-gpu=driver_version", "--format=csv,noheader"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6, **_sp_hidden_kwargs()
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


def _is_macos_pyside_pin_needed(plat_str=None, darwin_release=None, mac_ver=None):
    sync_mod = _load_asr_sync()
    if sync_mod is not None:
        return sync_mod.is_macos_below_14_4(sys_plat=plat_str, darwin_release=darwin_release, mac_ver=mac_ver)
    plat_v = sys.platform if plat_str is None else plat_str
    if plat_v != "darwin":
        return False
    import platform as _plat
    mv = mac_ver if mac_ver is not None else (_plat.mac_ver()[0] or "")
    if mv:
        nums = [int(x) for x in re.findall(r"\d+", str(mv))[:2]]
        if nums:
            return (nums[0], nums[1] if len(nums) > 1 else 0) < (14, 4)
    dr = darwin_release if darwin_release is not None else _plat.release()
    nums = [int(x) for x in re.findall(r"\d+", str(dr))[:2]]
    return bool(nums and (nums[0], nums[1] if len(nums) > 1 else 0) < (23, 4))


def _pyside6_pkg_spec(plat_str=None, darwin_release=None, mac_ver=None):
    return "PySide6<6.10" if _is_macos_pyside_pin_needed(plat_str, darwin_release, mac_ver) else "PySide6"


def resolve_setup_files_source(repo_root=None, extracted=None):
    """Prefer extracted remote archive over repo_root so remote updates refresh setupfiles/."""
    if extracted and os.path.isdir(str(extracted)):
        return extracted
    if repo_root and os.path.isdir(str(repo_root)):
        return repo_root
    return None


def _is_macos_symbol_err_text(err_text):
    low = str(err_text or "").lower()
    return (
        "symbol not found" in low
        or "_os_sync_wait_on_address" in low
        or "built for macos" in low
        or "which is newer than running os" in low
    )


def _install_or_downgrade_pyside6(venv_py, pip_run_fn):
    """Ensures PySide6.QtCore+QtWidgets import cleanly; auto-downgrades on macOS symbol mismatch."""
    pyside_spec = _pyside6_pkg_spec()
    pyside_ok, pyside_err = _probe_pyside6_widgets_real(venv_py)
    if pyside_ok:
        return True
    if sys.platform == "darwin" and _is_macos_symbol_err_text(pyside_err):
        pip_run_fn(
            "uninstall", "-y", "PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6", "-q",
            label="Removing incompatible PySide6",
        )
        pyside_spec = "PySide6<6.10"
    pip_run_fn(
        "install", "--upgrade", "--force-reinstall", pyside_spec, "-q",
        label=f"Installing {pyside_spec} GUI library",
    )
    pyside_ok, pyside_err = _probe_pyside6_widgets_real(venv_py)
    if not pyside_ok and sys.platform == "darwin" and _is_macos_symbol_err_text(pyside_err):
        pip_run_fn(
            "uninstall", "-y", "PySide6", "PySide6-Essentials", "PySide6-Addons", "shiboken6", "-q",
            label="Retrying PySide6<6.9",
        )
        pip_run_fn(
            "install", "--upgrade", "--force-reinstall", "PySide6<6.9", "-q",
            label="Installing PySide6<6.9 compatibility pin",
        )
        pyside_ok, _ = _probe_pyside6_widgets_real(venv_py)
    return bool(pyside_ok)


def _probe_pyside6_widgets_real(venv_py: str):
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        r = subprocess.run(
            [venv_py, "-c", "import PySide6.QtCore, PySide6.QtWidgets"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=25, **_sp_hidden_kwargs()
        )
        return r.returncode == 0, (r.stderr or r.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)


def _is_windows_vcpp_ready_cli(system32_dir=None):
    sync_mod = _load_asr_sync()
    if sync_mod is not None:
        return sync_mod.is_windows_vcpp_ready(system32_dir=system32_dir)
    if os.name != "nt" and system32_dir is None:
        return True
    sys32 = system32_dir or os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    return os.path.isfile(os.path.join(sys32, "vcruntime140.dll")) and os.path.isfile(os.path.join(sys32, "msvcp140.dll"))


def _is_apple_silicon_host(sys_plat=None, machine=None, check_rosetta=True):
    """True only on Apple Silicon Macs (native arm64 or Rosetta 2), False on Intel Mac x86_64 and other OSes."""
    plat_v = (sys.platform if sys_plat is None else str(sys_plat)).lower()
    if plat_v != "darwin" and "mac" not in plat_v:
        return False
    import platform as _plat
    mach = (machine if machine is not None else _plat.machine()).strip().lower()
    if mach in ("arm64", "aarch64"):
        return True
    if check_rosetta and machine is None and sys_plat is None:
        try:
            r = subprocess.run(["sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2)
            if r.returncode == 0 and r.stdout.strip() == "1":
                return True
        except Exception:
            pass
        try:
            r2 = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2)
            if r2.returncode == 0 and "apple" in (r2.stdout or "").lower():
                return True
        except Exception:
            pass
    return False


def _check_missing_dependencies(venv_py, check_nvidia=False, nvidia_pkgs="", check_faster_whisper=None):
    """Check if critical BadWords dependencies can be imported cleanly in the venv.
    Uses real `import PySide6.QtCore, PySide6.QtWidgets` (with QT_QPA_PLATFORM=offscreen) to catch
    macOS dyld Symbol not found crashes (#014) and real `import nvidia.cublas`/`nvidia.cudnn`
    when check_nvidia=True.
    S2B 4-tier policy: faster-whisper + av<19 (+ ctranslate2) are required on NvidiaCuda,
    VulkanGpu, and StandardCpu (skipped ONLY on AppleSilicon); nvidia-* ONLY on NvidiaCuda."""
    if check_faster_whisper is None:
        _is_arm_mac = _is_apple_silicon_host()
        check_faster_whisper = bool(check_nvidia or not _is_arm_mac)

    missing = []
    qt_ok, qt_err = _probe_pyside6_widgets_real(venv_py)
    if not qt_ok:
        low_qt = qt_err.lower()
        if sys.platform == "darwin" and (
            "symbol not found" in low_qt
            or "_os_sync_wait_on_address" in low_qt
            or "built for macos" in low_qt
        ):
            missing.append("PySide6<6.10")
        else:
            missing.append(_pyside6_pkg_spec())

    checks = [
        ("onnxruntime", "onnxruntime"),
        ("numpy", "numpy"),
        ("anyascii", "anyascii"),
        ("num2words", "num2words"),
        ("pypdf", "pypdf"),
        ("certifi", "certifi"),
        ("huggingface_hub", "huggingface_hub"),
    ]
    for mod_name, pip_name in checks:
        try:
            r = subprocess.run(
                [venv_py, "-c", f"import sys, importlib.util; sys.exit(0 if importlib.util.find_spec('{mod_name}') is not None else 1)"],
                capture_output=True, timeout=12, **_sp_hidden_kwargs()
            )
            if r.returncode != 0:
                missing.append(pip_name)
        except Exception:
            missing.append(pip_name)

    if check_faster_whisper:
        try:
            r = subprocess.run(
                [venv_py, "-c", "import sys, importlib.util; sys.exit(0 if (importlib.util.find_spec('faster_whisper') is not None and importlib.util.find_spec('ctranslate2') is not None) else 1)"],
                capture_output=True, timeout=12, **_sp_hidden_kwargs()
            )
            if r.returncode != 0:
                missing.append("faster-whisper")
        except Exception:
            missing.append("faster-whisper")
        try:
            r = subprocess.run(
                [venv_py, "-c", "import av; assert int(av.__version__.split('.')[0]) < 19"],
                capture_output=True, timeout=12, **_sp_hidden_kwargs()
            )
            if r.returncode != 0:
                missing.append("av<19")
        except Exception:
            missing.append("av<19")
        if check_nvidia:
            for nv_mod, nv_pip in (("nvidia.cublas", "nvidia-cublas-cu12"), ("nvidia.cudnn", "nvidia-cudnn-cu12")):
                try:
                    r = subprocess.run(
                        [venv_py, "-c", f"import {nv_mod}"],
                        capture_output=True, timeout=12, **_sp_hidden_kwargs()
                    )
                    if r.returncode != 0 and nv_pip not in missing:
                        missing.append(nv_pip)
                except Exception:
                    if nv_pip not in missing:
                        missing.append(nv_pip)

    return missing


_MIN_VULKAN_VRAM_BYTES = 5_800_000_000


def _is_legacy_or_igpu_name_cli(adapter_name: str) -> bool:
    """1:1 mirror of wcpp_backend.is_legacy_vulkan_igpu() & engine.rs::is_legacy_or_igpu_name()."""
    name = str(adapter_name or "").strip()
    if not name:
        return False
    low = name.lower()
    if re.search(
        r"\b(?:llvmpipe|lavapipe|swiftshader|microsoft\s+basic\s+render|microsoft\s+remote\s+display|"
        r"basic\s+display|softpipe|qxl|virtio|vmware|virtualbox|bochs|cirrus|hyper-v)\b",
        low,
    ):
        return True
    discrete_arc = bool(re.search(r"\barc(?:\(tm\)|\(r\))?\s+(?:a\d{3}|b\d{3}|pro)\b", low))
    if re.search(r"\b(?:intel(?:\(r\)|\(tm\))?|uhd\s+graphics|hd\s+graphics|iris(?:\(r\)|\(tm\))?)\b", low) or (
        "arc" in low and "radeon" not in low and "amd" not in low
    ):
        return not discrete_arc
    if re.search(r"\brx\s+vega\s+(?:[1-9]|1[01]|m|graphics)\b", low):
        return True
    if re.search(r"\b(?:radeon(?:\(tm\)|\(r\))?\s+)?[678]\d{2}m\b", low):
        return True
    if "vega" in low and not re.search(r"\b(?:rx\s+vega\s+(?:56|64)|radeon(?:\(tm\)|\(r\))?\s+pro\s+vega|vega\s+frontier)\b", low):
        return True
    discrete_amd = bool(re.search(
        r"\b(?:rx\s+\d{3,4}[a-z]?|radeon(?:\(tm\)|\(r\))?\s+pro\b|radeon(?:\(tm\)|\(r\))?\s+vii\b|"
        r"rx\s+vega\s+(?:56|64)\b|vega\s+frontier\b)",
        low,
    ))
    if re.search(r"\bradeon(?:\(tm\)|\(r\))?\s+graphics\b", low) and not discrete_amd:
        return True
    if re.search(
        r"\b(?:(?:amd\s+)?radeon(?:\(tm\)|\(r\))?\s+(?:hd|r[2-9]|kaveri|kabini|mullins|carrizo|stoney|"
        r"bonaire|hawaii|tahiti|pitcairn|cape\s+verde|oland|hainan)\b|"
        r"\(\s*radv\s+(?:raven|picasso|renoir|cezanne|lucienne|barcelo|rembrandt|phoenix|hawk|strix|vangogh|mendocino)\b)",
        low,
    ):
        return True
    return False


def _is_eligible_vulkan_gpu_cli(device_type, adapter_name: str, vram_bytes) -> bool:
    """1:1 mirror of wcpp_backend.is_eligible_vulkan_gpu() & engine.rs::is_eligible_vulkan_gpu()."""
    name = str(adapter_name or "").strip()
    if not name or device_type in (1, 3, 4):
        return False
    low = name.lower()
    if re.search(r"\b(?:nvidia|geforce|quadro|tesla)\b", low):
        return False
    if _is_legacy_or_igpu_name_cli(name):
        return False
    if vram_bytes is None:
        return False
    try:
        if int(vram_bytes) < _MIN_VULKAN_VRAM_BYTES:
            return False
    except (TypeError, ValueError):
        return False
    if device_type == 2:
        return True
    return bool(
        re.search(
            r"\b(?:rx\s+\d{3,4}[a-z]?|radeon(?:\(tm\)|\(r\))?\s+pro\b|radeon(?:\(tm\)|\(r\))?\s+vii\b|"
            r"rx\s+vega\s+(?:56|64)\b|vega\s+frontier\b|arc(?:\(tm\)|\(r\))?\s+(?:a\d{3}|b\d{3}|pro)\b)",
            low,
        )
    )


def _detect_vulkan_gpu_cli(has_nvidia=False, plat=""):
    """Decision 4A (S2B): True ONLY for modern dedicated AMD/Intel GPUs with >= 6 GB VRAM."""
    if has_nvidia or "mac" in plat or "darwin" in plat:
        return False
    if os.name == "nt":
        sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        if not os.path.isfile(os.path.join(sys32, "vulkan-1.dll")):
            return False
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}",
            ) as key:
                num = winreg.QueryInfoKey(key)[0]
                for i in range(num):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name) as sk:
                            desc, _ = winreg.QueryValueEx(sk, "DriverDesc")
                            vram_bytes = None
                            try:
                                raw_qw, _ = winreg.QueryValueEx(sk, "HardwareInformation.qwMemorySize")
                                if isinstance(raw_qw, int):
                                    vram_bytes = int(raw_qw)
                                elif isinstance(raw_qw, (bytes, bytearray)) and len(raw_qw) >= 8:
                                    vram_bytes = int.from_bytes(raw_qw[:8], "little", signed=False)
                            except OSError:
                                vram_bytes = None
                            if _is_eligible_vulkan_gpu_cli(None, str(desc), vram_bytes):
                                return True
                    except OSError:
                        continue
        except Exception:
            pass
        return False

    # Linux: vulkaninfo --summary (DISCRETE_GPU + name + VRAM) or lspci + mem_info_vram_total
    has_vk = any(
        os.path.isfile(p)
        for p in (
            "/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
            "/usr/lib/libvulkan.so.1",
            "/usr/lib64/libvulkan.so.1",
            "/lib/x86_64-linux-gnu/libvulkan.so.1",
        )
    )
    if not has_vk:
        return False

    drm_cards = []
    if os.path.isdir("/sys/class/drm"):
        try:
            for card in sorted(os.listdir("/sys/class/drm")):
                if not re.match(r"^card\d+$", card):
                    continue
                dev_dir = os.path.join("/sys/class/drm", card, "device")
                vp = os.path.join(dev_dir, "vendor")
                if not os.path.isfile(vp):
                    continue
                with open(vp, "r", encoding="utf-8", errors="ignore") as vf:
                    if vf.read().strip().lower() not in ("0x1002", "0x8086"):
                        continue
                vram_b = 0
                for mf in ("mem_info_vram_total", "lmem_total_bytes"):
                    mp = os.path.join(dev_dir, mf)
                    if os.path.isfile(mp):
                        with open(mp, "r", encoding="utf-8", errors="ignore") as f:
                            raw = f.read().strip()
                            if raw.isdigit():
                                vram_b = int(raw)
                                break
                pci_slot = ""
                up = os.path.join(dev_dir, "uevent")
                if os.path.isfile(up):
                    with open(up, "r", encoding="utf-8", errors="ignore") as uf:
                        for ul in uf:
                            if ul.startswith("PCI_SLOT_NAME="):
                                pci_slot = ul.split("=", 1)[1].strip()
                                break
                drm_cards.append((pci_slot, vram_b))
        except Exception:
            pass

    vinfo = shutil.which("vulkaninfo")
    if vinfo:
        try:
            r = subprocess.run([vinfo, "--summary"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=4)
            if r.returncode == 0 and r.stdout:
                parsed = []
                cur_t = 0
                for line in r.stdout.splitlines():
                    low = line.strip().lower()
                    if low.startswith("devicetype"):
                        if "discrete_gpu" in low:
                            cur_t = 2
                        elif "integrated_gpu" in low:
                            cur_t = 1
                        elif "virtual_gpu" in low:
                            cur_t = 3
                        elif "cpu" in low:
                            cur_t = 4
                        else:
                            cur_t = 0
                    elif low.startswith("devicename"):
                        dn = line.split("=", 1)[1].strip() if "=" in line else ""
                        if dn:
                            parsed.append((cur_t, dn))
                            cur_t = 0
                if any(dt == 2 and not _is_legacy_or_igpu_name_cli(dn) for dt, dn in parsed):
                    vrams = []
                    try:
                        rf = subprocess.run([vinfo], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6)
                        if rf.returncode == 0 and rf.stdout:
                            in_g = False
                            cmax = 0
                            psize = 0
                            for rl in rf.stdout.splitlines():
                                st = rl.strip()
                                lw = st.lower()
                                if re.match(r"^gpu\d+\s*:", lw):
                                    if in_g:
                                        vrams.append(cmax)
                                    in_g, cmax, psize = True, 0, 0
                                elif in_g:
                                    if lw.startswith("size") and "=" in st:
                                        m = re.search(r"=\s*(\d+)", st)
                                        psize = int(m.group(1)) if m else 0
                                    elif "memory_heap_device_local_bit" in lw and psize > 0:
                                        cmax = max(cmax, psize)
                                        psize = 0
                            if in_g:
                                vrams.append(cmax)
                    except Exception:
                        pass
                    nz_drm = [v for _, v in drm_cards if v > 0]
                    for idx, (dt, dn) in enumerate(parsed):
                        vb = vrams[idx] if idx < len(vrams) and vrams[idx] > 0 else None
                        if vb is None and dt == 2 and len(nz_drm) == 1:
                            vb = nz_drm[0]
                        if _is_eligible_vulkan_gpu_cli(dt, dn, vb):
                            return True
                return False
        except Exception:
            pass

    lspci_bin = shutil.which("lspci")
    if lspci_bin:
        for pci_slot, vram_b in drm_cards:
            if not pci_slot or vram_b < _MIN_VULKAN_VRAM_BYTES:
                continue
            try:
                r = subprocess.run([lspci_bin, "-s", pci_slot], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3)
                if r.returncode == 0 and r.stdout.strip():
                    first = r.stdout.strip().splitlines()[0]
                    desc = first.split(":", 2)[-1].strip() if ":" in first else first
                    if _is_eligible_vulkan_gpu_cli(None, desc, vram_b):
                        return True
            except Exception:
                continue
    return False


def _ensure_wcpp_binary(bin_dir, has_vulkan, plat):
    wcpp_dir = os.path.join(bin_dir, "whisper_cpp")
    exe_name = "whisper-server.exe" if os.name == "nt" else "whisper-server"
    vk_name = "ggml-vulkan.dll" if os.name == "nt" else "libggml-vulkan.so"
    exe_path = os.path.join(wcpp_dir, exe_name)
    if os.path.isfile(exe_path) and (not has_vulkan or os.path.isfile(os.path.join(wcpp_dir, vk_name))):
        log_ok(f"whisper-server verified: {exe_path}")
        return True

    if os.name == "nt":
        suffix = "windows-vulkan-x64.zip" if has_vulkan else "windows-cpu-x64.zip"
        is_zip = True
    elif "mac" in plat or "darwin" in plat:
        if not _is_apple_silicon_host(sys_plat=plat):
            log_info("Intel Mac (x86_64) uses CPU Faster-Whisper; skipping arm64 whisper-server binary.")
            return False
        suffix = "darwin-metal-arm64.tar.gz"
        is_zip = False
    elif has_vulkan:
        suffix = "linux-vulkan-x86_64.tar.gz"
        is_zip = False
    else:
        suffix = "linux-cpu-x86_64.tar.gz"
        is_zip = False

    url = f"https://github.com/lemonade-sdk/whisper.cpp-rocm/releases/download/v1.8.4/whisper-v1.8.4-{suffix}"
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/lemonade-sdk/whisper.cpp-rocm/releases/latest",
            headers={"User-Agent": "badwords-setup"},
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            rel = json.loads(resp.read().decode("utf-8"))
            for asset in rel.get("assets") or []:
                dl = str(asset.get("browser_download_url", ""))
                if dl.endswith(suffix):
                    url = dl
                    break
    except Exception:
        pass

    log_step(f"Downloading prebuilt whisper.cpp server ({'Vulkan GPU' if has_vulkan else 'CPU'})...")
    tmp_dir = tempfile.mkdtemp(prefix="bw_wcpp_")
    try:
        arc = os.path.join(tmp_dir, "wcpp.zip" if is_zip else "wcpp.tar.gz")
        if not download(url, arc):
            log_warn("Failed to download prebuilt whisper-server runtime.")
            return False
        ext = os.path.join(tmp_dir, "ext")
        os.makedirs(ext, exist_ok=True)
        if is_zip:
            import zipfile
            with zipfile.ZipFile(arc) as zf:
                zf.extractall(ext)
        else:
            subprocess.run(["tar", "-xzf", arc, "-C", ext], check=True)
        src_folder = None
        for root, _dirs, files in os.walk(ext):
            if exe_name in files:
                src_folder = root
                break
        if src_folder:
            os.makedirs(wcpp_dir, exist_ok=True)
            for fname in os.listdir(src_folder):
                sp = os.path.join(src_folder, fname)
                if os.path.isfile(sp) and (fname == exe_name or fname.endswith((".dll", ".dylib")) or ".so" in fname):
                    dp = os.path.join(wcpp_dir, fname)
                    shutil.copy2(sp, dp)
                    if os.name != "nt":
                        os.chmod(dp, 0o755)
            log_ok(f"whisper-server installed in {wcpp_dir}")
            return True
    except Exception as e:
        log_warn(f"whisper-server setup warning: {e}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return False

# ── Cancellation ─────────────────────────────────────────────
class UserCancelled(Exception):
    pass

# ── Single-keypress input ─────────────────────────────────────
def getch():
    """Read one keypress immediately (no Enter needed). Returns char or 'ESC'."""
    if os.name == "nt":
        import msvcrt
        while True:
            ch = msvcrt.getch()
            if ch in (b"\x00", b"\xe0"):
                msvcrt.getch()
                continue
            if ch in (b"\x1b", b"\x03"):
                return "ESC"
            try:
                return ch.decode("utf-8")
            except Exception:
                continue
    else:
        import tty, termios, select
        fd = sys.stdin.fileno()
        try:
            old = termios.tcgetattr(fd)
        except (termios.error, OSError):
            # stdin is not a TTY (pipe, subshell, etc.) — try /dev/tty directly (macOS Python 3.14+)
            try:
                with open("/dev/tty", "rb", buffering=0) as tty_f:
                    import tty as _tty_mod
                    tty_fd = tty_f.fileno()
                    old_tty = termios.tcgetattr(tty_fd)
                    try:
                        _tty_mod.setraw(tty_fd)
                        ch = tty_f.read(1).decode("utf-8", errors="replace")
                        if ch in ("\x1b", "\x03"):
                            return "ESC"
                        return ch if ch else "ESC"
                    finally:
                        termios.tcsetattr(tty_fd, termios.TCSADRAIN, old_tty)
            except (OSError, termios.error):
                # Last resort: plain readline (CI / headless environments)
                line = sys.stdin.readline()
                return line[0] if line else "ESC"
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
            if ch in ("\x1b", "\x03"):
                r, _, _ = select.select([sys.stdin], [], [], 0.05)
                if r:
                    sys.stdin.read(10)
                return "ESC"
            return ch if ch else "ESC"
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)

def readline_with_esc(show_cursor=True):
    """Read a line character-by-character. ESC/Ctrl+C cancels → raises UserCancelled.
    Handles bracketed paste (Windows Terminal ConPTY) and direct Ctrl+V / Cmd+V."""
    if os.name == "nt":
        import msvcrt
        buf = []

        def _win_paste_from_clipboard():
            """Try to read clipboard text on Windows."""
            # Method 1: ctypes WinAPI — must set proper argtypes/restype
            # to avoid truncating 64-bit HANDLE/pointer values.
            try:
                import ctypes
                import ctypes.wintypes as wt
                u32 = ctypes.windll.user32
                k32 = ctypes.windll.kernel32
                u32.OpenClipboard.argtypes = [wt.HWND]
                u32.OpenClipboard.restype = wt.BOOL
                u32.GetClipboardData.argtypes = [wt.UINT]
                u32.GetClipboardData.restype = wt.HANDLE
                u32.CloseClipboard.argtypes = []
                u32.CloseClipboard.restype = wt.BOOL
                k32.GlobalLock.argtypes = [wt.HANDLE]
                k32.GlobalLock.restype = ctypes.c_void_p
                k32.GlobalUnlock.argtypes = [wt.HANDLE]
                k32.GlobalUnlock.restype = wt.BOOL
                if u32.OpenClipboard(0):
                    try:
                        hData = u32.GetClipboardData(13)  # CF_UNICODETEXT
                        if hData:
                            pData = k32.GlobalLock(hData)
                            if pData:
                                text = ctypes.wstring_at(pData)
                                k32.GlobalUnlock(hData)
                                return text
                    finally:
                        u32.CloseClipboard()
            except Exception:
                pass
            # Method 2: PowerShell fallback — force UTF-8 output to avoid cp1250 crash
            try:
                r = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; Get-Clipboard"],
                    capture_output=True, text=False, timeout=3
                )
                if r.returncode == 0 and r.stdout:
                    return r.stdout.decode("utf-8", errors="replace")
            except Exception:
                pass
            return ""

        while True:
            ch = msvcrt.getwch()
            if ch == "\x03":
                raise UserCancelled()

            # ESC — could be a plain ESC or a bracketed paste from Windows Terminal.
            # Windows Terminal (ConPTY) sends paste as \x1b[200~...\x1b[201~
            # but characters may arrive with a slight delay. Wait before deciding.
            if ch == "\x1b":
                time.sleep(0.05)  # give WT time to deliver the rest of the sequence
                if msvcrt.kbhit():
                    next_ch = msvcrt.getwch()
                    if next_ch == "[":
                        # Read digits to distinguish \x1b[200~ (paste start) from arrow keys etc.
                        digits = ""
                        while msvcrt.kbhit():
                            c2 = msvcrt.getwch()
                            if c2 == "~":
                                break
                            if c2.isdigit():
                                digits += c2
                                continue
                            # Non-digit, non-~: it's a regular ANSI key (e.g. arrow)
                            # consume and stop
                            digits = ""
                            break
                        if digits == "200":
                            # Bracketed paste start — collect until \x1b[201~
                            while True:
                                if not msvcrt.kbhit():
                                    # Paste chars from ConPTY can arrive slowly.
                                    # Wait up to 100ms before giving up.
                                    _paste_deadline = time.time() + 0.1
                                    while time.time() < _paste_deadline:
                                        if msvcrt.kbhit():
                                            break
                                        time.sleep(0.005)
                                    if not msvcrt.kbhit():
                                        break
                                pc = msvcrt.getwch()
                                if pc == "\x1b":
                                    # Consume [201~
                                    while msvcrt.kbhit():
                                        ec = msvcrt.getwch()
                                        if ec == "~":
                                            break
                                    break
                                if pc in ("\r", "\n"):
                                    break
                                if pc.isprintable():
                                    buf.append(pc)
                                    sys.stdout.write(pc)
                            sys.stdout.flush()
                        # else: consumed a regular ANSI escape sequence
                    elif next_ch == "O":
                        if msvcrt.kbhit():
                            msvcrt.getwch()
                    continue
                else:
                    raise UserCancelled()

            if ch in ("\r", "\n"):
                sys.stdout.write("\r\n"); sys.stdout.flush()
                return "".join(buf)
            if ch in ("\x08", "\x7f"):
                if buf:
                    buf.pop()
                    sys.stdout.write("\b \b"); sys.stdout.flush()
                continue
            # Ctrl+V — explicit paste shortcut
            if ch == "\x16":
                raw_paste = _win_paste_from_clipboard()
                for c in raw_paste:
                    if c in ("\r", "\n"):
                        break
                    if c.isprintable():
                        buf.append(c)
                        sys.stdout.write(c)
                sys.stdout.flush()
                continue
            if ch in ("\x00", "\xe0"):
                if msvcrt.kbhit():
                    msvcrt.getwch()
                continue
            if ch.isprintable():
                buf.append(ch)
                sys.stdout.write(ch); sys.stdout.flush()
    else:
        import tty, termios, select
        fd = sys.stdin.fileno()
        try:
            old = termios.tcgetattr(fd)
        except (termios.error, OSError):
            # stdin is not a TTY — try /dev/tty directly (macOS Python 3.14+)
            try:
                tty_raw = open("/dev/tty", "r+b", buffering=0)
                old_tty = termios.tcgetattr(tty_raw.fileno())
                import tty as _tty_mod
                _tty_mod.setraw(tty_raw.fileno())
                buf_tty = []
                try:
                    while True:
                        ch = tty_raw.read(1).decode("utf-8", errors="replace")
                        if not ch or ch == "\x03":
                            raise UserCancelled()
                        if ch == "\x1b":
                            raise UserCancelled()
                        if ch in ("\r", "\n"):
                            tty_raw.write(b"\r\n"); tty_raw.flush()
                            return "".join(buf_tty)
                        if ch in ("\x7f", "\x08"):
                            if buf_tty:
                                buf_tty.pop()
                                tty_raw.write(b"\x08 \x08"); tty_raw.flush()
                            continue
                        if ch.isprintable():
                            buf_tty.append(ch)
                            tty_raw.write(ch.encode()); tty_raw.flush()
                finally:
                    termios.tcsetattr(tty_raw.fileno(), termios.TCSADRAIN, old_tty)
                    tty_raw.close()
            except (OSError, termios.error):
                # Last resort: plain input() for CI / headless environments
                try:
                    return input()
                except (EOFError, KeyboardInterrupt):
                    raise UserCancelled()
        buf = []
        try:
            tty.setraw(fd)
            while True:
                ch = sys.stdin.read(1)
                if not ch or ch == "\x03":
                    raise UserCancelled()
                if ch == "\x1b":
                    r, _, _ = select.select([sys.stdin], [], [], 0.05)
                    if r:
                        next_ch = sys.stdin.read(1)
                        if next_ch == "[":
                            # Read up to 3 digits + ~ to detect bracketed paste \x1b[200~
                            r2, _, _ = select.select([sys.stdin], [], [], 0.05)
                            if r2:
                                digits = ""
                                while True:
                                    rc2, _, _ = select.select([sys.stdin], [], [], 0.05)
                                    if not rc2:
                                        break
                                    c2 = sys.stdin.read(1)
                                    if c2 == "~":
                                        break
                                    if c2.isdigit():
                                        digits += c2
                                    else:
                                        digits = ""
                                        break
                                if digits == "200":
                                    # Bracketed paste — collect until \x1b[201~
                                    while True:
                                        rp, _, _ = select.select([sys.stdin], [], [], 0.2)
                                        if not rp:
                                            break
                                        pc = sys.stdin.read(1)
                                        if pc == "\x1b":
                                            rend, _, _ = select.select([sys.stdin], [], [], 0.05)
                                            if rend:
                                                sys.stdin.read(10)
                                            break
                                        if pc in ("\r", "\n"):
                                            break
                                        if pc.isprintable():
                                            buf.append(pc)
                                            sys.stdout.write(pc)
                                    sys.stdout.flush()
                                # else: regular ANSI escape, already consumed
                            continue
                        elif next_ch == "O":
                            r2, _, _ = select.select([sys.stdin], [], [], 0.05)
                            if r2:
                                sys.stdin.read(1)
                            continue
                        continue
                    else:
                        raise UserCancelled()
                if ch in ("\r", "\n"):
                    sys.stdout.write("\r\n"); sys.stdout.flush()
                    return "".join(buf)
                if ch in ("\x7f", "\x08"):
                    if buf:
                        buf.pop()
                        sys.stdout.write("\b \b"); sys.stdout.flush()
                    continue
                # Ctrl+V — try to read clipboard via system tools (Linux/macOS)
                if ch == "\x16":
                    try:
                        clip_txt = ""
                        for _cmd in (["pbpaste"],
                                     ["xclip", "-selection", "clipboard", "-o"],
                                     ["xsel", "--clipboard", "--output"]):
                            try:
                                res = subprocess.run(_cmd, capture_output=True,
                                                     text=True, encoding="utf-8", errors="replace", timeout=2)
                                if res.returncode == 0 and res.stdout:
                                    clip_txt = res.stdout
                                    break
                            except (FileNotFoundError, subprocess.TimeoutExpired):
                                continue
                        for c in clip_txt:
                            if c in ("\r", "\n"):
                                break
                            if c.isprintable():
                                buf.append(c)
                                sys.stdout.write(c)
                        sys.stdout.flush()
                    except Exception:
                        pass
                    continue
                if ch.isprintable():
                    buf.append(ch)
                    sys.stdout.write(ch); sys.stdout.flush()
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        return "".join(buf)



# ── UI ───────────────────────────────────────────────────────
def _resize(w=TERM_W, h=TERM_H):
    """Resize terminal window.
    IMPORTANT: On Windows Terminal (ConPTY), Win32 console API calls like
    SetConsoleScreenBufferSize / SetConsoleWindowInfo BREAK the pipe and
    cause every subsequent write to crash with WinError 233. We MUST skip
    them when WT_SESSION is detected.  mode con is safe everywhere."""
    if os.name == "nt":
        # mode con: works on classic CMD, also works on WT (resizes the buffer/tab)
        os.system(f"mode con cols={w} lines={h}")
        if not _IS_WINDOWS_TERMINAL:
            # Classic CMD only: Win32 API resize for extra reliability
            try:
                import ctypes
                STD_OUT = ctypes.windll.kernel32.GetStdHandle(-11)
                ctypes.windll.kernel32.SetConsoleScreenBufferSize(
                    STD_OUT, w | (9999 << 16)
                )
                class SMALL_RECT(ctypes.Structure):
                    _fields_ = [("Left", ctypes.c_short), ("Top", ctypes.c_short),
                               ("Right", ctypes.c_short), ("Bottom", ctypes.c_short)]
                rect = SMALL_RECT(0, 0, w - 1, h - 1)
                ctypes.windll.kernel32.SetConsoleWindowInfo(STD_OUT, True, ctypes.byref(rect))
            except Exception:
                pass
    else:
        # ANSI resize works in Terminal.app (macOS) and most Linux terminals.
        mac_h = max(h - 2, 24) if ("darwin" in PLAT or "mac" in PLAT) else h
        sys.stdout.write(f"\033[8;{mac_h};{w}t")
        sys.stdout.flush()
    time.sleep(0.2)

def _set_title(title="BadWords Setup"):
    """Set the terminal window title."""
    if os.name == "nt":
        os.system(f"title {title}")
    elif "mac" in PLAT or "darwin" in PLAT:
        # macOS terminal natively appends process name, which we already set to "BadWords Setup" via bash.
        # Setting ANSI title here creates a duplicate like "BadWords Setup — BadWords Setup".
        pass
    else:
        sys.stdout.write(f"\033]0;{title}\007")
        sys.stdout.flush()

def clear():
    os.system("cls" if os.name == "nt" else "clear")

def header():
    clear()
    console.print()
    console.print(Text("BadWords Installer", style="bold white"), justify="center", no_wrap=True)
    console.print(Text("Cross-Platform Setup  —  Linux / Windows / macOS", style="dim"), justify="center", no_wrap=True)
    console.print()
    console.print(Text(f"{PAD}Tip: For a fresh install or update, choose [1] and press Enter at every prompt.", style="green"), no_wrap=True)
    console.print()

def menu():
    console.print(Text(f"{PAD}Installation Options:", style="bold white"), no_wrap=True)
    console.print()
    items = [
        ("[1]", "bold green",  "Standard Install / Update",
         "Install or update BadWords. Keeps your settings and models."),
        ("[2]", "bold cyan",   "Repair Installation",
         "Replace core files only. Keeps your settings and models."),
        ("[3]", "bold blue",   "Move Installation",
         "Relocate BadWords to a different folder."),
        ("[4]", "bold yellow", "Complete Reset",
         "Delete EVERYTHING and reinstall from scratch."),
        ("[5]", "bold red",    "Uninstall",
         "Remove BadWords completely from this system."),
    ]
    for key, style, name, desc in items:
        t = Text(no_wrap=True)
        t.append(f"{PAD}{key} ", style=style)
        t.append(f"{name}\n", style="bright_white")
        t.append(f"{PAD}    {desc}", style="dim")
        console.print(t, no_wrap=True)
        console.print()
    console.print(Text(f"{PAD}[0] Exit", style="white"), no_wrap=True)
    console.print()

def prompt_choice():
    """Single keypress — no Enter needed. Scrollbar stays locked during menu."""
    console.print()
    console.print(Text(f"{PAD}Choose a menu option [1,2,3,4,5,0] : ", style="green"), end="", no_wrap=True)
    sys.stdout.flush()
    ch = getch()
    console.print(Text(ch if ch != "ESC" else "ESC", style="dim"))
    return ch

def pause(msg=None):
    msg = msg or f"{PAD}Press Enter to return to the menu..."
    _set_scrollbar(True)   # let user scroll while reading results
    console.print()
    console.print(Text(msg, style="dim"), no_wrap=True)
    try:
        readline_with_esc()
    except (UserCancelled, KeyboardInterrupt):
        pass

def log_info(msg):  _log_print("[INFO]", msg, "green",      "green")
def log_step(msg):  _log_print("[....]", msg, "cyan",       "cyan")
def log_ok(msg):    _log_print("[ OK ]", msg, "bold green",  "bold green")
def log_warn(msg):
    _log_print("[WARN]", msg, "yellow", "yellow")
    if _DEBUG_LOG_FILE: _log_print("[INFO]", f"More info in: {_DEBUG_LOG_FILE}", "dim", "dim")

def log_err(msg):
    _log_print("[ERR!]", msg, "bold red", "bold red")
    if _DEBUG_LOG_FILE: _log_print("[INFO]", f"More info in: {_DEBUG_LOG_FILE}", "dim", "dim")

# Continuation lines are indented to align with the text start,
# not crammed at the left edge.
_LOG_PFX_LEN = len(PAD) + 7   # "    [TAG] " = 4 + 7 chars

def _log_print(tag, msg, tag_style, msg_style):
    debug_log(f"{tag} {msg}")
    prefix    = f"{PAD}{tag} "
    available = TERM_W - 2 * _LOG_PFX_LEN  # symmetric right margin
    indent    = " " * _LOG_PFX_LEN

    if len(msg) <= available:
        # Fits on first line — print normally
        t = Text(no_wrap=True)
        t.append(prefix, style=tag_style)
        t.append(msg, style=msg_style)
        console.print(t, no_wrap=True)
        return

    # Break at last space within available window (word-wrap)
    bp = msg.rfind(' ', 0, available + 1)
    if bp > 0:
        first = msg[:bp]
        rest  = msg[bp + 1:]
    else:
        # No space in range: print everything on the tag line (terminal handles overflow)
        first = msg
        rest  = ""

    # First line (tag prefix + first chunk)
    t = Text(no_wrap=True)
    t.append(prefix, style=tag_style)
    t.append(first,  style=msg_style)
    console.print(t, no_wrap=True)

    # Continuation: ONE print call with soft_wrap=True.
    # Rich outputs the text as-is without inserting any \n mid-string.
    # The terminal soft-wraps if needed — clipboard selection gives the
    # full unbroken string (no embedded newlines or indent spaces).
    if rest:
        console.print(Text(indent + rest, style=msg_style), soft_wrap=True)

# ── Scrollbar control (Windows CMD) ──────────────────────────
def _set_scrollbar(enabled: bool):
    """Keep CMD scroll buffer always large so content is never lost.
    The 'enabled' flag is kept for API compatibility but we never shrink the buffer.
    SKIP on Windows Terminal — SetConsoleScreenBufferSize breaks ConPTY pipe."""
    if os.name != "nt" or _IS_WINDOWS_TERMINAL:
        return
    try:
        import ctypes
        STD_OUT = ctypes.windll.kernel32.GetStdHandle(-11)
        # Always 9999 — never shrink to TERM_H (that would cut history)
        ctypes.windll.kernel32.SetConsoleScreenBufferSize(STD_OUT, TERM_W | (9999 << 16))
    except Exception:
        pass


def _win_enable_quick_edit():
    """Enable Quick Edit Mode on Windows so users can select and copy text
    from the terminal with the mouse at any time."""
    if os.name != "nt":
        return
    try:
        import ctypes
        STD_IN = ctypes.windll.kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_ulong()
        if ctypes.windll.kernel32.GetConsoleMode(STD_IN, ctypes.byref(mode)):
            # ENABLE_MOUSE_INPUT      = 0x0010
            # ENABLE_QUICK_EDIT_MODE  = 0x0040
            # ENABLE_EXTENDED_FLAGS   = 0x0080  (must be set to use Quick Edit)
            mode.value |= 0x0010 | 0x0040 | 0x0080
            ctypes.windll.kernel32.SetConsoleMode(STD_IN, mode.value)
    except Exception:
        pass

# ── Spinner (runs in background thread during heavy ops) ──────
_ANSI_CYAN  = "\033[36m"
_ANSI_RESET = "\033[0m"

class Spinner:
    FRAMES = ["|", "/", "-", "\\"]

    def __init__(self, label):
        self.label   = label
        self._done   = threading.Event()
        self._thread = threading.Thread(target=self._spin, daemon=True)

    def _spin(self):
        i = 0
        while not self._done.is_set():
            frame     = self.FRAMES[i % len(self.FRAMES)]
            line_text = f"{PAD}[{frame}]  {self.label}"
            # Pad without ANSI length confusion
            padding   = " " * max(0, TERM_W - 1 - len(line_text))
            sys.stdout.write(f"\r{_ANSI_CYAN}{line_text}{_ANSI_RESET}{padding}")
            sys.stdout.flush()
            time.sleep(0.09)
            i += 1

    def start(self):
        self._thread.start()
        return self

    def done(self, ok=True):
        self._done.set()
        self._thread.join()
        # Clear spinner line
        sys.stdout.write(f"\r{' ' * (TERM_W - 1)}\r")
        sys.stdout.flush()
        tag   = "[ OK ]" if ok else "[ERR!]"
        color = "bold green" if ok else "bold red"
        _log_print(tag, self.label, color, color)

# ── Utility ──────────────────────────────────────────────────
def md5(path):
    try:
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except Exception:
        return None

def download(url, dest):
    """Download url → dest. Returns True on success. Windows-aware."""
    if shutil.which("curl"):
        r = subprocess.run(["curl", "-fsSL", "--retry", "3", url, "-o", dest],
                           capture_output=True)
        return r.returncode == 0 and os.path.isfile(dest)
    if shutil.which("wget"):
        r = subprocess.run(["wget", "-qO", dest, url], capture_output=True)
        return r.returncode == 0 and os.path.isfile(dest)
    # Fallback: PowerShell (always available on Windows)
    if os.name == "nt":
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"Invoke-WebRequest -Uri '{url}' -OutFile '{dest}' -UseBasicParsing"],
            capture_output=True
        )
        return r.returncode == 0 and os.path.isfile(dest)
    return False

def is_prerelease_tag(tag):
    """Returns True when a tag carries a prerelease suffix (-beta, -alpha, -rc, -pre, -dev)."""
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


def parse_version_key(tag):
    """Parses tag into a comparable SemVer tuple so 4.1.2 < 4.2.0-beta < 4.2.0-beta.2 < 4.2.0."""
    clean = str(tag or "").strip().lstrip("vV")
    if not clean:
        return (0, 0, 0, 0, ())
    m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-_.+]?([A-Za-z0-9._-]+))?$", clean)
    if not m:
        return (0, 0, 0, 0, ())
    nums = (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))
    pre_raw = (m.group(4) or "").strip()
    if not pre_raw:
        return nums + (1, ())
    stage_rank = {"dev": "0dev", "a": "1alpha", "alpha": "1alpha", "b": "2beta", "beta": "2beta", "pre": "3pre", "rc": "4rc"}
    tokens = []
    for tok in re.findall(r"\d+|[a-z]+", pre_raw.lower()):
        if tok.isdigit():
            tokens.append((0, int(tok), ""))
        else:
            tokens.append((1, 0, stage_rank.get(tok, f"5{tok}")))
    return nums + (0, tuple(tokens))


def get_latest_tag(force_main=False):
    """Return (tag, zip_url, source_repo). Uses release asset ZIP (stable structure)."""
    if force_main:
        return "main", "https://github.com/veritus-git/BadWords/archive/refs/heads/main.zip", "GitHub (dev)"
    import json, urllib.request

    def _pick_asset_url(assets, tag):
        if PLAT.startswith("win"):
            kws = ["windows", "win"]
        elif "darwin" in PLAT or "mac" in PLAT:
            kws = ["linux", "mac", "macos"]   # macOS uses Linux zip
        else:
            kws = ["linux"]
        for kw in kws:
            for a in assets:
                if kw in a["name"].lower() and a["name"].endswith(".zip"):
                    return a["browser_download_url"]
        for a in assets:
            if a["name"].endswith(".zip"):
                return a["browser_download_url"]
        return f"https://github.com/veritus-git/BadWords/archive/refs/tags/{tag}.zip"

    GH_API = "https://api.github.com/repos/veritus-git/BadWords/releases/latest"
    UA     = "BadWords-Installer/2.0 (https://github.com/veritus-git/BadWords)"

    # --- Try urllib first (with proper User-Agent GitHub requires) ---
    try:
        req = urllib.request.Request(GH_API, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
            tag  = data.get("tag_name", "")
            if tag:
                return tag, _pick_asset_url(data.get("assets", []), tag), "GitHub"
    except Exception:
        pass

    # --- Fallback: ask curl/wget to call the API (handles SSL quirks on macOS) ---
    try:
        import subprocess as _sp
        _hdrs = ["-H", f"User-Agent: {UA}", "-H", "Accept: application/vnd.github+json"]
        if shutil.which("curl"):
            r = _sp.run(["curl", "-fsSL", "--max-time", "15"] + _hdrs + [GH_API],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0 and r.stdout:
                data = json.loads(r.stdout)
                tag  = data.get("tag_name", "")
                if tag:
                    return tag, _pick_asset_url(data.get("assets", []), tag), "GitHub"
    except Exception:
        pass

    # --- GitLab fallback (prefer latest stable release, skip -beta/-alpha/-rc) ---
    try:
        GL_API = "https://gitlab.com/api/v4/projects/badwords%2FBadWords/releases"
        req = urllib.request.Request(GL_API, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
            if isinstance(data, list) and data:
                stable = [rel for rel in data if isinstance(rel, dict) and rel.get("tag_name") and not is_prerelease_tag(rel.get("tag_name"))]
                chosen = max(stable, key=lambda rel: parse_version_key(rel.get("tag_name")), default=None) if stable else data[0]
                tag = chosen.get("tag_name", "") if isinstance(chosen, dict) else ""
                if tag:
                    return tag, f"https://gitlab.com/badwords/BadWords/-/archive/{tag}/BadWords-{tag}.zip", "GitLab"
    except Exception:
        pass

    return "main", "", ""

def fetch_git_branches():
    """Fetches list of git branch names from GitHub / GitLab."""
    UA = "BadWords-Installer/2.0 (https://github.com/veritus-git/BadWords)"
    GH_BRANCHES = "https://api.github.com/repos/veritus-git/BadWords/branches"
    import json, urllib.request

    try:
        req = urllib.request.Request(GH_BRANCHES, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
            if isinstance(data, list):
                branches = [b["name"] for b in data if isinstance(b, dict) and "name" in b]
                if branches:
                    return branches
    except Exception:
        pass

    if shutil.which("curl"):
        try:
            r = subprocess.run(["curl", "-fsSL", "--max-time", "10", "-H", f"User-Agent: {UA}", GH_BRANCHES],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0 and r.stdout:
                data = json.loads(r.stdout)
                if isinstance(data, list):
                    branches = [b["name"] for b in data if isinstance(b, dict) and "name" in b]
                    if branches:
                        return branches
        except Exception:
            pass

    # GitLab fallback
    try:
        GL_BRANCHES = "https://gitlab.com/api/v4/projects/badwords%2FBadWords/repository/branches"
        req = urllib.request.Request(GL_BRANCHES, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
            if isinstance(data, list):
                branches = [b["name"] for b in data if isinstance(b, dict) and "name" in b]
                if branches:
                    return branches
    except Exception:
        pass

    return ["main", "dev-v4"]

def parse_releases_metadata(data, source="github"):
    """Normalizes GitHub/GitLab release payload into sorted v4+ entries with prerelease flags."""
    entries = {}
    if not isinstance(data, list):
        return []
    for rel in data:
        if not isinstance(rel, dict):
            continue
        if source == "github" and rel.get("draft", False):
            continue
        tag = str(rel.get("tag_name") or "").strip()
        if not tag or parse_version_key(tag)[0] < 4:
            continue
        is_pre = bool(rel.get("prerelease", False)) or is_prerelease_tag(tag)
        if tag in entries:
            entries[tag]["prerelease"] = entries[tag]["prerelease"] or is_pre
        else:
            entries[tag] = {"tag": tag, "prerelease": is_pre}
    return sorted(entries.values(), key=lambda r: parse_version_key(r["tag"]), reverse=True)


def fetch_git_releases():
    """Fetches list of git release metadata (>= 4.0.0) from GitHub / GitLab, sorted descending."""
    UA = "BadWords-Installer/2.0 (https://github.com/veritus-git/BadWords)"
    GH_RELEASES = "https://api.github.com/repos/veritus-git/BadWords/releases"
    GL_RELEASES = "https://gitlab.com/api/v4/projects/badwords%2FBadWords/releases"
    import json, urllib.request

    for source, url in (("github", GH_RELEASES), ("gitlab", GL_RELEASES)):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=10) as r:
                parsed = parse_releases_metadata(json.load(r), source=source)
                if parsed:
                    return parsed
        except Exception:
            pass
        if shutil.which("curl"):
            try:
                r = subprocess.run(["curl", "-fsSL", "--max-time", "10", "-H", f"User-Agent: {UA}", url],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
                if r.returncode == 0 and r.stdout:
                    parsed = parse_releases_metadata(json.loads(r.stdout), source=source)
                    if parsed:
                        return parsed
            except Exception:
                pass
    return []


def fetch_git_versions():
    """Fetches list of git release tags (>= 4.0.0) from GitHub / GitLab, sorted descending."""
    return [r["tag"] for r in fetch_git_releases()]

def detect_existing_install(default_dir, resolve_script_dirs):
    """Detect existing installation via system registration (Registry/.desktop), Resolve wrappers, or default dir."""
    # 1. Windows Registry check
    if PLAT.startswith("win"):
        try:
            import winreg
            for root_key in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(root_key, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\BadWords") as key:
                        val, _ = winreg.QueryValueEx(key, "InstallLocation")
                        if val and os.path.isdir(val) and os.path.isfile(os.path.join(val, "main.py")):
                            return os.path.abspath(val)
                except Exception:
                    pass
        except Exception:
            pass

    # 2. Linux .desktop check
    if PLAT.startswith("linux"):
        home = os.path.expanduser("~")
        for df in [os.path.join(home, ".local", "share", "applications", "badwords.desktop"),
                   os.path.join(home, ".local", "share", "applications", "BadWords.desktop"),
                   "/usr/share/applications/badwords.desktop"]:
            if os.path.isfile(df):
                try:
                    with open(df, encoding="utf-8") as f:
                        for line in f:
                            if line.startswith("Path="):
                                p = line.split("=", 1)[1].strip()
                                if os.path.isdir(p) and os.path.isfile(os.path.join(p, "main.py")):
                                    return os.path.abspath(p)
                except Exception:
                    pass

    # 3. macOS App Bundle check
    if "darwin" in PLAT or "mac" in PLAT:
        home = os.path.expanduser("~")
        for app_dir in [os.path.join(home, "Applications", "BadWords.app"), "/Applications/BadWords.app"]:
            cfg = os.path.join(app_dir, "Contents", "Resources", "BadWords.cfg")
            if os.path.isfile(cfg):
                try:
                    with open(cfg, encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if line.startswith("INSTALL_DIR="):
                                p = line.split("=", 1)[1].strip()
                                if os.path.isdir(p) and (os.path.isfile(os.path.join(p, "main.py")) or os.path.isfile(os.path.join(p, "src", "main.py"))):
                                    return os.path.abspath(p)
                except Exception:
                    pass
            launcher = os.path.join(app_dir, "Contents", "MacOS", "BadWords")
            if os.path.isfile(launcher):
                try:
                    with open(launcher, encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if line.startswith("cd \"") and line.endswith("\""):
                                p = line[4:-1]
                                if os.path.isdir(p) and os.path.isfile(os.path.join(p, "main.py")):
                                    return os.path.abspath(p)
                except Exception:
                    pass

    # 4. Resolve wrappers check
    for resolve_dir in resolve_script_dirs:
        for wf in [os.path.join(resolve_dir, "BadWords.py"),
                   os.path.join(resolve_dir, "Badwords.py"),
                   os.path.join(resolve_dir, "BadWords (Linux).py"),
                   os.path.join(resolve_dir, "BadWords (Mac).py"),
                   os.path.join(resolve_dir, "BadWords (Windows).py")]:
            if not os.path.isfile(wf):
                continue
            try:
                with open(wf, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("INSTALL_DIR"):
                            val = line.split("=", 1)[1].strip().strip("r\"'")
                            if os.path.isdir(val) and os.path.isfile(os.path.join(val, "main.py")):
                                return os.path.abspath(val)
            except Exception:
                pass

    # 5. Default directory check
    if os.path.isdir(default_dir) and os.path.isfile(os.path.join(default_dir, "main.py")):
        return os.path.abspath(default_dir)

    return None

def two_way_sync(src_paths, dst, protected_files, protected_dirs):
    for src in src_paths:
        if not os.path.exists(src):
            continue
        for root, dirs, files in os.walk(src):
            rel = os.path.relpath(root, src)
            dst_dir = dst if rel == "." else os.path.join(dst, rel)
            os.makedirs(dst_dir, exist_ok=True)
            for fname in files:
                sp = os.path.join(root, fname)
                dp = os.path.join(dst_dir, fname)
                if md5(sp) != md5(dp):
                    shutil.copy2(sp, dp)
                    debug_log(f"Updated: {os.path.join(rel, fname)}")
    for item in os.listdir(dst):
        dp = os.path.join(dst, item)
        in_src = any(os.path.exists(os.path.join(s, item)) for s in src_paths)
        if os.path.isdir(dp):
            if item not in protected_dirs and not in_src:
                debug_log(f"Removing obsolete dir: {item}")
                shutil.rmtree(dp)
        else:
            if item not in protected_files and not in_src:
                debug_log(f"Removing obsolete file: {item}")
                os.remove(dp)

def _clean_legacy_inno_setup(install_dir):
    """Silently cleans up old Inno Setup uninstaller files and registry keys on Windows."""
    if not PLAT.startswith("win"): return
    import winreg
    
    # 1. Delete uninstaller files
    for f in ["unins000.exe", "unins000.dat", "unins000.msg"]:
        p = os.path.join(install_dir, f)
        if os.path.isfile(p):
            try: os.remove(p)
            except Exception: pass

    # 2. Delete registry keys from HKCU and HKLM
    paths = [
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
        r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    ]
    
    def delete_reg_key(hive_str, subkey):
        try:
            cf = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
            subprocess.run(["reg", "delete", f"{hive_str}\\{subkey}", "/f"], 
                           creationflags=cf, capture_output=True)
        except Exception: pass

    for hive, hive_str in [(winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")]:
        for p in paths:
            try:
                with winreg.OpenKey(hive, p, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    num_subkeys = winreg.QueryInfoKey(key)[0]
                    to_delete = []
                    for i in range(num_subkeys):
                        sk_name = winreg.EnumKey(key, i)
                        try:
                            with winreg.OpenKey(key, sk_name) as sk:
                                display_name, _ = winreg.QueryValueEx(sk, "DisplayName")
                                if "BadWords" in str(display_name):
                                    to_delete.append(p + "\\" + sk_name)
                        except Exception: pass
            except Exception:
                to_delete = []
                
            for sk_path in to_delete:
                delete_reg_key(hive_str, sk_path)

def _detect_resolve_edition_info():
    """Detects Resolve edition ('Studio' vs 'Free') and version tuple."""
    info = {"installed": False, "edition": "Unknown", "version": "", "version_tuple": (0, 0, 0), "is_21_1_or_newer": False}
    try:
        if PLAT.startswith("win"):
            import winreg
            for hkey in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for subkey in (
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
                ):
                    try:
                        key = winreg.OpenKey(hkey, subkey)
                    except OSError:
                        continue
                    try:
                        for i in range(winreg.QueryInfoKey(key)[0]):
                            try:
                                sub_name = winreg.EnumKey(key, i)
                                sub_key = winreg.OpenKey(key, sub_name)
                                disp_name, _ = winreg.QueryValueEx(sub_key, "DisplayName")
                                if "DaVinci Resolve" in disp_name:
                                    info["installed"] = True
                                    info["edition"] = "Studio" if "Studio" in disp_name else "Free"
                                    try:
                                        ver, _ = winreg.QueryValueEx(sub_key, "DisplayVersion")
                                        info["version"] = ver
                                    except OSError:
                                        pass
                                    winreg.CloseKey(sub_key)
                                    break
                                winreg.CloseKey(sub_key)
                            except (OSError, ValueError):
                                continue
                    finally:
                        winreg.CloseKey(key)
                    if info["installed"]:
                        break
                if info["installed"]:
                    break

            exe_path = r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"
            if os.path.isfile(exe_path):
                info["installed"] = True
                if not info["version"]:
                    try:
                        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                               f"(Get-Item -LiteralPath '{exe_path}').VersionInfo.ProductVersion"]
                        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3, **_sp_hidden_kwargs())
                        if res.returncode == 0 and res.stdout.strip():
                            info["version"] = res.stdout.strip()
                    except Exception:
                        pass
                if info["edition"] == "Unknown":
                    try:
                        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                               f"(Get-Item -LiteralPath '{exe_path}').VersionInfo.ProductName"]
                        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3, **_sp_hidden_kwargs())
                        if res.returncode == 0 and res.stdout.strip():
                            prod_name = res.stdout.strip()
                            info["edition"] = "Studio" if "Studio" in prod_name else "Free"
                    except Exception:
                        pass

        elif "mac" in PLAT or "darwin" in PLAT:
            # Studio 21.x also installs as "DaVinci Resolve/DaVinci Resolve.app" with an identical
            # Info.plist (no "Studio" in name or bundle id), so that path alone can't tell the
            # edition apart. Keep it "Unknown" so deployment doesn't remove BadWords.py.
            candidate_apps = [
                ("/Applications/DaVinci Resolve Studio/DaVinci Resolve Studio.app", "Studio"),
                ("/Applications/DaVinci Resolve Studio.app", "Studio"),
                ("/Applications/DaVinci Resolve/DaVinci Resolve.app", "Unknown"),
                ("/Applications/DaVinci Resolve.app", "Unknown"),
            ]
            chosen_app = None
            for app_path, ed in candidate_apps:
                if os.path.isdir(app_path):
                    info["installed"] = True
                    info["edition"] = ed
                    chosen_app = app_path
                    break

            if chosen_app:
                plist_path = os.path.join(chosen_app, "Contents", "Info.plist")
                if os.path.isfile(plist_path):
                    try:
                        import plistlib
                        with open(plist_path, "rb") as f:
                            pl = plistlib.load(f)
                            info["version"] = str(pl.get("CFBundleShortVersionString") or pl.get("CFBundleVersion") or "")
                            bid = str(pl.get("CFBundleIdentifier") or "").lower()
                            dname = str(pl.get("CFBundleDisplayName") or pl.get("CFBundleName") or "").lower()
                            if "studio" in bid or "studio" in dname:
                                info["edition"] = "Studio"
                    except Exception:
                        pass

        else:
            # Linux
            resolve_bin = "/opt/resolve/bin/resolve"
            if os.path.isfile(resolve_bin):
                info["installed"] = True
                # Check documentation files in /opt/resolve/docs/
                for doc_name in ("ReadMe.html", "Welcome.txt", "License.html"):
                    doc_path = os.path.join("/opt/resolve/docs", doc_name)
                    if os.path.isfile(doc_path):
                        try:
                            with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
                                doc_content = f.read(65536)
                            import re
                            if re.search(r"DaVinci\s+Resolve\s+Studio", doc_content, re.IGNORECASE):
                                info["edition"] = "Studio"
                                break
                            elif info["edition"] == "Unknown" and re.search(r"DaVinci\s+Resolve", doc_content, re.IGNORECASE):
                                info["edition"] = "Free"
                        except Exception:
                            pass

                # Check resolve -v output
                if info["edition"] != "Studio" or not info["version"]:
                    try:
                        res = subprocess.run([resolve_bin, "-v"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2)
                        out = (res.stdout or "") + " " + (res.stderr or "")
                        if "studio" in out.lower():
                            info["edition"] = "Studio"
                        elif info["edition"] == "Unknown" and "davinci resolve" in out.lower():
                            info["edition"] = "Free"
                        if not info["version"]:
                            import re
                            m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
                            if m:
                                info["version"] = m.group(1)
                    except Exception:
                        pass

        if info["version"]:
            import re
            nums = re.findall(r"\d+", info["version"])
            if nums:
                t = tuple(int(x) for x in nums[:3])
                while len(t) < 3:
                    t = t + (0,)
                info["version_tuple"] = t
                info["is_21_1_or_newer"] = t >= (21, 1, 0)
    except Exception as e:
        debug_log(f"_detect_resolve_edition_info error: {e}")

    return info

def _create_davinci_wrappers(install_dir, resolve_dirs):
    """Generates and writes DaVinci Resolve scripts (BadWords.py and/or BadWords Bridge.lua)."""
    install_str = install_dir.replace('\\', "/")
    wrapper_content = ""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    for tmpl_cand in (
        os.path.join(script_dir, "resolve_wrapper_template.py"),
        os.path.join(install_dir, "setupfiles", "resolve_wrapper_template.py"),
        os.path.join(os.path.dirname(install_dir), "setupfiles", "resolve_wrapper_template.py"),
    ):
        if os.path.isfile(tmpl_cand):
            try:
                with open(tmpl_cand, "r", encoding="utf-8") as tf:
                    wrapper_content = tf.read().replace("__BADWORDS_INSTALL_DIR__", install_str)
                break
            except Exception as exc:
                debug_log(f"Failed to read {tmpl_cand}: {exc}")
    if not wrapper_content:
        debug_log("resolve_wrapper_template.py not found; skipping BadWords.py generation.")
    legacy_names = [
        "Badwords.py", "BadWords (Linux).py",
        "BadWords (Mac).py", "BadWords (macOS).py", "BadWords (Windows).py",
        "BadWords_Launcher.py", "BadWords.lua"
    ]

    # Clean old wrappers from ALL candidate script locations
    for rd in resolve_dirs:
        for leg in legacy_names:
            p = os.path.join(rd, leg)
            if os.path.exists(p):
                try: os.remove(p)
                except: pass

    res_info = _detect_resolve_edition_info()
    is_studio = (res_info.get("edition") == "Studio")
    # Only a confirmed Free 21.1+ drops BadWords.py; "Unknown" deploys both BadWords.py and the Bridge
    is_free_21_1 = (res_info.get("edition") == "Free" and res_info.get("is_21_1_or_newer", False))
    debug_log(f"DaVinci Resolve deployment: is_studio={is_studio}, is_free_21_1={is_free_21_1}")

    # Locate BadWords Bridge.lua source
    bridge_lua_src = None
    for cand in [
        os.path.join(install_dir, "setupfiles", "BadWords Bridge.lua"),
        os.path.join(install_dir, "BadWords Bridge.lua"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "BadWords Bridge.lua"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "setupfiles", "BadWords Bridge.lua"),
        os.path.join(os.path.dirname(install_dir), "setupfiles", "BadWords Bridge.lua"),
    ]:
        if os.path.isfile(cand):
            bridge_lua_src = cand
            break

    if not bridge_lua_src or not os.path.isfile(bridge_lua_src):
        try:
            target_tmp = os.path.join(install_dir, "setupfiles", "BadWords Bridge.lua")
            os.makedirs(os.path.dirname(target_tmp), exist_ok=True)
            url = "https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/BadWords%20Bridge.lua"
            import urllib.request
            urllib.request.urlretrieve(url, target_tmp)
            if os.path.isfile(target_tmp):
                bridge_lua_src = target_tmp
        except Exception:
            pass

    written = False
    for rd in resolve_dirs:
        try:
            os.makedirs(rd, exist_ok=True)
            wp = os.path.join(rd, "BadWords.py")
            target_lua = os.path.join(rd, "BadWords Bridge.lua")

            if is_studio:
                # ── 1. STUDIO EDITION ──────────────────────────────────────────────────────────
                # BadWords.py: deployed for Workspace -> Scripts
                # BadWords Bridge.lua: NEVER installed (removed if present)
                if wrapper_content:
                    with open(wp, "w", encoding="utf-8") as f:
                        f.write(wrapper_content)
                    os.chmod(wp, 0o755)
                    debug_log(f"BadWords.py written to: {wp}")
                    written = True

                if os.path.exists(target_lua):
                    try:
                        os.remove(target_lua)
                        debug_log(f"Removed BadWords Bridge.lua (Studio uses native scripting): {target_lua}")
                    except Exception:
                        pass

            else:
                # ── 2. FREE / UNKNOWN EDITION ──────────────────────────────────────────────────
                # BadWords.py: always deployed (harmless in Free 21.1+, never deleted based on edition)
                # BadWords Bridge.lua: deployed for Bridge connection
                if wrapper_content:
                    with open(wp, "w", encoding="utf-8") as f:
                        f.write(wrapper_content)
                    os.chmod(wp, 0o755)
                    debug_log(f"BadWords.py written to: {wp}")
                    written = True

                if bridge_lua_src and os.path.isfile(bridge_lua_src):
                    with open(bridge_lua_src, "r", encoding="utf-8") as bf:
                        b_code = bf.read()
                    clean_inst = install_dir.replace('\\', '/')
                    b_code = b_code.replace("__BADWORDS_INSTALL_DIR__", clean_inst)

                    bridge_dir = os.path.join(install_dir, "bridge")
                    try: os.makedirs(bridge_dir, exist_ok=True)
                    except Exception: pass

                    with open(target_lua, "w", encoding="utf-8") as bf:
                        bf.write(b_code)
                    os.chmod(target_lua, 0o755)
                    debug_log(f"BadWords Bridge.lua written to: {target_lua}")
                    written = True
        except Exception as exc:
            debug_log(f"Could not write scripts to {rd}: {exc}")

    return written


def _unblock_file_windows(path):
    if os.name != 'nt' or not path or not os.path.exists(path):
        return
    try:
        ads = f"{path}:Zone.Identifier"
        if os.path.exists(ads):
            os.remove(ads)
    except Exception:
        pass
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
             f"Unblock-File -LiteralPath '{path}' -ErrorAction SilentlyContinue; Remove-Item -LiteralPath '{path}:Zone.Identifier' -Force -ErrorAction SilentlyContinue"],
            capture_output=True,
            **_sp_hidden_kwargs()
        )
    except Exception:
        pass


def _unblock_tree_windows(dir_path):
    if os.name != 'nt' or not dir_path or not os.path.exists(dir_path):
        return
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
             f"Get-ChildItem -LiteralPath '{dir_path}' -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object {{ Unblock-File -LiteralPath $_.FullName -ErrorAction SilentlyContinue; Remove-Item -LiteralPath \"$($_.FullName):Zone.Identifier\" -Force -ErrorAction SilentlyContinue }}"],
            capture_output=True,
            **_sp_hidden_kwargs()
        )
    except Exception:
        pass


def _is_windows_smart_app_control_enabled():
    """Returns True if Windows 11 Smart App Control is in Enforcement mode (VerifiedAndReputablePolicyState == 1)."""
    if os.name != "nt":
        return False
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


def _should_use_native_windows_launcher():
    """Returns False when unsigned BadWords.exe should be skipped (Smart App Control or --no-native-launcher)."""
    if os.name != "nt":
        return False
    if getattr(ARGS, "no_native_launcher", False):
        return False
    if os.environ.get("BADWORDS_NO_NATIVE_LAUNCHER", "").strip().lower() in ("1", "true", "yes"):
        return False
    if _is_windows_smart_app_control_enabled():
        return False
    return True


def _create_os_shortcuts(install_dir, create_desktop=True, create_menu=True):
    install_dir = os.path.abspath(install_dir)
    main_py = os.path.join(install_dir, "main.py")
    if not os.path.isfile(main_py) and os.path.isfile(os.path.join(install_dir, "src", "main.py")):
        main_py = os.path.join(install_dir, "src", "main.py")
    icon_ico = os.path.join(install_dir, "assets", "icons", "icon_default.ico")
    if not os.path.isfile(icon_ico):
        icon_ico = os.path.join(install_dir, "icons", "icon_default.ico")
    icon_png = os.path.join(install_dir, "assets", "icons", "icon_default.png")
    if not os.path.isfile(icon_png):
        icon_png = os.path.join(install_dir, "icons", "icon_default.png")

    if os.name == "nt":
        # INVARIANT (Issue #22 / Smart App Control): When Smart App Control is enforced
        # or --no-native-launcher is requested, skip unsigned BadWords.exe and point
        # shortcuts directly to official signed venv\Scripts\pythonw.exe + main.py.
        use_native_launcher = _should_use_native_windows_launcher()
        badwords_exe = os.path.join(install_dir, "BadWords.exe")
        if use_native_launcher:
            setup_cand = os.path.join(install_dir, "setupfiles", "windows", "BadWords.exe")
            bootstrap_cand = os.path.join(os.environ.get("LOCALAPPDATA", ""), "BadWords-bootstrap", "BadWords.exe")
            repo_cand = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "BadWords.exe")
            local_cand = next((c for c in (setup_cand, repo_cand, bootstrap_cand) if os.path.isfile(c)), None)
            if local_cand:
                _unblock_file_windows(local_cand)
                need_copy = not os.path.isfile(badwords_exe)
                if not need_copy:
                    try:
                        need_copy = (
                            os.path.getsize(local_cand) != os.path.getsize(badwords_exe)
                            or os.path.getmtime(local_cand) > os.path.getmtime(badwords_exe)
                        )
                    except Exception:
                        need_copy = False
                if need_copy:
                    try:
                        shutil.copy2(local_cand, badwords_exe)
                    except Exception:
                        pass
            elif not os.path.isfile(badwords_exe):
                try:
                    import urllib.request
                    app_ver = _get_app_version(install_dir)
                    urls = [
                        "https://github.com/veritus-git/BadWords/releases/latest/download/BadWords.exe",
                        f"https://github.com/veritus-git/BadWords/releases/download/v{app_ver}/BadWords.exe",
                        f"https://github.com/veritus-git/BadWords/releases/download/{app_ver}/BadWords.exe",
                    ]
                    for url in urls:
                        try:
                            urllib.request.urlretrieve(url, badwords_exe)
                            if os.path.isfile(badwords_exe) and os.path.getsize(badwords_exe) > 10000:
                                break
                            else:
                                if os.path.isfile(badwords_exe): os.remove(badwords_exe)
                        except Exception:
                            if os.path.isfile(badwords_exe): os.remove(badwords_exe)
                except Exception:
                    pass
        else:
            log_info("Smart App Control safe mode: shortcuts configured via signed pythonw.exe (skipping unsigned BadWords.exe).")

        if use_native_launcher and os.path.isfile(badwords_exe):
            _unblock_file_windows(badwords_exe)
            target_path = badwords_exe
            args_str = ""
            shortcut_icon = f"{badwords_exe},0"
        else:
            pyw_path = os.path.join(install_dir, "venv", "Scripts", "pythonw.exe")
            target_path = pyw_path
            args_str = f'"{main_py}"'
            shortcut_icon = f"{icon_ico},0"

        ps_commands = ["$ws = New-Object -ComObject WScript.Shell;"]
        if create_desktop:
            ps_commands.append(f"$s1 = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\\BadWords.lnk'); $s1.TargetPath = '{target_path}'; $s1.Arguments = '{args_str}'; $s1.WorkingDirectory = '{install_dir}'; $s1.IconLocation = '{shortcut_icon}'; $s1.Description = 'BadWords'; $s1.Save();")
        if create_menu:
            ps_commands.append(f"$s2 = $ws.CreateShortcut([Environment]::GetFolderPath('Programs') + '\\BadWords.lnk'); $s2.TargetPath = '{target_path}'; $s2.Arguments = '{args_str}'; $s2.WorkingDirectory = '{install_dir}'; $s2.IconLocation = '{shortcut_icon}'; $s2.Description = 'BadWords'; $s2.Save();")
        
        full_script = " ".join(ps_commands)
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", full_script], capture_output=True, **_sp_hidden_kwargs())
        _unblock_tree_windows(install_dir)

        # Register in Windows Add/Remove Programs (HKCU)
        try:
            import winreg
            hkcu = winreg.HKEY_CURRENT_USER
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\BadWords"
            key = winreg.CreateKey(hkcu, key_path)
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "BadWords")
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Szymon Wolarz")
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
            winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(icon_ico))
            setup_script = os.path.join(install_dir, "setupfiles", "setup.py")
            py_bin = os.path.join(install_dir, "venv", "Scripts", "python.exe")
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'"{py_bin}" "{setup_script}" --uninstall')
            winreg.SetValueEx(key, "URLInfoAbout", 0, winreg.REG_SZ, "https://github.com/veritus-git/BadWords")
            winreg.CloseKey(key)
        except Exception as e:
            debug_log(f"Registry registration error: {e}")

    elif sys.platform.startswith("linux"):
        launcher_bin = os.path.join(install_dir, "BadWords")
        launcher_c = os.path.join(install_dir, "setupfiles", "linux", "launcher.c")
        if not os.path.isfile(launcher_c) and 'repo_root' in locals() and repo_root:
            launcher_c = os.path.join(repo_root, "setupfiles", "linux", "launcher.c")

        compiled = False
        cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
        if cc and os.path.isfile(launcher_c):
            try:
                res = subprocess.run([cc, "-O2", launcher_c, "-ldl", "-o", launcher_bin], capture_output=True)
                if res.returncode == 0 and os.path.isfile(launcher_bin):
                    compiled = True
                    os.chmod(launcher_bin, 0o755)
            except Exception:
                compiled = False

        home = os.path.expanduser("~")
        if compiled:
            exec_line = f'Exec="{launcher_bin}" %U'
            local_bin = os.path.join(home, ".local", "bin")
            if os.path.isdir(local_bin):
                bin_link = os.path.join(local_bin, "badwords")
                try:
                    if os.path.islink(bin_link) or os.path.exists(bin_link):
                        os.unlink(bin_link)
                    os.symlink(launcher_bin, bin_link)
                except Exception:
                    pass
        else:
            py_bin = os.path.join(install_dir, "venv", "bin", "python")
            if not os.path.isfile(py_bin):
                py_bin = os.path.join(install_dir, "venv", "bin", "python3")
            exec_line = f'Exec="{py_bin}" "{main_py}" %U'

        desktop_content = f"""[Desktop Entry]
Type=Application
Name=BadWords
Comment=AI Automated Profanity & Silence Detection for DaVinci Resolve
{exec_line}
Path={install_dir}
Icon={icon_png}
Terminal=false
Categories=AudioVideo;AudioVideoEditing;
StartupWMClass=BadWords
Keywords=davinci;resolve;subtitles;ai;whisper;
"""
        apps_dir = os.path.join(home, ".local", "share", "applications")
        os.makedirs(apps_dir, exist_ok=True)
        try:
            with open(os.path.join(apps_dir, "badwords.desktop"), "w", encoding="utf-8") as f:
                f.write(desktop_content)
        except Exception:
            pass

        if create_desktop:
            for dt_dir in _find_linux_desktop_dirs(home):
                dt_file = os.path.join(dt_dir, "BadWords.desktop")
                try:
                    with open(dt_file, "w", encoding="utf-8") as f:
                        f.write(desktop_content)
                    os.chmod(dt_file, 0o755)
                    subprocess.run(["gio", "set", dt_file, "metadata::trusted", "true"], capture_output=True)
                except Exception:
                    pass

        subprocess.run(["update-desktop-database", apps_dir], capture_output=True)

    elif sys.platform == "darwin":
        home = os.path.expanduser("~")
        app_dir = os.path.join(home, "Applications", "BadWords.app")
        contents = os.path.join(app_dir, "Contents")
        macos = os.path.join(contents, "MacOS")
        resources = os.path.join(contents, "Resources")
        os.makedirs(macos, exist_ok=True)
        os.makedirs(resources, exist_ok=True)

        icon_icns = os.path.join(install_dir, "assets", "icons", "icon_default.icns")
        if not os.path.isfile(icon_icns):
            icon_icns = os.path.join(install_dir, "icons", "icon_default.icns")
        if os.path.isfile(icon_icns):
            try: shutil.copy2(icon_icns, os.path.join(resources, "icon.icns"))
            except Exception: pass

        plist_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>BadWords</string>
    <key>CFBundleIconFile</key>
    <string>icon.icns</string>
    <key>CFBundleIdentifier</key>
    <string>com.veritus.badwords</string>
    <key>CFBundleName</key>
    <string>BadWords</string>
    <key>CFBundleDisplayName</key>
    <string>BadWords</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>{APP_VERSION}</string>
    <key>CFBundleVersion</key>
    <string>{APP_VERSION}</string>
    <key>LSMinimumSystemVersion</key>
    <string>11.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSPrincipalClass</key>
    <string>NSApplication</string>
</dict>
</plist>"""
        try:
            with open(os.path.join(contents, "Info.plist"), "w", encoding="utf-8") as f:
                f.write(plist_content)
        except Exception: pass

        # Write BadWords.cfg in Resources
        python_bin = os.path.join(install_dir, "venv", "bin", "python3")
        if not os.path.isfile(python_bin):
            python_bin = os.path.join(install_dir, "venv", "bin", "python")
        python_lib = ""
        try:
            p_fw = os.path.join(sys.base_prefix, "Python")
            if os.path.isfile(p_fw):
                python_lib = p_fw
            else:
                import sysconfig
                libdir = sysconfig.get_config_var('LIBDIR') or ""
                ldlibrary = sysconfig.get_config_var('LDLIBRARY') or ""
                if libdir and ldlibrary and os.path.isfile(os.path.join(libdir, ldlibrary)):
                    python_lib = os.path.join(libdir, ldlibrary)
        except Exception:
            pass

        cfg_path = os.path.join(resources, "BadWords.cfg")
        try:
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write(f"INSTALL_DIR={install_dir}\n")
                f.write(f"PYTHON_BIN={python_bin}\n")
                if python_lib:
                    f.write(f"PYTHON_LIB={python_lib}\n")
                f.write(f"MAIN_PY={main_py}\n")
        except Exception:
            pass

        # Build / Compile native Mach-O launcher (check xcode-select -p to avoid CLT popup)
        launcher_path = os.path.join(macos, "BadWords")
        launcher_c = os.path.join(install_dir, "setupfiles", "macos", "launcher.c")
        if not os.path.isfile(launcher_c) and 'repo_root' in locals() and repo_root:
            launcher_c = os.path.join(repo_root, "setupfiles", "macos", "launcher.c")

        compiled = False
        has_clt = False
        try:
            xs = subprocess.run(["xcode-select", "-p"], capture_output=True)
            has_clt = (xs.returncode == 0)
        except Exception:
            has_clt = False
        cc = shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
        if has_clt and cc and os.path.isfile(launcher_c):
            try:
                cmd = [cc, "-O2", "-o", launcher_path, launcher_c]
                res = subprocess.run(cmd, capture_output=True)
                if res.returncode == 0 and os.path.isfile(launcher_path):
                    compiled = True
                    os.chmod(launcher_path, 0o755)
            except Exception:
                compiled = False

        if not compiled:
            # Fallback shell script launcher if compilation unavailable
            launcher_script = f"""#!/bin/bash
DIR="{install_dir}"
if [ -f "$DIR/src/main.py" ]; then
    MAIN_PY="$DIR/src/main.py"
    CWD="$DIR/src"
else
    MAIN_PY="$DIR/main.py"
    CWD="$DIR"
fi

if [ -x "$DIR/venv/bin/python3" ]; then
    PY="$DIR/venv/bin/python3"
elif [ -x "$DIR/venv/bin/python" ]; then
    PY="$DIR/venv/bin/python"
else
    PY="python3"
fi

cd "$CWD"
exec "$PY" "$MAIN_PY" "$@"
"""
            try:
                with open(launcher_path, "w", encoding="utf-8") as f:
                    f.write(launcher_script)
                os.chmod(launcher_path, 0o755)
            except Exception:
                pass

        if create_desktop:
            dt_dir = os.path.join(home, "Desktop")
            if os.path.isdir(dt_dir):
                dt_link = os.path.join(dt_dir, "BadWords.app")
                try:
                    if os.path.islink(dt_link): os.unlink(dt_link)
                    elif os.path.exists(dt_link):
                        shutil.rmtree(dt_link)
                    os.symlink(app_dir, dt_link)
                except Exception: pass

        subprocess.run(["xattr", "-dr", "com.apple.quarantine", app_dir], capture_output=True)
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", app_dir], capture_output=True)
        subprocess.run(["touch", app_dir], capture_output=True)

def _remove_os_shortcuts(install_dir=None):
    home = os.path.expanduser("~")
    if os.name == "nt":
        try:
            # OneDrive-safe Desktop and Start Menu Programs lookup via SHGetFolderPathW
            # (CSIDL_DESKTOPDIRECTORY = 0x0010, CSIDL_PROGRAMS = 0x0002)
            try:
                import ctypes
                for csidl in (0x0010, 0x0002):
                    buf = ctypes.create_unicode_buffer(260)
                    if ctypes.windll.shell32.SHGetFolderPathW(0, csidl, 0, 0, buf) == 0 and buf.value:
                        csidl_lnk = os.path.join(buf.value, "BadWords.lnk")
                        if os.path.exists(csidl_lnk):
                            try: os.remove(csidl_lnk)
                            except Exception: pass
            except Exception:
                pass
            dt_lnk = os.path.join(home, "Desktop", "BadWords.lnk")
            if os.path.exists(dt_lnk):
                try: os.remove(dt_lnk)
                except Exception: pass
            appdata = os.environ.get("APPDATA")
            if appdata:
                prog_lnk = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "BadWords.lnk")
                if os.path.exists(prog_lnk):
                    try: os.remove(prog_lnk)
                    except Exception: pass
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE)
                winreg.DeleteKey(key, "BadWords")
                winreg.CloseKey(key)
            except Exception:
                pass
        except Exception:
            pass
    elif sys.platform == "darwin":
        for app_path in (
            os.path.join(home, "Applications", "BadWords.app"),
            "/Applications/BadWords.app",
            os.path.join(home, "Desktop", "BadWords.app"),
            os.path.join(home, "Desktop", "BadWords"),
        ):
            if os.path.islink(app_path):
                try: os.unlink(app_path)
                except Exception: pass
            elif os.path.isdir(app_path):
                try: shutil.rmtree(app_path)
                except Exception: pass
            elif os.path.exists(app_path):
                try: os.remove(app_path)
                except Exception: pass
    elif sys.platform.startswith("linux"):
        targets = [
            os.path.join(home, ".local", "share", "applications", "badwords.desktop"),
            os.path.join(home, ".local", "share", "applications", "badwords-uninstall.desktop"),
            os.path.join(home, ".local", "bin", "badwords"),
        ]
        for dt_dir in _find_linux_desktop_dirs(home):
            targets.append(os.path.join(dt_dir, "BadWords.desktop"))
            targets.append(os.path.join(dt_dir, "badwords.desktop"))
        # Always include ~/Desktop even if not returned by XDG
        targets.append(os.path.join(home, "Desktop", "BadWords.desktop"))
        targets.append(os.path.join(home, "Desktop", "badwords.desktop"))
        for p in targets:
            if os.path.islink(p):
                try: os.unlink(p)
                except Exception: pass
            elif os.path.exists(p):
                try: os.remove(p)
                except Exception: pass

def _launch_badwords(install_dir):
    try:
        if os.name == "nt":
            badwords_exe = os.path.join(install_dir, "BadWords.exe")
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            DETACHED_PROCESS = 0x00000008
            CREATE_NO_WINDOW = 0x08000000
            if _should_use_native_windows_launcher() and os.path.isfile(badwords_exe):
                try:
                    subprocess.Popen(
                        [badwords_exe],
                        cwd=install_dir,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
                        close_fds=True
                    )
                    return True
                except OSError:
                    pass
            pyw = os.path.join(install_dir, "venv", "Scripts", "pythonw.exe")
            main_py = os.path.join(install_dir, "main.py")
            if not os.path.isfile(main_py):
                main_py = os.path.join(install_dir, "src", "main.py")
            if os.path.isfile(pyw) and os.path.isfile(main_py):
                subprocess.Popen(
                    [pyw, main_py],
                    cwd=install_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
                    close_fds=True
                )
                return True
        elif "darwin" in PLAT or "mac" in PLAT:
            app_path = os.path.expanduser("~/Applications/BadWords.app")
            if os.path.isdir(app_path):
                subprocess.Popen(["open", app_path], close_fds=True)
                return True
            mach_launcher = os.path.join(install_dir, "BadWords")
            if os.path.isfile(mach_launcher) and os.access(mach_launcher, os.X_OK):
                subprocess.Popen([mach_launcher], cwd=install_dir, start_new_session=True, close_fds=True)
                return True
            py = os.path.join(install_dir, "venv", "bin", "python3")
            if not os.path.isfile(py):
                py = os.path.join(install_dir, "venv", "bin", "python")
            main_py = os.path.join(install_dir, "main.py")
            if not os.path.isfile(main_py):
                main_py = os.path.join(install_dir, "src", "main.py")
            if os.path.isfile(py) and os.path.isfile(main_py):
                subprocess.Popen(
                    [py, main_py],
                    cwd=install_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True
                )
                return True
        else:
            elf_launcher = os.path.join(install_dir, "BadWords")
            if os.path.isfile(elf_launcher) and os.access(elf_launcher, os.X_OK):
                subprocess.Popen(
                    [elf_launcher],
                    cwd=install_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True
                )
                return True
            local_bin = os.path.expanduser("~/.local/bin/badwords")
            if os.path.isfile(local_bin) and os.access(local_bin, os.X_OK):
                subprocess.Popen(
                    [local_bin],
                    cwd=install_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True
                )
                return True
            py = os.path.join(install_dir, "venv", "bin", "python3")
            if not os.path.isfile(py):
                py = os.path.join(install_dir, "venv", "bin", "python")
            main_py = os.path.join(install_dir, "main.py")
            if not os.path.isfile(main_py):
                main_py = os.path.join(install_dir, "src", "main.py")
            if os.path.isfile(py) and os.path.isfile(main_py):
                subprocess.Popen(
                    [py, main_py],
                    cwd=install_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True
                )
                return True
    except Exception as e:
        debug_log(f"Failed to launch BadWords: {e}")
    return False


def _configure_no_self_upgrade(install_dir):
    """Configures developer mode flag and setting to disable updater self-upgrade."""
    import json
    try:
        marker = os.path.join(install_dir, ".no_self_upgrade")
        with open(marker, "w", encoding="utf-8") as f:
            f.write("1")
    except Exception as e:
        debug_log(f"Warning writing .no_self_upgrade: {e}")

    settings_path = os.path.join(install_dir, "settings.json")
    try:
        data = {}
        if os.path.isfile(settings_path):
            with open(settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        data["no_self_upgrade"] = True
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        debug_log(f"Warning updating settings.json for no_self_upgrade: {e}")
    log_ok("Developer mode configured: Updater self-upgrade disabled.")


# ── Option 1 - Standard Install / Update ─────────────────────
def option_install_update(force_main=False, preset_path=None, title="── Standard Install / Update ──", title_color="green", is_dev=False, branch_url=None, branch_name=None, version_tag=None, version_url=None, prev_version_override=""):
    header()
    if version_tag:
        lbl = f"── Version Installation ({version_tag}) ──"
        console.print(Text(f"{PAD}{lbl}", style="bold magenta"), no_wrap=True)
    elif is_dev:
        lbl = f"── Developer Installation ({branch_name or 'local repository'}) ──"
        console.print(Text(f"{PAD}{lbl}", style="bold magenta"), no_wrap=True)
    elif force_main:
        console.print(Text(f"{PAD}── Dev Install (main) ──", style="bold magenta"), no_wrap=True)
    else:
        console.print(Text(f"{PAD}{title}", style=f"bold {title_color}"), no_wrap=True)
    console.print()

    resolve_dirs = _resolve_script_dirs()
    default_dir  = _default_install_dir()
    py_auto_installed = False
    if preset_path or (ARGS.non_interactive and ARGS.install):
        install_dir = preset_path or ARGS.install
        log_info(f"Using preset install path: {install_dir}")
    else:
        detected = detect_existing_install(default_dir, resolve_dirs)
        if detected:
            log_ok(f"Existing installation detected: {detected}")
            install_dir = detected
        else:
            install_dir = default_dir
            log_info(f"Default install path: {install_dir}")

        console.print()
        console.print(Text(f"{PAD}Install path: {install_dir}", style="dim"), no_wrap=True)
        console.print(Text(f"{PAD}Press Enter to accept, or type a custom path: ", style="cyan"), end="", no_wrap=True)
        sys.stdout.flush()
        custom = readline_with_esc()

        if custom:
            custom = os.path.expanduser(custom.strip())
            if not custom.endswith(APP_NAME):
                custom = os.path.join(custom.rstrip("/\\"), APP_NAME)
            install_dir = custom
            log_info(f"Using custom path: {install_dir}")

        if not (version_tag or is_dev or force_main):
            console.print()
            console.print(Text(f"{PAD}Target version: Latest release", style="dim"), no_wrap=True)
            console.print(Text(f"{PAD}Press Enter to use Latest, or type 'v' to pick a specific version: ", style="cyan"), end="", no_wrap=True)
            sys.stdout.flush()
            try:
                ans_v = readline_with_esc()
                if ans_v.strip().lower() == "v":
                    sp_v = Spinner("Fetching release versions from repository").start()
                    releases = fetch_git_releases()
                    sp_v.done(ok=True)
                    console.print()
                    console.print(Text(f"{PAD}Available versions (>= v4.0.0):", style="bold white"), no_wrap=True)
                    seen_latest_stable = False
                    for idx, rel_info in enumerate(releases, 1):
                        ver = rel_info["tag"]
                        is_pre = bool(rel_info.get("prerelease", False))
                        tag_clean = ver if ver.startswith("v") else f"v{ver}"
                        if is_pre:
                            lbl = "BETA" if "beta" in ver.lower() else "PRERELEASE"
                            console.print(Text(f"{PAD}[{idx}] {tag_clean} [{lbl}]", style="yellow"), no_wrap=True)
                        elif not seen_latest_stable:
                            seen_latest_stable = True
                            console.print(Text(f"{PAD}[{idx}] {tag_clean} [LATEST]", style="green"), no_wrap=True)
                        else:
                            console.print(Text(f"{PAD}[{idx}] {tag_clean}", style="cyan"), no_wrap=True)
                    console.print()
                    console.print(Text(f"{PAD}Select version [1-{len(releases)}, Enter for latest stable]: ", style="green"), end="", no_wrap=True)
                    sys.stdout.flush()
                    v_input = readline_with_esc().strip()
                    if v_input and v_input.isdigit() and 1 <= int(v_input) <= len(releases):
                        version_tag = releases[int(v_input) - 1]["tag"]
                        version_url = f"https://github.com/veritus-git/BadWords/archive/refs/tags/{version_tag}.zip"
                        log_ok(f"Selected version: {version_tag}")
            except UserCancelled:
                pass

    # Shortcuts options
    if ARGS.non_interactive:
        create_desktop = True
        create_menu = True
    else:
        console.print(Text(f"{PAD}Create Desktop shortcut? [Y/n]: ", style="cyan"), end="", no_wrap=True)
        sys.stdout.flush()
        try:
            ans_dt = readline_with_esc()
            create_desktop = ans_dt.strip().lower() != "n"
        except UserCancelled:
            create_desktop = True

        console.print(Text(f"{PAD}Create Start Menu shortcut? [Y/n]: ", style="cyan"), end="", no_wrap=True)
        sys.stdout.flush()
        try:
            ans_menu = readline_with_esc()
            create_menu = ans_menu.strip().lower() != "n"
        except UserCancelled:
            create_menu = True

    # Aggressively clean up old Inno Setup (Add/Remove Programs) leftovers
    _clean_legacy_inno_setup(install_dir)

    # ── Write-access test (catch C:\Program Files etc. early) ──
    try:
        os.makedirs(install_dir, exist_ok=True)
        _test_file = os.path.join(install_dir, ".bw_write_test")
        with open(_test_file, "w") as f:
            f.write("test")
        os.remove(_test_file)
    except PermissionError:
        console.print()
        log_err(f"Cannot write to: {install_dir}")
        log_err("This directory requires administrator privileges.")
        console.print(Text(f"{PAD}Please either:", style='white'), no_wrap=True)
        console.print(Text(f"{PAD}  1. Run the installer as Administrator", style='cyan'), no_wrap=True)
        console.print(Text(f"{PAD}  2. Use the default path (press Enter at path prompt)", style='cyan'), no_wrap=True)
        pause()
        return

    venv_dir  = os.path.join(install_dir, "venv")
    libs_link = os.path.join(install_dir, "libs")
    models_dir = os.path.join(install_dir, "models")
    bin_dir   = os.path.join(install_dir, "bin")
    log_file  = os.path.join(install_dir, "badwords_debug.log")
    
    global _DEBUG_LOG_FILE
    _DEBUG_LOG_FILE = log_file
    try:
        with open(_DEBUG_LOG_FILE, "w", encoding="utf-8") as f:
            for entry in _LOG_MESSAGES: f.write(entry + "\n")
    except: pass

    # ── Source fetch ──────────────────────────────────────────
    console.print()
    log_step("Resolving source files...")
    
    repo_root = ARGS.local_repo if ARGS.local_repo else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    local_src = os.path.join(repo_root, "src")
    local_assets = os.path.join(repo_root, "assets")
    local_main = os.path.join(local_src, "main.py")

    source_path = assets_path = None
    tmp_dl = None

    if version_tag:
        tag = version_tag
        zip_url = version_url or f"https://github.com/veritus-git/BadWords/archive/refs/tags/{version_tag}.zip"
        source_repo = f"GitHub (version: {tag})"
        tmp_dl = tempfile.mkdtemp()
    elif is_dev and branch_url:
        tag = branch_name or "dev"
        zip_url = branch_url
        source_repo = f"GitHub (branch: {tag})"
        tmp_dl = tempfile.mkdtemp()
    elif os.path.isfile(local_main):
        log_ok("Local source repository detected. Using local files.")
        source_path = local_src
        assets_path = local_assets if os.path.isdir(local_assets) else None

    if not source_path and not tmp_dl:
        tag, zip_url, source_repo = get_latest_tag(force_main)
        tmp_dl = tempfile.mkdtemp()

    try:
        if not source_path and zip_url and tmp_dl:
            sp_dl = Spinner(f"Downloading release {tag} from {source_repo}").start()
            zip_path = os.path.join(tmp_dl, "repo.zip")
            dl_ok = download(zip_url, zip_path)
            if not dl_ok:
                alt_tag = tag[1:] if (tag.startswith("v") or tag.startswith("V")) else f"v{tag}"
                alt_urls = [
                    f"https://github.com/veritus-git/BadWords/archive/refs/tags/{alt_tag}.zip",
                    f"https://gitlab.com/badwords/BadWords/-/archive/{tag}/BadWords-{tag}.zip",
                    f"https://gitlab.com/badwords/BadWords/-/archive/{alt_tag}/BadWords-{alt_tag}.zip",
                ]
                for a_url in alt_urls:
                    if download(a_url, zip_path):
                        dl_ok = True
                        break
            sp_dl.done(ok=dl_ok)
            if not dl_ok:
                log_err("Download failed.")
                pause()
                return
            sp_ex = Spinner("Extracting release archive").start()
            import zipfile
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(tmp_dl)
            sp_ex.done(ok=True)

            # Support both archive structures:
            # A) asset ZIP: src/main.py  (flat, no top-level subfolder)
            # B) source ZIP: BadWords-2.0.3/src/main.py  (GitHub auto-archive)
            top_dirs = [d for d in os.listdir(tmp_dl)
                        if os.path.isdir(os.path.join(tmp_dl, d))
                        and d not in ("__MACOSX", "repo.zip")]

            candidate_roots = [tmp_dl]  # structure A: src/ at extract root
            if top_dirs:
                candidate_roots.insert(0, os.path.join(tmp_dl, top_dirs[0]))  # structure B

            extracted = None
            for root in candidate_roots:
                if os.path.isdir(os.path.join(root, "src")):
                    extracted = root
                    break

            if extracted:
                source_path = os.path.join(extracted, "src")
                assets_path = os.path.join(extracted, "assets")
            else:
                log_err("Could not find src/ in downloaded archive.")
                pause()
                return

        if not source_path or not os.path.isfile(os.path.join(source_path, "main.py")):
            log_err("main.py not found in source. Aborting.")
            pause()
            return

        # ── GPU detection ─────────────────────────────────────
        console.print()
        log_step("Detecting GPU hardware...")
        has_nvidia_hw = False
        if os.name == "nt":
            # Windows: query WMI via PowerShell (same as legacy setup_windows.bat)
            try:
                r = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "try{$g=Get-WmiObject Win32_VideoController -EA Stop "
                     "| Where-Object {$_.Name -like '*NVIDIA*'} "
                     "| Select-Object -First 1; if($g){'1'}else{'0'}}catch{'0'}"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15
                )
                has_nvidia_hw = r.stdout.strip() == "1"
            except Exception as e:
                log_warn(f"GPU detection via WMI failed: {e}")
        else:
            # Linux/macOS: use lspci / lshw
            if shutil.which("lspci"):
                r = subprocess.run(["lspci"], capture_output=True, text=True, encoding="utf-8", errors="replace")
                has_nvidia_hw = "nvidia" in r.stdout.lower()
            if not has_nvidia_hw and shutil.which("lshw"):
                r = subprocess.run(["lshw", "-C", "display"], capture_output=True, text=True, encoding="utf-8", errors="replace")
                has_nvidia_hw = "nvidia" in r.stdout.lower()

        drv_major = _nvidia_driver_major_cli() if has_nvidia_hw else None
        if has_nvidia_hw and drv_major is not None and drv_major < 525:
            log_warn(f"NVIDIA GPU detected, but driver {drv_major} < 525 (CUDA 12 requires >= 525). Using CPU mode.")
            has_nvidia = False
        elif has_nvidia_hw and drv_major is None and not (
            (os.name == "nt" and os.path.isfile(r"C:\Windows\System32\nvcuda.dll"))
            or (os.name != "nt" and os.path.exists("/dev/nvidia0"))
        ):
            log_warn("NVIDIA GPU listed without active proprietary CUDA driver. Using CPU mode.")
            has_nvidia = False
        else:
            has_nvidia = bool(has_nvidia_hw)

        has_vulkan = False
        is_apple_silicon = False
        if "mac" in PLAT or "darwin" in PLAT:
            is_apple_silicon = _is_apple_silicon_host(sys_plat=PLAT)
            mode_name = "Apple Silicon (MLX)" if is_apple_silicon else "Intel Mac CPU (Faster-Whisper int8)"
        else:
            has_vulkan = _detect_vulkan_gpu_cli(has_nvidia=has_nvidia, plat=PLAT)
            if has_nvidia:
                mode_name = "NVIDIA (CUDA 12)"
            elif has_vulkan:
                mode_name = "AMD / Intel Vulkan GPU (whisper.cpp + CPU Faster-Whisper fallback)"
            else:
                mode_name = "CPU (Faster-Whisper int8)"
        nvidia_pkgs = "nvidia-cublas-cu12 nvidia-cudnn-cu12" if has_nvidia else ""
        hw_tier = (
            "NvidiaCuda" if has_nvidia
            else ("AppleSilicon" if is_apple_silicon
                  else ("VulkanGpu" if has_vulkan else "StandardCpu"))
        )
        log_ok(f"AI Engine Mode: {mode_name}")

        # ── Directory setup ───────────────────────────────────
        console.print()
        log_step("Preparing directories...")
        os.makedirs(install_dir, exist_ok=True)
        os.makedirs(models_dir, exist_ok=True)
        os.makedirs(bin_dir, exist_ok=True)

        prev_installed_ver = prev_version_override or detect_installed_version(install_dir)

        log_step("Refreshing BadWords application files (strict whitelist; preserving launchers, temp, .bws, settings, models & venv)...")
        clean_res = clean_badwords_code_whitelist(install_dir, cur_script=os.path.abspath(__file__))
        if not clean_res.get("cleaned"):
            reason = clean_res.get("reason")
            if reason == "git_repo":
                log_err(f"Safety block: Refusing to clean development .git repository: {install_dir}")
                if not ARGS.non_interactive:
                    pause()
                return False
            log_info("Fresh or unverified folder; skipping code cleanup.")
        else:
            log_ok(f"Target application code cleaned ({len(clean_res.get('removed', []))} entries).")

        # Clean previous user logs on install/update so logs start fresh
        for _log_name in ["badwords_debug.log", "badwords.log", "badwords_setup.log", "setup.log"]:
            _lf = os.path.join(install_dir, _log_name)
            if os.path.isfile(_lf):
                try: os.remove(_lf)
                except Exception: pass

        is_update = os.path.isdir(venv_dir)
        
        if is_update:
            # Check if existing venv is broken (e.g. system python uninstalled)
            venv_py_test = os.path.join(venv_dir, "Scripts" if os.name == "nt" else "bin", "python.exe" if os.name == "nt" else "python")
            broken_venv = True
            if os.path.isfile(venv_py_test):
                try:
                    if subprocess.run([venv_py_test, "-V"], capture_output=True, timeout=2).returncode == 0:
                        broken_venv = False
                except Exception: pass
            
            if broken_venv:
                log_warn("Existing virtual environment is broken (base Python missing). It will be recreated.")
                shutil.rmtree(venv_dir, ignore_errors=True)
                is_update = False

        # Prefer extracted remote archive over repo_root so remote updates always refresh setupfiles/
        setup_root_src = resolve_setup_files_source(
            repo_root if ('repo_root' in locals() and repo_root) else None,
            extracted if ('extracted' in locals() and extracted) else None,
        )
        setupfiles_src = os.path.join(setup_root_src, "setupfiles") if setup_root_src else None

        # Fresh deployment of code and assets
        log_step("Deploying fresh application files...")
        if source_path and os.path.isdir(source_path):
            shutil.copytree(source_path, install_dir, dirs_exist_ok=True)
        if assets_path and os.path.isdir(assets_path):
            dest_assets = os.path.join(install_dir, "assets")
            shutil.copytree(assets_path, dest_assets, dirs_exist_ok=True)
        if setupfiles_src and os.path.isdir(setupfiles_src):
            dst_setupfiles = os.path.join(install_dir, "setupfiles")
            shutil.copytree(setupfiles_src, dst_setupfiles, dirs_exist_ok=True)
            up_py = os.path.join(setupfiles_src, "updater.py")
            if os.path.isfile(up_py):
                shutil.copy2(up_py, os.path.join(install_dir, "updater.py"))

        # Stamp .version file
        ver_to_stamp = version_tag.lstrip("vV") if version_tag else (tag.lstrip("vV") if 'tag' in locals() and tag else "4.0.0")
        try:
            with open(os.path.join(install_dir, ".version"), "w", encoding="utf-8") as vf:
                vf.write(ver_to_stamp.strip())
        except Exception:
            pass

        # Clean stale __pycache__ and old pyc/pyo files
        for root, dirs, files in os.walk(install_dir):
            if "venv" in root:
                continue
            for d in dirs:
                if d == "__pycache__":
                    try: shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                    except Exception: pass
            for f in files:
                if f.endswith(".pyc") or f.endswith(".pyo"):
                    try: os.remove(os.path.join(root, f))
                    except Exception: pass

        log_ok("Application files cleanly deployed.")

        # ── FFmpeg ────────────────────────────────────────────
        console.print()
        ffmpeg_exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        ffmpeg_bin = os.path.join(bin_dir, ffmpeg_exe_name)
        if is_update and os.path.isfile(ffmpeg_bin):
            log_ok("Portable FFmpeg already present. Skipping download.")
        else:
            # First, check if system FFmpeg is present and copy it if available
            sys_ffmpeg = shutil.which("ffmpeg")
            copied_sys = False
            if sys_ffmpeg and os.path.isfile(sys_ffmpeg):
                try:
                    shutil.copy2(sys_ffmpeg, ffmpeg_bin)
                    if os.name != "nt":
                        os.chmod(ffmpeg_bin, 0o755)
                    sys_ffprobe = shutil.which("ffprobe")
                    if sys_ffprobe and os.path.isfile(sys_ffprobe):
                        shutil.copy2(sys_ffprobe, os.path.join(bin_dir, "ffprobe.exe" if os.name == "nt" else "ffprobe"))
                    log_ok(f"Copied system FFmpeg ({sys_ffmpeg}) into bin/ directory.")
                    copied_sys = True
                except Exception as e:
                    log_warn(f"Could not copy system FFmpeg: {e}")

            if not copied_sys and not os.path.isfile(ffmpeg_bin):
                log_step("Downloading portable FFmpeg...")
                if os.name == "nt":
                    # Windows: use Gyan.dev essentials build, fallback to BtbN
                    win_urls = [
                        "https://github.com/GyanD/codexffmpeg/releases/download/7.1.1/ffmpeg-7.1.1-essentials_build.zip",
                        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
                    ]
                    ffmpeg_arc = os.path.join(install_dir, "ffmpeg_win.zip")
                    dl_ok = False
                    for w_url in win_urls:
                        sp_ff = Spinner("Downloading FFmpeg (Windows native)").start()
                        dl_ok = download(w_url, ffmpeg_arc)
                        sp_ff.done(ok=dl_ok)
                        if dl_ok:
                            break
                    if dl_ok:
                        import zipfile
                        sp_ex2 = Spinner("Extracting FFmpeg").start()
                        try:
                            with zipfile.ZipFile(ffmpeg_arc) as zf:
                                for member in zf.namelist():
                                    fname = os.path.basename(member)
                                    if fname in ("ffmpeg.exe", "ffprobe.exe"):
                                        data = zf.read(member)
                                        dest = os.path.join(bin_dir, fname)
                                        with open(dest, "wb") as out:
                                            out.write(data)
                            sp_ex2.done(ok=True)
                        except Exception as e:
                            sp_ex2.done(ok=False)
                            log_warn(f"FFmpeg extraction failed: {e}")
                        finally:
                            try: os.remove(ffmpeg_arc)
                            except Exception: pass
                    else:
                        log_warn("FFmpeg download failed. App may not work without it.")
                elif "mac" in PLAT or "darwin" in PLAT:
                    # INVARIANT (Decision 5A): Prefer static binary on macOS; symlink Homebrew instead of copying dynamic binary.
                    brew_paths = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/opt/local/bin/ffmpeg"]

                    def _verify_mac_ff(bin_p):
                        try:
                            r = subprocess.run([bin_p, "-version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
                            return r.returncode == 0
                        except Exception:
                            return False

                    def _link_mac_brew(bp):
                        if not os.path.isfile(bp) or not _verify_mac_ff(bp):
                            return False
                        try:
                            if os.path.lexists(ffmpeg_bin):
                                os.remove(ffmpeg_bin)
                            os.symlink(bp, ffmpeg_bin)
                            bp_probe = os.path.join(os.path.dirname(bp), "ffprobe")
                            ffprobe_bin = os.path.join(bin_dir, "ffprobe")
                            if os.path.isfile(bp_probe):
                                if os.path.lexists(ffprobe_bin):
                                    os.remove(ffprobe_bin)
                                os.symlink(bp_probe, ffprobe_bin)
                            return True
                        except Exception:
                            return False

                    found_brew = False
                    for bp in brew_paths:
                        if _link_mac_brew(bp):
                            log_ok(f"Linked Homebrew FFmpeg ({bp}) into bin/ directory.")
                            found_brew = True
                            break

                    if not found_brew:
                        import gzip
                        is_arm = (platform.machine().lower() in ("arm64", "aarch64"))
                        arch_name = "arm64" if is_arm else "x64"
                        ff_url = f"https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/ffmpeg-darwin-{arch_name}.gz"
                        sp_dl = Spinner(f"Downloading static FFmpeg for macOS ({arch_name})").start()
                        ff_gz = os.path.join(bin_dir, "ffmpeg.gz")
                        dl_ok = download(ff_url, ff_gz)
                        if dl_ok and os.path.isfile(ff_gz):
                            try:
                                with gzip.open(ff_gz, 'rb') as f_in, open(ffmpeg_bin, 'wb') as f_out:
                                    shutil.copyfileobj(f_in, f_out)
                                os.chmod(ffmpeg_bin, 0o755)
                                subprocess.run(["xattr", "-d", "com.apple.quarantine", ffmpeg_bin], capture_output=True)
                                if _verify_mac_ff(ffmpeg_bin):
                                    sp_dl.done(ok=True)
                                    log_ok(f"Static FFmpeg ({arch_name}) installed into bin/ directory.")
                                else:
                                    try: os.remove(ffmpeg_bin)
                                    except Exception: pass
                                    sp_dl.done(ok=False)
                                    log_warn("Downloaded static FFmpeg failed verification on macOS.")
                            except Exception as ex:
                                sp_dl.done(ok=False)
                                log_warn(f"Failed to extract static FFmpeg: {ex}")
                            finally:
                                try: os.remove(ff_gz)
                                except Exception: pass
                        else:
                            sp_dl.done(ok=False)
                            log_warn("Failed to download static FFmpeg for macOS.")

                    if not os.path.exists(ffmpeg_bin) and shutil.which("brew"):
                        sp_ff = Spinner("Installing FFmpeg via Homebrew").start()
                        r = subprocess.run(["brew", "install", "ffmpeg"], capture_output=True)
                        sp_ff.done(ok=(r.returncode == 0))
                        for bp in brew_paths:
                            if _link_mac_brew(bp):
                                log_ok(f"Linked Homebrew FFmpeg ({bp}) into bin/ directory.")
                                break
                else:
                    # Linux: try BtbN GitHub release first, fallback to johnvansickle
                    linux_urls = [
                        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-linux64-gpl.tar.xz",
                        "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
                    ]
                    ffmpeg_arc = os.path.join(install_dir, "ffmpeg_static.tar.xz")
                    dl_ok = False
                    for f_url in linux_urls:
                        sp_ff = Spinner("Downloading FFmpeg (Linux static)").start()
                        dl_ok = download(f_url, ffmpeg_arc)
                        sp_ff.done(ok=dl_ok)
                        if dl_ok:
                            break
                    if dl_ok:
                        sp_ex2 = Spinner("Extracting FFmpeg").start()
                        try:
                            subprocess.run(["tar", "-xf", ffmpeg_arc, "-C", install_dir], check=True)
                            for name in ["ffmpeg", "ffprobe"]:
                                for root, _, files in os.walk(install_dir):
                                    if name in files and "ffmpeg-" in root:
                                        dest = os.path.join(bin_dir, name)
                                        shutil.move(os.path.join(root, name), dest)
                                        os.chmod(dest, 0o755)
                                        break
                            for item in os.listdir(install_dir):
                                if item.startswith("ffmpeg-") and os.path.isdir(os.path.join(install_dir, item)):
                                    shutil.rmtree(os.path.join(install_dir, item))
                            sp_ex2.done(ok=True)
                        except Exception as e:
                            sp_ex2.done(ok=False)
                            log_warn(f"FFmpeg install error: {e}")
                        finally:
                            try: os.remove(ffmpeg_arc)
                            except Exception: pass
                    else:
                        log_warn("FFmpeg download failed. App may not work without it.")

            # Final check: if still missing, attempt system copy again
            if not os.path.isfile(ffmpeg_bin):
                fallback_sys = shutil.which("ffmpeg")
                if fallback_sys and os.path.isfile(fallback_sys):
                    try:
                        shutil.copy2(fallback_sys, ffmpeg_bin)
                        if os.name != "nt":
                            os.chmod(ffmpeg_bin, 0o755)
                        log_ok(f"Restored FFmpeg binary from system: {fallback_sys}")
                    except Exception:
                        pass

        # ── whisper.cpp Native Server Runtime (VulkanGpu ONLY, NEVER StandardCpu) ──
        if has_vulkan:
            _ensure_wcpp_binary(bin_dir, True, PLAT)

        # ── Windows VC++ Runtime Check (requires msvcp140.dll >= 14.40.33810.0 for onnxruntime #011) ──
        if os.name == "nt":
            if not _is_windows_vcpp_ready_cli():
                log_warn("Microsoft Visual C++ 2015-2022 Runtime is missing or older than 14.40.33810.0.")
                log_info("Updating Microsoft Visual C++ Runtime is required for ONNX Runtime and PySide6.")
                log_info("Administrator approval (Windows UAC prompt) will be requested - please click 'Yes'.")
                try:
                    vc_url = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
                    vc_exe = os.path.join(tempfile.gettempdir(), "bw_vc_redist.x64.exe")
                    if download(vc_url, vc_exe) and os.path.getsize(vc_exe) > 10_000_000:
                        log_step("Installing Microsoft Visual C++ Runtime (confirm the Windows admin prompt)...")
                        vc_res = subprocess.run([vc_exe, "/install", "/passive", "/norestart"])
                        if vc_res.returncode in (0, 1638, 3010):
                            log_ok("Microsoft Visual C++ Runtime installed successfully.")
                        else:
                            log_warn(f"VC++ Runtime installer exited with code {vc_res.returncode} (continuing).")
                    if os.path.exists(vc_exe):
                        try: os.remove(vc_exe)
                        except Exception: pass
                except Exception as ve:
                    log_warn(f"Could not install VC++ Runtime automatically: {ve}")

        # ── System Python Check ───────────────────────────────
        comp_py = _find_compatible_system_python()
        if not comp_py:
            if os.name == "nt":
                console.print()
                log_warn("Compatible System Python (3.10 - 3.12) not detected. DaVinci Resolve requires it.")
                sp_py = Spinner("Downloading & installing System Python 3.12...").start()
                try:
                    py_url = "https://www.python.org/ftp/python/3.12.9/python-3.12.9-amd64.exe"
                    py_exe = os.path.join(tempfile.gettempdir(), "python_installer.exe")
                    if download(py_url, py_exe):
                        localappdata = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
                        target_py_dir = os.path.join(localappdata, "Programs", "Python", "Python312")
                        res = subprocess.run([
                            py_exe, "/quiet",
                            "InstallAllUsers=0",
                            "PrependPath=1",
                            "Include_test=0",
                            "Include_launcher=1",
                            f"TargetDir={target_py_dir}"
                        ])
                        installed_py = os.path.join(target_py_dir, "python.exe")
                        if res.returncode in (0, 1641, 3010) and os.path.isfile(installed_py) and _is_py_compatible(installed_py):
                            sp_py.done(ok=True)
                            log_ok("System Python 3.12 installed successfully.")
                            py_auto_installed = True

                            # Register in user PATH and update current process environment
                            _add_to_windows_user_path(target_py_dir)
                            _add_to_windows_user_path(os.path.join(target_py_dir, "Scripts"))
                            os.environ["PATH"] = target_py_dir + os.pathsep + os.path.join(target_py_dir, "Scripts") + os.pathsep + os.environ.get("PATH", "")

                            try:
                                with open(os.path.join(install_dir, ".python_auto_installed"), "w", encoding="utf-8") as f:
                                    f.write("3.12.9")
                            except Exception: pass
                        else:
                            sp_py.done(ok=False)
                            log_warn(f"Failed to auto-install Python: exit code {res.returncode}")
                    else:
                        sp_py.done(ok=False)
                        log_warn("Failed to download Python installer.")
                except Exception as e:
                    sp_py.done(ok=False)
                    log_warn(f"Failed to auto-install Python: {e}")

            elif _is_py_compatible(ARGS.bootstrap_python):
                log_ok(f"Using portable Python 3.12 runtime: {ARGS.bootstrap_python}")
                comp_py = ARGS.bootstrap_python

            elif "mac" in PLAT or "darwin" in PLAT:
                console.print()
                log_warn("System Python framework (3.10 - 3.12) not detected. DaVinci Resolve requires it!")
                console.print(Text(f"{PAD}BadWords cannot integrate with DaVinci Resolve without the official Python.", style="bold yellow"), no_wrap=True)
                console.print(Text(f"{PAD}Setup will now download and install the official Python 3.12 from python.org.", style="cyan"), no_wrap=True)
                console.print(Text(f"{PAD}This is a safe, standard installation, but it requires your Mac password.", style="bold red"), no_wrap=True)
                pause("Press Enter to proceed with the Python installation...")

                sp_py = Spinner("Downloading Python 3.12 for macOS...").start()
                py_url = "https://www.python.org/ftp/python/3.12.9/python-3.12.9-macos11.pkg"
                py_pkg = os.path.join(tempfile.gettempdir(), "python_installer.pkg")

                try:
                    if download(py_url, py_pkg):
                        sp_py.done(ok=True)
                        log_step("Installing Python (please enter your Mac password if prompted)...")
                        res = subprocess.run(["sudo", "installer", "-pkg", py_pkg, "-target", "/"])
                        if res.returncode == 0:
                            log_ok("System Python 3.12 installed successfully.")
                            py_auto_installed = True
                            try:
                                with open(os.path.join(install_dir, ".python_auto_installed"), "w", encoding="utf-8") as f:
                                    f.write("3.12.9")
                            except Exception: pass
                        else:
                            log_warn(f"Failed to auto-install Python: exit code {res.returncode}")
                    else:
                        sp_py.done(ok=False)
                        log_warn("Failed to download Python installer.")
                except Exception as e:
                    sp_py.done(ok=False)
                    log_warn(f"Failed to auto-install Python: {e}")

            else:
                # Linux fallback (only reached if bootstrap Python was not 3.10 - 3.12)
                console.print()
                log_warn("Compatible System Python (3.10 - 3.12) not detected.")
                console.print(Text(f"{PAD}Setup will try to safely install Python 3.12 using your system package manager.", style="cyan"), no_wrap=True)
                console.print(Text(f"{PAD}This requires administrator privileges. You may be prompted for your password.", style="bold red"), no_wrap=True)
                pause("Press Enter to proceed with the Python installation...")

                log_step("Installing Python 3.12 (please enter your sudo password if prompted)...")
                try:
                    pkg_mgrs = [
                        (["apt-get", "update"], ["apt-get", "install", "-y", "python3.12", "python3.12-venv"]),
                        (["dnf", "install", "-y", "python3.12"]),
                        (["zypper", "install", "-y", "python312"]),
                        (["pacman", "-Sy", "--noconfirm", "python"])
                    ]
                    installed = False
                    for cmds in pkg_mgrs:
                        base_cmd = cmds[-1] if len(cmds) > 1 else cmds[0]
                        cmd_name = base_cmd[0]
                        if shutil.which(cmd_name):
                            if len(cmds) > 1:
                                subprocess.run(["sudo"] + cmds[0], check=False)
                            res = subprocess.run(["sudo"] + base_cmd)
                            if res.returncode == 0 and _find_compatible_system_python():
                                installed = True
                                log_ok(f"Python 3.12 installed via {cmd_name}.")
                                py_auto_installed = True
                                try:
                                    with open(os.path.join(install_dir, ".python_auto_installed"), "w", encoding="utf-8") as f:
                                        f.write("3.12.9")
                                except Exception: pass
                                break

                    if not installed:
                        log_warn("Failed to automatically install Python 3.12 using package manager.")
                        log_warn("Please install Python 3.10 - 3.12 manually.")
                except Exception as e:
                    log_warn(f"Failed to auto-install Python: {e}")

        # ── Python for venv ───────────────────────────────────
        target_py = _find_compatible_system_python()
        if not target_py:
            bootstrap_py = ARGS.bootstrap_python
            if _is_py_compatible(bootstrap_py):
                target_py = bootstrap_py
            elif _is_py_compatible(sys.executable):
                target_py = sys.executable

        # ── Venv ──────────────────────────────────────────────
        console.print()
        if not os.path.isdir(venv_dir):
            if not target_py:
                log_err("No compatible Python (3.10 - 3.12) with venv found!")
                log_err("Please install Python 3.12 from https://www.python.org/downloads/ and try again.")
                if not ARGS.non_interactive:
                    pause()
                return False

            log_step(f"Creating virtual environment ({target_py})...")
            _venv_ok = False
            try:
                subprocess.run([target_py, "-m", "venv", venv_dir], check=True, capture_output=True, **_sp_hidden_kwargs())
                _venv_ok = True
            except (subprocess.CalledProcessError, FileNotFoundError, OSError):
                pass

            if not _venv_ok:
                log_step("Built-in venv failed, trying virtualenv...")
                try:
                    # Install virtualenv — try normal install first, then --user
                    _vi = subprocess.run([target_py, "-m", "pip", "install", "virtualenv", "--quiet"],
                                         capture_output=True, **_sp_hidden_kwargs())
                    if _vi.returncode != 0:
                        subprocess.run([target_py, "-m", "pip", "install", "virtualenv", "--user", "--quiet"],
                                       capture_output=True, **_sp_hidden_kwargs())
                    subprocess.run([target_py, "-m", "virtualenv", venv_dir],
                                   check=True, capture_output=True, **_sp_hidden_kwargs())
                    _venv_ok = True
                except Exception as e:
                    debug_log(f"virtualenv fallback also failed: {e}")

            if _venv_ok:
                log_ok("Virtual environment created.")
            else:
                log_err("Failed to create virtual environment.")
                log_err("Please install Python 3.10 - 3.12 from https://python.org and try again.")
                if not ARGS.non_interactive:
                    pause()
                return False
        else:
            log_ok("Virtual environment already exists.")

        if os.name == "nt":
            venv_py  = os.path.join(venv_dir, "Scripts", "python.exe")
            venv_pip = os.path.join(venv_dir, "Scripts", "pip.exe")
        else:
            venv_py  = os.path.join(venv_dir, "bin", "python")
            venv_pip = os.path.join(venv_dir, "bin", "pip")

        # ── Dependencies ──────────────────────────────────────
        console.print()
        log_step("Installing / upgrading dependencies...")

        def _pip_run(*args, label="pip", spinner=True):
            """Run pip with optional spinner; logs stderr on failure, never crashes."""
            sp = None
            if spinner:
                sp = Spinner(label).start()
            r = subprocess.run(
                [venv_py, "-m", "pip", "--no-cache-dir"] + list(args),
                capture_output=True, text=True, encoding="utf-8", errors="replace", **_sp_hidden_kwargs()
            )
            ok = r.returncode == 0
            if sp:
                sp.done(ok=ok)
            if not ok:
                for line in (r.stderr or "").splitlines()[-12:]:
                    if line.strip():
                        log_warn(f"  {line.strip()}")
            return ok

        _pip_run("install", "--upgrade", "pip", "-q", label="Upgrading pip", spinner=False)

        torch_ok = False
        try:
            torch_ok = subprocess.run([venv_py, "-m", "pip", "show", "torch"], capture_output=True, **_sp_hidden_kwargs()).returncode == 0
        except Exception:
            pass
        if torch_ok:
            log_info("Legacy PyTorch installation detected. Uninstalling to save disk space...")
            _pip_run("uninstall", "-y", "torch", "torchaudio", "-q", label="Uninstalling PyTorch")

        # S2B 4-tier package policy: faster-whisper + av<19 on NvidiaCuda, VulkanGpu, AND StandardCpu;
        # skipped ONLY on AppleSilicon; nvidia-cublas/cudnn ONLY on NvidiaCuda (NEVER on non-NVIDIA!).
        core_pkgs = ["onnxruntime", "numpy", "anyascii", "num2words", "pypdf", "certifi", "huggingface_hub"]
        if not is_apple_silicon:
            # av<19: PyAV 19 removed av.open(metadata_errors=...), which faster-whisper <= 1.2.1 still passes
            core_pkgs.extend(["faster-whisper", "av<19"])
        if has_nvidia and nvidia_pkgs:
            core_pkgs.extend(nvidia_pkgs.split())
        if is_update:
            log_info("Upgrading ASR v2 core dependencies...")
            _pip_run("install", "--upgrade", *core_pkgs, "-q",
                     label="Upgrading ONNX / ASR v2 Core Dependencies")
        else:
            _pip_run("install", *core_pkgs, "-q",
                     label="Installing ONNX / ASR v2 Dependencies")

        if _install_or_downgrade_pyside6(venv_py, _pip_run):
            log_info("PySide6 verified and ready.")
        else:
            log_warn("PySide6 verification failed; startup self-heal or retry will recover.")

        # Apple Silicon: GPU transcription engine (mlx-whisper), used for Device Auto/GPU.
        # Installed without PyTorch: torch is only used by mlx-whisper's model converter, not for
        # transcription (~630 MB saved). Optional: if it fails, BadWords keeps using the CPU engine.
        if ("mac" in PLAT or "darwin" in PLAT) and is_apple_silicon:
            mlx_ok = _pip_run("install", "--upgrade", "--no-deps", "mlx-whisper", "-q",
                              label="Installing Apple GPU engine (MLX)")
            mlx_ok = mlx_ok and _pip_run("install", "--upgrade", "mlx", "numba", "scipy", "tiktoken",
                                         "more-itertools", "tqdm", "huggingface_hub", "-q",
                                         label="Installing MLX dependencies")
            if mlx_ok:
                log_ok("Apple GPU engine (MLX) installed.")
            else:
                log_warn("Apple GPU engine (MLX) could not be installed. Transcription will use the CPU.")

        # ── Comprehensive Package Verification & Auto-Recovery ──
        console.print()
        pkg_summary = (
            "PySide6, ONNX Runtime, ASR v2 core, faster-whisper, pypdf, certifi"
            if not is_apple_silicon
            else "PySide6, ONNX Runtime, ASR v2 core, pypdf, certifi"
        )
        log_step(f"Verifying installed packages ({pkg_summary})...")
        missing_pkgs = _check_missing_dependencies(
            venv_py, check_nvidia=has_nvidia, nvidia_pkgs=nvidia_pkgs, check_faster_whisper=(not is_apple_silicon)
        )
        retry_count = 0
        MAX_RETRIES = 2

        while missing_pkgs and retry_count < MAX_RETRIES:
            retry_count += 1
            log_warn(f"Missing or incomplete packages: {', '.join(missing_pkgs)}. Network issue suspected.")
            log_step(f"Retrying download and installation (attempt {retry_count}/{MAX_RETRIES})...")

            _pip_run("install", *missing_pkgs, "-q", label=f"Re-downloading: {', '.join(missing_pkgs)}")
            missing_pkgs = _check_missing_dependencies(
                venv_py, check_nvidia=has_nvidia, nvidia_pkgs=nvidia_pkgs, check_faster_whisper=(not is_apple_silicon)
            )

        if missing_pkgs:
            console.print()
            log_err(f"Network error: Failed to download and verify required packages: {', '.join(missing_pkgs)}.")
            log_err("Please check your internet connection and run setup again.")
            if not ARGS.non_interactive:
                pause()
            return False

        log_ok(f"All required packages ({pkg_summary}) successfully verified.")

        # ── Libs symlink ──────────────────────────────────────
        console.print()
        log_step("Creating libs symlink...")
        site_pkgs = None
        lib_root = os.path.join(venv_dir, "Lib" if os.name == "nt" else "lib")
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

            linked = False
            if os.name == "nt":
                r = subprocess.run(
                    f'mklink /J "{libs_link}" "{site_pkgs}"',
                    shell=True, capture_output=True
                )
                if r.returncode == 0:
                    debug_log(f"libs junction created: {libs_link} -> {site_pkgs}")
                    log_ok("libs link created.")
                    linked = True
            else:
                try:
                    os.symlink(site_pkgs, libs_link, target_is_directory=True)
                    debug_log(f"libs symlink created: {libs_link} -> {site_pkgs}")
                    log_ok("libs link created.")
                    linked = True
                except (OSError, NotImplementedError):
                    pass

            if not linked:
                sp_copy = Spinner("Copying libs (one-time fallback)").start()
                try:
                    shutil.copytree(site_pkgs, libs_link, dirs_exist_ok=True)
                    sp_copy.done(ok=True)
                except Exception as e:
                    sp_copy.done(ok=False)
                    log_warn(f"libs copy failed: {e}")
        else:
            log_warn("Could not locate site-packages in venv.")

        # ── Patch PySide6 for older Python Compatibility ──────────
        pyside_init = os.path.join(libs_link, "PySide6", "__init__.py")
        if os.path.isfile(pyside_init):
            try:
                with open(pyside_init, "r", encoding="utf-8") as f:
                    p_content = f.read()
                if "def __getattr__(name: str) -> list[str]:" in p_content:
                    p_content = p_content.replace("def __getattr__(name: str) -> list[str]:", "def __getattr__(name: str) -> list:")
                    with open(pyside_init, "w", encoding="utf-8") as f:
                        f.write(p_content)
                    debug_log("Patched PySide6/__init__.py for older Python compatibility.")
            except Exception as e:
                debug_log(f"Failed to patch PySide6: {e}")

        # ── DaVinci Resolve wrapper ───────────────────────────
        console.print()
        log_step("Configuring DaVinci Resolve integration...")

        debug_log(f"Resolve script dirs being checked: {resolve_dirs}")

        success = _create_davinci_wrappers(install_dir, resolve_dirs)
        if success:
            log_ok("DaVinci Resolve wrapper installed.")
            # Show where wrappers were placed
            for rd in resolve_dirs:
                wp = os.path.join(rd, "BadWords.py")
                if os.path.isfile(wp):
                    log_info(f"  → {wp}")
        else:
            log_warn("Failed to write wrapper to any Resolve location.")
            log_warn("Check Resolve → Workspace → Scripts after restart.")


        try:
            with open(log_file, "a", encoding="utf-8"):
                pass
            os.chmod(log_file, 0o666)
        except Exception:
            pass  # Protected directory — can't write log file, not fatal

        if force_main or is_dev:
            try:
                import json
                dev_path = os.path.join(install_dir, "dev.json")
                with open(dev_path, "w", encoding="utf-8") as f:
                    json.dump({"dev_mode": True}, f)
                log_ok("Created dev.json for dev installation.")
            except Exception as e:
                log_warn(f"Failed to create dev.json: {e}")
            _configure_no_self_upgrade(install_dir)

        # ── ASR v2 Environment Sync & Model Pre-Download (Decisions 2A & 3A) ──
        asr_sync_py = os.path.join(install_dir, "setupfiles", "asr_sync.py")
        if os.path.isfile(asr_sync_py):
            sync_env = os.environ.copy()
            sync_env["PYTHONUTF8"] = "1"
            sync_env["PYTHONIOENCODING"] = "utf-8"
            sync_env["PYTHONUNBUFFERED"] = "1"
            try:
                log_step("Synchronizing ASR v2 environment and cleaning legacy artifacts...")
                sync_r = subprocess.run(
                    [venv_py, asr_sync_py, "--install-dir", install_dir, "--tier", hw_tier, "--prev-version", prev_installed_ver or "", "--mode", "sync", "--skip-pip"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    env=sync_env, timeout=120, **_sp_hidden_kwargs()
                )
                for ln in (sync_r.stdout or "").splitlines():
                    if ln.strip():
                        log_info(ln.strip())
            except Exception as exc:
                log_warn(f"ASR v2 cleanup notice: {exc}")

            if not getattr(ARGS, "skip_models", False):
                do_predl = True
                if not ARGS.non_interactive:
                    console.print()
                    console.print(Text(f"{PAD}Download default AI models now (large-v3 + ONNX aligners, ~3.5 GB)? [Y/n]: ", style="cyan"), end="", no_wrap=True)
                    sys.stdout.flush()
                    try:
                        ans_dl = readline_with_esc()
                        if ans_dl.strip().lower() in ("n", "no", "s", "skip", "p"):
                            do_predl = False
                    except UserCancelled:
                        do_predl = False

                if do_predl:
                    log_step("Pre-downloading default AI models (large-v3 + ONNX aligners + Silero VAD)...")
                    try:
                        proc_dl = subprocess.Popen(
                            [venv_py, asr_sync_py, "--install-dir", install_dir, "--tier", hw_tier, "--mode", "predownload"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace",
                            env=sync_env, **_sp_hidden_kwargs()
                        )
                        last_pct = -10
                        if proc_dl.stdout is not None:
                            for ln in iter(proc_dl.stdout.readline, ""):
                                ls = ln.strip()
                                if not ls:
                                    continue
                                if ls.startswith("BW_DL_PROGRESS:"):
                                    parts = ls[len("BW_DL_PROGRESS:"):].strip().split("|")
                                    if parts and parts[0].isdigit():
                                        pct_v = int(parts[0])
                                        if pct_v >= last_pct + 10 or pct_v == 100:
                                            last_pct = pct_v
                                            det = parts[3] if len(parts) > 3 else ""
                                            log_info(f"[{pct_v}%] {det}")
                                elif "[WARN]" in ls:
                                    log_warn(ls.replace("[WARN]", "").strip())
                                elif "[OK]" in ls:
                                    log_ok(ls.replace("[OK]", "").strip())
                        proc_dl.wait()
                    except Exception as dl_exc:
                        log_warn(f"AI model pre-download warning (non-fatal): {dl_exc}")
                else:
                    log_info("Skipped AI model pre-download (will download automatically on first analysis).")

        # ── OS Shortcuts & Registry Integration ───────────────
        _create_os_shortcuts(install_dir, create_desktop=create_desktop, create_menu=create_menu)
        log_ok("System shortcuts & application registration updated.")

        # ── Done ─────────────────────────────────────────────
        console.print()
        from rich.panel import Panel
        from rich.table import Table
        from rich.padding import Padding

        summary_tbl = Table.grid(padding=(0, 2))
        summary_tbl.add_column(style="bold green", justify="right", no_wrap=True)
        summary_tbl.add_column(style="white", overflow="fold")
        summary_tbl.add_row("Mode:", mode_name)
        summary_tbl.add_row("Path:", str(install_dir))
        summary_tbl.add_row("Log:", str(log_file))

        console.print(
            Padding(
                Panel(
                    summary_tbl,
                    title="[bold green]INSTALLATION SUCCESSFUL[/bold green]",
                    title_align="left",
                    border_style="green",
                    padding=(1, 2),
                ),
                (0, 4, 0, 4),
            )
        )

        if py_auto_installed:
            resolve_lines = (
                "1. Standalone: Launch via Desktop shortcut / Start Menu (File Mode or DaVinci Studio).\n"
                "2. Python 3.12 was installed automatically - restart DaVinci Resolve to detect it.\n"
                "3. Resolve Studio / Free <21.1: Workspace -> Scripts -> BadWords (connects automatically).\n"
                "4. Resolve Free 21.1+ (Bridge):\n"
                "   - Step 1: In Resolve open Workspace -> Scripts -> BadWords Bridge and keep it running.\n"
                "   - Step 2: Launch BadWords from Desktop or Start Menu - it connects automatically."
            )
        else:
            resolve_lines = (
                "1. Standalone: Launch via Desktop shortcut / Start Menu (File Mode or DaVinci Studio).\n"
                "2. Resolve Studio / Free <21.1: Workspace -> Scripts -> BadWords (restart Resolve if open).\n"
                "3. Resolve Free 21.1+ (Bridge):\n"
                "   - Step 1: In Resolve open Workspace -> Scripts -> BadWords Bridge and keep it running.\n"
                "   - Step 2: Launch BadWords from Desktop or Start Menu - it connects automatically."
            )

        console.print(
            Padding(
                Panel(
                    Text(resolve_lines, style="yellow"),
                    title="[bold yellow]How to launch BadWords[/bold yellow]",
                    title_align="left",
                    border_style="yellow",
                    padding=(0, 2),
                ),
                (1, 4, 0, 4),
            )
        )

        if ARGS.non_interactive or ARGS.no_launch:
            return

        console.print()
        console.print(Text(f"{PAD}Launch BadWords now? [Y/n]: ", style="bold green"), end="", no_wrap=True)
        sys.stdout.flush()
        launched = False
        try:
            launch_ans = readline_with_esc()
            if launch_ans.strip().lower() != "n":
                if _launch_badwords(install_dir):
                    log_ok("BadWords launched.")
                    launched = True
        except UserCancelled:
            pass

        if launched:
            console.print()
            time.sleep(0.6)
            return

    finally:
        if tmp_dl:
            shutil.rmtree(tmp_dl, ignore_errors=True)

    if not ARGS.non_interactive:
        pause(f"{PAD}Press Enter to exit...")

# ── Dummy stubs ───────────────────────────────────────────────
def option_dummy(n, label):
    header()
    console.print(Text(f"{PAD}You selected option {n}: {label}", style="cyan"), no_wrap=True)
    console.print(Text(f"{PAD}(This option is not yet implemented.)", style="dim"), no_wrap=True)
    pause()


# ── Option 2 — Repair Installation ─────────────────────────────
def option_repair(preset_path=None):
    header()
    console.print(Text(f"{PAD}-- Repair Installation --", style="bold cyan"), no_wrap=True)
    console.print()
    console.print(Text(f"{PAD}This will:", style="bold white"), no_wrap=True)
    console.print(Text(f"{PAD}  1. Remove core files, venv, and binaries", style="cyan"), no_wrap=True)
    console.print(Text(f"{PAD}  2. Preserve your models, saves, and settings", style="green"), no_wrap=True)
    console.print(Text(f"{PAD}  3. Reinstall the core components from scratch", style="cyan"), no_wrap=True)
    console.print()

    resolve_dirs = _resolve_script_dirs()
    default_dir  = _default_install_dir()

    if preset_path or (ARGS.non_interactive and ARGS.install):
        install_dir = preset_path or ARGS.install
    else:
        log_step("Searching via DaVinci Resolve wrapper...")
        wrapper_dir = detect_existing_install(default_dir, resolve_dirs)
        if wrapper_dir:
            log_ok(f"Wrapper found -> {wrapper_dir}")
            install_dir = wrapper_dir
        else:
            log_warn("No wrapper detected. Falling back to deep scan...")
            sp_scan = Spinner("Deep-scanning system for BadWords installations").start()
            found_dirs = _deep_search_badwords()
            sp_scan.done(ok=True)
            if not found_dirs:
                console.print()
                log_err("No BadWords installation found to repair.")
                if not ARGS.non_interactive:
                    pause()
                return
            install_dir = found_dirs[0]
            log_ok(f"Installation found -> {install_dir}")

    if not ARGS.non_interactive:
        console.print()
        console.print(Text(f'{PAD}Type "yes" to confirm Repair and press Enter: ', style="bold yellow"), end="", no_wrap=True)
        sys.stdout.flush()
        try:
            answer = readline_with_esc()
        except UserCancelled:
            console.print()
            log_info("Repair cancelled.")
            pause()
            return
        console.print()

        if answer.strip().lower() != "yes":
            log_info("Repair cancelled.")
            pause()
            return

    console.print()
    prev_repair_ver = detect_installed_version(install_dir)
    log_step(f"Cleaning core files in: {install_dir} (strict whitelist)")

    sp_rm = Spinner("Removing core components").start()
    clean_res = clean_badwords_code_whitelist(install_dir, cur_script=os.path.abspath(__file__))
    if not clean_res.get("cleaned"):
        sp_rm.done(ok=False)
        log_err(f"Repair safety abort ({clean_res.get('reason')}); preserving existing files.")
        if not ARGS.non_interactive:
            pause()
        return
    sp_rm.done(ok=True)
    log_ok(f"Removed {len(clean_res.get('removed', []))} core application entries (preserved launchers, temp, .bws, settings, models & venv).")

    console.print()
    log_step("Starting fresh installation phase...")
    option_install_update(
        preset_path=install_dir,
        title="── Repair Installation ──",
        title_color="cyan",
        prev_version_override=prev_repair_ver,
    )


# ── Option 3 - Move Installation ───────────────────────────────
def option_move():
    header()
    console.print(Text(f"{PAD}── Move Installation ──", style="bold blue"), no_wrap=True)
    console.print()

    resolve_dirs = _resolve_script_dirs()
    default_dir  = _default_install_dir()

    # ── Detect current installation ────────────────────────
    log_step("Searching via DaVinci Resolve wrapper...")
    wrapper_dir = detect_existing_install(default_dir, resolve_dirs)
    if wrapper_dir:
        log_ok(f"Found -> {wrapper_dir}")
        install_dir = wrapper_dir
    else:
        log_warn("No wrapper detected — falling back to deep scan...")
        sp_scan = Spinner("Deep-scanning system for BadWords installations").start()
        found_dirs = _deep_search_badwords()
        sp_scan.done(ok=True)
        if not found_dirs:
            console.print()
            log_err("No BadWords installation found to move.")
            pause()
            return
        install_dir = found_dirs[0]
        log_ok(f"Found -> {install_dir}")

    # ── Ask for destination ────────────────────────────
    console.print()
    console.print(Text(f"{PAD}Current location: {install_dir}", style="dim"), no_wrap=True)
    console.print(Text(f"{PAD}New location (or Enter to cancel): ", style="blue"), end="", no_wrap=True)
    sys.stdout.flush()
    try:
        raw = readline_with_esc()
    except UserCancelled:
        console.print()
        log_info("Move cancelled.")
        pause()
        return

    if not raw.strip():
        log_info("Move cancelled.")
        pause()
        return

    new_path = os.path.expanduser(raw.strip())
    if not new_path.endswith(APP_NAME):
        base = new_path.rstrip("/\\")
        # On Windows, bare drive letters like "G:" need a trailing sep
        # otherwise os.path.join("G:", "BadWords") → "G:BadWords" (relative!)
        if os.name == "nt" and len(base) == 2 and base[1] == ":":
            base = base + "\\"
        new_path = os.path.join(base, APP_NAME)

    if os.path.abspath(install_dir) == os.path.abspath(new_path):
        console.print()
        log_warn("Source and destination are the same. Nothing to do.")
        pause()
        return

    if os.path.exists(new_path):
        console.print()
        log_err(f"Destination already exists: {new_path}")
        pause()
        return

    console.print()

    # ── Step 1: Move directory ───────────────────────────
    sp_mv = Spinner(f"Moving files to {new_path}").start()
    try:
        os.makedirs(os.path.dirname(os.path.abspath(new_path)), exist_ok=True)
        shutil.move(install_dir, new_path)
        sp_mv.done(ok=True)
    except Exception as e:
        sp_mv.done(ok=False)
        log_err(f"Move failed: {e}")
        pause()
        return

    # ── Step 2: Transplant venv — no re-download needed ──────────
    # Python venv executables (bin/pip, bin/python) contain hardcoded
    # absolute shebangs → broken after shutil.move. Fix: rescue the
    # site-packages (all the actual packages), delete only the broken
    # venv shell, create a fresh venv with correct shebangs, then swap
    # the new empty site-packages for the rescued ones.
    old_venv = os.path.join(new_path, "venv")
    old_libs = os.path.join(new_path, "libs")
    new_venv = os.path.join(new_path, "venv")
    new_libs = os.path.join(new_path, "libs")

    # Locate site-packages inside the (broken) moved venv
    console.print()
    log_step("Locating installed packages in moved venv...")
    old_lib_root = os.path.join(old_venv, "Lib" if os.name == "nt" else "lib")
    old_site_pkgs = None
    for root, dirs, _ in os.walk(old_lib_root):
        if "site-packages" in dirs:
            old_site_pkgs = os.path.join(root, "site-packages")
            break

    # Rescue: move site-packages to a temp sibling dir BEFORE deleting venv
    rescued_pkgs = os.path.join(new_path, ".bw_pkgs_rescue")
    if old_site_pkgs and os.path.isdir(old_site_pkgs):
        sp_rescue = Spinner("Rescuing packages from stale venv").start()
        try:
            if os.path.exists(rescued_pkgs):
                shutil.rmtree(rescued_pkgs, ignore_errors=True)
            shutil.move(old_site_pkgs, rescued_pkgs)
            sp_rescue.done(ok=True)
        except Exception as e:
            sp_rescue.done(ok=False)
            log_warn(f"Could not rescue packages: {e} — will re-install from internet.")
            rescued_pkgs = None
    else:
        log_warn("No site-packages found in moved venv — will re-install from internet.")
        rescued_pkgs = None

    # Delete the stale venv shell (executables with wrong shebangs)
    if os.path.exists(old_venv):
        sp_rm = Spinner("Removing stale venv shell").start()
        shutil.rmtree(old_venv, ignore_errors=True)
        if os.name != "nt":
            subprocess.run(["rm", "-rf", old_venv], capture_output=True)
        sp_rm.done(ok=not os.path.exists(old_venv))
    if os.path.islink(old_libs) or os.path.isdir(old_libs):
        try:
            os.remove(old_libs)
        except Exception:
            shutil.rmtree(old_libs, ignore_errors=True)

    # Pick best available Python (must have venv support and be compatible with DaVinci Resolve)
    target_py = _find_compatible_system_python()
    if not target_py:
        bootstrap_py = ARGS.bootstrap_python
        if _is_py_compatible(bootstrap_py):
            target_py = bootstrap_py
        elif _is_py_compatible(sys.executable):
            target_py = sys.executable

    if not target_py:
        log_err("No compatible Python (3.10 - 3.12) with venv found!")
        log_err("Please install Python 3.12 from https://www.python.org/downloads/ and try again.")
        if rescued_pkgs and os.path.exists(rescued_pkgs):
            shutil.rmtree(rescued_pkgs, ignore_errors=True)
        if not ARGS.non_interactive:
            pause()
        return False

    log_step(f"Creating fresh venv ({target_py})...")
    try:
        subprocess.run([target_py, "-m", "venv", new_venv], check=True, capture_output=True, **_sp_hidden_kwargs())
        log_ok("Virtual environment created.")
    except Exception:
        try:
            log_step("Built-in venv failed, trying virtualenv...")
            subprocess.run([target_py, "-m", "pip", "install", "virtualenv", "--quiet"],
                           check=True, capture_output=True, **_sp_hidden_kwargs())
            subprocess.run([target_py, "-m", "virtualenv", new_venv],
                           check=True, capture_output=True, **_sp_hidden_kwargs())
            log_ok("Virtual environment created.")
        except Exception as e:
            log_err(f"Failed to create venv: {e}")
            if rescued_pkgs and os.path.exists(rescued_pkgs):
                shutil.rmtree(rescued_pkgs, ignore_errors=True)
            if not ARGS.non_interactive:
                pause()
            return False

    if os.name == "nt":
        venv_py = os.path.join(new_venv, "Scripts", "python.exe")
    else:
        venv_py = os.path.join(new_venv, "bin", "python")

    # Locate where new venv's (empty) site-packages are
    new_lib_root = os.path.join(new_venv, "Lib" if os.name == "nt" else "lib")
    new_site_pkgs = None
    for root, dirs, _ in os.walk(new_lib_root):
        if "site-packages" in dirs:
            new_site_pkgs = os.path.join(root, "site-packages")
            break

    transplanted = False
    if rescued_pkgs and new_site_pkgs:
        # Swap: remove the new empty site-packages, put in the rescued ones
        sp_swap = Spinner("Transplanting packages into new venv").start()
        try:
            shutil.rmtree(new_site_pkgs, ignore_errors=True)
            shutil.move(rescued_pkgs, new_site_pkgs)
            sp_swap.done(ok=True)
            log_ok("All packages transplanted — no downloads needed.")
            transplanted = True
            # On Windows, PySide6 DLLs have path-sensitive internal references
            # that break when moved between drives/directories. Force-reinstall
            # only PySide6 (small) to get correct DLL paths — PyTorch stays cached.
            if os.name == "nt":
                sp_ps = Spinner("Fixing PySide6 DLL paths (Windows)").start()
                r = subprocess.run(
                    [venv_py, "-m", "pip", "install", "--force-reinstall", "PySide6", "-q"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace")
                sp_ps.done(ok=r.returncode == 0)
                if r.returncode != 0:
                    log_warn("PySide6 re-install failed — app may not start correctly.")
        except Exception as e:
            sp_swap.done(ok=False)
            log_warn(f"Transplant failed: {e}")
            if os.path.exists(rescued_pkgs):
                shutil.rmtree(rescued_pkgs, ignore_errors=True)
    elif rescued_pkgs:
        shutil.rmtree(rescued_pkgs, ignore_errors=True)

    if not transplanted:
        # Fallback: full re-install (only if transplant wasn't possible)
        console.print()
        log_step("Re-installing dependencies (fallback)...")

        def _pip(label, *args):
            sp = Spinner(label).start()
            r = subprocess.run([venv_py, "-m", "pip"] + list(args),
                               capture_output=True, text=True, encoding="utf-8", errors="replace", **_sp_hidden_kwargs())
            sp.done(ok=r.returncode == 0)
            if r.returncode != 0:
                for ln in (r.stderr or "").splitlines()[-8:]:
                    if ln.strip():
                        log_warn(f"  {ln.strip()}")
            return r.returncode == 0

        _pip("Upgrading pip", "install", "--upgrade", "pip", "-q")
        has_nvidia = False
        try:
            has_nvidia = subprocess.run(["nvidia-smi"], capture_output=True, **_sp_hidden_kwargs()).returncode == 0
        except Exception:
            pass
        if not has_nvidia:
            _pip("Installing PyTorch (CPU)", "install", "torch", "torchaudio",
                 "--index-url", "https://download.pytorch.org/whl/cpu", "-q")
        else:
            cuda_ok = False
            for cu_tag in ("cu124", "cu121", "cu118"):
                if _pip(f"Installing PyTorch (CUDA {cu_tag})", "install", "torch", "torchaudio",
                        "--index-url", f"https://download.pytorch.org/whl/{cu_tag}", "-q"):
                    cuda_ok = True
                    break
            if not cuda_ok:
                _pip("Installing PyTorch (CPU fallback)", "install", "torch", "torchaudio",
                     "--index-url", "https://download.pytorch.org/whl/cpu", "-q")
        _pip("Installing Faster-Whisper + Stable-TS + PyPDF",
             "install", "faster-whisper", "stable-ts", "pypdf", "-q")
        if subprocess.run(
            [venv_py, "-c", "import sys; import importlib.util; sys.exit(0 if importlib.util.find_spec('PySide6') is not None else 1)"],
            capture_output=True, **_sp_hidden_kwargs()
        ).returncode != 0:
            _pip("Installing PySide6", "install", "PySide6", "-q")

        # ── Verify dependencies ──
        missing_repair = _check_missing_dependencies(venv_py)
        if missing_repair:
            log_warn(f"Missing packages detected during repair: {', '.join(missing_repair)}. Retrying installation...")
            r = subprocess.run([venv_py, "-m", "pip", "install"] + missing_repair + ["-q"], capture_output=True, **_sp_hidden_kwargs())
            missing_repair = _check_missing_dependencies(venv_py)

        if missing_repair:
            log_err(f"Repair failed: Could not install required packages: {', '.join(missing_repair)}.")
            log_err("Please check your internet connection and try again.")
            if not ARGS.non_interactive:
                pause()
            return False

        log_ok("All dependencies verified.")

    # ── Step 3: Recreate libs symlink ────────────────────────
    console.print()
    log_step("Creating libs link...")
    final_site_pkgs = new_site_pkgs
    if not final_site_pkgs or not os.path.isdir(final_site_pkgs):
        for root, dirs, _ in os.walk(new_lib_root):
            if "site-packages" in dirs:
                final_site_pkgs = os.path.join(root, "site-packages")
                break
    if final_site_pkgs:
        linked = False
        if os.name == "nt":
            r = subprocess.run(f'mklink /J "{new_libs}" "{final_site_pkgs}"',
                               shell=True, capture_output=True, **_sp_hidden_kwargs())
            linked = (r.returncode == 0)
        else:
            try:
                os.symlink(final_site_pkgs, new_libs, target_is_directory=True)
                linked = True
            except (OSError, NotImplementedError):
                pass
        if not linked:
            sp_copy = Spinner("Copying libs (fallback)").start()
            try:
                shutil.copytree(final_site_pkgs, new_libs, dirs_exist_ok=True)
                sp_copy.done(ok=True)
            except Exception as e:
                sp_copy.done(ok=False)
                log_warn(f"libs copy failed: {e}")
        else:
            log_ok("libs link created.")
    else:
        log_warn("Could not locate site-packages in new venv.")

    # ── Step 6: Update DaVinci Resolve wrapper & shortcuts ───
    console.print()
    log_step("Updating DaVinci Resolve wrapper & system shortcuts...")
    _remove_os_shortcuts(install_dir)
    _create_os_shortcuts(new_path)
    if _create_davinci_wrappers(new_path, resolve_dirs):
        log_ok("Wrapper and shortcuts updated.")
    else:
        log_warn("Failed to update wrapper.")

    # ── Done ─────────────────────────────────────────
    console.print()
    console.print(Text(f"{PAD}+ MOVE SUCCESSFUL!", style="bold blue"), no_wrap=True)
    console.print(Text(f"{PAD}  BadWords is now at: {new_path}", style="blue"), no_wrap=True)
    console.print()
    pause(f"{PAD}Press Enter to exit...")





# ── Option 5 — Uninstall (Deep Search) ───────────────────────

# Signature files unique to a BadWords installation.
# If a directory contains at least _BW_MATCH_MIN of these, it's ours.
_BW_SIGNATURES = frozenset({
    "main.py", "engine.py", "api.py", "algorithms.py", "algorythms.py",
    "assembler.py", "gui.py", "osdoc.py", "config.py",
    "engine", "api", "gui", "config", "i18n", "handlers", "BadWords.exe", "BadWords"
})
_BW_MATCH_MIN = 3   # >=3 of signatures = confirmed BadWords dir


def _is_badwords_dir(d):
    """Return True if directory d contains enough BadWords signature files."""
    try:
        contents = set(os.listdir(d))
    except OSError:
        return False
    return len(_BW_SIGNATURES & contents) >= _BW_MATCH_MIN


def _deep_search_badwords():
    """
    Scan well-known OS-specific locations for BadWords installation dirs.
    Strategy (2-level walk to stay fast):
      1. Any immediate child named 'badwords' (case-insensitive) + verified with signatures
      2. Any immediate child (any name) containing >=3 signature files
      3. Any grandchild named 'badwords' + verified with signatures
      4. Any grandchild (any name) containing >=3 signature files
    Returns a sorted list of unique absolute directory paths.
    """
    home = os.path.expanduser("~")

    if PLAT.startswith("win"):
        roots = list(filter(None, [
            os.environ.get("LOCALAPPDATA", ""),
            os.environ.get("APPDATA", ""),
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            home,
            "C:\\",
        ]))
    elif "darwin" in PLAT or "mac" in PLAT:
        roots = [
            os.path.join(home, "Library", "Application Support"),
            os.path.join(home, "Applications"),
            "/Applications",
            "/usr/local",
            "/opt",
        ]
    else:  # Linux
        roots = [
            os.path.join(home, ".local", "share"),
            os.path.join(home, ".local"),
            home,
            "/opt",
            "/usr/local",
        ]

    found = set()

    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        try:
            level1 = os.listdir(root)
        except OSError:
            continue

        for name1 in level1:
            path1 = os.path.join(root, name1)
            if not os.path.isdir(path1):
                continue

            # Level-1: name match OR signature match
            if name1.lower() == "badwords":
                if _is_badwords_dir(path1):
                    found.add(os.path.abspath(path1))
            elif _is_badwords_dir(path1):
                found.add(os.path.abspath(path1))

            # Level-2: scan children of this dir
            try:
                for name2 in os.listdir(path1):
                    path2 = os.path.join(path1, name2)
                    if not os.path.isdir(path2):
                        continue
                    if name2.lower() == "badwords" and _is_badwords_dir(path2):
                        found.add(os.path.abspath(path2))
                    elif name2.lower() != "badwords" and _is_badwords_dir(path2):
                        found.add(os.path.abspath(path2))
            except OSError:
                pass

    return sorted(found)


def option_uninstall():
    header()
    console.print(Text(f"{PAD}-- Uninstall BadWords --", style="bold red"), no_wrap=True)
    console.print()

    resolve_dirs = _resolve_script_dirs()
    default_dir  = _default_install_dir()

    # Fast path: detect via Resolve wrapper
    log_step("Searching via DaVinci Resolve wrapper...")
    wrapper_dir = detect_existing_install(default_dir, resolve_dirs)
    if wrapper_dir:
        log_ok(f"Wrapper found -> {wrapper_dir}")
    else:
        log_warn("No wrapper detected (may be corrupted or already removed).")

    # Deep search across popular OS locations
    sp_scan = Spinner("Deep-scanning system for BadWords installations").start()
    found_dirs = _deep_search_badwords()
    sp_scan.done(ok=True)

    # Merge wrapper result + deep search (deduplicated, wrapper first)
    all_install_dirs = list(dict.fromkeys(
        [os.path.abspath(d) for d in ([wrapper_dir] if wrapper_dir else []) + found_dirs]
    ))

    if not all_install_dirs:
        console.print()
        log_warn("No BadWords installation found anywhere on this system.")
        log_info(f"Default location checked: {default_dir}")
        pause()
        return

    # Show what was found
    console.print()
    console.print(Text(f"{PAD}Found {len(all_install_dirs)} BadWords installation(s):", style="bold white"), no_wrap=True)
    for d in all_install_dirs:
        console.print(Text(f"{PAD}  * {d}", style="red"), no_wrap=True)
    console.print()
    console.print(Text(f"{PAD}Additionally, ALL BadWords wrappers will be removed from", style="white"), no_wrap=True)
    console.print(Text(f"{PAD}every DaVinci Resolve script directory on this system.", style="white"), no_wrap=True)
    console.print()
    console.print(Text(f"{PAD}This removes EVERYTHING -- app files, venv, models, settings.", style="bold red"), no_wrap=True)
    console.print()
    console.print(Text(f'{PAD}Type "yes" to confirm and press Enter: ', style="bold yellow"), end="", no_wrap=True)
    sys.stdout.flush()
    try:
        answer = readline_with_esc()
    except UserCancelled:
        console.print()
        log_info("Uninstall cancelled.")
        pause()
        return
    console.print()

    if answer.strip().lower() != "yes":
        log_info("Uninstall cancelled.")
        pause()
        return

    # Check for auto-installed python
    python_auto_installed = False
    for d in all_install_dirs:
        if os.path.exists(os.path.join(d, ".python_auto_installed")):
            python_auto_installed = True
            break
            
    if python_auto_installed:
        console.print()
        console.print(Text(f"{PAD}BadWords installer previously downloaded Python 3.12 for its operation.", style="bold yellow"), no_wrap=True)
        console.print(Text(f"{PAD}Do you wish to uninstall Python 3.12 as well?", style="bold yellow"), no_wrap=True)
        console.print(Text(f"{PAD}  [yes] - Uninstalls Python 3.12 from your system.", style="yellow"), no_wrap=True)
        console.print(Text(f"{PAD}  [no]  - Leaves Python 3.12 (safe if you use it for other apps).", style="yellow"), no_wrap=True)
        console.print()
        console.print(Text(f'{PAD}Type "yes" or "no" and press Enter: ', style="bold white"), end="", no_wrap=True)
        sys.stdout.flush()
        try:
            ans_py = readline_with_esc()
            if ans_py.strip().lower() == "yes":
                log_step("Uninstalling Python 3.12...")
                sp_py_un = Spinner("Removing Python from system...").start()
                try:
                    if os.name == "nt":
                        py_url = "https://www.python.org/ftp/python/3.12.9/python-3.12.9-amd64.exe"
                        py_exe = os.path.join(tempfile.gettempdir(), "python_uninstaller.exe")
                        if download(py_url, py_exe):
                            res = subprocess.run([py_exe, "/uninstall", "/quiet"], **_sp_hidden_kwargs())
                            sp_py_un.done(ok=(res.returncode in (0, 1641, 3010)))
                        else:
                            sp_py_un.done(ok=False)
                            log_warn("Failed to download Python uninstaller.")

                        # Clean user PATH and remove directory
                        localappdata = os.environ.get("LOCALAPPDATA", "")
                        if localappdata:
                            target_py_dir = os.path.join(localappdata, "Programs", "Python", "Python312")
                            _remove_from_windows_user_path(target_py_dir)
                            _remove_from_windows_user_path(os.path.join(target_py_dir, "Scripts"))
                            shutil.rmtree(target_py_dir, ignore_errors=True)
                    else:
                        sp_py_un.done(ok=True)
                except Exception as e:
                    sp_py_un.done(ok=False)
                    log_warn(f"Failed to uninstall Python: {e}")
        except UserCancelled:
            pass
        console.print()

    _do_uninstall(resolve_dirs, all_install_dirs)

    # Done summary
    console.print()
    console.print(Text(f"{PAD}+ UNINSTALL SUCCESSFUL!", style="bold green"), no_wrap=True)
    console.print(Text(f"{PAD}  BadWords has been completely removed from this system.", style="green"), no_wrap=True)
    console.print()
    pause(f"{PAD}Press Enter to exit...")



def _do_uninstall(resolve_dirs, all_install_dirs):
    """
    Core deletion engine — no UI prompts, no pause.
    Removes all Resolve wrappers and every directory in all_install_dirs.
    Called by both option_uninstall() and option_reset().
    Returns a list of error strings (empty = all OK).
    """
    errors = []

    # Step 1: Remove DaVinci Resolve wrappers
    log_step("Removing DaVinci Resolve wrappers...")
    wrappers_removed = 0
    for rd in resolve_dirs:
        scripts_dir = os.path.dirname(rd)
        if not os.path.exists(scripts_dir):
            continue
        for root, dirs, files in os.walk(scripts_dir):
            for fname in files:
                if (
                    (fname.startswith("BadWords") and fname.endswith(".py"))
                    or fname in ("BadWords Bridge.lua", "BadWords.lua", "Badwords.py")
                ):
                    wp = os.path.join(root, fname)
                    try:
                        os.remove(wp)
                        debug_log(f"Removed wrapper: {wp}")
                        wrappers_removed += 1
                    except Exception as e:
                        debug_log(f"Could not remove wrapper {wp}: {e}")
                        errors.append(f"Wrapper: {wp}")

    if wrappers_removed > 0:
        log_ok(f"Removed {wrappers_removed} wrapper file(s) from Resolve script directories.")
    else:
        log_warn("No DaVinci Resolve wrappers found (may have already been removed).")

    # Step 2: Clean Windows registry and system shortcuts
    log_step("Cleaning system shortcuts and registry...")
    for d in all_install_dirs:
        try:
            _remove_os_shortcuts(d)
        except Exception as e:
            debug_log(f"Shortcut cleanup error for {d}: {e}")
    if PLAT.startswith("win"):
        for d in all_install_dirs:
            try:
                _clean_legacy_inno_setup(d)
            except Exception as e:
                log_warn(f"Registry cleanup error for {d}: {e}")
    log_ok("Shortcuts & registry cleaned.")

    # Step 3: Remove all found installation directories
    for install_dir in all_install_dirs:
        if _is_unsafe_dir_to_delete(install_dir):
            msg = f"Safety block: Refusing to delete protected system or user directory: {install_dir}"
            debug_log(msg)
            errors.append(msg)
            continue
        if is_dev_git_repo(install_dir):
            msg = f"Safety block: Refusing to delete git repository directory: {install_dir}"
            debug_log(msg)
            errors.append(msg)
            continue
        log_step(f"Deleting: {install_dir}")
        sp = Spinner(f"Removing {os.path.basename(install_dir)}").start()
        try:
            def _make_writable_uninstall(func, path, exc_info=None, *, _exc=None):
                import stat
                try:
                    os.chmod(path, stat.S_IWRITE)
                    (func)(path)
                except Exception:
                    pass
            # Python 3.12+ uses onexc=, older versions use onerror=
            try:
                shutil.rmtree(install_dir, onexc=_make_writable_uninstall)
            except TypeError:
                shutil.rmtree(install_dir, onerror=_make_writable_uninstall)  # noqa: deprecated
            
            # Robust OS-level fallback if Python's rmtree fails on tricky symlinks/permissions
            if os.path.exists(install_dir):
                if os.name == "nt":
                    subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", install_dir], capture_output=True, **_sp_hidden_kwargs())
                else:
                    subprocess.run(["rm", "-rf", install_dir], capture_output=True)
            
            if os.path.exists(install_dir):
                raise OSError("Directory is locked or contains undeletable files.")
                
            sp.done(ok=True)
        except Exception as e:
            sp.done(ok=False)
            debug_log(f"rmtree error on {install_dir}: {e}")
            errors.append(f"{install_dir}: {e}")
            # Removed log_err to prevent duplicated UI spam; caller handles printing the errors.

    return errors


# ── Option 4 — Complete Reset ──────────────────────────────────
def option_reset(preset_path=None):
    header()
    console.print(Text(f"{PAD}── Complete Reset ──", style="bold yellow"), no_wrap=True)
    console.print()
    console.print(Text(f"{PAD}This will completely delete ALL BadWords files, including:", style="yellow"), no_wrap=True)
    console.print(Text(f"{PAD}  * Downloaded Whisper models", style="dim"), no_wrap=True)
    console.print(Text(f"{PAD}  * Application settings and preferences", style="dim"), no_wrap=True)
    console.print(Text(f"{PAD}  * Project saves (.bws)", style="dim"), no_wrap=True)
    console.print(Text(f"{PAD}  * Virtual environment and dependencies", style="dim"), no_wrap=True)
    console.print(Text(f"{PAD}  * DaVinci Resolve script wrappers", style="dim"), no_wrap=True)
    console.print()
    console.print(Text(f"{PAD}And then perform a fresh installation from scratch.", style="yellow"), no_wrap=True)
    console.print()

    resolve_dirs = _resolve_script_dirs()
    default_dir  = _default_install_dir()

    if preset_path or (ARGS.non_interactive and ARGS.install):
        custom_path = preset_path or ARGS.install
        all_install_dirs = [custom_path] if os.path.exists(custom_path) else []
    else:
        # Fast path: detect via Resolve wrapper
        log_step("Searching via DaVinci Resolve wrapper...")
        wrapper_dir = detect_existing_install(default_dir, resolve_dirs)
        if wrapper_dir:
            log_ok(f"Wrapper found -> {wrapper_dir}")
        else:
            log_warn("No wrapper detected (will still deep-scan for leftovers).")

        # Deep search
        sp_scan = Spinner("Deep-scanning system for BadWords installations").start()
        found_dirs = _deep_search_badwords()
        sp_scan.done(ok=True)

        # Merge + deduplicate
        all_install_dirs = list(dict.fromkeys(
            [os.path.abspath(d) for d in ([wrapper_dir] if wrapper_dir else []) + found_dirs]
        ))
        
        # Save the old path so we can reinstall there by default
        reinstall_default = all_install_dirs[0] if all_install_dirs else default_dir

        # Show what will be wiped
        console.print()
        if all_install_dirs:
            console.print(Text(f"{PAD}The following installation(s) will be wiped:", style="bold white"), no_wrap=True)
            for d in all_install_dirs:
                console.print(Text(f"{PAD}  * {d}", style="magenta"), no_wrap=True)
        else:
            console.print(Text(f"{PAD}No existing installation found — will do a clean install.", style="dim"), no_wrap=True)
        console.print()
        console.print(Text(f"{PAD}All data (models, settings, saves) will be permanently lost.", style="bold magenta"), no_wrap=True)
        console.print()

        if not ARGS.non_interactive:
            console.print(Text(f'{PAD}Type "yes" to confirm Complete Reset and press Enter: ', style="bold yellow"), end="", no_wrap=True)
            sys.stdout.flush()
            try:
                answer = readline_with_esc()
            except UserCancelled:
                console.print()
                log_info("Reset cancelled.")
                pause()
                return
            console.print()

            if answer.strip().lower() != "yes":
                log_info("Reset cancelled.")
                pause()
                return

    # ── Phase 1: Uninstall ────────────────────────────────────
    console.print()
    console.print(Text(f"{PAD}[ Phase 1 / 2 ]  Wiping existing installation...", style="bold magenta"), no_wrap=True)
    console.print()

    if all_install_dirs:
        errors = _do_uninstall(resolve_dirs, all_install_dirs)
        if errors:
            console.print()
            log_warn("Some items could not be removed — continuing with install anyway:")
            for err in errors:
                console.print(Text(f"{PAD}  * {err}", style="yellow"), no_wrap=True)
    else:
        log_info("Nothing to wipe — proceeding directly to install.")

    # ── Phase 2: Fresh install ────────────────────────────────
    console.print()
    console.print(Text(f"{PAD}[ Phase 2 / 2 ]  Installing BadWords from scratch...", style="bold cyan"), no_wrap=True)
    console.print()

    if not (preset_path or (ARGS.non_interactive and ARGS.install)):
        # Let the user pick a new install path (or keep the default which is the previous install location)
        console.print(Text(f"{PAD}Install path: {reinstall_default}", style="dim"), no_wrap=True)
        console.print(Text(f"{PAD}Press Enter to use this path, or type a custom path: ", style="cyan"), end="", no_wrap=True)
        sys.stdout.flush()
        try:
            custom_path = readline_with_esc()
        except UserCancelled:
            custom_path = ""

        if custom_path.strip():
            custom_path = os.path.expanduser(custom_path.strip())
            if not custom_path.endswith(APP_NAME):
                custom_path = os.path.join(custom_path.rstrip("/\\"), APP_NAME)
            log_info(f"New install path: {custom_path}")
        else:
            custom_path = reinstall_default
            log_info(f"Using path: {custom_path}")

    option_install_update(preset_path=custom_path, title="── Complete Reset ──", title_color="yellow")


# ── Main loop ─────────────────────────────────────────────────
def main():
    _ensure_rich()
    if os.name == 'nt':
        # Proactively clear Zone.Identifier / SmartScreen block from any adjacent binaries
        script_dir = os.path.dirname(os.path.abspath(__file__))
        repo_dir = os.path.dirname(script_dir)
        for cand in [
            os.path.join(script_dir, "windows", "BadWords.exe"),
            os.path.join(repo_dir, "BadWords.exe"),
            os.path.join(repo_dir, "badwords-setup-windows.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "BadWords-bootstrap", "BadWords.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "BadWords-bootstrap", "BadWords-Setup.exe"),
        ]:
            if os.path.isfile(cand):
                _unblock_file_windows(cand)

    if ARGS.uninstall:
        if ARGS.non_interactive:
            target = ARGS.install or _default_install_dir()
            _do_uninstall(_resolve_script_dirs(), [target])
        else:
            option_uninstall()
        sys.exit(0)
    elif ARGS.repair:
        target = ARGS.install or _default_install_dir()
        option_repair(preset_path=target)
        sys.exit(0)
    elif ARGS.reset:
        target = ARGS.install or _default_install_dir()
        option_reset(preset_path=target)
        sys.exit(0)
    elif ARGS.install or getattr(ARGS, "non_interactive", False):
        v_tag = ARGS.version if ARGS.version else None
        v_url = f"https://github.com/veritus-git/BadWords/archive/refs/tags/{v_tag}.zip" if v_tag else None
        option_install_update(preset_path=ARGS.install, version_tag=v_tag, version_url=v_url)
        sys.exit(0)

    # One-time setup: resize + title + lock scrollbar + Quick Edit
    _resize()
    _set_title("BadWords Setup")
    _set_scrollbar(False)
    _win_enable_quick_edit()  # allow mouse text selection & copy at all times
    _pinned_v_tag = ARGS.version if ARGS.version else None
    _pinned_v_url = f"https://github.com/veritus-git/BadWords/archive/refs/tags/{_pinned_v_tag}.zip" if _pinned_v_tag else None
    while True:
        try:
            header()
            menu()
            choice = prompt_choice()
            if choice == "ESC" or choice == "0":
                _close_terminal()
            elif choice == "1":
                option_install_update(version_tag=_pinned_v_tag, version_url=_pinned_v_url)
            elif choice.lower() == "d":
                repo_root = ARGS.local_repo if ARGS.local_repo else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                local_main = os.path.join(repo_root, "src", "main.py")
                if os.path.isfile(local_main):
                    option_install_update(is_dev=True)
                else:
                    header()
                    console.print(Text(f"{PAD}── Developer Installation (Select Git Branch) ──", style="bold magenta"), no_wrap=True)
                    console.print()
                    sp_b = Spinner("Fetching branch list from repository").start()
                    branches = fetch_git_branches()
                    sp_b.done(ok=True)

                    console.print(Text(f"{PAD}Available branches:", style="bold white"), no_wrap=True)
                    console.print()
                    for idx, br in enumerate(branches, 1):
                        console.print(Text(f"{PAD}[{idx}] {br}", style="cyan"), no_wrap=True)
                    console.print()
                    console.print(Text(f"{PAD}[0] Cancel and return to menu", style="white"), no_wrap=True)
                    console.print()
                    console.print(Text(f"{PAD}Select branch [1-{len(branches)}, 0 to cancel]: ", style="green"), end="", no_wrap=True)
                    sys.stdout.flush()
                    try:
                        br_input = readline_with_esc().strip()
                        if not br_input or br_input in ("0", "ESC"):
                            continue
                        br_idx = int(br_input) - 1
                        if 0 <= br_idx < len(branches):
                            chosen_branch = branches[br_idx]
                            br_url = f"https://github.com/veritus-git/BadWords/archive/refs/heads/{chosen_branch}.zip"
                            option_install_update(is_dev=True, branch_url=br_url, branch_name=chosen_branch)
                        else:
                            console.print(Text(f"{PAD}Invalid choice. Returning to menu.", style="red"), no_wrap=True)
                            time.sleep(1)
                    except (ValueError, UserCancelled):
                        continue
            elif choice == "2":
                option_repair()
            elif choice == "3":
                option_move()
            elif choice == "4":
                option_reset()
            elif choice == "5":
                option_uninstall()
            else:
                header()
                console.print(Text(f"{PAD}Invalid option. Please try again.", style="red"), no_wrap=True)
                time.sleep(1)
        except UserCancelled:
            # ESC pressed mid-operation → return to menu silently
            pass
        except KeyboardInterrupt:
            _close_terminal()
        except Exception as e:
            import traceback
            err_msg = traceback.format_exc()
            try:
                debug_log(f"CRASH: {err_msg}")
            except Exception:
                pass
            try:
                log_err(f"An unexpected error occurred: {e}")
                pause("Press Enter to exit...")
            except Exception:
                # Console pipe might be broken — fall back to plain print
                print(f"\n[ERR] An unexpected error occurred: {e}")
                input("Press Enter to exit...")
            _close_terminal()

def _close_terminal():
    """Exit the process AND close the terminal window."""
    if os.name == "nt":
        # cmd /c automatically closes when python exits
        pass
    elif "darwin" in PLAT or "mac" in PLAT:
        # The bootstrapper used exec, so exiting Python closes the shell session.
        # Terminal.app closes the tab automatically when the process exits
        # (requires Terminal prefs: Shell → When shell exits: Close the window).
        # We also try AppleScript as a best-effort for default Terminal settings.
        subprocess.Popen(
            ["osascript", "-e",
             'tell application "Terminal" to close front window'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    else:
        # Linux: SIGHUP to parent closes the terminal session
        import signal
        try:
            os.kill(os.getppid(), signal.SIGHUP)
        except ProcessLookupError:
            pass
    sys.exit(0)

if __name__ == "__main__":
    main()
