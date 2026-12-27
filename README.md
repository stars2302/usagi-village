# 🐰 우사기마을 스타듀밸리 — 멀티 모드팩 설치 관리자

모드 파일은 **포함하지 않는** 설치 도구입니다. 모드 ZIP 은 각자 Nexus 공식 페이지에서 받아 준비 폴더에 넣고,
이 도구가 **버전·선행 모드·초상화 중복을 검사한 뒤** 설치하고, 멀티 플레이어끼리 **같은 환경인지 지문으로 확인**합니다.

## 쓰는 법 (친구들에게 전달할 내용)

1. `modpack/` 폴더(= `modpack.json`, `modpack.lock.json`, `shared_configs/`)와 실행 파일을 같은 폴더에 둡니다.
2. 앱의 모드 목록에서 **공식 페이지** 링크로 ZIP 을 받아 준비 폴더(기본 `바탕화면/스타듀밸리 모드`)에 넣습니다.
   - **잠금 파일에 적힌 정확한 버전**을 받아야 합니다. 버전이 다르면 설치 전 검사에서 막힙니다.
3. 실행 → ① 게임 경로 → ② 모드 선택 → ③ 설치 전 검사 → ④ 설치 → ⑤ 완료.
4. 완료 화면의 **지문**이 호스트와 같으면 멀티 준비 끝. (`일치 확인` 버튼으로도 확인)
5. 게임은 반드시 **SMAPI 로 실행**하세요 (Windows: `StardewModdingAPI.exe`).
6. 처음 한 번 게임을 켰다 끈 뒤 `SMAPI 로그 점검`을 눌러 오류를 확인하세요.

## 호스트(기준 PC)가 할 일

1. 내 PC에서 모드를 설치하고 게임이 정상 동작하는지 확인합니다.
2. 완료 화면에서 **이 PC를 기준으로 잠금 파일 만들기** → `modpack/modpack.lock.json` 생성.
3. 이 `modpack/` 폴더를 친구들에게 전달합니다 (모드 파일이 아니라 목록·버전·해시만 들어 있어 재배포 문제가 없어요).
4. 모드 설정을 맞추고 싶으면 `modpack/shared_configs/<UniqueID>.json` 으로 넣어두면 설치 시 `config.json` 으로 적용됩니다.

## 무엇을 검사하나

| 항목 | 방식 |
|---|---|
| 선행 모드 | 각 ZIP 의 `manifest.json` `Dependencies` 를 읽어 누락/최소 버전 확인 |
| SMAPI 최소 버전 | `MinimumApiVersion` 과 SMAPI 로그에서 읽은 설치 버전 비교 |
| 게임 최소 버전 | `modpack.json` 의 `min_game` (Nexus 요구사항을 확인해 적는 값) |
| 중복 설치 | 같은 UniqueID 가 Mods 에 둘 이상이거나 ZIP 두 곳에서 겹침 |
| 초상화 중복 | Content Patcher `content.json` (+`Include`) 의 `Portraits/<NPC>` 대상을 읽어 겹치는 NPC 표시 |
| 제외 모드 | PyTK 등은 설치하지 않고, 선택한 모드가 **필수로 요구하면** 예외 안내 |
| 멀티 일치 | 모드별 UniqueID + 버전 + 파일 내용 해시 → 전체 지문. 설정/세이브/로그는 제외 |

## 안전 장치

- 설치 전 `Mods` 전체를 `data/backups/` 로 백업, 앱에서 복원 가능 (복원 시 현재 Mods 는 삭제하지 않고 이동).
- 원본 ZIP 은 읽기만 합니다. 기존 모드는 삭제하지 않고 `data/work/*/replaced/` 로 이동.
- 설치 중 오류가 나면 이번에 바꾼 것을 자동으로 되돌립니다. 이력은 `data/install_history.json`, 로그는 `data/logs/`.
- 업데이트 시 기존 `config.json` 은 유지됩니다 (공유 설정 적용을 켜면 공유 설정이 우선).
- 로컬 서버는 `127.0.0.1` 에만 열리고 실행마다 바뀌는 토큰이 필요합니다.

## 모드 추가/수정

`modpack/modpack.json` 의 `mods` 배열에 항목을 추가하면 앱 재빌드 없이 반영됩니다.

```json
{"id": "my-mod", "name": "표시 이름", "category": "지도 및 정보", "nexus_id": 1234,
 "unique_id": "선택(없어도 됨)", "default": true, "page": "https://www.nexusmods.com/stardewvalley/mods/1234",
 "min_game": "1.6.15", "check": "경고로 보여줄 메모"}
```

ZIP 매칭은 Nexus 파일명(`이름-모드ID-버전-타임스탬프.zip`)의 모드 ID 또는 `unique_id` 로 합니다.
**ZIP 이름을 바꾸지 마세요** (바꿨다면 `unique_id` 를 적어두면 됩니다).

## 빌드

- **GitHub Actions**: 저장소에 올리고 Actions → build → Run workflow. Windows `.exe` 와 macOS `.app` 이 아티팩트로 나옵니다.
- 직접 빌드: Windows 는 `build_windows.bat`, Mac 은 `./build_mac.sh` (각 OS 에서 실행해야 합니다).
- 빌드 없이: Python 3.9+ 만 있으면 `run.bat` / `run.command` 로 바로 실행됩니다.

## 알려진 제한

- 서명되지 않은 앱이라 Windows SmartScreen / macOS Gatekeeper 경고가 뜹니다. Windows: 추가 정보 → 실행. Mac: 앱을 우클릭 → 열기.
- Mac 빌드는 Apple Silicon 기준입니다. Intel Mac 은 `run.command` 를 쓰세요.
- 게임/SMAPI 버전은 SMAPI 를 한 번 실행한 뒤 남는 로그에서 읽습니다. 그 전에는 "미확인"으로 표시됩니다.
- Nexus 파일은 자동 다운로드하지 않습니다 (로그인/약관 우회 금지 원칙).
- 같은 주민 초상화를 두 모드가 덮어쓸 때 어느 쪽이 이길지는 Content Patcher 적용 순서에 달려 있어 사용자가 정할 수 없습니다. 그래서 자동 해결 대신 한쪽을 빼도록 안내합니다.
