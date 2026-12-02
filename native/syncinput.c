/*
 * syncinput.dll - AutoSync input bridge, injected into each slave game process.
 *
 * Observed-behaviour rebuild of 360AutoSync's injected bridge. A Unity game
 * reads input from Raw Input (WM_INPUT + GetRawInputData) and from GetCursorPos
 * for the absolute cursor, and ignores windows that are not the foreground one.
 * Clicks posted from outside are therefore ignored. This DLL runs inside the
 * game process and, while a sync command is active:
 *   1. makes the cursor/focus APIs report the virtual cursor and that the game
 *      window is foreground (MinHook inline hooks);
 *   2. SYNTHESISES raw input: it posts a WM_INPUT to the game window and serves
 *      a crafted RAWINPUT from a hooked GetRawInputData, so the game's raw-input
 *      path receives our mouse/keyboard events as if from a real device;
 *   3. also posts the matching WM_* messages for UI widgets that read them.
 *
 * It never reads or modifies the game's own code or memory; it only redirects
 * its own process's calls to a few Windows input APIs and posts messages to its
 * own window. Build (64-bit MinGW): see native/build.ps1.
 */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include "MinHook.h"

#define ACTIVE_MS 150
#define PIPE_FMT L"\\\\.\\pipe\\autosync_%lu"

/* Sentinel stuffed into the HRAWINPUT handle so our GetRawInputData hook knows
 * a WM_INPUT is one we synthesised. Real handles never look like this. */
#define RI_MAGIC 0x5241574900000000ULL   /* 'RAWI' in the high bits */
#define RI_MASK  0xFFFFFFFFFFFF0000ULL    /* high 48 bits = magic; low 16 = slot */

#pragma pack(push, 1)
typedef struct {
    uint32_t type;   /* 1=mouse 2=key 3=config 4=clear */
    uint32_t msg;    /* WM_* */
    int32_t  x, y;   /* client coords (mouse) */
    uint32_t flags;  /* MK_* (mouse wparam) */
    int32_t  wheel;  /* wheel delta */
    uint32_t vk, scan;
    uint64_t hwnd;   /* config: game top-level HWND */
} Cmd;
#pragma pack(pop)

#define CMD_MOUSE  1u
#define CMD_KEY    2u
#define CMD_CONFIG 3u
#define CMD_CLEAR  4u

static volatile LONG64 g_active_until = 0;
static volatile LONG64 g_cursor_until = 0;
static volatile LONG   g_sx = 0, g_sy = 0;
static volatile LONG   g_have_pos = 0;
static volatile HWND   g_hwnd = NULL;
static WNDPROC g_orig_proc = NULL;        /* game's original window proc (for subclass) */
static volatile LONG g_fake_focus = 1;    /* make the slave always believe it is focused */
static volatile UCHAR  g_keys[256];
static HANDLE g_mouse_dev = NULL, g_kbd_dev = NULL;
static HWND g_mouse_target = NULL, g_kbd_target = NULL;  /* where Unity registered raw input */
static RAWINPUT g_ri_slots[256];
static volatile LONG g_ri_head = 0;
static volatile LONG g_rid_real = 0;  /* count of real GetRawInputData calls by the game */
static volatile LONG g_dbg_gcp = 0, g_dbg_served = 0; /* diagnostics */
static UCHAR g_seen_gaks[256], g_seen_gks[256];        /* VKs the game polls, logged once each */
static FILE *g_log = NULL;

static void dlog(const char *fmt, ...) {
    if (!g_log) return;
    va_list ap; va_start(ap, fmt);
    vfprintf(g_log, fmt, ap); fputc('\n', g_log); fflush(g_log);
    va_end(ap);
}

static int mouse_held(void) { return g_keys[VK_LBUTTON] || g_keys[VK_RBUTTON] || g_keys[VK_MBUTTON]; }
static int any_held(void) { for (int i = 0; i < 256; i++) if (g_keys[i]) return 1; return 0; }
static int active(void) { return (LONG64)GetTickCount64() <= g_active_until || any_held(); }
static int cursor_active(void) { return ((LONG64)GetTickCount64() <= g_cursor_until || mouse_held()) && g_have_pos; }

/* ---- originals (trampolines filled by MinHook) ---- */
typedef BOOL  (WINAPI *GetCursorPos_t)(LPPOINT);
typedef SHORT (WINAPI *GetAsyncKeyState_t)(int);
typedef SHORT (WINAPI *GetKeyState_t)(int);
typedef HWND  (WINAPI *HwndNoArg_t)(void);
typedef UINT  (WINAPI *GetRawInputData_t)(HRAWINPUT, UINT, LPVOID, PUINT, UINT);

static GetCursorPos_t     o_GetCursorPos = NULL;
static GetAsyncKeyState_t o_GetAsyncKeyState = NULL;
static GetKeyState_t      o_GetKeyState = NULL;
static HwndNoArg_t        o_GetForegroundWindow = NULL;
static HwndNoArg_t        o_GetActiveWindow = NULL;
static HwndNoArg_t        o_GetFocus = NULL;
static GetRawInputData_t  o_GetRawInputData = NULL;

static BOOL WINAPI h_GetCursorPos(LPPOINT p) {
    if (g_dbg_gcp++ < 2) dlog("[diag] game calls GetCursorPos");
    if (p && cursor_active()) { p->x = g_sx; p->y = g_sy; return TRUE; }
    return o_GetCursorPos(p);
}
static SHORT WINAPI h_GetAsyncKeyState(int vk) {
    if (vk >= 0 && vk < 256 && !g_seen_gaks[vk]) { g_seen_gaks[vk] = 1; dlog("[diag] GetAsyncKeyState vk=0x%02x", vk); }
    if (active() && vk >= 0 && vk < 256 && (g_keys[vk] & 0x80)) return (SHORT)0x8000;
    return o_GetAsyncKeyState(vk);
}
static SHORT WINAPI h_GetKeyState(int vk) {
    if (vk >= 0 && vk < 256 && !g_seen_gks[vk]) { g_seen_gks[vk] = 1; dlog("[diag] GetKeyState vk=0x%02x", vk); }
    if (active() && vk >= 0 && vk < 256 && (g_keys[vk] & 0x80)) return (SHORT)0x8000;
    return o_GetKeyState(vk);
}
static HWND WINAPI h_GetForegroundWindow(void) { if (active() && g_hwnd) return g_hwnd; return o_GetForegroundWindow(); }
static HWND WINAPI h_GetActiveWindow(void)     { if (active() && g_hwnd) return g_hwnd; return o_GetActiveWindow(); }
static HWND WINAPI h_GetFocus(void)            { if (active() && g_hwnd) return g_hwnd; return o_GetFocus(); }

/* Serve our synthetic RAWINPUT for WM_INPUT messages we posted. */
static UINT WINAPI h_GetRawInputData(HRAWINPUT h, UINT cmd, LPVOID data, PUINT size, UINT hdr) {
    ULONGLONG v = (ULONGLONG)(uintptr_t)h;
    if ((v & RI_MASK) == RI_MAGIC) {
        RAWINPUT *ri = &g_ri_slots[v & 0xFF];
        UINT need = (cmd == RID_HEADER) ? (UINT)sizeof(RAWINPUTHEADER) : ri->header.dwSize;
        if (data == NULL) { if (size) *size = need; return 0; }
        if (!size || *size < need) { if (size) *size = need; return (UINT)-1; }
        memcpy(data, ri, need);
        if (g_dbg_served++ < 4) dlog("[diag] game READ our synthetic raw input (good)");
        return need;
    }
    if (g_rid_real++ < 4) dlog("[diag] game calls GetRawInputData (real) -> game uses raw input");
    return o_GetRawInputData(h, cmd, data, size, hdr);
}

/* ---- synthesise one raw-input event into the game's queue ---- */
static void post_raw(HWND target, RAWINPUT *tmpl) {
    HWND h = target ? target : (HWND)g_hwnd;  /* fall back to main window */
    if (!h) return;
    LONG idx = InterlockedIncrement(&g_ri_head) & 0xFF;
    g_ri_slots[idx] = *tmpl;
    HRAWINPUT hr = (HRAWINPUT)(uintptr_t)(RI_MAGIC | (ULONGLONG)idx);
    /* wParam low bits = RIM_INPUT (0): looks like foreground input. */
    PostMessageW(h, WM_INPUT, 0, (LPARAM)hr);
}

static void post_raw_mouse(USHORT button_flags, USHORT button_data) {
    RAWINPUT ri;
    ZeroMemory(&ri, sizeof(ri));
    ri.header.dwType = RIM_TYPEMOUSE;
    ri.header.dwSize = (DWORD)(sizeof(RAWINPUTHEADER) + sizeof(RAWMOUSE));
    ri.header.hDevice = g_mouse_dev;
    ri.header.wParam = 0;
    ri.data.mouse.usFlags = MOUSE_MOVE_RELATIVE;
    ri.data.mouse.usButtonFlags = button_flags;
    ri.data.mouse.usButtonData = button_data;
    ri.data.mouse.lLastX = 0;
    ri.data.mouse.lLastY = 0;
    post_raw(g_mouse_target, &ri);
}

static void post_raw_key(USHORT vk, USHORT scan, int up) {
    RAWINPUT ri;
    ZeroMemory(&ri, sizeof(ri));
    ri.header.dwType = RIM_TYPEKEYBOARD;
    ri.header.dwSize = (DWORD)(sizeof(RAWINPUTHEADER) + sizeof(RAWKEYBOARD));
    ri.header.hDevice = g_kbd_dev;
    ri.header.wParam = 0;
    ri.data.keyboard.MakeCode = scan;
    ri.data.keyboard.Flags = up ? RI_KEY_BREAK : RI_KEY_MAKE;
    ri.data.keyboard.VKey = vk;
    ri.data.keyboard.Message = up ? WM_KEYUP : WM_KEYDOWN;
    post_raw(g_kbd_target, &ri);
}

static USHORT mouse_raw_flags(UINT msg, int *is_button) {
    *is_button = 1;
    switch (msg) {
        case WM_LBUTTONDOWN: return RI_MOUSE_LEFT_BUTTON_DOWN;
        case WM_LBUTTONUP:   return RI_MOUSE_LEFT_BUTTON_UP;
        case WM_RBUTTONDOWN: return RI_MOUSE_RIGHT_BUTTON_DOWN;
        case WM_RBUTTONUP:   return RI_MOUSE_RIGHT_BUTTON_UP;
        case WM_MBUTTONDOWN: return RI_MOUSE_MIDDLE_BUTTON_DOWN;
        case WM_MBUTTONUP:   return RI_MOUSE_MIDDLE_BUTTON_UP;
        case WM_MOUSEWHEEL:  return RI_MOUSE_WHEEL;
        default: *is_button = 0; return 0;
    }
}

static void grab_devices(void) {
    UINT n = 0;
    if (GetRawInputDeviceList(NULL, &n, (UINT)sizeof(RAWINPUTDEVICELIST)) == (UINT)-1 || n == 0) return;
    static RAWINPUTDEVICELIST list[256];
    if (n > 256) n = 256;
    UINT got = GetRawInputDeviceList(list, &n, (UINT)sizeof(RAWINPUTDEVICELIST));
    if (got == (UINT)-1) return;
    for (UINT i = 0; i < got; i++) {
        if (list[i].dwType == RIM_TYPEMOUSE && !g_mouse_dev) g_mouse_dev = list[i].hDevice;
        if (list[i].dwType == RIM_TYPEKEYBOARD && !g_kbd_dev) g_kbd_dev = list[i].hDevice;
    }
    dlog("devices mouse=%p kbd=%p", g_mouse_dev, g_kbd_dev);
}

/* Which window did the game register raw input on? WM_INPUT must go there. */
typedef UINT (WINAPI *GetRegRID_t)(PRAWINPUTDEVICE, PUINT, UINT);
static void query_raw_targets(void) {
    GetRegRID_t f = (GetRegRID_t)GetProcAddress(GetModuleHandleW(L"user32.dll"),
                                                "GetRegisteredRawInputDevices");
    if (!f) { dlog("[diag] GetRegisteredRawInputDevices missing"); return; }
    UINT num = 0;
    f(NULL, &num, (UINT)sizeof(RAWINPUTDEVICE));
    if (num == 0) { dlog("[diag] game registered NO raw input devices"); return; }
    static RAWINPUTDEVICE dev[64];
    if (num > 64) num = 64;
    UINT got = f(dev, &num, (UINT)sizeof(RAWINPUTDEVICE));
    if (got == (UINT)-1) { dlog("[diag] GetRegisteredRawInputDevices failed"); return; }
    for (UINT i = 0; i < got; i++) {
        dlog("[diag] raw dev usagePage=%u usage=%u flags=0x%x hwnd=%p",
             dev[i].usUsagePage, dev[i].usUsage, dev[i].dwFlags, (void *)dev[i].hwndTarget);
        if (dev[i].usUsagePage == 1 && dev[i].usUsage == 2) g_mouse_target = dev[i].hwndTarget;
        if (dev[i].usUsagePage == 1 && dev[i].usUsage == 6) g_kbd_target = dev[i].hwndTarget;
    }
    dlog("[diag] raw targets mouse=%p kbd=%p (main window=%p)",
         (void *)g_mouse_target, (void *)g_kbd_target, (void *)g_hwnd);
}

/* ---- find this process's main top-level window ---- */
static HWND g_found = NULL;
static BOOL CALLBACK enum_cb(HWND h, LPARAM lp) {
    (void)lp;
    DWORD pid = 0;
    GetWindowThreadProcessId(h, &pid);
    if (pid == GetCurrentProcessId() && IsWindowVisible(h) && !GetWindow(h, GW_OWNER)
        && GetWindowTextLengthW(h) > 0) { g_found = h; return FALSE; }
    return TRUE;
}
static HWND find_main_window(void) { g_found = NULL; EnumWindows(enum_cb, 0); return g_found; }

/* ---- subclass the game window so Unity never thinks it lost focus ---- */
static LRESULT CALLBACK sub_proc(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (g_fake_focus) {
        switch (m) {
            case WM_KILLFOCUS:      return 0;            /* swallow focus loss */
            case WM_MOUSEACTIVATE:  return MA_ACTIVATE;  /* accept clicks without real activation */
            case WM_ACTIVATE:
                if (LOWORD(w) == WA_INACTIVE) w = MAKEWPARAM(WA_ACTIVE, 0); /* stay "active" */
                break;
            case WM_ACTIVATEAPP:
                if (w == FALSE) return 0;                /* ignore app deactivation */
                break;
            case WM_NCACTIVATE:
                return CallWindowProcW(g_orig_proc, h, m, (WPARAM)TRUE, l); /* keep active look */
            default: break;
        }
    }
    return CallWindowProcW(g_orig_proc, h, m, w, l);
}

static void install_subclass(void) {
    if (!g_hwnd || g_orig_proc) return;
    g_orig_proc = (WNDPROC)(uintptr_t)SetWindowLongPtrW(g_hwnd, GWLP_WNDPROC, (LONG_PTR)(uintptr_t)sub_proc);
    dlog("subclass installed on %p (orig proc=%p)", (void *)g_hwnd, (void *)g_orig_proc);
}

static LPARAM key_lparam(const Cmd *c) {
    int up = (c->msg == WM_KEYUP || c->msg == WM_SYSKEYUP);
    LPARAM v = 1 | ((LPARAM)(c->scan & 0xFF) << 16);
    if (up) v |= (1LL << 30) | (1LL << 31);
    return v;
}

static void apply(const Cmd *c) {
    LONG64 now = (LONG64)GetTickCount64();
    if (c->type == CMD_CONFIG) { if (c->hwnd) g_hwnd = (HWND)(uintptr_t)c->hwnd; install_subclass(); dlog("config hwnd=%p", (void *)g_hwnd); return; }
    if (c->type == CMD_CLEAR) { for (int i = 0; i < 256; i++) g_keys[i] = 0; g_active_until = g_cursor_until = 0; return; }
    if (!g_hwnd) g_hwnd = find_main_window();
    g_active_until = now + ACTIVE_MS;

    if (c->type == CMD_MOUSE) {
        g_cursor_until = now + ACTIVE_MS;
        POINT pt = { c->x, c->y };
        if (g_hwnd) ClientToScreen(g_hwnd, &pt);
        g_sx = pt.x; g_sy = pt.y; g_have_pos = 1;
        switch (c->msg) {
            case WM_LBUTTONDOWN: g_keys[VK_LBUTTON] = 0x80; break;
            case WM_LBUTTONUP:   g_keys[VK_LBUTTON] = 0;    break;
            case WM_RBUTTONDOWN: g_keys[VK_RBUTTON] = 0x80; break;
            case WM_RBUTTONUP:   g_keys[VK_RBUTTON] = 0;    break;
            case WM_MBUTTONDOWN: g_keys[VK_MBUTTON] = 0x80; break;
            case WM_MBUTTONUP:   g_keys[VK_MBUTTON] = 0;    break;
            default: break;
        }
        int is_button = 0;
        USHORT rf = mouse_raw_flags(c->msg, &is_button);
        if (is_button) post_raw_mouse(rf, (USHORT)(c->msg == WM_MOUSEWHEEL ? c->wheel : 0));
        if (g_hwnd) {
            /* position first so Unity's Input.mousePosition updates to the click spot */
            if (c->msg != WM_MOUSEMOVE && c->msg != WM_MOUSEWHEEL)
                PostMessageW(g_hwnd, WM_MOUSEMOVE, c->flags, MAKELPARAM(c->x, c->y));
            if (c->msg == WM_MOUSEWHEEL)
                PostMessageW(g_hwnd, c->msg, ((WPARAM)(c->wheel & 0xFFFF) << 16) | (c->flags & 0xFFFF),
                             MAKELPARAM(g_sx, g_sy));
            else
                PostMessageW(g_hwnd, c->msg, c->flags, MAKELPARAM(c->x, c->y));
        }
    } else if (c->type == CMD_KEY) {
        int down = (c->msg == WM_KEYDOWN || c->msg == WM_SYSKEYDOWN);
        if (c->vk < 256) g_keys[c->vk] = down ? 0x80 : 0;
        post_raw_key((USHORT)c->vk, (USHORT)c->scan, !down);
        if (g_hwnd) PostMessageW(g_hwnd, c->msg, c->vk, key_lparam(c));
    }
}

static DWORD WINAPI pipe_thread(LPVOID arg) {
    (void)arg;
    wchar_t name[128];
    _snwprintf(name, 128, PIPE_FMT, GetCurrentProcessId());
    for (;;) {
        HANDLE pipe = CreateNamedPipeW(name, PIPE_ACCESS_INBOUND,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT, 1, 0, sizeof(Cmd) * 16, 0, NULL);
        if (pipe == INVALID_HANDLE_VALUE) { Sleep(500); continue; }
        if (!ConnectNamedPipe(pipe, NULL) && GetLastError() != ERROR_PIPE_CONNECTED) { CloseHandle(pipe); continue; }
        dlog("controller connected");
        BYTE buf[sizeof(Cmd)];
        DWORD have = 0, n = 0;
        while (ReadFile(pipe, buf + have, sizeof(Cmd) - have, &n, NULL) && n > 0) {
            have += n;
            if (have == sizeof(Cmd)) { apply((Cmd *)buf); have = 0; }
        }
        dlog("controller disconnected");
        DisconnectNamedPipe(pipe);
        CloseHandle(pipe);
    }
    return 0;
}

static int hook_one(HMODULE u, const char *name, void *detour, void **orig) {
    void *target = (void *)GetProcAddress(u, name);
    if (!target) { dlog("no %s", name); return 0; }
    if (MH_CreateHook(target, detour, orig) != MH_OK) { dlog("MH_CreateHook %s failed", name); return 0; }
    return 1;
}

static DWORD WINAPI init_thread(LPVOID arg) {
    (void)arg;
    wchar_t tmp[MAX_PATH], file[MAX_PATH];
    GetTempPathW(MAX_PATH, tmp);
    _snwprintf(file, MAX_PATH, L"%sautosync_inject_%lu.log", tmp, GetCurrentProcessId());
    g_log = _wfopen(file, L"w");
    dlog("syncinput loaded in pid %lu", GetCurrentProcessId());

    g_hwnd = find_main_window();
    dlog("main window %p", (void *)g_hwnd);
    grab_devices();
    query_raw_targets();
    install_subclass();

    if (MH_Initialize() != MH_OK) { dlog("MH_Initialize failed"); return 0; }
    HMODULE u = GetModuleHandleW(L"user32.dll");
    int n = 0;
    n += hook_one(u, "GetCursorPos",        (void *)h_GetCursorPos,        (void **)&o_GetCursorPos);
    n += hook_one(u, "GetAsyncKeyState",    (void *)h_GetAsyncKeyState,    (void **)&o_GetAsyncKeyState);
    n += hook_one(u, "GetKeyState",         (void *)h_GetKeyState,         (void **)&o_GetKeyState);
    n += hook_one(u, "GetForegroundWindow", (void *)h_GetForegroundWindow, (void **)&o_GetForegroundWindow);
    n += hook_one(u, "GetActiveWindow",     (void *)h_GetActiveWindow,     (void **)&o_GetActiveWindow);
    n += hook_one(u, "GetFocus",            (void *)h_GetFocus,            (void **)&o_GetFocus);
    n += hook_one(u, "GetRawInputData",     (void *)h_GetRawInputData,     (void **)&o_GetRawInputData);
    if (MH_EnableHook(MH_ALL_HOOKS) != MH_OK) { dlog("MH_EnableHook failed"); return 0; }
    dlog("installed %d inline hooks", n);

    pipe_thread(NULL);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(inst);
        CreateThread(NULL, 0, init_thread, NULL, 0, NULL);
    }
    return TRUE;
}
