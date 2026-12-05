/*
 * litebox.c -- Revelation (tym.exe) combined "lightweight box" mod.
 *
 * One DLL, four proven levers, all runtime-toggleable per instance:
 *   1. QUALITY CLAMP  -- MinHook-clamps the Unity QualitySettings/Application
 *      setters so the game's own continuous re-apply yields LOW values
 *      (shadows off, mipmap drop, lod low, fps cap, vsync off). Gated by g_lite:
 *      when lite is OFF the detours forward the game's own value (transparent).
 *   2. RENDER TOGGLE  -- disables the main Camera (world stops rendering, UI +
 *      game + bot keep running => GPU ~0). Enforced every tick from the main
 *      thread so a scene change can't turn it back on. Gated by g_render.
 *   3. RENDER DISTANCE -- clamps the MAIN camera's farClipPlane to g_farclip
 *      metres (0 = off). Surgical: only the world camera, re-applied each tick.
 *   4. DYNAMIC RESOLUTION -- ScalableBufferManager.ResizeBuffers(scale,scale)
 *      renders the world at g_resscale of native res (best-effort: needs the
 *      camera's allowDynamicResolution; no-op and harmless if unsupported).
 *
 * All Unity calls run on the MAIN THREAD only (Unity's hard rule) -- the clamp
 * detours fire on the game's own setter thread (main), and the per-frame work
 * runs inside the CanvasScaler HandleScaleWithScreenSize hook, which keeps
 * firing because only the WORLD camera is disabled, never the UI.
 *
 * Control: write key=value lines to  %TEMP%\revlite_<pid>.txt  (polled 500ms):
 *     render=1        (0 = world render OFF, 1 = ON)
 *     lite=1          (0 = quality normal, 1 = quality clamped LOW)
 *     fps=30          (frame-rate cap applied while lite=1)
 *     resscale=1.0    (0.1..1.0; <1.0 renders world at that fraction)
 *     farclip=0       (metres; 0 = off, else clamp main camera far plane)
 * Defaults on inject (file absent): render=1, lite=1, fps=30, resscale=1.0, farclip=0.
 *
 * Log: %TEMP%\litebox.log   RVAs are build-specific (Il2CppDumper script.json).
 * Build: build_litebox.ps1 (MinGW-w64 + vendored MinHook).
 */

#include <windows.h>
#include <stdio.h>
#include <stdint.h>
#include <stdarg.h>
#include <string.h>
#include "MinHook.h"

/* ---- RVAs (script.json "Address", decimal) --------------------------------- */
#define RVA_HSSS                  0x2FDFEF0u /* CanvasScaler HandleScaleWithScreenSize (per-frame, main thread) */
#define RVA_Camera_get_main       47553376u  /* UnityEngine.Camera.get_main() -> Camera* (static) */
#define RVA_Behaviour_set_enabled 47780176u  /* UnityEngine.Behaviour.set_enabled(this, bool) */
#define RVA_Camera_set_farClip    47556144u  /* UnityEngine.Camera.set_farClipPlane(this, float) */
#define RVA_ResizeBuffers         47666896u  /* UnityEngine.ScalableBufferManager.ResizeBuffers(float,float) */

#define RVA_set_targetFrameRate          47541424u  /* Application.set_targetFrameRate(int) */
#define RVA_set_shadowDistance           47648160u  /* QualitySettings.set_shadowDistance(float) */
#define RVA_set_pixelLightCount          47647840u  /* QualitySettings.set_pixelLightCount(int) */
#define RVA_set_vSyncCount               47649056u  /* QualitySettings.set_vSyncCount(int) */
#define RVA_set_globalTextureMipmapLimit 47647712u  /* QualitySettings.set_globalTextureMipmapLimit(int) */
#define RVA_set_lodBias                  47647776u  /* QualitySettings.set_lodBias(float) */
#define RVA_set_shadowCascades           47648096u  /* QualitySettings.set_shadowCascades(int) */

/* ---- clamp values applied while lite=1 (tunables) -------------------------- */
#define V_MIPMAP   2       /* drop 2 mip levels -> quarter-res textures */
#define V_LOD      0.4f

/* ---- control state (int for atomic InterlockedExchange) -------------------- */
static volatile LONG g_render   = 1;    /* 1 = world render ON */
static volatile LONG g_lite     = 1;    /* 1 = quality clamped LOW */
static volatile LONG g_fps      = 30;   /* fps cap while lite */
static volatile LONG g_resscale = 100;  /* percent 10..100 (100 = off) */
static volatile LONG g_farclip  = 0;    /* metres, 0 = off */

/* remembered game-requested values so lite=off can restore fps/vsync */
static volatile LONG g_game_fps   = -1;
static volatile LONG g_game_vsync = -1;

/* ---- il2cpp function typedefs ---------------------------------------------- */
typedef void *(*get_main_t)(void *mi);
typedef void  (*set_enabled_t)(void *self, int32_t value, void *mi);
typedef void  (*set_farclip_t)(void *self, float value, void *mi);
typedef void  (*resize_t)(float ws, float hs, void *mi);
typedef void  (*set_i_t)(int32_t v, void *mi);
typedef void  (*set_f_t)(float v, void *mi);
typedef void  (*hsss_t)(void *thisptr);

static get_main_t    p_get_main;
static set_enabled_t p_set_enabled;
static set_farclip_t p_set_farclip;
static resize_t      p_resize;

/* trampolines (real originals) filled by MinHook */
static set_i_t o_targetFrameRate, o_pixelLightCount, o_vSyncCount, o_mipmapLimit, o_shadowCascades;
static set_f_t o_shadowDistance, o_lodBias;
static hsss_t  o_hsss;

static void lg(const char *fmt, ...) {
    wchar_t path[MAX_PATH];
    if (!GetTempPathW(MAX_PATH, path)) return;
    wcscat(path, L"litebox.log");
    FILE *f = _wfopen(path, L"a");
    if (!f) return;
    va_list ap; va_start(ap, fmt);
    vfprintf(f, fmt, ap);
    va_end(ap);
    fputc('\n', f);
    fclose(f);
}

/* ---- quality clamp detours (gated by g_lite) ------------------------------- */
static void hk_shadowDistance(float v, void *mi)  { o_shadowDistance(g_lite ? 0.0f : v, mi); }
static void hk_lodBias(float v, void *mi)         { o_lodBias(g_lite ? V_LOD : v, mi); }
static void hk_pixelLightCount(int32_t v, void *mi){ o_pixelLightCount(g_lite ? 0 : v, mi); }
static void hk_mipmapLimit(int32_t v, void *mi)   { o_mipmapLimit(g_lite ? V_MIPMAP : v, mi); }
static void hk_shadowCascades(int32_t v, void *mi){ o_shadowCascades(g_lite ? 0 : v, mi); }
static void hk_vSyncCount(int32_t v, void *mi)    { InterlockedExchange(&g_game_vsync, v);
                                                    o_vSyncCount(g_lite ? 0 : v, mi); }
static void hk_targetFrameRate(int32_t v, void *mi){ InterlockedExchange(&g_game_fps, v);
                                                     o_targetFrameRate(g_lite ? g_fps : v, mi); }

/* ---- per-frame enforcement on the MAIN THREAD ------------------------------ */
static void enforce(void) {
    static ULONGLONG last = 0, last_resize = 0;
    static LONG last_lite = -1, last_rs = -1;
    ULONGLONG now = GetTickCount64();
    if (now - last < 300) return;
    last = now;

    LONG render = g_render, lite = g_lite, fc = g_farclip, rs = g_resscale;

    /* render on/off + render distance: main camera only */
    if (p_get_main) {
        void *cam = p_get_main(NULL);
        if (cam) {
            if (p_set_enabled)  p_set_enabled(cam, render ? 1 : 0, NULL);
            if (p_set_farclip && fc > 0) p_set_farclip(cam, (float)fc, NULL);
        }
    }

    /* dynamic resolution: re-apply on change or every ~2s (game may reset it) */
    if (p_resize) {
        if (rs >= 10 && rs < 100) {
            if (rs != last_rs || now - last_resize > 2000) {
                p_resize(rs / 100.0f, rs / 100.0f, NULL);
                last_rs = rs; last_resize = now;
            }
        } else if (last_rs != 100 && last_rs != -1) {   /* restored to full once */
            p_resize(1.0f, 1.0f, NULL);
            last_rs = 100;
        } else {
            last_rs = 100;
        }
    }

    /* fps cap: force every tick while lite so a rare game re-apply can't win */
    if (lite && o_targetFrameRate) o_targetFrameRate(g_fps, NULL);

    if (lite != last_lite) {
        if (lite) {
            if (o_vSyncCount) o_vSyncCount(0, NULL);
        } else {
            if (o_targetFrameRate) o_targetFrameRate(g_game_fps > 0 ? g_game_fps : 60, NULL);
            if (o_vSyncCount)      o_vSyncCount(g_game_vsync >= 0 ? g_game_vsync : 1, NULL);
        }
        lg("[litebox] lite=%s render=%s fps=%ld resscale=%ld farclip=%ld",
           lite ? "ON" : "off", render ? "ON" : "off", (long)g_fps, (long)rs, (long)fc);
        last_lite = lite;
    }
}

static void hk_HSSS(void *thisptr) {
    o_hsss(thisptr);
    enforce();
}

/* ---- control file polling (off the main thread) ---------------------------- */
static void parse_line(const char *line) {
    char key[32]; char val[32];
    if (sscanf(line, " %31[^=] = %31s", key, val) != 2) return;
    /* trim trailing spaces on key */
    size_t k = strlen(key);
    while (k && (key[k-1] == ' ' || key[k-1] == '\t' || key[k-1] == '\r')) key[--k] = 0;
    double d = atof(val);
    if      (!strcmp(key, "render"))   InterlockedExchange(&g_render, d != 0.0 ? 1 : 0);
    else if (!strcmp(key, "lite"))     InterlockedExchange(&g_lite,   d != 0.0 ? 1 : 0);
    else if (!strcmp(key, "fps"))      InterlockedExchange(&g_fps,    (LONG)(d > 0 ? d : 30));
    else if (!strcmp(key, "farclip"))  InterlockedExchange(&g_farclip,(LONG)(d > 0 ? d : 0));
    else if (!strcmp(key, "resscale")) {
        LONG pct = (LONG)(d * 100.0 + 0.5);
        if (pct < 10) pct = 10; if (pct > 100) pct = 100;
        InterlockedExchange(&g_resscale, pct);
    }
}

static DWORD WINAPI poll_thread(LPVOID unused) {
    (void)unused;
    wchar_t tmp[MAX_PATH];
    if (!GetTempPathW(MAX_PATH, tmp)) return 0;
    wchar_t file[MAX_PATH];
    _snwprintf(file, MAX_PATH, L"%srevlite_%lu.txt", tmp, GetCurrentProcessId());
    for (;;) {
        FILE *f = _wfopen(file, L"r");
        if (f) {
            char line[128];
            while (fgets(line, sizeof line, f)) parse_line(line);
            fclose(f);
        }
        Sleep(500);
    }
    return 0;
}

static int arm(void *base, unsigned rva, void *detour, void **orig, const char *tag) {
    void *target = (char *)base + rva;
    MH_STATUS s = MH_CreateHook(target, detour, orig);
    if (s != MH_OK) { lg("[arm] %s CreateHook FAIL %d @ %p", tag, s, target); return 0; }
    s = MH_EnableHook(target);
    if (s != MH_OK) { lg("[arm] %s EnableHook FAIL %d @ %p", tag, s, target); return 0; }
    return 1;
}

static DWORD WINAPI worker(LPVOID unused) {
    (void)unused;
    HMODULE ga = NULL;
    for (int i = 0; i < 600 && !ga; i++) { ga = GetModuleHandleW(L"GameAssembly.dll"); if (!ga) Sleep(100); }
    if (!ga) { lg("GameAssembly.dll not found; abort."); return 0; }
    char *base = (char *)ga;

    p_get_main    = (get_main_t)(base + RVA_Camera_get_main);
    p_set_enabled = (set_enabled_t)(base + RVA_Behaviour_set_enabled);
    p_set_farclip = (set_farclip_t)(base + RVA_Camera_set_farClip);
    p_resize      = (resize_t)(base + RVA_ResizeBuffers);
    lg("=== litebox loaded, pid %lu, GameAssembly=%p ===", GetCurrentProcessId(), (void *)ga);

    if (MH_Initialize() != MH_OK) { lg("MH_Initialize failed"); return 0; }
    arm(ga, RVA_set_shadowDistance,           (void *)hk_shadowDistance,  (void **)&o_shadowDistance,  "shadowDistance");
    arm(ga, RVA_set_shadowCascades,           (void *)hk_shadowCascades,  (void **)&o_shadowCascades,  "shadowCascades");
    arm(ga, RVA_set_pixelLightCount,          (void *)hk_pixelLightCount, (void **)&o_pixelLightCount, "pixelLightCount");
    arm(ga, RVA_set_vSyncCount,               (void *)hk_vSyncCount,      (void **)&o_vSyncCount,      "vSyncCount");
    arm(ga, RVA_set_globalTextureMipmapLimit, (void *)hk_mipmapLimit,     (void **)&o_mipmapLimit,     "mipmapLimit");
    arm(ga, RVA_set_lodBias,                  (void *)hk_lodBias,         (void **)&o_lodBias,         "lodBias");
    arm(ga, RVA_set_targetFrameRate,          (void *)hk_targetFrameRate, (void **)&o_targetFrameRate, "targetFrameRate");

    void *hsss = base + RVA_HSSS;
    if (!arm(ga, RVA_HSSS, (void *)hk_HSSS, (void **)&o_hsss, "HSSS")) {
        lg("HSSS hook failed -- render/farclip/resscale enforcement disabled");
    }
    lg("hooks installed. Control: %%TEMP%%\\revlite_%lu.txt (render/lite/fps/resscale/farclip)",
       GetCurrentProcessId());
    CreateThread(NULL, 0, poll_thread, NULL, 0, NULL);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE h, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(h);
        CreateThread(NULL, 0, worker, NULL, 0, NULL);
    }
    return TRUE;
}
