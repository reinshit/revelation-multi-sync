# Build syncinput.dll (with MinHook) and the probe test target, MinGW gcc 64-bit.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$gcc = (Get-Command gcc -ErrorAction SilentlyContinue).Source
if (-not $gcc) { throw "gcc (MinGW 64-bit) tidak ditemukan di PATH." }

$minhook = @(
    "minhook/src/buffer.c",
    "minhook/src/hook.c",
    "minhook/src/trampoline.c",
    "minhook/src/hde/hde64.c"
)

Write-Host "Membangun syncinput.dll..."
& $gcc -O2 -shared -o syncinput.dll syncinput.c $minhook -I minhook/include -lkernel32 -luser32
if ($LASTEXITCODE -ne 0) { throw "Build syncinput.dll gagal." }

Write-Host "Membangun probe.exe..."
& $gcc -O2 -o probe.exe probe.c -luser32 -lgdi32
if ($LASTEXITCODE -ne 0) { throw "Build probe.exe gagal." }

Write-Host "Selesai:"
Get-ChildItem syncinput.dll, probe.exe | Select-Object Name, Length
