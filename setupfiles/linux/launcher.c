/*
 * Copyright (c) 2026 Szymon Wolarz
 * Licensed under the MIT License.
 *
 * BadWords Linux Native ELF Launcher
 * -------------------------------------------------------------
 * Runs as the main standalone binary on Linux.
 *
 * It dynamically initializes Python inside this process so that:
 *  1. In htop, top, ps, and system monitors the process name is "BadWords" (not "python3")
 *  2. prctl(PR_SET_NAME) sets /proc/self/comm to "BadWords"
 *  3. Virtualenv (venv) packages and paths are accurately loaded
 *  4. Immediate stderr/stdout redirection to badwords_debug.log so errors are never lost
 *  5. Bulletproof fallback to execv if in-process loading cannot be performed
 */

#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <dlfcn.h>
#include <limits.h>
#include <sys/stat.h>
#include <sys/prctl.h>
#include <dirent.h>
#include <errno.h>

#define MAX_PATH_LEN 4096
#define MAX_ENV_LEN  16384

static void trim(char *s) {
    char *p = s;
    int l = (int)strlen(p);
    while (l > 0 && (p[l - 1] == ' ' || p[l - 1] == '\t' || p[l - 1] == '\n' || p[l - 1] == '\r')) {
        p[--l] = '\0';
    }
    while (*p && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')) {
        p++;
    }
    if (p != s) {
        memmove(s, p, strlen(p) + 1);
    }
}

static int file_exists(const char *path) {
    if (!path || path[0] == '\0') return 0;
    struct stat st;
    return (stat(path, &st) == 0 && S_ISREG(st.st_mode));
}

static int dir_exists(const char *path) {
    if (!path || path[0] == '\0') return 0;
    struct stat st;
    return (stat(path, &st) == 0 && S_ISDIR(st.st_mode));
}

int main(int argc, char *argv[]) {
    // 1. Immediately set thread and process name in Linux kernel
    prctl(PR_SET_NAME, "BadWords", 0, 0, 0);

    // Save copy of original arguments before wiping argv memory
    char **saved_argv = (char **)malloc((argc + 1) * sizeof(char *));
    for (int i = 0; i < argc; i++) {
        saved_argv[i] = strdup(argv[i] ? argv[i] : "");
        if (strcmp(saved_argv[i], "--embedded") == 0) {
            setenv("BADWORDS_EMBEDDED", "1", 1);
        }
    }
    saved_argv[argc] = NULL;

    // Overwrite the entire argv memory space so /proc/self/cmdline displays cleanly as "BadWords" in htop/top/ps
    if (argc > 0 && argv && argv[0]) {
        char *arg_start = argv[0];
        char *arg_end = argv[argc - 1] + strlen(argv[argc - 1]);
        size_t total_len = (size_t)(arg_end - arg_start);
        memset(arg_start, 0, total_len);
        strncpy(arg_start, "BadWords", total_len);
    }

    // 2. Resolve real path of this launcher binary (/proc/self/exe)
    char real_exe[MAX_PATH_LEN] = {0};
    ssize_t r = readlink("/proc/self/exe", real_exe, sizeof(real_exe) - 1);
    if (r > 0) {
        real_exe[r] = '\0';
    } else {
        if (saved_argv[0] && realpath(saved_argv[0], real_exe) == NULL) {
            strncpy(real_exe, saved_argv[0], sizeof(real_exe) - 1);
        }
    }

    // Determine install directory (where BadWords binary resides)
    char install_dir[MAX_PATH_LEN] = {0};
    strncpy(install_dir, real_exe, sizeof(install_dir) - 1);
    char *last_slash = strrchr(install_dir, '/');
    if (last_slash) {
        *last_slash = '\0';
    }

    // If install_dir ends with /bin, strip /bin (e.g. ~/.local/share/BadWords/bin -> ~/.local/share/BadWords)
    size_t id_len = strlen(install_dir);
    if (id_len > 4 && strcmp(install_dir + id_len - 4, "/bin") == 0) {
        install_dir[id_len - 4] = '\0';
    }

    char python_lib[MAX_PATH_LEN] = {0};
    char python_bin[MAX_PATH_LEN] = {0};
    char main_py[MAX_PATH_LEN] = {0};

    // Check config file if available
    char cfg_path[MAX_PATH_LEN] = {0};
    snprintf(cfg_path, sizeof(cfg_path), "%s/badwords.cfg", install_dir);
    FILE *f = fopen(cfg_path, "r");
    if (f) {
        char line[1024];
        while (fgets(line, sizeof(line), f)) {
            trim(line);
            if (line[0] == '#' || line[0] == '\0') continue;
            char *eq = strchr(line, '=');
            if (!eq) continue;
            *eq = '\0';
            char *key = line;
            char *val = eq + 1;
            trim(key);
            trim(val);
            if (strcmp(key, "INSTALL_DIR") == 0) {
                strncpy(install_dir, val, sizeof(install_dir) - 1);
            } else if (strcmp(key, "PYTHON_LIB") == 0) {
                strncpy(python_lib, val, sizeof(python_lib) - 1);
            } else if (strcmp(key, "PYTHON_BIN") == 0) {
                strncpy(python_bin, val, sizeof(python_bin) - 1);
            } else if (strcmp(key, "MAIN_PY") == 0) {
                strncpy(main_py, val, sizeof(main_py) - 1);
            }
        }
        fclose(f);
    }

    // Fallbacks if not specified in config
    const char *home = getenv("HOME");
    if (install_dir[0] == '\0') {
        if (home) {
            snprintf(install_dir, sizeof(install_dir), "%s/.local/share/BadWords", home);
        } else {
            strncpy(install_dir, "/opt/BadWords", sizeof(install_dir) - 1);
        }
    }

    // 3. Redirect stdout & stderr to badwords_debug.log immediately for diagnostic safety
    char log_path[MAX_PATH_LEN];
    snprintf(log_path, sizeof(log_path), "%s/badwords_debug.log", install_dir);
    FILE *log_fp = fopen(log_path, "a");
    if (!log_fp) {
        const char *xdg_data = getenv("XDG_DATA_HOME");
        char fallback_dir[MAX_PATH_LEN] = {0};
        if (xdg_data && xdg_data[0] != '\0') {
            snprintf(fallback_dir, sizeof(fallback_dir), "%s/BadWords", xdg_data);
        } else if (home && home[0] != '\0') {
            snprintf(fallback_dir, sizeof(fallback_dir), "%s/.local/share/BadWords", home);
        }
        if (fallback_dir[0] != '\0') {
            // Best-effort create parent directories for user-profile fallback log
            char mk_buf[MAX_PATH_LEN];
            snprintf(mk_buf, sizeof(mk_buf), "%s", fallback_dir);
            for (char *p = mk_buf + 1; *p; p++) {
                if (*p == '/') {
                    *p = '\0';
                    mkdir(mk_buf, 0755);
                    *p = '/';
                }
            }
            mkdir(mk_buf, 0755);
            snprintf(log_path, sizeof(log_path), "%s/badwords_debug.log", fallback_dir);
            log_fp = fopen(log_path, "a");
        }
    }
    if (log_fp) {
        int log_fd = fileno(log_fp);
        dup2(log_fd, STDOUT_FILENO);
        dup2(log_fd, STDERR_FILENO);
        setvbuf(stdout, NULL, _IONBF, 0);
        setvbuf(stderr, NULL, _IONBF, 0);
        setenv("BADWORDS_STDIO_REDIRECTED", "1", 1);
    }
    fprintf(stderr, "\n=== BadWords Linux Native Launcher (PID %d) ===\n", getpid());
    fprintf(stderr, "[LAUNCHER] Executable:   %s\n", real_exe);
    fprintf(stderr, "[LAUNCHER] Install dir:  %s\n", install_dir);

    // 4. Resolve Python binary (check both python3 and python inside venv)
    if (python_bin[0] == '\0' || !file_exists(python_bin)) {
        char cand[MAX_PATH_LEN];
        snprintf(cand, sizeof(cand), "%s/venv/bin/python3", install_dir);
        if (file_exists(cand)) {
            strncpy(python_bin, cand, sizeof(python_bin) - 1);
        } else {
            snprintf(cand, sizeof(cand), "%s/venv/bin/python", install_dir);
            if (file_exists(cand)) {
                strncpy(python_bin, cand, sizeof(python_bin) - 1);
            }
        }
    }
    fprintf(stderr, "[LAUNCHER] Python binary: %s\n", python_bin);

    // 5. Resolve Main Python script
    if (main_py[0] == '\0' || !file_exists(main_py)) {
        char cand[MAX_PATH_LEN];
        snprintf(cand, sizeof(cand), "%s/src/main.py", install_dir);
        if (file_exists(cand)) {
            strncpy(main_py, cand, sizeof(main_py) - 1);
        } else {
            snprintf(cand, sizeof(cand), "%s/main.py", install_dir);
            if (file_exists(cand)) {
                strncpy(main_py, cand, sizeof(main_py) - 1);
            }
        }
    }
    fprintf(stderr, "[LAUNCHER] Main script:   %s\n", main_py);

    // 6. Inspect pyvenv.cfg to detect Python home and version
    char venv_home[MAX_PATH_LEN] = {0};
    char py_version[64] = {0};
    char pyvenv_cfg[MAX_PATH_LEN];
    snprintf(pyvenv_cfg, sizeof(pyvenv_cfg), "%s/venv/pyvenv.cfg", install_dir);
    FILE *fcfg = fopen(pyvenv_cfg, "r");
    if (fcfg) {
        char line[512];
        while (fgets(line, sizeof(line), fcfg)) {
            trim(line);
            if (line[0] == '#' || line[0] == '\0') continue;
            char *eq = strchr(line, '=');
            if (!eq) continue;
            *eq = '\0';
            char *k = line; char *v = eq + 1;
            trim(k); trim(v);
            if (strcmp(k, "home") == 0) {
                strncpy(venv_home, v, sizeof(venv_home) - 1);
            } else if (strcmp(k, "version") == 0 || strcmp(k, "version_info") == 0) {
                strncpy(py_version, v, sizeof(py_version) - 1);
            }
        }
        fclose(fcfg);
        fprintf(stderr, "[LAUNCHER] pyvenv.cfg: home=%s, version=%s\n", venv_home, py_version);
    }

    // 7. Discover exact libpython matching pyvenv.cfg version (never load a mismatched version)
    if (python_lib[0] == '\0' || !file_exists(python_lib)) {
        char ver_short[16] = {0};
        if (py_version[0] != '\0') {
            int mj = 0, mn = -1;
            if (sscanf(py_version, "%d.%d", &mj, &mn) == 2 && mj > 0 && mn >= 0) {
                snprintf(ver_short, sizeof(ver_short), "%d.%d", mj, mn);
            }
        }

        if (ver_short[0] != '\0') {
            char venv_home_lib[MAX_PATH_LEN] = {0};
            if (venv_home[0] != '\0') {
                char vh_copy[MAX_PATH_LEN];
                strncpy(vh_copy, venv_home, sizeof(vh_copy) - 1);
                vh_copy[sizeof(vh_copy) - 1] = '\0';
                char *slash = strrchr(vh_copy, '/');
                if (slash && strcmp(slash, "/bin") == 0) {
                    *slash = '\0';
                }
                snprintf(venv_home_lib, sizeof(venv_home_lib), "%s/lib", vh_copy);
            }

            const char *search_dirs[] = {
                venv_home_lib[0] ? venv_home_lib : NULL,
                "/usr/lib/x86_64-linux-gnu",
                "/usr/lib/aarch64-linux-gnu",
                "/usr/lib64",
                "/usr/lib",
                "/usr/local/lib",
                NULL
            };

            for (int d = 0; d < 6 && python_lib[0] == '\0'; d++) {
                if (!search_dirs[d]) continue;
                char cand_so[MAX_PATH_LEN];
                snprintf(cand_so, sizeof(cand_so), "%s/libpython%s.so.1.0", search_dirs[d], ver_short);
                if (file_exists(cand_so)) {
                    strncpy(python_lib, cand_so, sizeof(python_lib) - 1);
                    break;
                }
                snprintf(cand_so, sizeof(cand_so), "%s/libpython%s.so", search_dirs[d], ver_short);
                if (file_exists(cand_so)) {
                    strncpy(python_lib, cand_so, sizeof(python_lib) - 1);
                    break;
                }
            }
        }
    }
    fprintf(stderr, "[LAUNCHER] Python library: %s\n", python_lib[0] ? python_lib : "(none)");

    // 8. Detect site-packages directory inside venv/lib/
    char site_pkgs[MAX_PATH_LEN] = {0};
    char venv_lib[MAX_PATH_LEN];
    snprintf(venv_lib, sizeof(venv_lib), "%s/venv/lib", install_dir);
    DIR *dirp = opendir(venv_lib);
    if (dirp) {
        struct dirent *ent;
        while ((ent = readdir(dirp)) != NULL) {
            if (strncmp(ent->d_name, "python", 6) == 0) {
                char cand_sp[MAX_PATH_LEN * 2];
                snprintf(cand_sp, sizeof(cand_sp), "%s/%s/site-packages", venv_lib, ent->d_name);
                if (dir_exists(cand_sp)) {
                    strncpy(site_pkgs, cand_sp, sizeof(site_pkgs) - 1);
                    break;
                }
            }
        }
        closedir(dirp);
    }
    fprintf(stderr, "[LAUNCHER] Site packages:  %s\n", site_pkgs[0] ? site_pkgs : "(none)");

    // 9. Configure Isolated Virtual Environment Variables (strip foreign Python/Conda)
    char venv_dir[MAX_PATH_LEN];
    snprintf(venv_dir, sizeof(venv_dir), "%s/venv", install_dir);
    if (dir_exists(venv_dir)) {
        setenv("VIRTUAL_ENV", venv_dir, 1);
    }
    unsetenv("PYTHONHOME");
    setenv("PYTHONNOUSERSITE", "1", 1);

    char new_path[MAX_ENV_LEN];
    const char *cur_path = getenv("PATH");
    snprintf(new_path, sizeof(new_path), "%s/venv/bin:%s/bin:%s", install_dir, install_dir, cur_path ? cur_path : "/usr/bin:/bin");
    setenv("PATH", new_path, 1);

    char py_path[MAX_ENV_LEN];
    if (site_pkgs[0] != '\0') {
        snprintf(py_path, sizeof(py_path), "%s/src:%s:%s", install_dir, install_dir, site_pkgs);
    } else {
        snprintf(py_path, sizeof(py_path), "%s/src:%s", install_dir, install_dir);
    }
    setenv("PYTHONPATH", py_path, 1);

    // 9b. Isolate Qt environment from system KDE/Qt mismatches (Fedora KDE, Arch, openSUSE)
    unsetenv("QT_QPA_PLATFORMTHEME");
    unsetenv("QT_STYLE_OVERRIDE");

    if (site_pkgs[0] != '\0') {
        char qt_lib_dir[MAX_PATH_LEN];
        snprintf(qt_lib_dir, sizeof(qt_lib_dir), "%s/PySide6/Qt/lib", site_pkgs);
        if (dir_exists(qt_lib_dir)) {
            // Preload bundled Qt6 libraries into RTLD_GLOBAL so system libraries are never loaded
            const char *qt_libs[] = {
                "libQt6Core.so.6",
                "libQt6Network.so.6",
                "libQt6DBus.so.6",
                "libQt6Gui.so.6",
                "libQt6Widgets.so.6",
                "libQt6OpenGL.so.6",
                "libQt6WaylandClient.so.6",
                "libQt6XcbQpa.so.6",
                NULL
            };
            for (int q = 0; qt_libs[q] != NULL; q++) {
                char qpath[MAX_PATH_LEN * 2];
                snprintf(qpath, sizeof(qpath), "%s/%s", qt_lib_dir, qt_libs[q]);
                if (file_exists(qpath)) {
                    dlopen(qpath, RTLD_NOW | RTLD_GLOBAL);
                }
            }

            char qt_plugins_dir[MAX_PATH_LEN * 2];
            snprintf(qt_plugins_dir, sizeof(qt_plugins_dir), "%s/PySide6/Qt/plugins", site_pkgs);
            if (dir_exists(qt_plugins_dir)) {
                setenv("QT_PLUGIN_PATH", qt_plugins_dir, 1);
            }

            const char *cur_ld = getenv("LD_LIBRARY_PATH");
            char new_ld[MAX_ENV_LEN];
            if (cur_ld && cur_ld[0] != '\0') {
                snprintf(new_ld, sizeof(new_ld), "%s:%s", qt_lib_dir, cur_ld);
            } else {
                snprintf(new_ld, sizeof(new_ld), "%s", qt_lib_dir);
            }
            setenv("LD_LIBRARY_PATH", new_ld, 1);
        }
    }

    // 10. Set Working Directory
    char work_dir[MAX_PATH_LEN];
    snprintf(work_dir, sizeof(work_dir), "%s/src", install_dir);
    if (dir_exists(work_dir)) {
        if (chdir(work_dir) != 0) { /* continue */ }
    } else {
        if (chdir(install_dir) != 0) { /* continue */ }
    }

    // 11. Construct command line arguments
    int new_argc = argc + 1;
    char **new_argv = (char **)malloc((new_argc + 1) * sizeof(char *));
    new_argv[0] = (python_bin[0] != '\0') ? python_bin : "python3";
    new_argv[1] = main_py;
    for (int i = 1; i < argc; i++) {
        new_argv[i + 1] = saved_argv[i];
    }
    new_argv[new_argc] = NULL;

    // 12. Strategy A: In-process execution via libpython
    if (python_lib[0] != '\0' && file_exists(python_lib)) {
        fprintf(stderr, "[LAUNCHER] Attempting in-process execution via dlopen(%s)...\n", python_lib);
        void *py_handle = dlopen(python_lib, RTLD_NOW | RTLD_GLOBAL);
        if (py_handle) {
            int (*Py_BytesMain)(int, char **) = (int (*)(int, char **))dlsym(py_handle, "Py_BytesMain");
            if (Py_BytesMain) {
                fprintf(stderr, "[LAUNCHER] Invoking in-process Py_BytesMain (comm=BadWords)...\n");
                prctl(PR_SET_NAME, "BadWords", 0, 0, 0);
                int ret = Py_BytesMain(new_argc, new_argv);
                fprintf(stderr, "[LAUNCHER] In-process execution finished with code %d\n", ret);
                for (int i = 0; i < argc; i++) { if (saved_argv[i]) free(saved_argv[i]); }
                free(saved_argv);
                free(new_argv);
                return ret;
            } else {
                fprintf(stderr, "[LAUNCHER] dlsym could not find Py_BytesMain: %s\n", dlerror());
            }
        } else {
            fprintf(stderr, "[LAUNCHER] dlopen failed: %s\n", dlerror());
        }
    }

    // 13. Strategy B: Safe Fallback to execv
    fprintf(stderr, "[LAUNCHER] Falling back to execv(%s)...\n", python_bin);
    prctl(PR_SET_NAME, "BadWords", 0, 0, 0);
    if (file_exists(python_bin)) {
        execv(python_bin, new_argv);
        fprintf(stderr, "[LAUNCHER] execv failed: %s (errno %d)\n", strerror(errno), errno);
    }

    fprintf(stderr, "[LAUNCHER] Falling back to execvp('python3')...\n");
    execvp("python3", new_argv);
    fprintf(stderr, "[LAUNCHER] execvp failed: %s (errno %d)\n", strerror(errno), errno);

    for (int i = 0; i < argc; i++) { if (saved_argv[i]) free(saved_argv[i]); }
    free(saved_argv);
    free(new_argv);
    return 1;
}
