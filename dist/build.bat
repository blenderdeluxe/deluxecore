@echo off
chcp 65001 >nul
title BlendTrace - compilar
cd /d "%~dp0"

where g++ >nul 2>nul
if not errorlevel 1 (
  echo Compilando con MinGW-w64...
  g++ -O2 -std=c++17 -static -static-libgcc -static-libstdc++ src\blendtrace.cpp -o blendtrace.exe
  goto :fin
)

where cl >nul 2>nul
if not errorlevel 1 (
  echo Compilando con Visual Studio...
  cl /O2 /EHsc /std:c++17 src\blendtrace.cpp /Fe:blendtrace.exe
  goto :fin
)

echo No encontre g++ ni cl.
echo Instala MinGW-w64 o Visual Studio Build Tools.
goto :fin

:fin
echo.
if exist blendtrace.exe echo Listo: blendtrace.exe
pause
