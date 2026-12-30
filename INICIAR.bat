@echo off
setlocal
title Farol
chcp 65001 >nul
cd /d "%~dp0"

if not exist "agente\pyproject.toml" (
  echo.
  echo  Faltan archivos. Si has abierto esto desde dentro del ZIP, cierra la ventana,
  echo  pulsa el ZIP con el boton derecho, elige "Extraer todo" y vuelve a probar.
  goto fallo
)

rem Todo se guarda en esta carpeta: para desinstalar Farol basta con borrarla.
set "UV_UNMANAGED_INSTALL=%~dp0programa"
set "UV_PYTHON_INSTALL_DIR=%~dp0programa\python"
set "UV_CACHE_DIR=%~dp0programa\cache"
set "UV_PROJECT_ENVIRONMENT=%~dp0programa\entorno"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_LINK_MODE=copy"
set "UV=%~dp0programa\uv.exe"

if not exist "%UV%" (
  echo.
  echo  Preparando Farol. Solo pasa la primera vez y tarda unos minutos.
  echo  Hace falta internet. No cierres esta ventana.
  echo.
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; irm https://astral.sh/uv/install.ps1 | iex"
)
if not exist "%UV%" (
  echo.
  echo  No he podido descargar lo necesario. Comprueba internet y vuelve a probar.
  goto fallo
)

"%UV%" sync --quiet --no-dev --python 3.13 --project agente
if errorlevel 1 (
  echo.
  echo  La instalacion no ha terminado bien. Vuelve a abrir INICIAR para seguir.
  goto fallo
)

"%UV%" run --quiet --no-sync --project agente python -m farol %*
if errorlevel 1 goto fallo
exit /b 0

:fallo
echo.
echo  Si no se arregla, haz una foto de esta ventana y mandala al chat.
echo.
pause
exit /b 1
