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
    Paso "Deteniendo el cerebro para actualizarlo"
    # con el cerebro corriendo, Windows bloquea archivos y uv no puede instalar librerias nuevas
    Stop-ScheduledTask -TaskName "Halo Stack" -ErrorAction SilentlyContinue
    Get-Process python, pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$app\*" } | Stop-Process -Force -ErrorAction SilentlyContinue
    # el navegador oculto de WhatsApp del asistente (su perfil esta en HaloStack\whatsapp)
    Get-CimInstance Win32_Process -Filter "Name='chrome.exe' or Name='msedge.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*HaloStack\whatsapp*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    Ok "listo"

    # la version que estaba funcionando queda guardada en HaloStack\anterior: con "Volver a la version anterior"
    # (Ajustes, o volver.ps1) se reinstala en un minuto si la nueva salio mal
    Paso "Guardando la version actual por si hay que volver"
    $anterior = Join-Path $base "anterior"
    if (Test-Path (Join-Path $app "cerebro")) {
        robocopy $app (Join-Path $anterior "cerebro-app") /MIR /XD .venv __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
        if (Test-Path (Join-Path $base "web\index.html")) {
            robocopy (Join-Path $base "web") (Join-Path $anterior "web") /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
        }
        # cuando se instalo la que se guarda (no la hora de guardarla)
        $info = Join-Path $base "instalada.txt"
        if (Test-Path $info) { Copy-Item $info (Join-Path $anterior "info.txt") -Force }
        else { Set-Content (Join-Path $anterior "info.txt") "anterior a $(Get-Date -Format 'yyyy-MM-dd HH:mm')|" -Encoding utf8 }
        $global:LASTEXITCODE = 0
        Ok "guardada en $anterior"
    }

    Paso "Copiando la version nueva del cerebro"
    robocopy (Join-Path $origen "servidor") $app /MIR /XD .venv __pycache__ tests /NFL /NDL /NJH /NJS /NP | Out-Null
    $uvLog = Join-Path $base "uv.log"
    $uvErr = Join-Path $base "uv-errores.log"
    $uv = (Get-Command uv).Source
    $p = Start-Process -FilePath $uv -ArgumentList "sync --python 3.12" -WorkingDirectory $app -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $uvLog -RedirectStandardError $uvErr
    Get-Content $uvErr -Tail 6 -ErrorAction SilentlyContinue | Out-Host
    if ($p.ExitCode -ne 0) { Write-Host "    uv sync fallo (codigo $($p.ExitCode)); detalle en $uvErr" -ForegroundColor Yellow } else { Ok "librerias al dia" }

    Paso "Voz: Whisper large-v3-turbo (en la GPU entiende mucho mejor el espanol)"
    $vozLog = Join-Path $base "voz.log"
    $vozErr = Join-Path $base "voz-errores.log"
    $py = Join-Path $app ".venv\Scripts\python.exe"
    $script = Join-Path $PSScriptRoot "preparar_voz.py"
    $p = Start-Process -FilePath $py -ArgumentList "`"$script`"" -WorkingDirectory $app -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $vozLog -RedirectStandardError $vozErr
    Get-Content $vozLog -ErrorAction SilentlyContinue | Out-Host
    if ($p.ExitCode -ne 0) { Write-Host "    la voz nueva no quedo lista; detalle en $vozErr" -ForegroundColor Yellow }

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

    $verApp = ""
    try { $verApp = (Get-Content (Join-Path $origen "app\version.txt") -Raw).Trim() } catch { }
    Set-Content (Join-Path $base "instalada.txt") "$(Get-Date -Format 'yyyy-MM-dd HH:mm')|$verApp" -Encoding utf8

    $webNueva = Join-Path $origen "web\index.html"
    if (Test-Path $webNueva) {
        Paso "Version web de la app"
        $webDestino = Join-Path $base "web"
        robocopy (Join-Path $origen "web") $webDestino /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
        $global:LASTEXITCODE = 0  # robocopy usa 1-7 para "copiado bien"
        Ok "lista en http://<tu PC>:8765/web"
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
