# Halo Stack - volver a la version anterior del cerebro y de la web (no toca tu memoria ni tu configuracion)
# La anterior la guarda actualizar.ps1 en HaloStack\anterior cada vez que instala una nueva. Al volver, la que
# estaba queda a su vez como "anterior": correr esto otra vez regresa a la nueva.
# La app del telefono no se puede bajar de version (Android no deja instalar una mas vieja encima sin borrarla).
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$origen = Split-Path -Parent $PSScriptRoot
$base = Join-Path $env:USERPROFILE "HaloStack"
$anterior = Join-Path $base "anterior"
Start-Transcript -Path (Join-Path $base "volver.log") -Force | Out-Null
try {
    if (-not (Test-Path (Join-Path $anterior "cerebro-app\cerebro"))) { throw "No hay una version anterior guardada." }
    Write-Host "==> Volviendo a la version del $((Get-Content (Join-Path $anterior 'info.txt') -Raw).Split('|')[0])"
    # se pone la anterior como "la nueva a instalar" y se instala igual que una actualizacion normal
    $tmp = Join-Path $env:TEMP "halo-volver"
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    robocopy (Join-Path $anterior "cerebro-app") (Join-Path $tmp "servidor") /MIR /XD .venv __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    if (Test-Path (Join-Path $anterior "web\index.html")) {
        robocopy (Join-Path $anterior "web") (Join-Path $tmp "web") /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
    }
    robocopy (Join-Path $tmp "servidor") (Join-Path $origen "servidor") /MIR /XD .venv __pycache__ tests /NFL /NDL /NJH /NJS /NP | Out-Null
    if (Test-Path (Join-Path $tmp "web\index.html")) {
        robocopy (Join-Path $tmp "web") (Join-Path $origen "web") /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
    }
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    $global:LASTEXITCODE = 0
    Stop-Transcript | Out-Null
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "actualizar.ps1")
    Start-Transcript -Path (Join-Path $base "volver.log") -Append | Out-Null
    Write-Host "LISTO: volvio la version anterior." -ForegroundColor Green
} catch {
    Write-Host "ERROR: $_" -ForegroundColor Red
} finally {
    try { Stop-Transcript | Out-Null } catch { }
}
