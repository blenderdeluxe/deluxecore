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

echo Renderizando "%~nx1" con BlendTrace en GPU...
echo.
"%~dp0blendtrace.exe" "%~1" "%~dpn1_blendtrace.png" %2
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" goto :listo

echo.
echo La GPU no pudo renderizar. Reintentando con el motor CPU...
"%~dp0blendtrace_cpu.exe" "%~1" "%~dpn1_blendtrace.png" %2
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" goto :listo

echo.
echo Hubo un error. Codigo: %RC%
echo Revisa que Blender este instalado en C:\Program Files\Blender Foundation
goto :fin

:listo
echo.
echo Imagen: %~dpn1_blendtrace.png

:fin
pause
