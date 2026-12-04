@echo off
chcp 65001 >nul
title BlendTrace
cd /d "%~dp0"

if "%~1"=="" (
  echo.
  echo   Arrastra un archivo .blend sobre este .bat
  echo   o ejecuta: blendtrace.exe mi_escena.blend mi_render.png
  echo.
  pause
  exit /b 1
)

echo Renderizando "%~nx1" con BlendTrace...
echo.
"%~dp0blendtrace.exe" "%~1" "%~dpn1_blendtrace.png" %2
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
  echo Hubo un error. Codigo: %RC%
  echo Revisa que Blender este instalado en C:\Program Files\Blender Foundation
) else (
  echo Imagen: %~dpn1_blendtrace.png
)
pause
