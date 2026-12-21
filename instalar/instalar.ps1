# Halo Stack - instalador para Windows
# Instala y deja corriendo el cerebro (modelo local + memoria) y Tailscale.
param(
    [switch]$SinSuspension = $true,   # no dormir la PC enchufada (el usuario lo aprobo)
    [switch]$ClaudeCode = $true       # instalar Claude Code para usar Claude Pro
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# --- pedir permisos de administrador una sola vez (firewall y ajustes de energia) ---
$esAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $esAdmin) {
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}

function Paso($t) { Write-Host ""; Write-Host "==> $t" -ForegroundColor Cyan }
function Ok($t) { Write-Host "    $t" -ForegroundColor Green }
function Aviso($t) { Write-Host "    $t" -ForegroundColor Yellow }

$origen = Split-Path -Parent $PSScriptRoot
$base = Join-Path $env:USERPROFILE "HaloStack"
$app = Join-Path $base "cerebro-app"
$log = Join-Path $base "instalacion.log"
New-Item -ItemType Directory -Force -Path $base | Out-Null
Start-Transcript -Path $log -Append | Out-Null

function Refrescar-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User") + ";" +
                (Join-Path $env:USERPROFILE ".local\bin")
}

function Winget($id) {
    winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
}

try {
    Write-Host "Halo Stack - instalacion" -ForegroundColor White
    Write-Host "Esto tarda unos minutos (descarga el modelo de ~7 GB la primera vez)."

    # 1) copiar el cerebro
    Paso "Copiando el cerebro a $app"
    New-Item -ItemType Directory -Force -Path $app | Out-Null
    robocopy (Join-Path $origen "servidor") $app /MIR /XD .venv __pycache__ tests /NFL /NDL /NJH /NJS /NP | Out-Null
    Ok "listo"

    # 2) uv (maneja Python y las librerias, muy rapido)
    Paso "Preparando Python"
    Refrescar-Path
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
        Refrescar-Path
    }
    Push-Location $app
    uv sync --python 3.12 | Out-Host
    Pop-Location
    Ok "Python y librerias instaladas"

    # 3) Ollama + modelo local
    Paso "Modelos locales (Ollama + Qwen 3.5 4B rapido y 9B inteligente)"
    Refrescar-Path
    $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ollama) {
        $posible = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $posible) { $ollama = $posible } else {
            Winget "Ollama.Ollama"
            Refrescar-Path
            $ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
            if (-not $ollama) { $ollama = $posible }
        }
    }
    try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 3 | Out-Null } catch {
        Start-Process $ollama -ArgumentList "serve" -WindowStyle Hidden
        Start-Sleep -Seconds 5
    }
    [Environment]::SetEnvironmentVariable("OLLAMA_FLASH_ATTENTION", "1", "User")
    [Environment]::SetEnvironmentVariable("OLLAMA_KV_CACHE_TYPE", "q8_0", "User")
    [Environment]::SetEnvironmentVariable("OLLAMA_MAX_LOADED_MODELS", "1", "User")
    [Environment]::SetEnvironmentVariable("OLLAMA_KEEP_ALIVE", "-1", "User")
    & $ollama pull qwen3.5:4b
    & $ollama pull qwen3.5:9b
    Ok "modelo descargado"

    # 4) modelos de memoria y voz (se descargan una vez)
    Paso "Modelos de memoria y voz"
    Push-Location $app
    uv run python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'); from faster_whisper.utils import download_model; download_model('large-v3-turbo'); download_model('small'); print('ok')" | Out-Host
    Pop-Location
    Ok "listos"

    # 5) Tailscale (conexion gratis y cifrada entre tu telefono y tu PC)
    Paso "Tailscale"
    $ts = "C:\Program Files\Tailscale\tailscale.exe"
    if (-not (Test-Path $ts)) { Winget "Tailscale.Tailscale"; Start-Sleep -Seconds 5 }
    $estadoTs = ""
    try { $estadoTs = & $ts status 2>&1 | Out-String } catch {}
    if ($estadoTs -notmatch "100\.\d+\.\d+\.\d+") {
        Aviso "Se abrira el navegador: inicia sesion en Tailscale (usa la misma cuenta que pondras en el telefono)."
        & $ts up
    }
    Ok "Tailscale instalado"

    # 6) firewall: el cerebro solo acepta conexiones de tus dispositivos en Tailscale
    Paso "Firewall"
    Get-NetFirewallRule -DisplayName "Halo Stack" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName "Halo Stack" -Direction Inbound -Protocol TCP -LocalPort 8765 `
        -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any | Out-Null
    Ok "puerto 8765 abierto solo para Tailscale"

    # 7) energia
    if ($SinSuspension) {
        Paso "Energia: no suspender mientras este enchufada"
        powercfg /change standby-timeout-ac 0
        powercfg /change hibernate-timeout-ac 0
        Ok "listo (con bateria sigue suspendiendose normal; cerrar la tapa la duerme)"
    }

    # 8) Claude Code (opcional) para usar tu suscripcion Claude Pro
    if ($ClaudeCode) {
        Paso "Claude Code"
        Refrescar-Path
        if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
            try {
                Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression
                Refrescar-Path
            } catch { Aviso "No pude instalar Claude Code: $_" }
        }
        if (Get-Command claude -ErrorAction SilentlyContinue) {
            Ok "instalado. Falta iniciar sesion: se abre una ventana; escribe /login si te lo pide y elige tu cuenta Claude Pro."
            Start-Process powershell -ArgumentList "-NoExit", "-Command", "claude"
        }
    }

    # 9) arrancar con Windows y ahora mismo
    Paso "Arranque automatico"
    $pythonw = Join-Path $app ".venv\Scripts\pythonw.exe"
    $accion = New-ScheduledTaskAction -Execute $pythonw -Argument "-m cerebro vigilar" -WorkingDirectory $app
    $disparador = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew
    $quien = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName "Halo Stack" -Action $accion -Trigger $disparador -Settings $ajustes `
        -Principal $quien -Force | Out-Null
    Stop-ScheduledTask -TaskName "Halo Stack" -ErrorAction SilentlyContinue
    Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $pythonw } | Stop-Process -Force
    Start-ScheduledTask -TaskName "Halo Stack"
    Ok "el cerebro arranca solo al iniciar sesion en Windows"

    # 10) acceso directo para vincular el telefono
    $atajo = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Vincular telefono (Halo Stack).url"))
    $atajo.TargetPath = "http://127.0.0.1:8765/vincular"
    $atajo.Save()

    Paso "Esperando a que el cerebro responda"
    $listo = $false
    foreach ($i in 1..60) {
        try { Invoke-RestMethod http://127.0.0.1:8765/salud -TimeoutSec 2 | Out-Null; $listo = $true; break } catch { Start-Sleep -Seconds 2 }
    }
    if ($listo) {
        Ok "cerebro funcionando"
        Start-Process "http://127.0.0.1:8765/vincular"
        Write-Host ""
        Write-Host "TODO LISTO. Escanea el codigo con la app Halo Stack del telefono." -ForegroundColor Green
    } else {
        Aviso "El cerebro no respondio todavia. Revisa $base\logs\cerebro.log"
    }
}
catch {
    Write-Host ""
    Write-Host "ERROR: $_" -ForegroundColor Red
    Write-Host "Detalles en $log"
}
finally {
    Stop-Transcript | Out-Null
}
Write-Host ""
Read-Host "Presiona Enter para cerrar"
