import argparse
import json
import sys

from . import core


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sdvpack", description="우사기마을 스타듀밸리 모드팩 설치 관리자")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="브라우저 UI 실행 (기본)")
    for name, h in (("verify", "잠금 파일과 비교해 멀티 환경 일치 확인"),
                    ("lock", "현재 Mods 폴더로 잠금 파일/지문 생성 (기준 PC에서)"),
                    ("precheck", "설치 전 검사 결과 출력"), ("logs", "SMAPI 로그 점검")):
        p = sub.add_parser(name, help=h)
        p.add_argument("--game-path")
        p.add_argument("--prep")
    a = ap.parse_args(argv)
    if a.cmd in (None, "gui"):
        from .webui import serve
        serve()
        return 0
    game = core.normalize_game_dir(a.game_path) if a.game_path else core.find_game()
    if not game:
        print("게임 폴더를 찾지 못했습니다. --game-path 로 지정하세요.")
        return 2
    if a.cmd == "lock":
        l = core.make_lock(game)
        print(f"잠금 파일 생성: 모드 {len(l['mods'])}개, 지문 {l['fingerprint']}, SMAPI {l['smapi']}, 게임 {l['game']}")
    elif a.cmd == "verify":
        r = core.verify_against_lock(game)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 1
    elif a.cmd == "precheck":
        pack = core.load_pack()
        ids = [m["id"] for m in pack["mods"] if m.get("default")]
        r = core.precheck(game, a.prep or ".", ids)
        print(json.dumps({k: r[k] for k in ("errors", "warnings", "portrait_overlaps")}, ensure_ascii=False, indent=2))
        return 0 if r["ok"] else 1
    elif a.cmd == "logs":
        print(json.dumps(core.check_logs(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
