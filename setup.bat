@echo off
rem Set up Verba to run from source (run once, and again after an update). See scripts\setup.ps1 for details.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1"
pause
