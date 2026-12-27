import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def mkzip(path, files):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for n, c in files.items():
            z.writestr(n, c if isinstance(c, str) else json.dumps(c))


def mf(uid, name, ver, deps=None, cp=None):
    d = {"Name": name, "UniqueID": uid, "Version": ver}
    if deps:
        d["Dependencies"] = deps
    if cp:
        d["ContentPackFor"] = {"UniqueID": cp}
    return d


def cp_content(*targets):
    return {"Format": "2.0.0", "Changes": [{"Action": "Load", "Target": t, "FromFile": "a.png"} for t in targets]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["SDVPACK_HOME"] = str(self.tmp / "home")
        (self.tmp / "home").mkdir()
        shutil.copytree(ROOT / "modpack", self.tmp / "home" / "modpack")
        self.game = self.tmp / "game"
        self.game.mkdir()
        (self.game / "Stardew Valley.dll").touch()
        (self.game / "StardewModdingAPI").touch()
        self.prep = self.tmp / "prep"
        self.prep.mkdir()
        import importlib
        from sdvpack import core
        self.core = importlib.reload(core)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, name, nexus_id, files, ver="1-0"):
        mkzip(self.prep / f"{name}-{nexus_id}-{ver}-1700000000.zip", files)

    def base_zips(self):
        self.put("Content Patcher", 1915, {"ContentPatcher/manifest.json": mf("Pathoschild.ContentPatcher", "Content Patcher", "2.0.0"),
                                           "ContentPatcher/ContentPatcher.dll": "x"})
        self.put("BaZhua", 20236, {"[CP] BaZhua/manifest.json": mf("BaZhua.Portraits", "BaZhua", "1.0.0", cp="Pathoschild.ContentPatcher"),
                                   "[CP] BaZhua/content.json": cp_content("Portraits/Abigail", "Portraits/Abigail_Winter", "Portraits/Sam")})


class Tests(Base):
    def test_missing_zip_blocks(self):
        r = self.core.precheck(self.game, self.prep, ["content-patcher"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["items"][0]["status"], "need_zip")

    def test_install_idempotent_and_no_nesting(self):
        self.base_zips()
        r = self.core.precheck(self.game, self.prep, ["content-patcher", "bazhua"])
        self.assertTrue(r["ok"], r["errors"])
        res = self.core.install(self.game, r["plan"])
        self.assertEqual(len(res["installed"]), 2)
        self.assertTrue((self.game / "Mods" / "ContentPatcher" / "manifest.json").exists())
        self.assertFalse((self.game / "Mods" / "ContentPatcher" / "ContentPatcher" / "manifest.json").exists())
        r2 = self.core.precheck(self.game, self.prep, ["content-patcher", "bazhua"])
        self.assertTrue(all(i["status"] == "installed" for i in r2["items"]))
        self.assertTrue(self.prep.joinpath("Content Patcher-1915-1-0-1700000000.zip").exists())  # 원본 보존

    def test_missing_dependency(self):
        self.put("BaZhua", 20236, {"[CP] B/manifest.json": mf("B.P", "B", "1.0", deps=[{"UniqueID": "Pathoschild.ContentPatcher"}])})
        r = self.core.precheck(self.game, self.prep, ["bazhua"])
        self.assertFalse(r["ok"])
        self.assertTrue(any("필수 선행 모드 누락" in e for e in r["errors"]))

    def test_excluded_dep_exception_message(self):
        self.put("BaZhua", 20236, {"B/manifest.json": mf("B.P", "B", "1.0", deps=[{"UniqueID": "spacechase0.SpaceCore"}])})
        r = self.core.precheck(self.game, self.prep, ["bazhua"])
        self.assertTrue(any("예외 설치" in e for e in r["errors"]))

    def test_portrait_overlap_detected_and_allowed(self):
        self.base_zips()
        self.put("hjwhuhu Abigail", 34596, {"[CP] hj/manifest.json": mf("hj.Abigail", "hj", "1.0", cp="Pathoschild.ContentPatcher"),
                                            "[CP] hj/content.json": cp_content("Portraits/Abigail")})
        ids = ["content-patcher", "bazhua", "hj-abigail"]
        r = self.core.precheck(self.game, self.prep, ids)
        self.assertFalse(r["ok"])
        self.assertEqual([o["npc"] for o in r["portrait_overlaps"]], ["Abigail"])
        self.assertIn("우선", r["portrait_overlaps"][0]["suggestion"])
        self.assertTrue(self.core.precheck(self.game, self.prep, ids, allow_conflicts=True)["ok"])

    def test_include_and_dynamic_targets(self):
        self.put("BaZhua", 20236, {
            "[CP] B/manifest.json": mf("B.P", "B", "1.0", cp="Pathoschild.ContentPatcher"),
            "[CP] B/content.json": {"Changes": [{"Action": "Include", "FromFile": "p.json"},
                                                {"Action": "Load", "Target": "Portraits/{{Name}}", "FromFile": "x"}]},
            "[CP] B/p.json": cp_content("Portraits/Leah")})
        npcs, dyn = self.core.portraits_of_zip(next(self.prep.glob("*.zip")), "[CP] B")
        self.assertEqual(npcs, {"Leah"})
        self.assertTrue(dyn)

    def test_rollback_on_bad_manifest(self):
        self.base_zips()
        r = self.core.precheck(self.game, self.prep, ["content-patcher"])
        self.core.install(self.game, r["plan"])
        cfg = self.game / "Mods" / "ContentPatcher" / "config.json"
        cfg.write_text('{"mine":1}')
        # 새 버전 zip: 설치 중 manifest UID 가 달라지도록 plan 을 조작
        plan = self.core.precheck(self.game, self.prep, ["content-patcher", "bazhua"])["plan"]
        plan[1]["roots"][0] = ("WRONG.UID",) + tuple(plan[1]["roots"][0][1:])
        with self.assertRaises(self.core.InstallError):
            self.core.install(self.game, plan)
        self.assertEqual(cfg.read_text(), '{"mine":1}')
        self.assertFalse((self.game / "Mods" / "[CP] BaZhua").exists())

    def test_update_preserves_config_and_moves_old(self):
        self.base_zips()
        self.core.install(self.game, self.core.precheck(self.game, self.prep, ["content-patcher"])["plan"])
        (self.game / "Mods" / "ContentPatcher" / "config.json").write_text('{"keep":true}')
        for p in self.prep.glob("*.zip"):
            p.unlink()
        self.put("Content Patcher", 1915, {"ContentPatcher/manifest.json": mf("Pathoschild.ContentPatcher", "Content Patcher", "2.1.0"),
                                           "ContentPatcher/ContentPatcher.dll": "y"}, ver="2-1")
        r = self.core.precheck(self.game, self.prep, ["content-patcher"])
        self.assertEqual(r["items"][0]["status"], "update")
        self.core.install(self.game, r["plan"])
        self.assertEqual((self.game / "Mods" / "ContentPatcher" / "config.json").read_text(), '{"keep":true}')
        self.assertEqual(self.core.scan_installed(self.game / "Mods")["Pathoschild.ContentPatcher"][0]["version"], "2.1.0")
        self.assertTrue(list((self.tmp / "home" / "data" / "work").glob("*/replaced/ContentPatcher")))  # 삭제가 아니라 이동

    def test_lock_verify_multiplayer(self):
        self.base_zips()
        self.core.install(self.game, self.core.precheck(self.game, self.prep, ["content-patcher", "bazhua"])["plan"])
        lock = self.core.make_lock(self.game)
        self.assertTrue(self.core.verify_against_lock(self.game)["ok"])
        # 친구 PC: 같은 zip 으로 설치 → 지문 동일 (config 달라도 무관)
        friend = self.tmp / "friend"
        friend.mkdir()
        (friend / "Stardew Valley.dll").touch()
        (friend / "StardewModdingAPI").touch()
        self.core.install(friend, self.core.precheck(friend, self.prep, ["content-patcher", "bazhua"])["plan"])
        (friend / "Mods" / "ContentPatcher" / "config.json").write_text('{"x":1}')
        v = self.core.verify_against_lock(friend)
        self.assertTrue(v["ok"], v)
        self.assertEqual(v["fingerprint"], lock["fingerprint"])
        # 파일 한 개만 달라도 불일치, 추가 모드도 탐지
        (friend / "Mods" / "ContentPatcher" / "ContentPatcher.dll").write_text("tampered")
        mkzip(friend / "Mods" / "Extra" / "x.zip", {})
        (friend / "Mods" / "Extra" / "manifest.json").write_text(json.dumps(mf("E.x", "Extra", "1.0")))
        v = self.core.verify_against_lock(friend)
        self.assertFalse(v["ok"])
        types = {p["type"] for p in v["problems"]}
        self.assertEqual(types, {"files", "extra"})

    def test_version_pin_mismatch(self):
        self.base_zips()
        self.core.install(self.game, self.core.precheck(self.game, self.prep, ["content-patcher"])["plan"])
        self.core.make_lock(self.game)
        for p in self.prep.glob("*.zip"):
            p.unlink()
        self.put("Content Patcher", 1915, {"ContentPatcher/manifest.json": mf("Pathoschild.ContentPatcher", "Content Patcher", "9.9.9")}, ver="9-9")
        r = self.core.precheck(self.game, self.prep, ["content-patcher"])
        self.assertEqual(r["items"][0]["status"], "version_mismatch")
        self.assertFalse(r["ok"])

    def test_backup_restore(self):
        self.base_zips()
        (self.game / "Mods" / "Old").mkdir(parents=True)
        (self.game / "Mods" / "Old" / "manifest.json").write_text(json.dumps(mf("O.ld", "Old", "1.0")))
        self.core.install(self.game, self.core.precheck(self.game, self.prep, ["content-patcher"])["plan"])
        b = self.core.list_backups()
        self.assertEqual(len(b), 1)
        self.core.restore_backup(self.game, b[0])
        self.assertTrue((self.game / "Mods" / "Old").exists())
        self.assertFalse((self.game / "Mods" / "ContentPatcher").exists())

    def test_loose_manifest_and_zip_slip(self):
        m = self.core.parse_manifest(b'\xef\xbb\xbf{ // c\n "UniqueID": "a.b", /* x */ "Version": "1.0", }')
        self.assertEqual(m["UniqueID"], "a.b")
        mkzip(self.prep / "Evil-1-1-1700000000.zip", {"../evil/manifest.json": mf("e.v", "Evil", "1")})
        self.assertTrue(self.core.inspect_zip(self.prep / "Evil-1-1-1700000000.zip")["error"])

    def test_versions(self):
        c = self.core.ver_cmp
        self.assertEqual(c("1.6.15", "1.6.15"), 0)
        self.assertTrue(c("1.6.15", "1.6.14") > 0)
        self.assertTrue(c("2.0.0-beta", "2.0.0") < 0)


class SyncTests(Base):
    def serve(self, files):
        import functools
        import threading
        from http.server import HTTPServer, SimpleHTTPRequestHandler
        root = self.tmp / "srv"
        for name, content in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(json.dumps(content), encoding="utf-8")
        h = functools.partial(SimpleHTTPRequestHandler, directory=str(root))
        h.log_message = lambda *a: None
        srv = HTTPServer(("127.0.0.1", 0), h)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        (self.tmp / "home" / "modpack" / "sync.json").write_text(json.dumps({"base_url": base}))
        return base

    def test_sync_overrides_bundled_and_host_mode_ignores(self):
        remote = {"name": "REMOTE", "mods": [{"id": "x", "name": "X", "category": "c", "nexus_id": 1}], "shared_configs": ["a.b.json"]}
        self.serve({"modpack.json": remote, "modpack.lock.json": {"created": "t", "mods": [], "fingerprint": "F"},
                    "shared_configs/a.b.json": {"k": 1}})
        r = self.core.sync_remote()
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(self.core.load_pack()["name"], "REMOTE")
        self.assertEqual(self.core.load_lock()["fingerprint"], "F")
        self.assertEqual(json.loads(self.core.shared_config_path("a.b").read_text()), {"k": 1})
        cfg = self.core.load_config()
        cfg["host_mode"] = True
        self.core.save_config(cfg)
        self.assertEqual(self.core.sync_remote()["status"], "host")
        self.assertNotEqual(self.core.load_pack()["name"], "REMOTE")  # 호스트는 로컬 파일 사용

    def test_sync_offline_keeps_cache_and_bad_json_rejected(self):
        self.serve({"modpack.json": {"name": "R1", "mods": []}})
        self.assertEqual(self.core.sync_remote()["status"], "ok")
        (self.tmp / "home" / "modpack" / "sync.json").write_text(json.dumps({"base_url": "http://127.0.0.1:1"}))
        r = self.core.sync_remote()
        self.assertEqual(r["status"], "offline")
        self.assertEqual(self.core.load_pack()["name"], "R1")     # 이전 캐시 유지
        self.serve({"modpack.json": {"name": "bad"}})              # mods 없음 → 거부
        self.assertEqual(self.core.sync_remote()["status"], "offline")
        self.assertEqual(self.core.load_pack()["name"], "R1")

    def test_no_sync_json_uses_bundled(self):
        (self.tmp / "home" / "modpack" / "sync.json").unlink()
        self.assertEqual(self.core.sync_remote()["status"], "off")
        self.assertTrue(self.core.load_pack()["mods"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
