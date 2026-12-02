# Temuan REA: 360AutoSync (aplikasi #57 di 360Auto 2.1.0.5)

Analisis statis memakai REA 7.0.0 + Ghidra 12.2 terhadap
`360Auto_2.1.0.5\Apps\57`. Tidak ada file yang dijalankan. Evidence ID (`ev_…`)
merujuk ke catatan REA di sesi analisis.

## Ringkasan

**360AutoSync ("Đồng Bộ Cửa Sổ" = sinkron jendela)** adalah controller
multi-jendela untuk emulator Android (BlueStacks, NoxPlayer, LDPlayer, MEmu),
terutama untuk game *Võ Lâm Truyền Kỳ*. Fiturnya:

- sinkron input dari satu jendela **master** ke banyak jendela lain;
- perekam/pemutar makro;
- susun jendela, ganti nama judul, dan thumbnail live;
- proxy per jendela, pembatas FPS, serta "optimize game" lewat DLL yang
  disuntikkan ke proses emulator.

## Komponen

| File | Isi (teramati) |
|---|---|
| `360AutoSync.exe` | PE32 x86, MFC, libcurl statis. Import: DWM thumbnail, `SetWindowsHookExW`, `PostMessageW`, `CreateProcessW`, klien named pipe, `SetTcpEntry`/`GetExtendedTcpTable`, WinINet, Crypto (`ev_ebe39633…`) |
| `Host.x86/x64.exe` | String `SetWindowsHookExW`, `PostMessageW`, `LoadLibraryW` |
| `libbridge.x86/x64.dll` | Hanya satu export: `CBT` (`ev_4e2d4c8e…`). String `CreateNamedPipeW`, `ConnectNamedPipe` |
| `libhotgirl.x86/x64.dll` | 8 MB, tanpa export (`ev_02583ffa…`), nama section acak (dipacking/diproteksi). String `d3d9.dll`, `d3d11.dll`, `D3D11CreateDeviceAndSwapChain`, `WS2_32.dll` |
| `Settings/AppConfig.json` | `drops_fps`, `max_instance`, `num_window_per_proxy_ip`, `run_recorder_num_loop`, `run_recorder_delay_time`, `sort_window_*`, `thumbnail_window_inline`, `auto_rename_window_caption`, … |

## Fakta dari kode (teramati)

1. **Login ke hub 360Auto lewat TCP** (`FUN_0042d473`, `ev_8dc7990b…`).
   - Controller tersambung ke `127.0.0.1:<port>` dan mengirim paket `CONN` berisi `{57, 1016}` (ID app 57, versi 1.0.1.6).
   - Hub membalas `AUTH`. Controller menjawab memakai kunci tertanam, lalu menerima `OKAY` berisi ID sesi dan memulai thread penerima.
   - Bagian ini adalah lisensi/login dan sengaja tidak dianalisis lebih jauh.
2. **Format pesan** (`FUN_0042d773`, `ev_029f1b02…`): header 16 byte, lalu payload, lewat socket yang sama.
3. **Perintah sinkron** (`FUN_0042e073`, `ev_47adf26b…`): JSON `{"IsAutoSync":…, "IsSyncMaster":…}` dengan header bermagic `"SYNC"`, nomor urut yang terus naik, dan ID sesi.
   Kunci JSON lain yang ditemukan (`ev_5a15fa7c…`): `hWnd`, `hWndList`, `ip`, `port`, `user`, `pass`, `bIsGameOptimize`, `uGameFps`, `updateWindowPos` (`x`, `y`, `h`), `applicationFocus`, `appInfo`, `proxy`.
4. **Agen di dalam emulator** (`FUN_00426924`, `ev_42000931…`).
   - Untuk tiap jendela, controller tersambung ke named pipe `\\.\pipe\<pid>\connectpipe.dll` (timeout 20 detik).
   - Jika pipe belum ada, controller menjalankan `Host.*.exe` dengan argumen PID, path DLL, dan HWND, lalu membuat event `HostClose_<pid>`.
   - Fungsi klien pipe (`FUN_00401050`, `ev_fde6a086…`) diobfuskasi dengan control-flow flattening.
5. **Model input = pesan jendela** (`FUN_0043adf0`, `ev_d551deac…`). Nama event recorder dipetakan langsung ke kode pesan Windows:
   - `MOUSE MOVE`=0x200, `LEFT MOUSE DOWN/UP`=0x201/0x202, `RIGHT MOUSE DOWN/UP`=0x204/0x205;
   - `KEY DOWN/UP`=0x100/0x101 (dan 0x104/0x105), `SEND CHAR`=0x102, `SEND UNICODE CHAR`=0x109, `SEND SYSTEM CHAR`=0x106.
6. Makro disimpan sebagai `*.json` di folder `recorder`. Pengecekan IP proxy memakai `https://ipecho.net/plan`.

## Inferensi (belum dibuktikan dengan dekompilasi)

- `Host.exe` memasang hook `WH_CBT` dengan fungsi `CBT` dari `libbridge` ke thread jendela emulator, supaya `libbridge` termuat di proses emulator. `libbridge` lalu membuka named pipe dan memuat `libhotgirl`.
- `libhotgirl` meng-hook Direct3D (pembatas FPS, `uGameFps`) dan Winsock (proxy per jendela). Dugaan ini didasarkan pada string dan setting, karena isinya dipacking.
- Input master kemungkinan ditangkap dari dalam proses emulator master. Semua pemanggil `SetWindowsHookExW` di `360AutoSync.exe` adalah internal MFC (`AfxInitThread`, dan lain-lain).

## Belum diketahui

Arti field ke-4 header `SYNC`, algoritme `AUTH` (sengaja tidak dianalisis),
dan isi `libhotgirl`.

## Konsekuensi untuk versi Python

Versi Python **meniru perilaku yang teramati, bukan kodenya**:

- input master diubah menjadi pesan jendela yang sama (WM_*) dan dikirim ke
  child jendela yang sesuai di tiap slave;
- rekaman makro memakai nama event yang sama;
- jendela bisa disusun, diganti nama, dan ditampilkan sebagai thumbnail DWM.

Bedanya, versi Python tidak menyuntikkan DLL. Input ditangkap dengan hook
low-level di prosesnya sendiri dan dikirim memakai `PostMessageW`.

**Tidak ditiru:**
- proxy per jendela, pembatas FPS, dan optimize game, karena membutuhkan injeksi DLL dan hook API di proses emulator;
- login/VIP ke hub 360Auto.
