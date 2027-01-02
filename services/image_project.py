import json
import re
import shutil
from collections import Counter
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4
from zipfile import ZipFile

from filelock import FileLock
from PIL import Image

from services.workspace_common import Conflict, checked_path


FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP",
           ".gif": "GIF", ".bmp": "BMP", ".ico": "ICO", ".avif": "AVIF"}
REQUEST = re.compile(rb'^[^"\r\n]*"[A-Z]+ (/static/[^ "\r\n]+) HTTP/[\d.]+" 404(?:\s|$)')


def image_path(path):
    if not isinstance(path, str) or not path.startswith("/static/"):
        raise ValueError("请输入 /static/ 开头的图片路径")
    checked_path(path[1:], "static/")
    if Path(path).suffix.lower() not in FORMATS or "#" in path or "%" in path:
        raise ValueError("不支持的图片路径或格式")
    return path


def parse_log(stream):
    counts = Counter()
    for line in stream:
        match = REQUEST.search(line)
        if match:
            try:
                path = unquote(match[1].split(b"?")[0].split(b"#")[0].decode(), errors="strict")
                counts[image_path(path)] += 1
            except ValueError:
                continue
    return {path: count for path, count in counts.items() if count > 3}


def validate_image(path, data):
    expected = FORMATS[Path(path).suffix.lower()]
    try:
        with Image.open(BytesIO(data), formats=[expected]) as image:
            if image.width * image.height > 32_000_000:
                raise ValueError("图片尺寸过大")
            image.verify()
        with Image.open(BytesIO(data), formats=[expected]) as image:
            image.load()
    except (OSError, Image.DecompressionBombError, SyntaxError, EOFError, KeyError) as error:
        raise ValueError(f"请上传有效的 {expected} 图片") from error


def new_item(count=0):
    return dict(count=count, author=None, version=uuid4().hex)


class ImageProject:
    def __init__(self, root):
        self.root = root / "images"
        self.root.mkdir(exist_ok=True, parents=True)
        self.state = self.root / "project.json"
        self.lock = FileLock(str(self.root / "project.lock"), timeout=10)

    def _save(self, project):
        project["revision"] = uuid4().hex
        stage = self.state.with_suffix(".tmp")
        stage.write_text(json.dumps(project), encoding="utf-8")
        stage.replace(self.state)
        return project

    def _load(self, project_id=None):
        if not self.state.exists():
            self._save(dict(id=uuid4().hex, items={}))
        project = json.loads(self.state.read_text(encoding="utf-8"))
        if project_id != project["id"] and project_id is not None:
            raise Conflict("项目已结束，请刷新")
        return project

    def status(self, admin):
        with self.lock:
            project = self._load()
            if admin:
                project["archives"] = [p.stem for p in sorted(
                    self.root.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)]
            return project

    def _file(self, project, path):
        return self.root / project["id"] / path[1:]

    def _prune_parents(self, project, file):
        boundary = self.root / project["id"]
        for parent in file.parents:
            if parent == boundary:
                break
            try:
                parent.rmdir()
            except FileNotFoundError:
                continue
            except OSError:
                break  # A sibling image still uses this directory.

    @staticmethod
    def _prepare_destination(file):
        # Handle empty directories left by older releases. Never remove files.
        if file.is_dir():
            try:
                file.rmdir()
            except OSError as error:
                raise Conflict("目标路径仍被其他文件占用") from error
        file.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _check_names(paths):
        # ZIP consumers may extract onto case-insensitive filesystems.
        names = set()
        directories = set()
        for path in paths:
            name = path.casefold()
            if name in names:
                raise ValueError("图片路径重复（忽略大小写）")
            names.add(name)
            directories.update(str(p).replace("\\", "/") for p in Path(name).parents)
        if names & directories:
            raise ValueError("图片路径与目录重名")

    def add(self, project_id, paths, manual=False):
        with self.lock:
            project = self._load(project_id)
            items = project["items"]
            for path, count in paths.items():
                image_path(path)
                if path in items:
                    if manual:
                        raise Conflict("条目已存在")
                    items[path]["count"] = count
                else:
                    items[path] = new_item(count)
            self._check_names(items)
            return self._save(project)

    def preview(self, project_id, path):
        with self.lock:
            project = self._load(project_id)
            if not project["items"].get(image_path(path), {}).get("author"):
                raise ValueError("尚未上传图片")
            return self._file(project, path).read_bytes()

    def clear_missing(self, project_id, revision):
        with self.lock:
            project = self._load(project_id)
            if project["revision"] != revision:
                raise Conflict("项目已变更，请刷新后重新确认清除范围")
            items = project["items"]
            project["items"] = {path: item for path, item in items.items() if item["author"]}
            removed = len(items) - len(project["items"])
            if removed:
                self._save(project)
            return removed

    def update(self, project_id, path, version, action, author=None, data=None, target=None, admin=False):
        image_path(path)
        if action == "upload":
            validate_image(path, data)
        elif not admin:
            raise ValueError("无效操作")
        with self.lock:
            project = self._load(project_id)
            items = project["items"]
            item = items.get(path)
            if not item or item["version"] != version:
                raise Conflict("条目已变更，请刷新后重试")
            file = self._file(project, path)
            if action == "upload":
                if item["author"] and not admin:
                    raise Conflict("已有开发者上传了该图片")
                self._prepare_destination(file)
                stage = self.root / "upload.tmp"
                stage.write_bytes(data)
                stage.replace(file)
                item["author"] = author
            elif action in ("clear", "delete"):
                if item["author"]:
                    file.unlink(missing_ok=True)
                self._prune_parents(project, file)
                item["author"] = None
                if action == "delete":
                    del items[path]
            elif action == "rename":
                image_path(target)
                del items[path]
                self._check_names([*items, target])
                if item["author"]:
                    dest = self._file(project, target)
                    validate_image(target, file.read_bytes())
                    # Moving between /a.png and /a.png/b.png changes a directory
                    # into a file or vice versa. Keep the source until commit.
                    stage = self.root / "rename.tmp"
                    file.replace(stage)
                    self._prune_parents(project, file)
                    try:
                        self._prepare_destination(dest)
                        stage.replace(dest)
                    except Exception:
                        self._prune_parents(project, dest)
                        self._prepare_destination(file)
                        stage.replace(file)
                        raise
                items[target] = item
            else:
                raise ValueError("无效操作")
            item["version"] = uuid4().hex
            return self._save(project)

    def finish(self, project_id, revision):
        with self.lock:
            project = self._load(project_id)
            items = project["items"]
            if project["revision"] != revision or not items or not all(i["author"] for i in items.values()):
                raise Conflict("项目已变更或尚未全部完成，请刷新")
            stage = self.root / "archive.tmp"
            with ZipFile(stage, "w") as archive:
                for path in items:
                    archive.write(self._file(project, path), path[1:])
            stage.replace(self.root / f"{project_id}.zip")
            self._save(dict(id=uuid4().hex, items={}))
            shutil.rmtree(self.root / project_id, ignore_errors=True)
            return project_id
