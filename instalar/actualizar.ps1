# Halo Stack - actualizar el cerebro (no toca tu memoria ni tu configuracion)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

function Paso($t) { Write-Host ""; Write-Host "==> $t" -ForegroundColor Cyan }
function Ok($t) { Write-Host "    $t" -ForegroundColor Green }

$origen = Split-Path -Parent $PSScriptRoot
$base = Join-Path $env:USERPROFILE "HaloStack"
$app = Join-Path $base "cerebro-app"
Start-Transcript -Path (Join-Path $base "actualizacion.log") -Append | Out-Null
$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
            [Environment]::GetEnvironmentVariable("Path", "User") + ";" + (Join-Path $env:USERPROFILE ".local\bin")

try {
    Paso "Copiando la version nueva del cerebro"
    robocopy (Join-Path $origen "servidor") $app /MIR /XD .venv __pycache__ tests /NFL /NDL /NJH /NJS /NP | Out-Null
    Push-Location $app
    uv sync --python 3.12 | Out-Host
    Pop-Location
    Ok "listo"

    Paso "Voz: Whisper large-v3-turbo (en la GPU entiende mucho mejor el espanol)"
    try {
        Push-Location $app
        uv run python -c "from faster_whisper.utils import download_model; download_model('large-v3-turbo'); from cerebro.voz import Whisper; w = Whisper({'whisper': 'large-v3-turbo', 'dispositivo': 'auto', 'idioma': 'es'}); w._cargar(); print('    voz lista:', w.descripcion)" | Out-Host
    } catch { Write-Host "    no pude preparar la voz nueva; sigue la anterior" -ForegroundColor Yellow }
    finally { Pop-Location }

    Paso "Ajustes de velocidad de Ollama"
    # atencion rapida, cache del contexto en 8 bits y un solo modelo en la GPU a la vez
    [Environment]::SetEnvironmentVariable("OLLAMA_FLASH_ATTENTION", "1", "User")
    [Environment]::SetEnvironmentVariable("OLLAMA_KV_CACHE_TYPE", "q8_0", "User")
    [Environment]::SetEnvironmentVariable("OLLAMA_MAX_LOADED_MODELS", "1", "User")
    [Environment]::SetEnvironmentVariable("OLLAMA_KEEP_ALIVE", "-1", "User")
    $env:OLLAMA_FLASH_ATTENTION = "1"; $env:OLLAMA_KV_CACHE_TYPE = "q8_0"
    $env:OLLAMA_MAX_LOADED_MODELS = "1"; $env:OLLAMA_KEEP_ALIVE = "-1"
    $reiniciar = $true
    Get-Process "ollama app", "ollama" -ErrorAction SilentlyContinue | ForEach-Object {
        try { Stop-Process -Id $_.Id -Force -ErrorAction Stop } catch { $reiniciar = $false }
    }
    if (-not $reiniciar) { Write-Host "    Ollama corre como administrador: los ajustes aplican al reiniciar la PC" -ForegroundColor Yellow }
    Start-Sleep -Seconds 2
    $ollamaApp = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
    # se abre a traves de explorer para que Ollama corra como tu usuario normal (no administrador)
    $vivo = $false; try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2 | Out-Null; $vivo = $true } catch {}
    if ($vivo) { } elseif (Test-Path $ollamaApp) { Start-Process explorer.exe -ArgumentList "`"$ollamaApp`"" } else { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden }
    foreach ($i in 1..30) { try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep 1 } }
    & ollama pull qwen3.5:4b
    Ok "Ollama reiniciado con los ajustes rapidos"

    $apkNuevo = Join-Path $origen "app\HaloStack.apk"
    if (Test-Path $apkNuevo) {
        Paso "App Android para descargar desde el telefono"
        New-Item -ItemType Directory -Force -Path (Join-Path $base "app") | Out-Null
        Copy-Item $apkNuevo (Join-Path $base "app\HaloStack.apk") -Force
        Copy-Item (Join-Path $origen "app\version.txt") (Join-Path $base "app\version.txt") -Force
        Ok "lista en http://<tu PC>:8765/app"
    }

    Copy-Item (Join-Path $PSScriptRoot "conectar-claude-pro.bat") (Join-Path $base "conectar-claude-pro.bat") -Force -ErrorAction SilentlyContinue

    Paso "Reiniciando el cerebro"
    $pythonw = Join-Path $app ".venv\Scripts\pythonw.exe"
    Stop-ScheduledTask -TaskName "Halo Stack" -ErrorAction SilentlyContinue
    Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $pythonw } | Stop-Process -Force
    Start-Sleep -Seconds 1
    Start-ScheduledTask -TaskName "Halo Stack"
    $listo = $false
    foreach ($i in 1..60) {
        try { Invoke-RestMethod http://127.0.0.1:8765/salud -TimeoutSec 2 | Out-Null; $listo = $true; break } catch { Start-Sleep -Seconds 2 }
    }
    if ($listo) { Ok "cerebro funcionando" } else { Write-Host "    El cerebro no respondio; revisa $base\logs\cerebro.log" -ForegroundColor Yellow }
    Write-Host ""
    Write-Host "ACTUALIZADO." -ForegroundColor Green
}
catch {
    Write-Host "ERROR: $_" -ForegroundColor Red
}
finally {
    Stop-Transcript | Out-Null
}
Start-Sleep -Seconds 4
