@echo off
chcp 65001 >nul
title BlendTrace - compilar
cd /d "%~dp0"

where g++ >nul 2>nul
if errorlevel 1 (
  echo No encontre g++.
  echo Instala MinGW-w64 y vuelve a ejecutar este archivo.
  goto :fin
)

echo Compilando motor Vulkan...
g++ -O2 -std=c++17 -static -static-libgcc -static-libstdc++ -Iinclude src\vulkan_render.cpp -L. -lvulkan-1 -o blendtrace.exe
if errorlevel 1 (
  echo Fallo la compilacion del motor Vulkan.
  goto :fin
)

echo Compilando motor CPU de respaldo...
g++ -O2 -std=c++17 -static -static-libgcc -static-libstdc++ src\blendtrace.cpp -o blendtrace_cpu.exe
if errorlevel 1 (
  echo Fallo la compilacion del motor CPU.
  goto :fin
)

echo.
echo Listo: blendtrace.exe y blendtrace_cpu.exe

:fin
pause
