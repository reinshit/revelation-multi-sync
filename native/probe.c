/*
 * probe.exe - test target for syncinput.dll (stands in for the Unity game).
 *
 * Creates a visible window, then every ~25 ms samples the same input APIs the
 * game reads and appends one line to a log file:
 *     fg=<hwnd> cur=<x>,<y> A=<0|1> L=<0|1>
 * The test injects syncinput.dll, sends a command, and checks these values
 * change to the virtual ones. All calls go through this exe's own IAT, so the
 * DLL's main-exe hook intercepts them exactly as it would UnityPlayer.dll.
 *
 * Build: gcc -O2 -o probe.exe probe.c -luser32 -lgdi32
 * Usage: probe.exe <title> <logfile>
 */
#include <windows.h>
#include <stdio.h>

static const char *g_log_path;
static HWND g_hwnd;

static LRESULT CALLBACK wnd_proc(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (m == WM_DESTROY) { PostQuitMessage(0); return 0; }
    if (m == WM_INPUT) {
        /* Read raw input exactly like a Unity game would. */
        UINT size = 0;
        GetRawInputData((HRAWINPUT)l, RID_INPUT, NULL, &size, sizeof(RAWINPUTHEADER));
        BYTE buf[1024];
        if (size > 0 && size <= sizeof(buf)
            && GetRawInputData((HRAWINPUT)l, RID_INPUT, buf, &size, sizeof(RAWINPUTHEADER)) != (UINT)-1) {
            RAWINPUT *ri = (RAWINPUT *)buf;
            FILE *f = fopen(g_log_path, "a");
            if (f) {
                if (ri->header.dwType == RIM_TYPEMOUSE)
                    fprintf(f, "ri mouse btn=0x%x data=%u\n",
                            ri->data.mouse.usButtonFlags, ri->data.mouse.usButtonData);
                else if (ri->header.dwType == RIM_TYPEKEYBOARD)
                    fprintf(f, "ri key vk=%u flags=%u msg=%u\n",
                            ri->data.keyboard.VKey, ri->data.keyboard.Flags, ri->data.keyboard.Message);
                fclose(f);
            }
        }
        return 0;
    }
    return DefWindowProcA(h, m, w, l);
}

static void sample(void) {
    HWND fg = GetForegroundWindow();
    POINT pt = { -1, -1 };
    GetCursorPos(&pt);
    int a = (GetAsyncKeyState('A') & 0x8000) ? 1 : 0;
    int lb = (GetAsyncKeyState(VK_LBUTTON) & 0x8000) ? 1 : 0;
    FILE *f = fopen(g_log_path, "a");
    if (f) {
        fprintf(f, "fg=%p cur=%ld,%ld A=%d L=%d\n", (void *)fg, pt.x, pt.y, a, lb);
        fclose(f);
    }
}

int main(int argc, char **argv) {
    const char *title = argc > 1 ? argv[1] : "AutoSyncProbe";
    g_log_path = argc > 2 ? argv[2] : "probe.log";

    WNDCLASSA wc = {0};
    wc.lpfnWndProc = wnd_proc;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.lpszClassName = "AutoSyncProbeClass";
    RegisterClassA(&wc);
    g_hwnd = CreateWindowExA(0, wc.lpszClassName, title, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                             100, 100, 320, 240, NULL, NULL, wc.hInstance, NULL);

    FILE *f = fopen(g_log_path, "w");
    if (f) { fprintf(f, "ready hwnd=%p\n", (void *)g_hwnd); fclose(f); }

    MSG msg;
    for (;;) {
        while (PeekMessageA(&msg, NULL, 0, 0, PM_REMOVE)) {
            if (msg.message == WM_QUIT) return 0;
            TranslateMessage(&msg);
            DispatchMessageA(&msg);
        }
        sample();
        Sleep(25);
    }
}
