"""SDV ModPack 핵심 로직 (표준 라이브러리만 사용, Windows/macOS/Linux 공통).

원칙
- 사용자의 원본 ZIP 은 읽기만 한다 (수정/삭제 없음).
- 기존 모드는 삭제하지 않는다. 교체/격리 대상은 data/ 아래로 '이동'만 한다.
- 모든 변경 전 Mods 폴더 전체를 백업한다.
"""
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

SYSTEM = platform.system()  # Windows / Darwin / Linux
UA = "sdvpack/1.0"
GAME_MARKERS = ["Stardew Valley.dll", "Stardew Valley.exe", "StardewValley.exe",
                "StardewValley", "Stardew Valley"]
VOLATILE_DIRS = {"data", "logs", ".git", "__macosx"}  # 지문 계산에서 제외
VOLATILE_FILES = {"config.json"}


# ============================================================ 경로/설정
def base_dir():
    """exe(앱) 옆의 작업 폴더. modpack/, data/ 가 여기에 생긴다."""
    if os.environ.get("SDVPACK_HOME"):
        return Path(os.environ["SDVPACK_HOME"])
    if getattr(sys, "frozen", False):
        p = Path(sys.executable).resolve()
        for parent in p.parents:           # macOS: Foo.app/Contents/MacOS/foo
            if parent.suffix == ".app":
                return parent.parent
        return p.parent
    return Path(__file__).resolve().parent.parent


def data_dir():
    d = base_dir() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def modpack_dir():
    return base_dir() / "modpack"


def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default


def save_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def load_config():
    return load_json(data_dir() / "config.json", {}) or {}


def save_config(cfg):
    save_json(data_dir() / "config.json", cfg)


def remote_dir():
    return data_dir() / "remote"


def host_mode():
    return bool(load_config().get("host_mode"))


def _pick(name):
    """친구 모드: 동기화로 받은 파일 우선. 호스트 모드: 로컬 modpack/ 만 사용."""
    local = modpack_dir() / name
    remote = remote_dir() / name
    if not host_mode() and remote.exists():
        return remote
    return local


def load_pack():
    path = _pick("modpack.json")
    pack = load_json(path)
    if pack is None:
        raise FileNotFoundError(f"modpack.json 을 찾을 수 없습니다: {path}")
    return pack


def load_lock():
    return load_json(_pick("modpack.lock.json"))


def shared_config_path(uid):
    p = _pick(f"shared_configs/{uid}.json")
    return p


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def sync_remote():
    """GitHub 등에 올려둔 모드 목록/잠금 파일을 받아 data/remote 에 저장.
    실패하면 이전에 받아둔 파일(또는 번들된 파일)을 그대로 쓴다."""
    if host_mode():
        return {"status": "host", "message": "호스트 모드: 동기화하지 않고 내 modpack 폴더를 사용합니다"}
    cfg = load_json(modpack_dir() / "sync.json", {}) or {}
    base = (cfg.get("base_url") or "").rstrip("/")
    if not base:
        return {"status": "off", "message": "동기화 주소가 없어 번들된 목록을 사용합니다"}
    try:
        pack_raw = _fetch(base + "/modpack.json")
        pack = json.loads(pack_raw.decode("utf-8-sig"))
        if not isinstance(pack.get("mods"), list):
            raise ValueError("modpack.json 형식이 올바르지 않습니다")
        files = {"modpack.json": pack_raw}
        try:
            lock_raw = _fetch(base + "/modpack.lock.json")
            json.loads(lock_raw.decode("utf-8-sig"))
            files["modpack.lock.json"] = lock_raw
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        for name in pack.get("shared_configs", []):
            if not re.fullmatch(r"[\w.\- ]+\.json", name):
                continue
            raw = _fetch(f"{base}/shared_configs/{urllib.request.quote(name)}")
            json.loads(raw.decode("utf-8-sig"))
            files[f"shared_configs/{name}"] = raw
    except Exception as e:  # 오프라인/404 등
        have = (remote_dir() / "modpack.json").exists()
        return {"status": "offline",
                "message": f"동기화 실패({type(e).__name__}) — " + ("이전에 받은 목록을 사용합니다" if have else "번들된 목록을 사용합니다")}
    d = remote_dir()
    tmp = d.parent / "remote.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    for name, raw in files.items():
        t = tmp / name
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_bytes(raw)
    if d.exists():
        shutil.rmtree(d)  # 앱이 직접 받은 캐시이므로 교체해도 안전 (사용자 파일 아님)
    tmp.rename(d)
    lock = json.loads(files["modpack.lock.json"]) if "modpack.lock.json" in files else None
    return {"status": "ok", "message": "최신 모드 목록을 받았습니다", "lock_created": (lock or {}).get("created"),
            "mods": len(pack["mods"]), "lock_mods": len((lock or {}).get("mods", []))}


# ============================================================ 버전
def parse_ver(s):
    s = str(s or "0").strip().lstrip("vV")
    main, _, pre = s.partition("-")
    nums = [int(x) for x in re.findall(r"\d+", main)] or [0]
    while len(nums) < 3:
        nums.append(0)
    # 정식(1) > 프리릴리스(0)
    return (tuple(nums), 0 if pre else 1, pre)


def ver_cmp(a, b):
    pa, pb = parse_ver(a), parse_ver(b)
    return (pa > pb) - (pa < pb)


# ============================================================ manifest (SMAPI 는 주석/후행 쉼표 허용)
def loose_json(text):
    text = text.lstrip("\ufeff")
    out, i, n, in_str, esc = [], 0, len(text), False, False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif c == "/" and text[i:i + 2] == "//":
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif c == "/" and text[i:i + 2] == "/*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(c)
        i += 1
    cleaned = re.sub(r",(\s*[}\]])", r"\1", "".join(out))
    return json.loads(cleaned)


def parse_manifest(raw):
    try:
        m = loose_json(raw.decode("utf-8-sig", errors="replace") if isinstance(raw, bytes) else raw)
    except Exception:
        return None
    if not isinstance(m, dict) or not m.get("UniqueID"):
        return None
    return m


# ============================================================ 게임/SMAPI 탐지
def is_game_dir(p):
    p = Path(p)
    return p.is_dir() and any((p / m).exists() for m in GAME_MARKERS)


def normalize_game_dir(p):
    """Mac 은 Contents/MacOS 가 실제 위치. 사용자가 상위 폴더를 줘도 보정."""
    p = Path(p)
    mac = p / "Contents" / "MacOS"
    if is_game_dir(mac):
        return mac
    return p


def _steam_roots():
    roots = []
    if SYSTEM == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
        except Exception:
            pass
        for env in ("ProgramFiles(x86)", "ProgramFiles"):
            if os.environ.get(env):
                roots.append(Path(os.environ[env]) / "Steam")
    elif SYSTEM == "Darwin":
        roots.append(Path.home() / "Library/Application Support/Steam")
    else:
        roots += [Path.home() / ".steam/steam", Path.home() / ".local/share/Steam"]
    return roots


def find_game():
    libs = []
    for root in _steam_roots():
        libs.append(root)
        vdf = root / "steamapps/libraryfolders.vdf"
        if vdf.exists():
            for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(errors="ignore")):
                libs.append(Path(m.group(1).replace("\\\\", "\\")))
    for lib in libs:
        g = normalize_game_dir(lib / "steamapps/common/Stardew Valley")
        if is_game_dir(g):
            return g
    return None


def smapi_installed(game):
    return any((Path(game) / n).exists() for n in ("StardewModdingAPI", "StardewModdingAPI.exe"))


def log_dir():
    if SYSTEM == "Windows":
        return Path(os.environ.get("APPDATA", str(Path.home()))) / "StardewValley" / "ErrorLogs"
    return Path.home() / ".config" / "StardewValley" / "ErrorLogs"


def read_env_versions():
    """SMAPI/게임 버전은 SMAPI 가 남긴 마지막 로그의 첫 줄에서만 안정적으로 알 수 있다."""
    log = log_dir() / "SMAPI-latest.txt"
    info = {"smapi": None, "game": None, "source": None}
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for _ in range(10):
                line = f.readline()
                m = re.search(r"SMAPI\s+([\d.]+(?:-[\w.]+)?)\s+with Stardew Valley\s+([\d.]+)", line)
                if m:
                    info.update(smapi=m.group(1), game=m.group(2), source=str(log))
                    break
    except OSError:
        pass
    return info


# ============================================================ ZIP / 폴더 읽기
NEXUS_RE = re.compile(r"^(?P<name>.+?)-(?P<id>\d+)-(?P<ver>\d+(?:-\w+)*)-(?P<ts>\d{9,})\.zip$", re.I)


def zip_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_name(n):
    p = Path(n)
    return not (n.startswith(("/", "\\")) or ".." in p.parts or re.match(r"^[A-Za-z]:", n))


def inspect_zip(path):
    """zip 안의 SMAPI 모드 목록. 파일은 건드리지 않고 읽기만 한다."""
    path = Path(path)
    m = NEXUS_RE.match(path.name)
    info = {"path": str(path), "file": path.name, "nexus_id": int(m["id"]) if m else None,
            "mods": [], "error": None}
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if _safe_name(n)]
            if len(names) != len(z.namelist()):
                info["error"] = "zip 안에 안전하지 않은 경로가 있습니다"
                return info
            manifests = [n for n in names if n.lower().endswith("manifest.json")
                         and Path(n).name.lower() == "manifest.json" and "__macosx" not in n.lower()]
            dirs = [str(Path(n).parent).replace("\\", "/") for n in manifests]
            dirs = [("" if d == "." else d) for d in dirs]
            roots = [d for d in dirs if not any(o != d and (o == "" or d.startswith(o + "/")) for o in dirs)]
            for n, d in zip(manifests, dirs):
                if d not in roots:
                    continue
                mf = parse_manifest(z.read(n))
                if mf:
                    info["mods"].append({
                        "uid": mf["UniqueID"], "name": mf.get("Name", mf["UniqueID"]),
                        "version": str(mf.get("Version", "0")), "root": d,
                        "deps": [x for x in (mf.get("Dependencies") or []) if isinstance(x, dict)],
                        "min_api": mf.get("MinimumApiVersion"),
                        "content_pack_for": (mf.get("ContentPackFor") or {}).get("UniqueID"),
                    })
            if not info["mods"]:
                info["error"] = "SMAPI 모드가 아닙니다 (manifest.json 없음)"
    except zipfile.BadZipFile:
        info["error"] = "손상된 zip 파일입니다"
    except OSError as e:
        info["error"] = str(e)
    return info


def scan_zips(prep):
    prep = Path(prep)
    out = []
    if prep.is_dir():
        for p in sorted(prep.rglob("*.zip")):
            if p.is_file() and "manual_downloads_done" not in p.parts:
                out.append(inspect_zip(p))
    return out


def scan_installed(mods_dir):
    """Mods 폴더의 설치된 모드: uid -> [{path, version, name, deps...}]"""
    res = {}
    mods_dir = Path(mods_dir)
    if not mods_dir.is_dir():
        return res
    for mf in mods_dir.rglob("manifest.json"):
        d = parse_manifest(mf.read_bytes())
        if d:
            res.setdefault(d["UniqueID"], []).append({
                "path": mf.parent, "version": str(d.get("Version", "0")), "name": d.get("Name", ""),
                "deps": [x for x in (d.get("Dependencies") or []) if isinstance(x, dict)],
                "min_api": d.get("MinimumApiVersion"),
            })
    return res


# ============================================================ 초상화(Content Patcher) 대상 분석
PORTRAIT_RE = re.compile(r"Portraits/([^,/{}\s\"]+)", re.I)


def _npc_from_target(name):
    base = name.split("_")[0]
    return base


def _cp_targets(read, root, fname="content.json", seen=None, depth=0):
    """content.json (+Include) 에서 Portraits/<NPC> 대상 NPC 와 동적 대상 여부를 수집."""
    seen = seen if seen is not None else set()
    npcs, dynamic = set(), False
    key = (root, fname)
    if key in seen or depth > 6:
        return npcs, dynamic
    seen.add(key)
    raw = read(f"{root}/{fname}" if root else fname)
    if raw is None:
        return npcs, dynamic
    try:
        data = loose_json(raw.decode("utf-8-sig", errors="replace"))
    except Exception:
        return npcs, True
    for ch in (data.get("Changes") or []) if isinstance(data, dict) else []:
        if not isinstance(ch, dict):
            continue
        tgt = str(ch.get("Target", ""))
        for m in PORTRAIT_RE.finditer(tgt):
            npcs.add(_npc_from_target(m.group(1)))
        if "Portraits" in tgt and "{{" in tgt and not PORTRAIT_RE.search(tgt):
            dynamic = True
        if str(ch.get("Action", "")).lower() == "include":
            ff = str(ch.get("FromFile", ""))
            if "{{" in ff:
                dynamic = True
            else:
                n2, d2 = _cp_targets(read, root, ff.replace("\\", "/"), seen, depth + 1)
                npcs |= n2
                dynamic |= d2
    return npcs, dynamic


def portraits_of_zip(zip_path, root):
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())

        def read(rel):
            return z.read(rel) if rel in names else None
        return _cp_targets(read, root)


def portraits_of_dir(folder):
    folder = Path(folder)

    def read(rel):
        p = folder / rel
        return p.read_bytes() if p.is_file() else None
    return _cp_targets(read, "")


# ============================================================ 지문 / 잠금
def tree_hash(folder):
    """모드 폴더 내용 해시. 설정/데이터/로그는 제외해 사용자별 차이가 지문에 섞이지 않게 한다."""
    folder = Path(folder)
    h = hashlib.sha256()
    entries = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(folder)
        parts = [x.lower() for x in rel.parts]
        if parts[0] in VOLATILE_DIRS or parts[-1] in VOLATILE_FILES or parts[-1].endswith(".log"):
            continue
        fh = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                fh.update(chunk)
        entries.append(f"{'/'.join(rel.parts)}\0{fh.hexdigest()}")
    for e in entries:
        h.update(e.encode("utf-8") + b"\n")
    return h.hexdigest()


def snapshot(mods_dir):
    items = []
    for uid, lst in sorted(scan_installed(mods_dir).items()):
        for it in lst:
            items.append({"unique_id": uid, "name": it["name"], "version": it["version"],
                          "folder": Path(it["path"]).name, "tree_sha256": tree_hash(it["path"])})
    return items


def fingerprint(items):
    h = hashlib.sha256()
    for it in sorted(items, key=lambda x: (x["unique_id"], x["folder"])):
        h.update(f"{it['unique_id']}|{it['version']}|{it['tree_sha256']}\n".encode())
    return h.hexdigest()[:16].upper()


def make_lock(game):
    items = snapshot(Path(game) / "Mods")
    env = read_env_versions()
    lock = {"created": time.strftime("%Y-%m-%d %H:%M:%S"), "smapi": env["smapi"], "game": env["game"],
            "fingerprint": fingerprint(items), "mods": items}
    save_json(modpack_dir() / "modpack.lock.json", lock)
    return lock


def verify_against_lock(game, lock=None):
    lock = lock or load_lock()
    if not lock:
        return {"ok": False, "error": "modpack.lock.json 이 없습니다. 기준 PC에서 '잠금 파일 만들기'를 먼저 실행하세요."}
    items = snapshot(Path(game) / "Mods")
    have = {(i["unique_id"], i["folder"]): i for i in items}
    want = {(i["unique_id"], i["folder"]): i for i in lock["mods"]}
    problems = []
    for k, w in want.items():
        h = have.get(k)
        if not h:
            problems.append({"type": "missing", "id": k[0], "msg": f"{w['name']} {w['version']} 없음"})
        elif h["version"] != w["version"]:
            problems.append({"type": "version", "id": k[0],
                             "msg": f"{w['name']}: 버전 {h['version']} (기준 {w['version']})"})
        elif h["tree_sha256"] != w["tree_sha256"]:
            problems.append({"type": "files", "id": k[0],
                             "msg": f"{w['name']} {w['version']}: 파일 내용이 기준과 다름"})
    for k, h in have.items():
        if k not in want:
            problems.append({"type": "extra", "id": k[0], "msg": f"기준에 없는 모드: {h['name']} {h['version']}"})
    env = read_env_versions()
    for key, label in (("smapi", "SMAPI"), ("game", "게임")):
        if lock.get(key) and env.get(key) and lock[key] != env[key]:
            problems.append({"type": "env", "id": key, "msg": f"{label} 버전 {env[key]} (기준 {lock[key]})"})
    mine = fingerprint(items)
    return {"ok": not problems and mine == lock["fingerprint"], "fingerprint": mine,
            "expected": lock["fingerprint"], "problems": problems,
            "env_checked": bool(env["smapi"])}


# ============================================================ 설치 전 검사
def _ver_ok(have, need):
    return need is None or ver_cmp(have, need) >= 0


def precheck(game, prep, selected_ids, allow_conflicts=False):
    pack = load_pack()
    lock = load_lock()
    mods_dir = Path(game) / "Mods"
    zips = scan_zips(prep)
    installed = scan_installed(mods_dir)
    env = read_env_versions()
    lock_ver = {m["unique_id"]: m["version"] for m in (lock or {}).get("mods", [])}
    by_id = {m["id"]: m for m in pack["mods"]}
    selected = [by_id[i] for i in selected_ids if i in by_id]

    result = {"items": [], "errors": [], "warnings": [], "plan": [], "portrait_overlaps": [],
              "env": env, "smapi_installed": smapi_installed(game)}
    if not result["smapi_installed"]:
        result["errors"].append("SMAPI 가 설치되어 있지 않습니다.")

    # 각 선택 모드에 맞는 zip 매칭
    planned_uids = {}      # uid -> (version, source)
    plan = []
    for m in selected:
        cands = []
        for z in zips:
            if z["error"]:
                continue
            hit = (m.get("nexus_id") and z["nexus_id"] == m["nexus_id"]) or \
                  (m.get("unique_id") and any(x["uid"] == m["unique_id"] for x in z["mods"]))
            if hit:
                cands.append(z)
        item = {"id": m["id"], "name": m["name"], "category": m["category"], "status": "ok",
                "messages": [], "zip": None, "version": None}
        if not cands:
            item["status"] = "need_zip"
            item["messages"].append(f"ZIP 없음 — 공식 페이지에서 받아 준비 폴더에 넣어주세요 ({m.get('page', '')})")
            if m.get("file_hint"):
                item["messages"].append(f"받을 파일: {m['file_hint']}")
        else:
            def zver(z):
                return max((x["version"] for x in z["mods"]), key=parse_ver)
            first_uid = cands[0]["mods"][0]["uid"]
            pinned = lock_ver.get(first_uid)
            exact = [z for z in cands if pinned and any(x["version"] == pinned for x in z["mods"])]
            if lock and pinned and not exact:
                best = max(cands, key=lambda z: parse_ver(zver(z)))
                item["status"] = "version_mismatch"
                item["messages"].append(f"잠금 파일은 {pinned} 버전을 요구하지만 ZIP 은 {zver(best)} 입니다")
                z = best
            else:
                z = exact[0] if exact else max(cands, key=lambda z: parse_ver(zver(z)))
            item["zip"], item["version"] = z["path"], zver(z)
            item["zip_sha256"] = zip_sha256(z["path"])
            item["mod_uids"] = [x["uid"] for x in z["mods"]]
            for x in z["mods"]:
                if x["uid"] in planned_uids:
                    result["errors"].append(f"같은 모드({x['name']})가 ZIP 두 곳에서 중복됩니다")
                planned_uids[x["uid"]] = (x["version"], m["id"])
                cur = installed.get(x["uid"])
                if cur:
                    c = cur[0]["version"]
                    if len(cur) > 1:
                        result["errors"].append(f"{x['name']} 가 Mods 에 여러 폴더로 중복 설치돼 있습니다")
                    if ver_cmp(c, x["version"]) == 0:
                        item["status"] = "installed" if item["status"] == "ok" else item["status"]
                    elif ver_cmp(c, x["version"]) < 0:
                        item["status"] = "update" if item["status"] == "ok" else item["status"]
                        item["messages"].append(f"설치된 {c} → {x['version']} 로 교체(기존 폴더는 백업 후 이동)")
                    else:
                        item["messages"].append(f"설치된 {c} 가 ZIP({x['version']}) 보다 최신입니다")
                if x["min_api"] and env["smapi"] and not _ver_ok(env["smapi"], x["min_api"]):
                    item["status"] = "incompat"
                    item["messages"].append(f"SMAPI {x['min_api']} 이상 필요 (현재 {env['smapi']})")
                elif x["min_api"] and not env["smapi"]:
                    item["messages"].append(f"SMAPI {x['min_api']} 이상 필요 — SMAPI 버전 미확인")
            plan.append({"id": m["id"], "name": m["name"], "zip": z["path"], "zip_sha256": item["zip_sha256"],
                         "roots": [(x["uid"], x["name"], x["version"], x["root"]) for x in z["mods"]],
                         "skip": item["status"] == "installed"})
        if m.get("min_game"):
            if env["game"] and ver_cmp(env["game"], m["min_game"]) < 0:
                item["status"] = "incompat"
                item["messages"].append(f"게임 {m['min_game']} 이상 필요 (현재 {env['game']})")
            elif not env["game"]:
                item["messages"].append(f"게임 {m['min_game']} 이상 필요 — 게임 버전 미확인(SMAPI 한 번 실행 후 확인)")
        if m.get("check"):
            if item["status"] in ("ok", "update"):
                item["status"] = "check"
            item["messages"].append(m["check"])
        result["items"].append(item)

    # 필수 선행 모드: 설치될 것 + 이미 설치된 것으로 충족되는지
    have = {u: v[0]["version"] for u, v in installed.items()}
    have.update({u: v for u, (v, _) in planned_uids.items()})
    excluded_ids = {e.lower() for ex in pack.get("excluded", []) for e in ex.get("unique_ids", [])}
    excluded_names = {ex["name"].lower() for ex in pack.get("excluded", [])}
    for z in zips:
        for x in z["mods"]:
            if x["uid"] not in planned_uids:
                continue
            for d in x["deps"]:
                if not d.get("IsRequired", True) and "IsRequired" in d:
                    continue
                du = d.get("UniqueID")
                if not du or du == "SMAPI":
                    continue
                if du not in have:
                    tag = " (제외 목록 모드지만 필수 요구라 예외 설치 필요)" if du.lower() in excluded_ids else ""
                    result["errors"].append(f"필수 선행 모드 누락: {x['name']} → {du}{tag}")
                    _mark(result["items"], planned_uids[x["uid"]][1], "missing_dep", f"선행 모드 누락: {du}")
                elif d.get("MinimumVersion") and not _ver_ok(have[du], d["MinimumVersion"]):
                    result["errors"].append(f"{x['name']} 는 {du} {d['MinimumVersion']} 이상 필요 (현재 {have[du]})")
                    _mark(result["items"], planned_uids[x["uid"]][1], "missing_dep", f"{du} 업데이트 필요")
    # 이미 설치된 모드의 필수 요구도 확인
    for uid, lst in installed.items():
        if uid in planned_uids:
            continue
        for d in lst[0]["deps"]:
            du = d.get("UniqueID")
            if du and du != "SMAPI" and d.get("IsRequired", True) and du not in have:
                result["warnings"].append(f"기존 설치 모드 {lst[0]['name']} 에 필요한 {du} 가 없습니다")

    # 제외 목록(PyTK 등) 이 이미 설치돼 있으면 경고
    for uid, lst in installed.items():
        if uid.lower() in excluded_ids or lst[0]["name"].lower() in excluded_names:
            result["warnings"].append(f"제외 대상 모드가 설치돼 있습니다: {lst[0]['name']}")

    # 초상화 중복
    owners = {}
    dyn = []
    for p in plan:
        for uid, name, ver, root in p["roots"]:
            try:
                npcs, d = portraits_of_zip(p["zip"], root)
            except Exception:
                continue
            for n in npcs:
                owners.setdefault(n, set()).add(p["name"])
            if d:
                dyn.append(p["name"])
    planned_roots = {u for p in plan for (u, *_r) in p["roots"]}
    for uid, lst in installed.items():
        if uid in planned_roots:
            continue
        try:
            npcs, d = portraits_of_dir(lst[0]["path"])
        except Exception:
            continue
        for n in npcs:
            owners.setdefault(n, set()).add(f"{lst[0]['name']} (기존 설치)")
    marriable = {x.lower() for x in pack.get("marriable", [])}
    for npc, who in sorted(owners.items()):
        if len(who) > 1:
            sug = ""
            if npc.lower() in marriable and pack.get("portrait_priority"):
                sug = f"결혼 가능 주민 → 우선: {', '.join(pack['portrait_priority'])}"
            result["portrait_overlaps"].append({"npc": npc, "mods": sorted(who), "suggestion": sug})
    if result["portrait_overlaps"] and not allow_conflicts:
        npcs = ", ".join(o["npc"] for o in result["portrait_overlaps"])
        result["errors"].append(f"초상화 중복: {npcs} — 한쪽 모드를 선택 해제하거나 '충돌 허용'을 체크하세요")
        for it in result["items"]:
            if any(it["name"] in o["mods"] for o in result["portrait_overlaps"]):
                it["status"] = "conflict"
                it["messages"].append("다른 모드와 같은 주민 초상화를 덮어씁니다")
    for n in sorted(set(dyn)):
        result["warnings"].append(f"{n}: 동적 대상(Target) 이 있어 초상화 중복을 완전히 확인하지 못했습니다")

    # 설치 불가 항목
    for it in result["items"]:
        if it["status"] in ("need_zip", "incompat", "version_mismatch"):
            result["errors"].append(f"{it['name']}: {it['messages'][0] if it['messages'] else it['status']}")
    # 경로 길이
    if SYSTEM == "Windows" and len(str(mods_dir)) > 150:
        result["warnings"].append("Mods 경로가 깁니다. Windows 260자 제한에 걸릴 수 있어요.")
    result["plan"] = [p for p in plan]
    result["errors"] = list(dict.fromkeys(result["errors"]))
    result["ok"] = not result["errors"]
    return result


def _mark(items, mod_id, status, msg):
    for it in items:
        if it["id"] == mod_id:
            it["status"] = status
            it["messages"].append(msg)


# ============================================================ 백업 / 설치 / 복구
_TS_USED = set()


def _ts():
    """초 단위 충돌을 피하는 고유 타임스탬프."""
    t = time.strftime("%Y%m%d-%H%M%S")
    cand, n = t, 0
    while cand in _TS_USED:
        n += 1
        cand = f"{t}-{n}"
    _TS_USED.add(cand)
    return cand


def backup_mods(game):
    mods = Path(game) / "Mods"
    dest = data_dir() / "backups" / _ts() / "Mods"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if mods.is_dir():
        shutil.copytree(mods, dest)
    else:
        dest.mkdir()
    return dest.parent


def _extract_root(zpath, root, dest):
    with zipfile.ZipFile(zpath) as z:
        prefix = root + "/" if root else ""
        count = 0
        for info in z.infolist():
            n = info.filename
            if not _safe_name(n) or "__macosx" in n.lower() or info.is_dir():
                continue
            if prefix and not n.startswith(prefix):
                continue
            rel = n[len(prefix):]
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            count += 1
    return count


def install(game, plan, apply_shared_configs=True, quarantine_extras=False, progress=None):
    """트랜잭션 설치. 실패하면 이번 실행에서 바꾼 것을 되돌린다 (삭제 대신 이동)."""
    progress = progress or (lambda *a, **k: None)
    game = Path(game)
    mods = game / "Mods"
    mods.mkdir(exist_ok=True)
    stamp = _ts()
    work = data_dir() / "work" / stamp
    replaced, created, installed = work / "replaced", [], []
    log = []
    todo = [p for p in plan if not p.get("skip")]
    backup = backup_mods(game)
    log.append(f"백업: {backup}")
    progress(0, len(todo), "백업 완료")
    try:
        for i, p in enumerate(todo):
            progress(i, len(todo), f"{p['name']} 설치 중")
            for uid, name, ver, root in p["roots"]:
                stage = work / "stage" / re.sub(r"[^\w.-]", "_", uid)
                stage.mkdir(parents=True, exist_ok=True)
                n = _extract_root(p["zip"], root, stage)
                mf = parse_manifest((stage / "manifest.json").read_bytes()) if (stage / "manifest.json").exists() else None
                if not mf or mf["UniqueID"] != uid:
                    raise RuntimeError(f"{name}: 압축을 푼 manifest.json 이 올바르지 않습니다")
                folder = Path(root).name if root else re.sub(r'[<>:"/\\|?*]', "_", name)
                dest = mods / folder
                for uid_old, lst in scan_installed(mods).items():
                    if uid_old == uid:
                        for old in lst:
                            tgt = replaced / Path(old["path"]).name
                            tgt.parent.mkdir(parents=True, exist_ok=True)
                            if tgt.exists():
                                tgt = replaced / f"{Path(old['path']).name}-{len(list(replaced.iterdir()))}"
                            cfg = Path(old["path"]) / "config.json"
                            cfg_bytes = cfg.read_bytes() if cfg.exists() else None
                            shutil.move(str(old["path"]), str(tgt))
                            log.append(f"기존 {old['path']} → {tgt} (이동)")
                            if cfg_bytes is not None:
                                (stage / "config.json").write_bytes(cfg_bytes)  # 사용자 설정 유지
                if dest.exists():
                    raise RuntimeError(f"{dest} 가 이미 있어 덮어쓰지 않습니다")
                shutil.copytree(stage, dest)
                created.append(dest)
                shared = shared_config_path(uid)
                if apply_shared_configs and shared.exists():
                    shutil.copyfile(shared, dest / "config.json")
                    log.append(f"공유 설정 적용: {uid}")
                installed.append({"unique_id": uid, "name": name, "version": ver, "folder": folder,
                                  "zip": Path(p["zip"]).name, "zip_sha256": p["zip_sha256"]})
                log.append(f"설치: {name} {ver} ({n}개 파일)")
        extras = []
        if quarantine_extras:
            lock = load_lock()
            if lock:
                wanted = {m["unique_id"] for m in lock["mods"]}
                for uid, lst in scan_installed(mods).items():
                    if uid not in wanted and uid != "SMAPI":
                        for it in lst:
                            q = data_dir() / "quarantine" / stamp / Path(it["path"]).name
                            q.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(it["path"]), str(q))
                            extras.append(it["name"])
                            log.append(f"기준에 없는 모드 격리(이동): {it['name']} → {q}")
        progress(len(todo), len(todo), "완료")
    except Exception as e:
        log.append(f"오류: {e} — 되돌리는 중")
        failed = data_dir() / "failed" / stamp
        failed.mkdir(parents=True, exist_ok=True)
        for d in created:
            if d.exists():
                shutil.move(str(d), str(failed / d.name))
        if replaced.exists():
            for old in replaced.iterdir():
                shutil.move(str(old), str(mods / old.name))
        log.append("되돌리기 완료. 백업: " + str(backup))
        _write_log(stamp, log)
        raise InstallError(str(e), log) from e
    snap = snapshot(mods)
    hist = load_json(data_dir() / "install_history.json", []) or []
    hist.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "backup": str(backup), "installed": installed,
                 "fingerprint": fingerprint(snap), "unique_ids": sorted({i["unique_id"] for i in installed})})
    save_json(data_dir() / "install_history.json", hist)
    _write_log(stamp, log)
    return {"installed": installed, "fingerprint": fingerprint(snap), "log": log, "backup": str(backup)}


class InstallError(Exception):
    def __init__(self, msg, log):
        super().__init__(msg)
        self.log = log


def _write_log(stamp, lines):
    p = data_dir() / "logs"
    p.mkdir(exist_ok=True)
    (p / f"install-{stamp}.log").write_text("\n".join(lines), encoding="utf-8")


def list_backups():
    root = data_dir() / "backups"
    return sorted([p.name for p in root.iterdir() if (p / "Mods").is_dir()], reverse=True) if root.is_dir() else []


def restore_backup(game, name):
    src = data_dir() / "backups" / name / "Mods"
    if not src.is_dir():
        raise FileNotFoundError(name)
    mods = Path(game) / "Mods"
    keep = data_dir() / "replaced-by-restore" / _ts()
    keep.mkdir(parents=True, exist_ok=True)
    if mods.exists():
        shutil.move(str(mods), str(keep / "Mods"))
    shutil.copytree(src, mods)
    return str(keep)


# ============================================================ SMAPI 로그 점검
def check_logs():
    log = log_dir() / "SMAPI-latest.txt"
    if not log.exists():
        return {"found": False}
    text = log.read_text(encoding="utf-8", errors="replace").splitlines()
    errs = [l for l in text if " ERROR " in l]
    warns = [l for l in text if " WARN " in l]
    cp = [l for l in errs + warns if "Content Patcher" in l or "ContentPatcher" in l]
    skipped, grab = [], False
    for l in text:
        if "Skipped mods" in l:
            grab = True
            continue
        if grab:
            if l.strip().startswith(("-", "—")) or "because" in l or "requires" in l.lower():
                skipped.append(l.strip())
            elif l.strip() == "" or " TRACE " in l or " DEBUG " in l:
                grab = False
    return {"found": True, "path": str(log), "errors": errs[:50], "warnings": warns[:50],
            "content_patcher": cp[:50], "skipped": skipped[:50], "env": read_env_versions()}


# ============================================================ SMAPI 설치 보조
def install_smapi(game, prep):
    game = Path(game)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        zpath = None
        for p in Path(prep).rglob("SMAPI*.zip"):
            if "installer" in p.name.lower() and "developer" not in p.name.lower():
                zpath = p
                break
        if zpath is None:
            req = urllib.request.Request("https://api.github.com/repos/Pathoschild/SMAPI/releases/latest",
                                         headers={"User-Agent": UA})
            rel = json.load(urllib.request.urlopen(req, timeout=60))
            asset = next((a for a in rel["assets"] if a["name"].endswith("installer.zip")), None)
            if not asset:
                raise RuntimeError("SMAPI 인스톨러를 찾지 못했습니다. https://smapi.io 에서 받아 준비 폴더에 넣어주세요.")
            zpath = tmp / asset["name"]
            with urllib.request.urlopen(urllib.request.Request(asset["browser_download_url"],
                                                               headers={"User-Agent": UA}), timeout=120) as r, open(zpath, "wb") as f:
                shutil.copyfileobj(r, f)
        ex = tmp / "smapi"
        with zipfile.ZipFile(zpath) as z:
            for n in z.namelist():
                if not _safe_name(n):
                    raise RuntimeError("SMAPI zip 에 안전하지 않은 경로가 있습니다")
            z.extractall(ex)
        os_dir = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}[SYSTEM]
        inst = next((p for p in ex.rglob("*") if p.is_file() and p.name in ("SMAPI.Installer", "SMAPI.Installer.exe")
                     and os_dir in [x.lower() for x in p.parts]), None)
        if not inst:
            raise RuntimeError("인스톨러 실행 파일을 찾지 못했습니다. smapi.io 에서 수동 설치해 주세요.")
        if SYSTEM != "Windows":
            inst.chmod(inst.stat().st_mode | stat.S_IXUSR)
        r = subprocess.run([str(inst), "--install", "--no-prompt", "--game-path", str(game)], cwd=str(inst.parent))
        if r.returncode != 0 or not smapi_installed(game):
            raise RuntimeError("SMAPI 설치 확인에 실패했습니다. https://smapi.io 의 수동 설치를 이용해 주세요.")
    return True


def open_path(path):
    path = str(path)
    if SYSTEM == "Windows":
        os.startfile(path)  # noqa
    elif SYSTEM == "Darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
