# Build litebox.dll (MinGW-w64 gcc, x64) with the vendored MinHook in this folder.
# Output goes straight into native\ so the GUI's injector can load it.
# Close the game first if the DLL is already loaded (a loaded DLL is locked).
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here
$gcc = (Get-Command gcc -ErrorAction SilentlyContinue).Source
if (-not $gcc) { throw "gcc (MinGW-w64 64-bit) not found on PATH." }

$MinHook = Join-Path $here "minhook"
if (-not (Test-Path (Join-Path $MinHook "include\MinHook.h"))) {
    throw "MinHook not found at $MinHook (expected include\MinHook.h)."
}
$src = @("src/buffer.c", "src/hook.c", "src/trampoline.c", "src/hde/hde64.c") |
    ForEach-Object { Join-Path $MinHook $_ }

$out = Join-Path $here "litebox.dll"
if (Test-Path $out) { Move-Item $out "$out.old" -Force -ErrorAction SilentlyContinue }
Write-Host "Building litebox.dll..."
& $gcc -O2 -shared -o $out (Join-Path $here "litebox.c") $src `
    -I (Join-Path $MinHook "include") -lkernel32
if ($LASTEXITCODE -ne 0) { throw "Build failed." }
Remove-Item "$out.old" -Force -ErrorAction SilentlyContinue
Get-ChildItem $out | Select-Object Name, Length, LastWriteTime
