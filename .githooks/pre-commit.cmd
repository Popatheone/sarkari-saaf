@echo off
node scripts\scan-secrets.mjs --staged
if errorlevel 1 exit /b %errorlevel%
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pre-commit.ps1"
exit /b %errorlevel%
