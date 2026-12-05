# Build oauth_hook.dll with MinGW-w64 gcc (64-bit) + the vendored MinHook in this dir.
# Close the game before rebuilding if the DLL is already loaded (loaded DLL is locked).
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

$out = Join-Path $here "oauth_hook.dll"
if (Test-Path $out) { Move-Item $out "$out.old" -Force -ErrorAction SilentlyContinue }

Write-Host "Building oauth_hook.dll (MinHook: $MinHook)..."
& $gcc -O2 -shared -o $out (Join-Path $here "oauth_hook.c") $src `
    -I (Join-Path $MinHook "include") -lkernel32 -luser32 -lshell32
if ($LASTEXITCODE -ne 0) { throw "Build failed." }

Remove-Item "$out.old" -Force -ErrorAction SilentlyContinue
Write-Host "Done:"
Get-ChildItem $out | Select-Object Name, Length, LastWriteTime
