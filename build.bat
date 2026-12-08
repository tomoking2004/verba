@echo off
rem Build Verba into a standalone exe. See scripts\build.ps1 for details.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\build.ps1"
pause
