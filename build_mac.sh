#!/usr/bin/env bash
# macOS 에서 직접 .app 빌드 (Python 3.9+ 필요)
set -e
cd "$(dirname "$0")"
python3 -m pip install pyinstaller
python3 -m PyInstaller --windowed --name UsagiVillage --add-data "sdvpack/ui.html:sdvpack" app.py
mkdir -p dist/pkg && cp -R dist/UsagiVillage.app dist/pkg/ && cp -R modpack dist/pkg/modpack
echo "완료: dist/pkg 폴더를 압축해서 배포하세요."
