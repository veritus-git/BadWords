/*
 * Copyright (c) 2026 Szymon Wolarz
 * Licensed under the MIT License.
 *
 * BadWords Windows Native GUI Subsystem Launcher
 * -------------------------------------------------------------
 * Runs as the main standalone binary (BadWords.exe) on Windows.
 *
 * It dynamically initializes Python inside this process so that:
 *  1. In Windows Task Manager (Processes & Details) the process is "BadWords.exe"
 *  2. The window and taskbar entry use the embedded BadWords icon
 *  3. Subsystem is WINDOWS GUI - NO console CMD window will ever pop up
 *  4. Virtualenv (venv) packages and paths are accurately loaded
 *  5. Immediate stderr/stdout redirection to badwords_debug.log so errors are never lost
 *  6. Bulletproof fallback to CreateProcessW if in-process loading cannot be performed
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <io.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define MAX_PATH_LEN 4096
#define MAX_ENV_LEN  32768

static FILE *g_log_fp = NULL;
static wchar_t g_log_path[MAX_PATH_LEN] = {0};

static void launcher_log(const wchar_t *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    if (g_log_fp) {
        vfwprintf(g_log_fp, fmt, ap);
        fflush(g_log_fp);
    } else {
        vfwprintf(stderr, fmt, ap);
        fflush(stderr);
    }
    va_end(ap);
}

static LONG WINAPI badwords_seh_handler(EXCEPTION_POINTERS *ep) {
    DWORD code = (ep && ep->ExceptionRecord) ? ep->ExceptionRecord->ExceptionCode : 0;
    void *addr = (ep && ep->ExceptionRecord) ? ep->ExceptionRecord->ExceptionAddress : NULL;
    launcher_log(L"[LAUNCHER] FATAL UNHANDLED SEH EXCEPTION: 0x%08lX at %p\n", code, addr);
    return EXCEPTION_CONTINUE_SEARCH;
}

static int relaunch_safe_boot(const wchar_t *real_exe, const wchar_t *work_dir) {
    wchar_t retry_flag[16] = {0};
    if (GetEnvironmentVariableW(L"_BADWORDS_SAFE_BOOT_RETRY", retry_flag, 15) &&
        wcscmp(retry_flag, L"1") == 0) {
        return 0;
    }

    launcher_log(L"[LAUNCHER] Abnormal startup exit detected. Retrying once in software safe-boot mode...\n");
    if (g_log_fp) {
        fclose(g_log_fp);
        g_log_fp = NULL;
    }

    SetEnvironmentVariableW(L"_BADWORDS_SAFE_BOOT_RETRY", L"1");
    SetEnvironmentVariableW(L"BADWORDS_SAFE_BOOT", L"1");
    SetEnvironmentVariableW(L"QSG_RHI_BACKEND", L"software");
    SetEnvironmentVariableW(L"QT_OPENGL", L"software");

    wchar_t cmdline[MAX_ENV_LEN] = {0};
    _snwprintf(cmdline, MAX_ENV_LEN - 1, L"\"%s\"", real_exe);
    cmdline[MAX_ENV_LEN - 1] = L'\0';
    int argc = 0;
    LPWSTR *argvW = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argvW && argc > 1) {
        for (int i = 1; i < argc; i++) {
            size_t cur_len = wcslen(cmdline);
            if (cur_len + 4 < MAX_ENV_LEN) {
                _snwprintf(cmdline + cur_len, MAX_ENV_LEN - 1 - cur_len, L" \"%s\"", argvW[i]);
                cmdline[MAX_ENV_LEN - 1] = L'\0';
            }
        }
    }
    if (argvW) {
        LocalFree(argvW);
    }

    STARTUPINFOW si;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi;
    ZeroMemory(&pi, sizeof(pi));
    if (CreateProcessW(NULL, cmdline, NULL, NULL, FALSE, 0, NULL, work_dir, &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        return 1;
    }
    return 0;
}

static int file_exists_w(const wchar_t *path) {
    if (!path || path[0] == L'\0') return 0;
    DWORD attr = GetFileAttributesW(path);
    return (attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY));
}

static int dir_exists_w(const wchar_t *path) {
    if (!path || path[0] == L'\0') return 0;
    DWORD attr = GetFileAttributesW(path);
    return (attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY));
}

static void trim_w(wchar_t *s) {
    wchar_t *p = s;
    int l = (int)wcslen(p);
    while (l > 0 && (p[l - 1] == L' ' || p[l - 1] == L'\t' || p[l - 1] == L'\n' || p[l - 1] == L'\r')) {
        p[--l] = L'\0';
    }
    while (*p && (*p == L' ' || *p == L'\t' || *p == L'\n' || *p == L'\r')) {
        p++;
    }
    if (p != s) {
        wmemmove(s, p, wcslen(p) + 1);
    }
}

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE hPrevInstance, PWSTR pCmdLine, int nCmdShow) {
    (void)hInstance; (void)hPrevInstance; (void)pCmdLine; (void)nCmdShow;

    // 1. Resolve executable path (BadWords.exe)
    wchar_t real_exe[MAX_PATH_LEN] = {0};
    GetModuleFileNameW(NULL, real_exe, MAX_PATH_LEN - 1);

    // Determine install directory (where BadWords.exe resides)
    wchar_t install_dir[MAX_PATH_LEN] = {0};
    wcsncpy(install_dir, real_exe, MAX_PATH_LEN - 1);
    wchar_t *last_slash = wcsrchr(install_dir, L'\\');
    if (last_slash) {
        *last_slash = L'\0';
    }

    // If install_dir ends with \bin, strip \bin
    size_t id_len = wcslen(install_dir);
    if (id_len > 4 && _wcsicmp(install_dir + id_len - 4, L"\\bin") == 0) {
        install_dir[id_len - 4] = L'\0';
    }

    // 2. Redirect stdout & stderr to badwords_debug.log immediately for diagnostic safety
    _snwprintf(g_log_path, MAX_PATH_LEN, L"%s\\badwords_debug.log", install_dir);
    g_log_fp = _wfsopen(g_log_path, L"a", _SH_DENYNO);
    if (!g_log_fp) {
        wchar_t local_app[MAX_PATH_LEN] = {0};
        if (GetEnvironmentVariableW(L"LOCALAPPDATA", local_app, MAX_PATH_LEN - 1)) {
            wchar_t local_bw_dir[MAX_PATH_LEN] = {0};
            _snwprintf(local_bw_dir, MAX_PATH_LEN - 1, L"%s\\BadWords", local_app);
            local_bw_dir[MAX_PATH_LEN - 1] = L'\0';
            CreateDirectoryW(local_bw_dir, NULL);
            _snwprintf(g_log_path, MAX_PATH_LEN - 1, L"%s\\badwords_debug.log", local_bw_dir);
            g_log_path[MAX_PATH_LEN - 1] = L'\0';
            g_log_fp = _wfsopen(g_log_path, L"a", _SH_DENYNO);
        }
    }
    if (g_log_fp) {
        int log_fd = _fileno(g_log_fp);
        (void)_dup2(log_fd, 1);
        (void)_dup2(log_fd, 2);
        HANDLE hLog = (HANDLE)_get_osfhandle(log_fd);
        if (hLog && hLog != INVALID_HANDLE_VALUE) {
            SetStdHandle(STD_OUTPUT_HANDLE, hLog);
            SetStdHandle(STD_ERROR_HANDLE, hLog);
        }
        setvbuf(g_log_fp, NULL, _IONBF, 0);
        setvbuf(stdout, NULL, _IONBF, 0);
        setvbuf(stderr, NULL, _IONBF, 0);
        SetEnvironmentVariableW(L"BADWORDS_STDIO_REDIRECTED", L"1");
        _wputenv_s(L"BADWORDS_STDIO_REDIRECTED", L"1");
    }
    SetUnhandledExceptionFilter(badwords_seh_handler);
    launcher_log(L"\n=== BadWords Windows Native Launcher (PID %lu) ===\n", GetCurrentProcessId());
    launcher_log(L"[LAUNCHER] Executable:   %s\n", real_exe);
    launcher_log(L"[LAUNCHER] Install dir:  %s\n", install_dir);

    // 3. Resolve Python binary (prefer pythonw.exe for windowed, python.exe fallback)
    wchar_t python_bin[MAX_PATH_LEN] = {0};
    wchar_t pythonw_bin[MAX_PATH_LEN] = {0};
    _snwprintf(pythonw_bin, MAX_PATH_LEN, L"%s\\venv\\Scripts\\pythonw.exe", install_dir);
    _snwprintf(python_bin, MAX_PATH_LEN, L"%s\\venv\\Scripts\\python.exe", install_dir);

    wchar_t active_py[MAX_PATH_LEN] = {0};
    if (file_exists_w(pythonw_bin)) {
        wcsncpy(active_py, pythonw_bin, MAX_PATH_LEN - 1);
    } else if (file_exists_w(python_bin)) {
        wcsncpy(active_py, python_bin, MAX_PATH_LEN - 1);
    }
    launcher_log(L"[LAUNCHER] Python target: %s\n", active_py);

    // 4. Resolve Main Python script
    wchar_t main_py[MAX_PATH_LEN] = {0};
    wchar_t cand_main[MAX_PATH_LEN];
    _snwprintf(cand_main, MAX_PATH_LEN, L"%s\\src\\main.py", install_dir);
    if (file_exists_w(cand_main)) {
        wcsncpy(main_py, cand_main, MAX_PATH_LEN - 1);
    } else {
        _snwprintf(cand_main, MAX_PATH_LEN, L"%s\\main.py", install_dir);
        if (file_exists_w(cand_main)) {
            wcsncpy(main_py, cand_main, MAX_PATH_LEN - 1);
        }
    }
    launcher_log(L"[LAUNCHER] Main script:   %s\n", main_py);

    if (active_py[0] == L'\0') {
        launcher_log(L"[LAUNCHER] ERROR: No valid python.exe or pythonw.exe found in %s\\venv\\Scripts\n", install_dir);
        MessageBoxW(NULL,
            L"BadWords could not locate Python in the virtual environment.\n\n"
            L"Please reinstall or run the BadWords Setup Installer to repair the environment.",
            L"BadWords - Python Environment Missing",
            MB_ICONERROR | MB_OK);
        return 1;
    }
    if (main_py[0] == L'\0') {
        launcher_log(L"[LAUNCHER] ERROR: No main.py found in %s\n", install_dir);
        MessageBoxW(NULL,
            L"BadWords could not locate the main application script (main.py).\n\n"
            L"Please reinstall or run the BadWords Setup Installer to repair the files.",
            L"BadWords - Core Files Missing",
            MB_ICONERROR | MB_OK);
        return 1;
    }

    // 5. Inspect pyvenv.cfg to detect Python home and version
    wchar_t venv_home[MAX_PATH_LEN] = {0};
    int py_maj = 0;
    int py_min = -1;
    wchar_t pyvenv_cfg[MAX_PATH_LEN];
    _snwprintf(pyvenv_cfg, MAX_PATH_LEN, L"%s\\venv\\pyvenv.cfg", install_dir);
    FILE *fcfg = _wfsopen(pyvenv_cfg, L"r", _SH_DENYNO);
    if (fcfg) {
        wchar_t line[512];
        while (fgetws(line, 512, fcfg)) {
            trim_w(line);
            if (line[0] == L'#' || line[0] == L'\0') continue;
            wchar_t *eq = wcschr(line, L'=');
            if (!eq) continue;
            *eq = L'\0';
            wchar_t *k = line; wchar_t *v = eq + 1;
            trim_w(k); trim_w(v);
            if (_wcsicmp(k, L"home") == 0) {
                wcsncpy(venv_home, v, MAX_PATH_LEN - 1);
            } else if (_wcsicmp(k, L"version") == 0 || _wcsicmp(k, L"version_info") == 0) {
                int mj = 0, mn = -1;
                if (swscanf(v, L"%d.%d", &mj, &mn) == 2 && mj > 0 && mn >= 0) {
                    py_maj = mj;
                    py_min = mn;
                }
            }
        }
        fclose(fcfg);
        launcher_log(L"[LAUNCHER] pyvenv.cfg home: %s (ver=%d.%d)\n", venv_home, py_maj, py_min);
    }

    // 6. Discover exact pythonXYY.dll matching pyvenv.cfg
    wchar_t python_dll[MAX_PATH_LEN] = {0};
    const wchar_t *search_dirs[4] = {0};
    int sc = 0;
    wchar_t venv_scripts[MAX_PATH_LEN];
    _snwprintf(venv_scripts, MAX_PATH_LEN, L"%s\\venv\\Scripts", install_dir);
    search_dirs[sc++] = venv_scripts;
    wchar_t venv_root[MAX_PATH_LEN];
    _snwprintf(venv_root, MAX_PATH_LEN, L"%s\\venv", install_dir);
    search_dirs[sc++] = venv_root;
    if (venv_home[0] != L'\0') {
        search_dirs[sc++] = venv_home;
    }

    if (py_maj > 0 && py_min >= 0) {
        wchar_t exact_dll_name[64];
        _snwprintf(exact_dll_name, 64, L"python%d%d.dll", py_maj, py_min);
        for (int d = 0; d < sc; d++) {
            wchar_t cand_dll[MAX_PATH_LEN];
            _snwprintf(cand_dll, MAX_PATH_LEN, L"%s\\%s", search_dirs[d], exact_dll_name);
            if (file_exists_w(cand_dll)) {
                wcsncpy(python_dll, cand_dll, MAX_PATH_LEN - 1);
                break;
            }
        }
    } else {
        for (int d = 0; d < sc && python_dll[0] == L'\0'; d++) {
            wchar_t mask[MAX_PATH_LEN];
            _snwprintf(mask, MAX_PATH_LEN, L"%s\\python3*.dll", search_dirs[d]);
            WIN32_FIND_DATAW fd;
            HANDLE hFind = FindFirstFileW(mask, &fd);
            if (hFind != INVALID_HANDLE_VALUE) {
                do {
                    if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) {
                        if (_wcsicmp(fd.cFileName, L"python3.dll") != 0) {
                            _snwprintf(python_dll, MAX_PATH_LEN, L"%s\\%s", search_dirs[d], fd.cFileName);
                            break;
                        }
                    }
                } while (FindNextFileW(hFind, &fd));
                FindClose(hFind);
            }
        }
    }
    launcher_log(L"[LAUNCHER] Python DLL:    %s\n", python_dll[0] ? python_dll : L"(none)");

    // 7. Detect site-packages directory
    wchar_t site_pkgs[MAX_PATH_LEN] = {0};
    wchar_t cand_sp[MAX_PATH_LEN];
    _snwprintf(cand_sp, MAX_PATH_LEN, L"%s\\venv\\Lib\\site-packages", install_dir);
    if (dir_exists_w(cand_sp)) {
        wcsncpy(site_pkgs, cand_sp, MAX_PATH_LEN - 1);
    }
    launcher_log(L"[LAUNCHER] Site packages: %s\n", site_pkgs[0] ? site_pkgs : L"(none)");

    // 8. Configure Isolated Virtual Environment Variables (strip foreign Python/Conda)
    wchar_t venv_dir[MAX_PATH_LEN];
    _snwprintf(venv_dir, MAX_PATH_LEN, L"%s\\venv", install_dir);
    SetEnvironmentVariableW(L"VIRTUAL_ENV", venv_dir);
    SetEnvironmentVariableW(L"PYTHONHOME", NULL);
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");

    wchar_t cur_path[MAX_ENV_LEN] = {0};
    GetEnvironmentVariableW(L"PATH", cur_path, MAX_ENV_LEN - 1);
    wchar_t new_path[MAX_ENV_LEN];
    if (venv_home[0] != L'\0') {
        SetDllDirectoryW(venv_home);
        _snwprintf(new_path, MAX_ENV_LEN, L"%s;%s\\venv\\Scripts;%s\\bin;%s", venv_home, install_dir, install_dir, cur_path);
    } else {
        _snwprintf(new_path, MAX_ENV_LEN, L"%s\\venv\\Scripts;%s\\bin;%s", install_dir, install_dir, cur_path);
    }
    SetEnvironmentVariableW(L"PATH", new_path);

    wchar_t py_path[MAX_ENV_LEN];
    if (site_pkgs[0] != L'\0') {
        _snwprintf(py_path, MAX_ENV_LEN, L"%s\\src;%s;%s", install_dir, install_dir, site_pkgs);
    } else {
        _snwprintf(py_path, MAX_ENV_LEN, L"%s\\src;%s", install_dir, install_dir);
    }
    SetEnvironmentVariableW(L"PYTHONPATH", py_path);

    // 9. Set Working Directory
    wchar_t work_dir[MAX_PATH_LEN];
    _snwprintf(work_dir, MAX_PATH_LEN, L"%s\\src", install_dir);
    if (!dir_exists_w(work_dir)) {
        wcsncpy(work_dir, install_dir, MAX_PATH_LEN - 1);
    }
    if (dir_exists_w(work_dir)) {
        SetCurrentDirectoryW(work_dir);
    } else if (dir_exists_w(install_dir)) {
        SetCurrentDirectoryW(install_dir);
    }

    const wchar_t *lp_work_dir = dir_exists_w(work_dir) ? work_dir : (dir_exists_w(install_dir) ? install_dir : NULL);

    // 10. Strategy A: In-Process Execution via python3xx.dll
    if (python_dll[0] != L'\0' && file_exists_w(python_dll)) {
        launcher_log(L"[LAUNCHER] Attempting in-process execution via LoadLibraryW(%s)...\n", python_dll);
        wchar_t dll_dir[MAX_PATH_LEN] = {0};
        wcsncpy(dll_dir, python_dll, MAX_PATH_LEN - 1);
        wchar_t *last_p = wcsrchr(dll_dir, L'\\');
        if (last_p) {
            *last_p = L'\0';
            SetDllDirectoryW(dll_dir);
        }
        HMODULE hPy = LoadLibraryW(python_dll);
        if (hPy) {
            int (*Py_BytesMain)(int, char **) = (int (*)(int, char **))GetProcAddress(hPy, "Py_BytesMain");
            if (Py_BytesMain) {
                launcher_log(L"[LAUNCHER] Invoking in-process Py_BytesMain (BadWords.exe)...\n");

                // Convert arguments to UTF-8
                int argc = 0;
                LPWSTR *argvW = CommandLineToArgvW(GetCommandLineW(), &argc);
                int new_argc = 2 + (argc > 1 ? (argc - 1) : 0);
                char **new_argv = (char **)malloc((new_argc + 1) * sizeof(char *));

                // argv[0] = active_py (converted to UTF-8)
                char py_u8[MAX_PATH_LEN];
                WideCharToMultiByte(CP_UTF8, 0, active_py, -1, py_u8, sizeof(py_u8), NULL, NULL);
                new_argv[0] = _strdup(py_u8);

                // argv[1] = main_py (converted to UTF-8)
                char main_u8[MAX_PATH_LEN];
                WideCharToMultiByte(CP_UTF8, 0, main_py, -1, main_u8, sizeof(main_u8), NULL, NULL);
                new_argv[1] = _strdup(main_u8);

                int idx = 2;
                for (int i = 1; i < argc; i++) {
                    int needed = WideCharToMultiByte(CP_UTF8, 0, argvW[i], -1, NULL, 0, NULL, NULL);
                    char *arg_buf = (char *)malloc(needed + 1);
                    WideCharToMultiByte(CP_UTF8, 0, argvW[i], -1, arg_buf, needed + 1, NULL, NULL);
                    new_argv[idx++] = arg_buf;
                }
                new_argv[new_argc] = NULL;
                if (argvW) LocalFree(argvW);

                DWORD t_start = GetTickCount();
                int ret = 1;
#ifdef _MSC_VER
                __try {
                    ret = Py_BytesMain(new_argc, new_argv);
                } __except (EXCEPTION_EXECUTE_HANDLER) {
                    DWORD exc = GetExceptionCode();
                    launcher_log(L"[LAUNCHER] Caught Win32 SEH exception 0x%08lX inside Py_BytesMain\n", exc);
                    ret = (int)exc;
                    if (ret == 0 || ret == 3) ret = 1;
                }
#else
                ret = Py_BytesMain(new_argc, new_argv);
#endif
                DWORD t_dur = GetTickCount() - t_start;
                launcher_log(L"[LAUNCHER] In-process execution finished with code %d (ran for %lu ms)\n", ret, t_dur);
                // INVARIANT (Point 20): Only retry safe-boot on early startup crashes (< 15s),
                // never relaunch after a long editing session exits non-zero.
                if (ret != 0 && ret != 3 && t_dur < 15000) {
                    if (relaunch_safe_boot(real_exe, lp_work_dir)) {
                        return 0;
                    }
                    wchar_t err_msg[1024];
                    _snwprintf(err_msg, 1024,
                        L"BadWords failed to start (exit code %d).\n\n"
                        L"Diagnostic logs were written to:\n%s\n\n"
                        L"On a fresh Windows installation, installing Microsoft Visual C++ 2015-2022 Redistributable (x64) may help.",
                        ret, g_log_path);
                    MessageBoxW(NULL, err_msg, L"BadWords - Startup Error", MB_ICONERROR | MB_OK);
                }
                return ret;
            } else {
                launcher_log(L"[LAUNCHER] GetProcAddress failed to find Py_BytesMain\n");
            }
        } else {
            launcher_log(L"[LAUNCHER] LoadLibraryW failed (error %lu)\n", GetLastError());
        }
    }

    // 11. Strategy B: Safe Fallback to CreateProcessW (CREATE_NO_WINDOW)
    launcher_log(L"[LAUNCHER] Falling back to CreateProcessW(%s)...\n", active_py);
    wchar_t cmdline[MAX_ENV_LEN] = {0};
    _snwprintf(cmdline, MAX_ENV_LEN - 1, L"\"%s\" \"%s\"", active_py, main_py);
    cmdline[MAX_ENV_LEN - 1] = L'\0';

    int argc = 0;
    LPWSTR *argvW = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argvW && argc > 1) {
        for (int i = 1; i < argc; i++) {
            size_t cur_len = wcslen(cmdline);
            if (cur_len + 4 < MAX_ENV_LEN) {
                _snwprintf(cmdline + cur_len, MAX_ENV_LEN - 1 - cur_len, L" \"%s\"", argvW[i]);
                cmdline[MAX_ENV_LEN - 1] = L'\0';
            }
        }
    }
    if (argvW) {
        LocalFree(argvW);
    }

    STARTUPINFOW si;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi;
    ZeroMemory(&pi, sizeof(pi));

    BOOL ok = CreateProcessW(
        NULL,
        cmdline,
        NULL,
        NULL,
        FALSE,
        CREATE_NO_WINDOW,
        NULL,
        lp_work_dir,
        &si,
        &pi
    );

    if (ok) {
        DWORD t_start = GetTickCount();
        WaitForSingleObject(pi.hProcess, INFINITE);
        DWORD exit_code = 0;
        GetExitCodeProcess(pi.hProcess, &exit_code);
        CloseHandle(pi.hProcess);
        CloseHandle(pi.hThread);
        DWORD t_dur = GetTickCount() - t_start;
        launcher_log(L"[LAUNCHER] Child process exited with code %lu (ran for %lu ms)\n", exit_code, t_dur);
        // INVARIANT (Point 20): Only retry safe-boot on early startup crashes (< 15s),
        // never relaunch after a long editing session exits non-zero.
        if (exit_code != 0 && exit_code != 3 && t_dur < 15000) {
            if (relaunch_safe_boot(real_exe, lp_work_dir)) {
                return 0;
            }
            wchar_t err_msg[1024];
            _snwprintf(err_msg, 1024,
                L"BadWords failed to start (exit code %lu).\n\n"
                L"Diagnostic logs were written to:\n%s\n\n"
                L"On a fresh Windows installation, installing Microsoft Visual C++ 2015-2022 Redistributable (x64) may help.",
                exit_code, g_log_path);
            MessageBoxW(NULL, err_msg, L"BadWords - Startup Error", MB_ICONERROR | MB_OK);
        }
        return (int)exit_code;
    } else {
        DWORD err = GetLastError();
        launcher_log(L"[LAUNCHER] CreateProcessW failed (error %lu)\n", err);
        wchar_t err_msg[1024];
        _snwprintf(err_msg, 1024,
            L"Failed to launch BadWords process (System Error %lu).\n\n"
            L"Command: %s",
            err, cmdline);
        MessageBoxW(NULL, err_msg, L"BadWords - Launch Error", MB_ICONERROR | MB_OK);
    }

    return 1;
}
