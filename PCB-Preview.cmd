@echo off
setlocal
cd /d "%~dp0"
python -B experiments\pcb_live.py --open
if errorlevel 1 pause
