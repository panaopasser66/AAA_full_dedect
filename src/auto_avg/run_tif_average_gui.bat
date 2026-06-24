@echo off
cd /d "%~dp0"
python auto_avg_tif_gui.py
if errorlevel 1 pause
