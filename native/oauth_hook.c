/*
 * oauth_hook.c -- Revelation PC-client login-trigger capture + (optional) suppress.
 *
 * Injected into tym.exe. Hooks the Win32 calls the game uses to open the VNG OAuth
 * login in the default browser, so we can:
 *   - CAPTURE the exact OAuth URL (incl. the per-launch callback `port=`). Always on.
 *     Latest URL written to the path in env REVLOGIN_URLFILE when that var is set, else
 *     the shared fallback  %TEMP%\revlogin_hook\oauth_url.txt .
 *   - SUPPRESS the real browser launch, if env REVLOGIN_SUPPRESS=1 is set by the
 *     launcher. Then OUR automation (Playwright) does the login instead -- no popup.
 *
 * MULTI-ACCOUNT SAFETY: the original build wrote the captured URL to ONE shared file,
 * which two concurrent instances would clobber. Each launch now passes a UNIQUE
 * REVLOGIN_URLFILE, so every instance writes (and the orchestrator reads) its own file.
 *
 * It never types credentials. Suppress only blocks launches whose URL is the
 * login.vnggames.com OAuth page; every other ShellExecute/CreateProcess passes through.
 *
 * Hooks: ShellExecuteW, ShellExecuteExW, CreateProcessW.
 * Output: REVLOGIN_URLFILE (or %TEMP%\revlogin_hook\oauth_url.txt) + oauth_capture.log
 * Build: native\build_oauth.ps1  (MinGW-w64 gcc + vendored MinHook). x64.
 */

#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include "MinHook.h"

static CRITICAL_SECTION g_cs;
static wchar_t g_log[MAX_PATH];
static wchar_t g_urlfile[MAX_PATH];
static int g_suppress = 0;
static wchar_t g_method[40] = L"/oauth/email";  /* which login method to drive (env REVLOGIN_METHOD) */

static void log_line(const char *tag, const wchar_t *w) {
    char buf[8192];
    buf[0] = 0;
    if (w) WideCharToMultiByte(CP_UTF8, 0, w, -1, buf, sizeof(buf) - 1, NULL, NULL);
    EnterCriticalSection(&g_cs);
    FILE *f = _wfopen(g_log, L"a");
    if (f) { fprintf(f, "[%s] %s\n", tag, buf); fclose(f); }
    LeaveCriticalSection(&g_cs);
}

/* the OAuth login URL inside an arbitrary wide string, or NULL */
static const wchar_t *find_oauth(const wchar_t *s) {
    return s ? wcsstr(s, L"https://login.vnggames.com/oauth") : NULL;
}

/* write the latest captured OAuth URL (UTF-8) for the orchestrator to pick up.
   The game opens BOTH an /oauth/email and an /oauth/google browser, each on its OWN
   callback port. We drive the chosen flow, so ONLY that method's URL goes to the file
   (writing another method would hand the orchestrator the wrong port). The target path
   is per-launch (env REVLOGIN_URLFILE), so concurrent logins never clash. */
static void write_url(const wchar_t *url) {
    log_line("oauth.url", url);
    if (!wcsstr(url, g_method)) return;   /* only the chosen method (email/zing/google) */
    char buf[8192];
    buf[0] = 0;
    WideCharToMultiByte(CP_UTF8, 0, url, -1, buf, sizeof(buf) - 1, NULL, NULL);
    for (char *p = buf; *p; p++) {   /* URL ends at first whitespace/quote */
        if (*p == ' ' || *p == '"' || *p == '\r' || *p == '\n') { *p = 0; break; }
    }
    EnterCriticalSection(&g_cs);
    FILE *f = _wfopen(g_urlfile, L"w");
    if (f) { fputs(buf, f); fclose(f); }
    LeaveCriticalSection(&g_cs);
}

static int interesting(const wchar_t *s) {
    if (!s) return 0;
    return wcsstr(s, L"http") || wcsstr(s, L"vnggames") || wcsstr(s, L"oauth") ||
           wcsstr(s, L"chrome") || wcsstr(s, L"msedge") || wcsstr(s, L"firefox") ||
           wcsstr(s, L"brave") || wcsstr(s, L"opera") || wcsstr(s, L"Helium");
}

/* ---- ShellExecuteW ---- */
typedef HINSTANCE (WINAPI *ShellExecuteW_t)(HWND, LPCWSTR, LPCWSTR, LPCWSTR, LPCWSTR, INT);
static ShellExecuteW_t o_ShellExecuteW;
static HINSTANCE WINAPI hk_ShellExecuteW(HWND hwnd, LPCWSTR op, LPCWSTR file,
                                         LPCWSTR params, LPCWSTR dir, INT show) {
    const wchar_t *u = find_oauth(file);
    if (!u) u = find_oauth(params);
    if (u) {
        write_url(u);
        if (g_suppress) { log_line("SUPPRESSED.ShellExecuteW", file); return (HINSTANCE)42; }
    } else {
        log_line("ShellExecuteW.file", file);
    }
    return o_ShellExecuteW(hwnd, op, file, params, dir, show);
}

/* ---- ShellExecuteExW ---- */
typedef BOOL (WINAPI *ShellExecuteExW_t)(SHELLEXECUTEINFOW *);
static ShellExecuteExW_t o_ShellExecuteExW;
static BOOL WINAPI hk_ShellExecuteExW(SHELLEXECUTEINFOW *info) {
    if (info) {
        const wchar_t *u = find_oauth(info->lpFile);
        if (!u) u = find_oauth(info->lpParameters);
        if (u) {
            write_url(u);
            if (g_suppress) { log_line("SUPPRESSED.ShellExecuteExW", info->lpFile); return TRUE; }
        } else {
            log_line("ShellExecuteExW.file", info->lpFile);
        }
    }
    return o_ShellExecuteExW(info);
}

/* ---- CreateProcessW (the game launches the browser this way) ---- */
typedef BOOL (WINAPI *CreateProcessW_t)(LPCWSTR, LPWSTR, LPSECURITY_ATTRIBUTES,
    LPSECURITY_ATTRIBUTES, BOOL, DWORD, LPVOID, LPCWSTR, LPSTARTUPINFOW, LPPROCESS_INFORMATION);
static CreateProcessW_t o_CreateProcessW;
static BOOL WINAPI hk_CreateProcessW(LPCWSTR app, LPWSTR cmd, LPSECURITY_ATTRIBUTES pa,
    LPSECURITY_ATTRIBUTES ta, BOOL inherit, DWORD flags, LPVOID env, LPCWSTR curdir,
    LPSTARTUPINFOW si, LPPROCESS_INFORMATION pi) {
    const wchar_t *u = find_oauth(cmd);
    if (u) {
        write_url(u);
        if (g_suppress) {
            /* Do NOT fail the call -- the game treats a failed browser launch as an
               error and tears down its 127.0.0.1 callback listener, so our handoff
               gets refused. Instead launch a harmless no-op process: the game sees a
               successful CreateProcess (flow + listener stay alive) but no browser
               window appears. Our Playwright automation delivers the real callback. */
            log_line("SUPPRESSED->noop", cmd);
            wchar_t noop[] = L"cmd.exe /c exit";
            STARTUPINFOW nsi;
            ZeroMemory(&nsi, sizeof(nsi));
            nsi.cb = sizeof(nsi);
            PROCESS_INFORMATION local_pi;
            PROCESS_INFORMATION *ppi = pi ? pi : &local_pi;
            return o_CreateProcessW(NULL, noop, NULL, NULL, FALSE,
                                    CREATE_NO_WINDOW, NULL, NULL, &nsi, ppi);
        }
    } else if (interesting(app) || interesting(cmd)) {
        log_line("CreateProcessW.cmd", cmd);
    }
    return o_CreateProcessW(app, cmd, pa, ta, inherit, flags, env, curdir, si, pi);
}

static void arm(const char *mod, const char *fn, void *detour, void **orig) {
    HMODULE h = GetModuleHandleA(mod);
    if (!h) { log_line("arm.nomodule", NULL); return; }
    void *target = (void *)GetProcAddress(h, fn);
    if (!target) { log_line("arm.noproc", NULL); return; }
    if (MH_CreateHook(target, detour, orig) == MH_OK && MH_EnableHook(target) == MH_OK)
        log_line("armed", NULL);
    else
        log_line("arm.fail", NULL);
}

static DWORD WINAPI init_thread(LPVOID unused) {
    (void)unused;
    wchar_t tmp[MAX_PATH];
    if (!GetTempPathW(MAX_PATH, tmp)) return 0;
    wchar_t dir[MAX_PATH];
    _snwprintf(dir, MAX_PATH, L"%srevlogin_hook", tmp);
    CreateDirectoryW(dir, NULL);
    _snwprintf(g_log, MAX_PATH, L"%s\\oauth_capture.log", dir);

    /* URL output path: per-launch REVLOGIN_URLFILE if set (multi-account safe),
       else the shared legacy fallback. */
    _snwprintf(g_urlfile, MAX_PATH, L"%s\\oauth_url.txt", dir);
    wchar_t uf[MAX_PATH];
    DWORD ufn = GetEnvironmentVariableW(L"REVLOGIN_URLFILE", uf, MAX_PATH);
    if (ufn > 0 && ufn < MAX_PATH) {
        wcsncpy(g_urlfile, uf, MAX_PATH);
        g_urlfile[MAX_PATH - 1] = 0;
    }

    InitializeCriticalSection(&g_cs);

    wchar_t v[8];
    if (GetEnvironmentVariableW(L"REVLOGIN_SUPPRESS", v, 8) && v[0] == L'1') g_suppress = 1;
    wchar_t m[16];
    if (GetEnvironmentVariableW(L"REVLOGIN_METHOD", m, 16) && m[0])
        _snwprintf(g_method, 40, L"/oauth/%ls", m);

    EnterCriticalSection(&g_cs);
    FILE *f = _wfopen(g_log, L"a");
    if (f) { fprintf(f, "=== oauth_hook loaded, pid %lu, suppress=%d ===\n",
                     GetCurrentProcessId(), g_suppress); fclose(f); }
    LeaveCriticalSection(&g_cs);
    log_line("urlfile", g_urlfile);

    if (MH_Initialize() != MH_OK) { log_line("MH_Initialize.fail", NULL); return 0; }
    arm("shell32.dll", "ShellExecuteW",   (void *)hk_ShellExecuteW,   (void **)&o_ShellExecuteW);
    arm("shell32.dll", "ShellExecuteExW", (void *)hk_ShellExecuteExW, (void **)&o_ShellExecuteExW);
    arm("kernel32.dll", "CreateProcessW", (void *)hk_CreateProcessW,  (void **)&o_CreateProcessW);
    log_line("ready", NULL);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE h, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(h);
        CreateThread(NULL, 0, init_thread, NULL, 0, NULL);
    }
    return TRUE;
}
