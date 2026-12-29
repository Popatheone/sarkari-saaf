@echo off
title Sarkari Saaf - Parser GUI
cd /d "%~dp0parser"
uv run parse gui
if errorlevel 1 (
  echo.
  echo Failed to start the parser GUI. Make sure uv is installed and synced.
  pause
)
