@echo off
rem Inicia sesion con TU cuenta Claude Pro solo para Halo Stack.
rem Usa una configuracion separada: no cambia tu Claude Code normal (GLM, cuenta del trabajo, etc.).
set ANTHROPIC_API_KEY=
set ANTHROPIC_AUTH_TOKEN=
set ANTHROPIC_BASE_URL=
set ANTHROPIC_MODEL=
set ANTHROPIC_SMALL_FAST_MODEL=
set ANTHROPIC_DEFAULT_OPUS_MODEL=
set ANTHROPIC_DEFAULT_SONNET_MODEL=
set ANTHROPIC_DEFAULT_HAIKU_MODEL=
set API_TIMEOUT_MS=
set CLAUDE_CONFIG_DIR=%USERPROFILE%\HaloStack\claude-pro
if not exist "%CLAUDE_CONFIG_DIR%" mkdir "%CLAUDE_CONFIG_DIR%"
cd /d "%CLAUDE_CONFIG_DIR%"
echo.
echo  ==== Halo Stack: conectar tu Claude Pro ====
echo  1. Elige "Claude account with subscription" (Pro/Max).
echo  2. En el navegador entra con TU cuenta personal que tiene Claude Pro.
echo  3. Cuando diga "Login successful", escribe /exit y cierra esta ventana.
echo.
claude
