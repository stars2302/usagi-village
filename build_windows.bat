@echo off
REM Windows 에서 직접 EXE 빌드 (Python 3.9+ 필요)
py -3 -m pip install pyinstaller
py -3 -m PyInstaller --onefile --noconsole --name UsagiVillage --add-data "sdvpack\ui.html;sdvpack" app.py
mkdir dist\pkg 2>nul
copy dist\UsagiVillage.exe dist\pkg\ >nul
xcopy /E /I /Y modpack dist\pkg\modpack >nul
echo 완료: dist\pkg 폴더를 압축해서 배포하세요.
pause
