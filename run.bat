@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py -3 -m sdvpack & goto end)
where python >nul 2>nul && (python -m sdvpack & goto end)
echo Python 3 이 필요해요: https://www.python.org/downloads/
:end
pause
