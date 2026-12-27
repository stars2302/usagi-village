"""브라우저 기반 로컬 UI (tkinter 불필요). 127.0.0.1 에만 열리고 토큰으로 보호된다."""
import json
import os
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import core

STATE = {"progress": {"done": 0, "total": 0, "msg": "", "finished": False, "result": None, "error": None}}
TOKEN = secrets.token_urlsafe(24)
HTML = (Path(__file__).parent / "ui.html")


def _cfg_paths():
    cfg = core.load_config()
    pack = core.load_pack()
    game = cfg.get("game_path")
    if not game:
        g = core.find_game()
        game = str(g) if g else ""
    prep = cfg.get("prep_path") or str(Path(pack.get("prep_folder_default", "~")).expanduser())
    return game, prep


PING = {"last": None}


def api_ping(_):
    PING["last"] = time.time()
    return {"ok": True}


def api_state(_):
    game, prep = _cfg_paths()
    pack = core.load_pack()
    ok = bool(game) and core.is_game_dir(game)
    env = core.read_env_versions()
    return {"host_mode": core.host_mode(), "game": game, "game_ok": ok, "prep": prep, "prep_ok": Path(prep).is_dir(),
            "smapi": ok and core.smapi_installed(game), "env": env, "pack": pack,
            "lock": bool(core.load_lock()), "backups": core.list_backups(), "system": core.SYSTEM}


def api_config(b):
    cfg = core.load_config()
    if b.get("game_path") is not None:
        g = core.normalize_game_dir(b["game_path"]) if b["game_path"] else ""
        cfg["game_path"] = str(g)
    if b.get("prep_path") is not None:
        cfg["prep_path"] = b["prep_path"]
    if b.get("host_mode") is not None:
        cfg["host_mode"] = bool(b["host_mode"])
    core.save_config(cfg)
    return api_state(b)


def api_sync(_):
    return core.sync_remote()


def api_precheck(b):
    game, prep = _cfg_paths()
    r = core.precheck(game, prep, b.get("selected", []), b.get("allow_conflicts", False))
    r["fingerprint_note"] = ""
    return r


def api_install(b):
    game, prep = _cfg_paths()
    r = core.precheck(game, prep, b.get("selected", []), b.get("allow_conflicts", False))
    if not r["ok"]:
        return {"error": "사전 검사를 통과하지 못했습니다", "errors": r["errors"]}
    p = STATE["progress"]
    p.update(done=0, total=len(r["plan"]), msg="시작", finished=False, result=None, error=None)

    def run():
        try:
            res = core.install(game, r["plan"], b.get("apply_shared_configs", True),
                               b.get("quarantine_extras", False),
                               lambda d, t, m: p.update(done=d, total=t, msg=m))
            p.update(finished=True, result=res)
        except core.InstallError as e:
            p.update(finished=True, error=str(e), result={"log": e.log})
        except Exception as e:  # noqa
            p.update(finished=True, error=str(e))
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}


def api_progress(_):
    return STATE["progress"]


def api_verify(_):
    game, _p = _cfg_paths()
    return core.verify_against_lock(game)


def api_lock(_):
    game, _p = _cfg_paths()
    lock = core.make_lock(game)
    return {"fingerprint": lock["fingerprint"], "count": len(lock["mods"]), "smapi": lock["smapi"], "game": lock["game"]}


def api_restore(b):
    game, _p = _cfg_paths()
    return {"kept": core.restore_backup(game, b["name"])}


def api_logs(_):
    return core.check_logs()


def api_smapi(_):
    game, prep = _cfg_paths()
    core.install_smapi(game, prep)
    return {"ok": True}


def api_open(b):
    game, prep = _cfg_paths()
    target = {"mods": Path(game) / "Mods", "prep": Path(prep), "data": core.data_dir(),
              "logs": core.data_dir() / "logs"}[b["what"]]
    target.mkdir(parents=True, exist_ok=True)
    core.open_path(target)
    return {"ok": True}


ROUTES = {("POST", "/api/sync"): api_sync, ("GET", "/api/ping"): api_ping, ("GET", "/api/state"): api_state, ("POST", "/api/config"): api_config,
          ("POST", "/api/precheck"): api_precheck, ("POST", "/api/install"): api_install,
          ("GET", "/api/progress"): api_progress, ("POST", "/api/verify"): api_verify,
          ("POST", "/api/lock"): api_lock, ("POST", "/api/restore"): api_restore,
          ("GET", "/api/logs"): api_logs, ("POST", "/api/smapi"): api_smapi, ("POST", "/api/open"): api_open}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        return (self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost"))

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        path = self.path.split("?")[0]
        if path == "/":
            html = HTML.read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
            return self._send(200, html.encode(), "text/html; charset=utf-8")
        self._api("GET", path)

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        self._api("POST", self.path.split("?")[0])

    def _api(self, method, path):
        fn = ROUTES.get((method, path))
        if not fn or self.headers.get("X-Token") != TOKEN:
            return self._send(404 if not fn else 403, {"error": "not found or bad token"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if method == "POST" else {}
            self._send(200, fn(body))
        except Exception as e:  # noqa
            self._send(500, {"error": f"{type(e).__name__}: {e}"})


def serve(open_browser=True, port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"우사기마을 스타듀밸리 실행 중: {url}  (창을 닫아도 이 프로그램을 종료해야 서버가 멈춰요: Ctrl+C)")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    def watchdog():  # 브라우저 탭을 닫으면 서버도 종료 (창 없는 exe/app 용)
        while True:
            time.sleep(5)
            last = PING["last"]
            if last and time.time() - last > 45 and not (STATE["progress"]["total"] and not STATE["progress"]["finished"]):
                os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return url
