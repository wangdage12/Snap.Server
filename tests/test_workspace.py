import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from unittest.mock import Mock, patch
from zipfile import ZipFile

from bson import ObjectId
from flask import Flask
from PIL import Image

from routes.workspace import expand_legacy_names, legacy_author_label, workspace_bp
from services.image_project import ImageProject, parse_log
from services.workspace_common import Conflict
from services.metadata_service import DEFAULT_SETTINGS, MetadataService
from services.metadata_editor import EXPORT_SECONDS, MetadataEditor
from services.json_merge import merge, parse, encode

FILE = "Genshin/CHS/Weapon.json"
IMAGE = "/static/raw/角色/one.png"
BASE = '[{"Id":1,"Name":"old","Rank":2},{"Id":2,"Name":"two"}]'


def png():
    stream = BytesIO()
    Image.new("RGB", (2, 2)).save(stream, "PNG")
    return stream.getvalue()


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.metadata = MetadataService(self.root)
        self.editor = MetadataEditor(self.metadata)
        self.publish("a", BASE)

    def publish(self, version, text):
        digest = version * 64
        archive = self.metadata.archive_path(digest)
        archive.parent.mkdir(exist_ok=True)
        with ZipFile(archive, "w") as package:
            package.writestr(FILE, text)
            package.writestr("Genshin/EN/Weapon.json", "[]")
            package.writestr("Genshin/version.txt", version)
        self.metadata._write_state({"publication": {"sha256": digest}, "settings": DEFAULT_SETTINGS})

    def test_images(self):
        def line(name, status=404):
            return f'host - - [now] "GET {name} HTTP/1.1" {status} 130 "-" "agent"\n'.encode()
        log = line(IMAGE)*3 + line(IMAGE+"?v=2") + line(IMAGE, 206)*5
        log += line("/static/three.png")*3 + line("/static/m.txt")*4 + line("/api/m.png")*4
        log += line("/static/%2e%2e/secret.png")*4 + line("/static/bad%5Cname.png")*4
        entries = parse_log(BytesIO(log))
        self.assertEqual(entries, {IMAGE: 4})
        service = ImageProject(self.root)
        project = service.status(True)["id"]
        state = service.add(project, entries)
        version = state["items"][IMAGE]["version"]
        with self.assertRaises(Conflict):
            service.finish(project, state["revision"])
        with self.assertRaises(ValueError):
            service.update(project, IMAGE, version, "upload", "dev", b"not an image")
        data = png()

        def race(author):
            try:
                service.update(project, IMAGE, version, "upload", author, data)
                return True
            except Conflict:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(race, ("alice", "bob"))), [False, True])
        version = service.status(False)["items"][IMAGE]["version"]
        with self.assertRaises(Conflict):
            service.update(project, IMAGE, version, "upload", "dev", data)
        state = service.update(project, IMAGE, version, "upload", "admin", data, admin=True)
        state = service.update(project, IMAGE, state["items"][IMAGE]["version"], "rename",
                               target="/static/other.png", admin=True)
        service.finish(project, state["revision"])
        with ZipFile(service.root / (project + ".zip")) as archive:
            self.assertEqual(archive.read("static/other.png"), data)
        self.assertFalse(service.status(True)["items"])
        with self.assertRaises(Conflict):
            service.add(project, entries)

    def reference_files(self):
        with ZipFile(self.metadata.archive_path("a"*64), "a") as package:
            for path, document in {
                "CHS/Avatar/100001.json": {
                    "Id": 100001, "Name": "测试角色", "Icon": "UI_AvatarIcon_Test",
                    "SideIcon": "UI_AvatarIcon_Side_Test", "CultivationItems": [100121],
                    "SkillDepot": {"Skills": [{"Name":"风刃", "Id": 8020, "Icon": "Skill_A_Wind"}]},
                    "NameCard": {"Name":"清风", "PicturePrefix":"UI_NameCard_Test"},
                },
                "CHS/Material.json": [
                    {"Id":100121,"Name":"样本材料","Icon":"UI_ItemIcon_100121"},
                    {"Id":9007199254740993,"Name":"大型 ID","Icon":"Shared"},
                ],
                "EN/Material.json": [{"Id":100121,"Name":"Sample","Icon":"UI_ItemIcon_100121"}],
                "CHS/Monster.json": [{"Id":100121,"Name":"样本怪物","DescribeId":101,"Icon":"Shared"}],
                "CHS/Achievement.json": [{"Id":3001,"Title":"成就甲","Icon":"UI_AchievementIcon_A"}],
                "EN/ProfilePicture.json": [{"Id":301,"Name":"Portrait","Icon":"UI_TestPortrait"}],
            }.items():
                package.writestr("Genshin/"+path, json.dumps(document))

    def test_reference_images(self):
        self.reference_files()
        paths = {
            "AvatarIcon/UI_AvatarIcon_Test.png":"角色「测试角色」的图标",
            "AvatarIconCircle/UI_AvatarIcon_Test.png":"角色「测试角色」的圆形头像",
            "AvatarIcon/UI_AvatarIcon_Side_Test.png":"角色「测试角色」的侧面头像",
            "GachaAvatarImg/UI_Gacha_AvatarImg_Test.webp":"角色「测试角色」的祈愿立绘",
            "Skill/Skill_A_Wind.png":"角色「测试角色」的技能「风刃」的图标",
            "NameCardPic/UI_NameCard_Test_P.png":"角色「测试角色」的名片「清风」的背景图",
            "AchievementIcon/UI_AchievementIcon_A.png":"成就「成就甲」的图标",
            "Other/UI_TestPortrait.png":"头像「Portrait」的图标",
            "MonsterIcon/Shared.png":"怪物「样本怪物」的图标",
            "ItemIcon/shared.png":"物品「大型 ID」的图标",
        }
        expected = {"/static/raw/"+key: value for key, value in paths.items()}
        self.assertEqual(self.metadata.references.descriptions([*expected, "/static/missing.png"]),expected)
        self.assertFalse((self.root/"editor"/"editor.sqlite").exists())

    def test_reference_locale_and_revision(self):
        self.reference_files()
        cache = self.metadata.references
        refs, _ = cache.approved("EN")
        self.assertEqual(refs.entries[("100121","物品")]["name"],"Sample")
        self.assertEqual(refs.entries[("100121","怪物")]["name"],"样本怪物")
        self.assertEqual(refs.entries[("9007199254740993","物品")]["name"],"大型 ID")
        self.assertIn(("101","怪物图鉴"), refs.entries)
        self.assertIn(("100001","角色"), refs.entries)
        self.assertIn(("8020","技能"), refs.entries)
        self.assertIn(("1","武器"), refs.entries)
        path = "Genshin/CHS/Material.json"
        file = self.editor.document(path)
        # Store literal names even when the source JSON uses escaped characters.
        new = json.loads(file["text"])
        new[0]["Name"] = "新名字"
        text = json.dumps(new)
        change = self.editor.submit(dict(path=path,base=file["base"],text=text),"id","dev")
        icon = "/static/raw/ItemIcon/UI_ItemIcon_100121.png"
        self.assertIn("样本材料",cache.descriptions([icon])[icon])
        self.editor.review(change,dict(base=file["base"],text=text,status="approved"),"admin")
        self.assertIn("新名字",cache.descriptions([icon])[icon])
        self.publish("b",'[{"Id":10002,"Name":"新武器","Icon":"UI_EquipIcon_Test"}]')
        weapon = "/static/raw/EquipIcon/UI_EquipIcon_Test.png"
        self.assertIn("新武器",cache.descriptions([weapon])[weapon])
        self.assertNotIn(("10002","武器"),cache.approved("CHS")[0].entries)

    def test_change_description_upgrade_and_validation(self):
        editor = self.editor
        base = editor.document(FILE)["base"]
        body = dict(path=FILE, base=base, text="[]")
        old_id = editor.submit(body, "id", "legacy")
        with editor.transaction(True) as db:
            db.execute("ALTER TABLE changes DROP COLUMN description")
            db.execute("PRAGMA user_version=1")
        self.assertEqual(editor.detail(old_id)["description"], "")
        self.assertEqual(editor.detail(old_id)["texts"]["submitted"], "[]")
        for invalid in (None, 42, [], "字" * 4001):
            with self.assertRaisesRegex(ValueError, "变更描述"):
                editor.submit(dict(body, description=invalid), "id", "dev")
        change = editor.submit(dict(body, description="字" * 4000), "id", "dev")
        self.assertEqual(editor.detail(change)["description"], "字" * 4000)
        self.assertEqual(len(editor.index()["changes"]), 2)

    def test_reviews_and_sync(self):
        editor = self.editor
        original = editor.document(FILE)
        base = original["base"]

        def submit(text, author):
            return editor.submit(dict(path=FILE, base=base, text=text, description=f"  修改名称\n{author}  "),
                                 author, author)

        a = submit(BASE.replace("old", "alice"), "alice")
        b = submit(BASE.replace("old", "bob"), "bob")
        c = submit(BASE.replace("two", "third"), "carol")
        changes = {x["id"]: x for x in editor.index()["changes"]}
        self.assertEqual(changes[a]["peers"], {b: ["/Id=1/Name"]})
        self.assertFalse(changes[c]["peers"])
        self.assertIn("bob", editor.detail(a, b)["texts"]["peer"])
        self.assertEqual(changes[a]["description"], "修改名称\nalice")
        self.assertEqual(editor.detail(a, b)["peerDescription"], "修改名称\nbob")
        editor.review(a, dict(status="approved", text=BASE.replace("old", "adjusted"),
                              base=base, comment="manual"), "reviewer")
        with self.assertRaises(Conflict):
            editor.review(b, dict(status="approved", text="[]", base=base), "reviewer")
        self.assertEqual(editor.detail(b)["conflicts"], ["/Id=1/Name"])
        self.assertIn("adjusted", editor.detail(c)["texts"]["proposal"])
        new_base = editor.document(FILE)["base"]
        with self.assertRaises(Conflict):
            editor.review(b, dict(status="approved", text="[]", base=new_base), "reviewer")
        editor.review(b, dict(status="rejected", base=new_base, comment="duplicate"), "reviewer")
        history = [editor.detail(i) for i in (a, b)]
        self.assertIn("alice", history[0]["texts"]["submitted"])
        self.assertIn("adjusted", history[0]["texts"]["final"])
        self.assertEqual(history[1]["comment"], "duplicate")
        self.assertEqual([row["description"] for row in history], ["修改名称\nalice", "修改名称\nbob"])

        upstream = BASE.replace("old", "upstream")
        self.publish("b", upstream)
        self.assertIn("adjusted", editor.document(FILE)["text"])
        with self.assertRaises(Conflict):
            editor.overwrite(dict(source="b"*64, revision=1))
        editor.overwrite(dict(source="b"*64, revision=2))
        self.assertEqual([editor.detail(i) for i in (a, b)], history)
        self.assertEqual(editor.detail(c)["texts"]["base"], upstream)
        self.assertEqual(editor.detail(c)["description"], "修改名称\ncarol")
        self.assertIn("third", editor.detail(c)["texts"]["proposal"])
        self.assertIn("upstream", editor.detail(c)["texts"]["proposal"])
        package = editor.export()
        with ZipFile(editor.exports / (package["token"]+".zip")) as archive:
            self.assertEqual(archive.read(FILE).decode(), upstream)
            self.assertEqual(archive.read("Genshin/version.txt"), b"b")
            self.assertEqual(archive.read("Genshin/EN/Weapon.json"), b"[]")
        with patch("services.metadata_editor.time", return_value=package["expires"]):
            editor.cleanup()
        self.assertFalse(list(editor.exports.glob("*.zip")))

    def test_image_path_reuse(self):
        service = ImageProject(self.root)
        project = service.status(True)["id"]
        root = service.root / project / "static"
        parent, nested = "/static/a.png", "/static/a.png/b.png"
        sibling = "/static/a.png/c.png"

        def update(path, action, **kwargs):
            item = service.status(True)["items"][path]
            return service.update(project, path, item["version"], action, admin=True, **kwargs)

        def upload(path):
            service.add(project, {path: 4})
            update(path, "upload", data=png(), author="alice")

        upload(nested)
        upload(sibling)
        update(sibling, "clear")
        self.assertTrue((root / "a.png").is_dir())
        update(sibling, "delete")
        update(nested, "delete")
        self.assertFalse((root / "a.png").exists())
        upload(parent)
        self.assertEqual(service.preview(project, parent), png())
        update(parent, "rename", target=nested)
        update(nested, "rename", target=parent)
        self.assertEqual(service.preview(project, parent), png())
        update(parent, "delete")
        (root / "a.png").mkdir(parents=True)  # Leftover directory from an older release.
        upload(parent)
        self.assertTrue((root / "a.png").is_file())

    def test_clear_missing_keeps_uploads_and_checks_revision(self):
        service = ImageProject(self.root)
        project = service.status(True)["id"]
        initial = service.add(project, {IMAGE: 5, "/static/b.jpg": 0, "/static/c.png": 4})
        state = service.update(project, IMAGE, initial["items"][IMAGE]["version"], "upload", "dev", png())
        with self.assertRaises(Conflict):
            service.clear_missing(project, initial["revision"])
        self.assertEqual(service.clear_missing(project, state["revision"]), 2)
        remaining = service.status(True)
        self.assertEqual(remaining["items"], {IMAGE: state["items"][IMAGE]})
        self.assertEqual(service.preview(project, IMAGE), png())
        self.assertEqual(service.clear_missing(project, remaining["revision"]), 0)
        service.finish(project, remaining["revision"])

    def test_legacy_names(self):
        alice = dict(_id=ObjectId(), UserName="alice@example.test")
        reviewer = dict(_id=ObjectId(), UserName="reviewer@example.test")
        change = dict(author_id=str(alice["_id"]), author=legacy_author_label(alice), reviewer=legacy_author_label(reviewer))
        db = Mock()
        with patch("app.extensions.client", db):
            db.ht_server.users.find.return_value = [alice, reviewer]
            record = change.copy()
            expand_legacy_names([record])
            self.assertEqual(record["author"], alice["UserName"])
            self.assertEqual(record["reviewer"], reviewer["UserName"])
            other = dict(_id=ObjectId("0"*18+str(reviewer["_id"])[-6:]), UserName="rev2@example.test")
            db.ht_server.users.find.return_value = [other, reviewer]
            record = change.copy()
            expand_legacy_names([record])
            self.assertEqual(record, change)

    def test_add_delete_and_validate(self):
        editor = self.editor
        path = "Genshin/EN/New.json"
        for text in ('{"a":1,"a":2}', "{", "NaN", "Infinity"):
            with self.assertRaises(ValueError):
                editor.submit(dict(path=path, base=None, text=text), "id", "user")
        with self.assertRaises(ValueError):
            editor.submit(dict(path="Genshin/../other.json", base=None, text="[]"), "id", "user")
        for value in ("null", None):
            base = editor.document(path)["base"]
            change = editor.submit(dict(path=path, base=base, text=value), "id", "user")
            editor.review(change, dict(status="approved", base=base, text=value), "admin")
            self.assertEqual(editor.document(path)["text"], value)
            self.assertEqual(path in editor.index()["files"], value is not None)
        self.assertEqual(encode(parse("[9007199254740993,0.123456789012345678]")),
                         "[9007199254740993,0.123456789012345678]")
        conflicts = []
        merge({"x": 1}, {"x": True}, {"x": 0}, conflicts)
        self.assertEqual(conflicts, ["/x"])

    def test_array_insert_and_preserve_upstream(self):
        old = parse(BASE)
        edited = [old[0], {"Id": 3, "Name": "new"}, old[1]]
        latest = parse(BASE.replace("two", "upstream"))
        conflicts = []
        result = merge(old, edited, latest, conflicts)
        self.assertFalse(conflicts)
        self.assertEqual([row["Id"] for row in result], [1, 3, 2])
        self.assertEqual(result[-1]["Name"], "upstream")
        merge(old, old[1:], parse(BASE.replace("old", "upstream")), conflicts)
        self.assertEqual(conflicts, ["/Id=1"])

    def test_decimal_identifiers_match_without_rounding(self):
        original = parse('[{"Id":1.0},{"Id":2.0}]')
        proposed = parse('[{"Id":1},{"Id":3.0},{"Id":2.00}]')
        current = parse('[{"Id":1.0},{"Id":2,"Name":"edited"}]')
        conflicts = []
        result = merge(original, proposed, current, conflicts)
        self.assertEqual([row["Id"] for row in result], [1, 3, 2])
        self.assertEqual(result[-1]["Name"], "edited")
        result = merge(original, proposed[1:], current, conflicts)
        self.assertEqual([row["Id"] for row in result], [3, 2])
        self.assertEqual(result[-1]["Name"], "edited")
        self.assertFalse(conflicts)

    def test_shared_insertion_order_through_review(self):
        editor = self.editor
        old = parse(BASE)
        first = encode([old[0], {"Id": 3}, old[1]])
        second = encode([*old, {"Id": 3}])
        base = editor.document(FILE)["base"]
        a = editor.submit(dict(path=FILE, base=base, text=first), "a", "a")
        b = editor.submit(dict(path=FILE, base=base, text=second), "b", "b")
        self.assertEqual(editor.index()["changes"][0]["peers"], {a: ["/@order"]})
        editor.review(b, dict(status="approved", base=base, text=second), "admin")
        history = editor.detail(b)
        # Simulate the persisted proposal from a deployment before order conflict detection.
        with editor.transaction(True) as db:
            db.execute("UPDATE changes SET proposal=base,conflicts='[]' WHERE id=?", (a,))
            db.execute("PRAGMA user_version=0")
        detail = editor.detail(a)
        self.assertEqual(history, editor.detail(b))
        self.assertEqual(detail["conflicts"], ["/@order"])
        self.assertEqual(detail["texts"]["proposal"], first)
        with self.assertRaises(Conflict):
            editor.review(a, dict(status="approved", base=detail["base"], text=first), "admin")
        editor.review(a, dict(status="approved", base=detail["base"], text=first, resolved=True), "admin")
        self.assertEqual(editor.document(FILE)["text"], first)

    def test_shared_insertions_ignore_unrelated_moves(self):
        def rows(*ids):
            return [{"Id": i} for i in ids]
        conflicts = []
        result = merge(rows(1, 2), rows(1, 2, 3), rows(2, 1, 3), conflicts)
        self.assertEqual(result, rows(2, 1, 3))
        self.assertFalse(conflicts)
        result = merge(rows(1, 2), rows(1, 3, 4, 2), rows(1, 4, 3, 2), conflicts)
        self.assertEqual(result, rows(1, 3, 4, 2))
        self.assertEqual(conflicts, ["/@order"])

    def test_export_snapshot_allows_concurrent_approval(self):
        path = "Genshin/EN/Weapon.json"
        base = self.editor.document(path)["base"]
        change = self.editor.submit(dict(path=path, base=base, text=BASE), "a", "alice")
        started, release = Event(), Event()
        write = ZipFile.writestr

        def paused_write(archive, name, content):
            started.set()
            self.assertTrue(release.wait(5))
            return write(archive, name, content)

        with patch.object(ZipFile, "writestr", paused_write), ThreadPoolExecutor(1) as pool:
            task = pool.submit(self.editor.export, 1)
            self.assertTrue(started.wait(5))
            try:
                self.editor.review(change, dict(status="approved", base=base, text=BASE), "reviewer")
            finally:
                release.set()
            result = task.result()
        with ZipFile(self.editor.exports / (result["token"] + ".zip")) as archive:
            self.assertEqual(archive.read(path), b"[]")
        self.assertEqual(self.editor.document(path)["text"], BASE)

    def test_export_worker_recovery_failure_and_expiry(self):
        queue = self.metadata.exports
        revision = self.editor.index()["revision"]
        job = queue.enqueue(revision)
        self.assertEqual(job, queue.enqueue(revision))
        with queue._jobs() as db:
            db.execute("UPDATE jobs SET status='running'")
        restarted = MetadataService(self.root).exports
        self.assertTrue(restarted.run_once())
        ready = queue.get(job["id"])
        self.assertEqual(ready["status"], "ready")
        self.assertEqual(EXPORT_SECONDS, 86400)
        self.assertAlmostEqual(ready["expires"] - time(), 86400, delta=5)
        package = self.editor.exports / (ready["token"] + ".zip")
        self.assertTrue(package.is_file())
        stale = self.editor.exports / "old.zip"
        stale.touch()
        old = time() - 86401
        os.utime(stale, (old, old))
        other = self.metadata.archive_path("a" * 64)
        os.utime(other, (old, old))
        failed = queue.enqueue(revision + 1)
        self.assertTrue(queue.run_once())
        self.assertEqual(queue.get(failed["id"])["status"], "failed")
        self.assertFalse(stale.exists())
        self.assertTrue(other.exists())
        self.assertTrue(package.exists())
        with patch("services.metadata_exports.time", return_value=ready["expires"]), \
             patch("services.metadata_editor.time", return_value=ready["expires"]):
            self.assertFalse(queue.run_once())
            self.assertIsNone(queue.get(job["id"]))
            self.assertFalse(package.exists())

    def test_image_uploader_full_username(self):
        app = Flask(__name__)
        app.extensions["metadata"] = self.metadata
        app.register_blueprint(workspace_bp)
        client = app.test_client()
        client.environ_base["HTTP_AUTHORIZATION"] = "Bearer fixture"
        db = Mock()
        service = ImageProject(self.root)
        project = service.status(True)["id"]
        item = service.add(project, {IMAGE: 4})["items"][IMAGE]
        for admin, name in [(False, "developer.long.name@example.test"), (True, "替换图片的管理员")]:
            user = dict(_id=ObjectId(), UserName=name, IsLicensedDeveloper=True, IsMaintainer=admin)
            db.ht_server.users.find_one.return_value = user
            with patch("app.extensions.client", db), patch("app.decorators.verify_token", return_value=str(user["_id"])):
                response = client.post(f"/images/{project}/upload", data={
                    "path": IMAGE, "version": item["version"], "file": (BytesIO(png()), "one.png"),
                })
                self.assertEqual(response.status_code, 200)
                item = client.get("/images").json["data"]["items"][IMAGE]
                self.assertEqual(item["author"], name)

    def test_roles_and_download(self):
        app = Flask(__name__)
        app.extensions["metadata"] = self.metadata
        app.register_blueprint(workspace_bp)
        client = app.test_client()
        db = Mock()
        user = dict(_id=ObjectId(), UserName="someone@example.test", IsMaintainer=True)
        db.ht_server.users.find_one.return_value = user
        with patch("app.extensions.client", db), patch("app.decorators.verify_token", return_value=str(user["_id"])):
            self.assertEqual(client.get("/images").status_code, 401)
            client.environ_base["HTTP_AUTHORIZATION"] = "Bearer fixture"
            self.assertEqual(client.get("/images").status_code, 403)
            self.assertEqual(client.get("/metadata/references").status_code, 403)
            user.update(IsMaintainer=False, IsLicensedDeveloper=True)
            self.assertEqual(client.get("/metadata").status_code, 200)
            items = client.get("/metadata/references?locale=CHS").json["data"]
            self.assertIn({"id": "1", "kind": "武器", "name": "old"}, items)
            self.assertEqual(client.get("/metadata/references?locale=../").status_code, 400)
            for url in ("/images/1/log", "/images/1/entries", "/images/1/finish", "/images/1/clear-missing",
                        "/metadata/overwrite", "/metadata/changes/1/review"):
                self.assertEqual(client.post(url).status_code, 403)
            response = client.post("/metadata/exports", json={"revision": 1})
            self.assertEqual(response.status_code, 202)
            job = response.json["data"]
            self.assertEqual(job["status"], "queued")
            lookup = "/metadata/exports/"+job["id"]+"/status"
            self.assertEqual(client.get(lookup).json["data"]["status"], "queued")
            queue = self.metadata.exports
            started, release = Event(), Event()
            export = self.editor.export

            def slow_export(revision):
                started.set()
                self.assertTrue(release.wait(5))
                return export(revision)

            with patch.object(MetadataEditor, "export", side_effect=slow_export), ThreadPoolExecutor(1) as pool:
                task = pool.submit(queue.run_once)
                self.assertTrue(started.wait(5))
                try:
                    self.assertEqual(client.get(lookup).json["data"]["status"], "running")
                    self.assertFalse(MetadataService(self.root).exports.run_once())
                finally:
                    release.set()
                self.assertTrue(task.result())
            ready = client.get(lookup).json["data"]
            self.assertEqual(ready["status"], "ready")
            token = ready["token"]
            download = client.get("/metadata/exports/"+token)
            self.assertEqual(download.status_code, 200)
            self.assertTrue(download.cache_control.no_store)
            download.close()
            with patch("routes.workspace.time", return_value=int(token[:10])):
                self.assertEqual(client.get("/metadata/exports/"+token).status_code, 410)
            submitted = client.post("/metadata/changes", json=dict(
                path=FILE, text="[]", base=self.editor.document(FILE)["base"], description="清理旧数据")).json["data"]
            self.assertEqual(client.get("/metadata").json["data"]["changes"][0]["author"],user["UserName"])
            self.assertEqual(client.get("/metadata").json["data"]["changes"][0]["description"], "清理旧数据")
            user.update(IsMaintainer=True, UserName="reviewer@example.test")
            url = f"/metadata/changes/{submitted}"
            self.assertEqual(client.post(url+"/review", json=dict(
                status="rejected", base=self.editor.document(FILE)["base"])).status_code, 200)
            detail = client.get(url).json["data"]
            self.assertEqual(detail["author"], "someone@example.test")
            self.assertEqual(detail["reviewer"], "reviewer@example.test")
            self.assertEqual(detail["description"], "清理旧数据")
            project = client.get("/images").json["data"]["id"]
            self.assertEqual(client.post(f"/images/{project}/entries",
                                         json=dict(action="add", path=IMAGE)).status_code, 200)
            revision = client.get("/images").json["data"]["revision"]
            self.assertEqual(client.post(f"/images/{project}/clear-missing",
                                         json=dict(revision=revision)).json["data"], 1)
