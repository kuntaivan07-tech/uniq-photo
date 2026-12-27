@echo off
chcp 65001 >nul
cd /d "%~dp0"
python uniq_photo.py --watch -m strip -s medium --sync-mtime
echo.
pause
