import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import time
from zipfile import BadZipFile

from filelock import FileLock, Timeout

from app.extensions import logger
from services.gacha_metadata import build_achievement_metadata, build_gacha_items
from services.git_metadata_repositories import validate_branch, validate_http_url
from services.metadata_exports import MetadataExports
from services.metadata_references import ReferenceCache


DEFAULT_SETTINGS = {
    "repository_url": "",
    "branch": "main",
    "auto_sync": False,
    "interval_minutes": 60,
    "cdn_base_url": "",
    "manifest_cache_seconds": 60,
}
ARCHIVE_HASH = re.compile(r"[a-f0-9]{64}")


class MetadataService:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.exports = MetadataExports(self)
        self.references = ReferenceCache(self)
        self.state_file = data_dir / "state.json"
        self.wake = Event()
        self.web_backfill_retry_at = 0

    def start_scheduler(self):
        self.exports.start()
        Thread(target=self._schedule, name="metadata-sync", daemon=True).start()

    def _schedule(self):
        while True:
            try:
                self.sync_if_due()
            except Exception:
                logger.exception("Metadata scheduler failed")
            self.wake.wait(5)
            self.wake.clear()

    def _lock(self, timeout=0):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.data_dir / "sync.lock"), timeout=timeout)

    def _read_state(self):
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"settings": DEFAULT_SETTINGS.copy()}

    def _write_state(self, state):
        temporary = self.state_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.state_file)

    def status(self):
        state = self._read_state()
        return {**state, "sync_status": state.get("sync_status", "idle")}

    def save_settings(self, settings):
        settings = self._validate_settings(settings)
        with self._lock(timeout=0.5):
            state = self._read_state()
            previous = state["settings"]
            source_changed = any(settings[key] != previous[key] for key in ("repository_url", "branch"))
            state["settings"] = settings
            if settings["auto_sync"] and (source_changed or not previous["auto_sync"]):
                state["sync_status"] = "queued"
            elif not settings["repository_url"]:
                state["sync_status"] = "idle"
                state.pop("error", None)
            self._write_state(state)
        self.wake.set()
        return self.status()

    def request_sync(self):
        with self._lock(timeout=0.5):
            state = self._read_state()
            if not state["settings"]["repository_url"]:
                raise ValueError("请先配置 Git 仓库地址")
            state["sync_status"] = "queued"
            state.pop("error", None)
            self._write_state(state)
        self.wake.set()
        return self.status()

    def latest(self):
        state = self._read_state()
        publication = state.get("publication")
        if not publication or not self.archive_path(publication["sha256"]).is_file():
            return None, 0
        settings = state["settings"]
        filename = f'{publication["sha256"]}.zip'
        cdn_url = settings["cdn_base_url"]
        data = {
            **publication,
            "download_url": f"{cdn_url}/{filename}" if cdn_url else f"zip/{filename}",
        }
        return data, settings["manifest_cache_seconds"]

    def archive_path(self, sha256):
        return self.data_dir / "zip" / f"{sha256}.zip"

    def gacha_items(self):
        state = self._read_state()
        publication = state.get("publication")
        if publication:
            path = self._gacha_items_path(publication["sha256"])
            if path.is_file():
                return path, state["settings"]["manifest_cache_seconds"]
        return None, 0

    def achievement_metadata(self):
        state = self._read_state()
        publication = state.get("publication")
        if publication:
            path = self._achievement_metadata_path(publication["sha256"])
            if path.is_file():
                return path, state["settings"]["manifest_cache_seconds"]
        return None, 0

    def _gacha_items_path(self, sha256):
        return self.data_dir / "web" / f"{sha256}.json"

    def _achievement_metadata_path(self, sha256):
        return self.data_dir / "web" / f"{sha256}-achievements.json"

    def _publish_gacha_items(self, archive, sha256, temporary):
        destination = self._gacha_items_path(sha256)
        if destination.is_file():
            return
        items = build_gacha_items(archive)
        staged = temporary / "gacha-items.json"
        staged.write_text(json.dumps(items, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        destination.parent.mkdir(exist_ok=True)
        staged.replace(destination)

    def _publish_achievement_metadata(self, archive, sha256, temporary):
        destination = self._achievement_metadata_path(sha256)
        if destination.is_file():
            return
        metadata = build_achievement_metadata(archive)
        staged = temporary / "achievement-metadata.json"
        staged.write_text(json.dumps(metadata, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        destination.parent.mkdir(exist_ok=True)
        staged.replace(destination)

    def sync_if_due(self):
        try:
            with self._lock():
                self._sync_if_due_locked()
        except Timeout:
            pass

    def _sync_if_due_locked(self):
        state = self._read_state()
        settings = state["settings"]
        sync_status = state.get("sync_status")
        if sync_status == "running":
            state["sync_status"] = "failed"
            state["error"] = "上次同步意外中断"
            self._write_state(state)

        elapsed = time() - state.get("last_attempt", 0)
        due = settings["auto_sync"] and elapsed >= settings["interval_minutes"] * 60
        self._backfill_gacha_items(state.get("publication"))
        if not settings["repository_url"] or (sync_status != "queued" and not due):
            return

        state["sync_status"] = "running"
        state["last_attempt"] = time()
        state.pop("error", None)
        self._write_state(state)
        try:
            state["publication"] = self._publish(settings, state.get("publication"))
            state["last_success_at"] = datetime.now(timezone.utc).isoformat()
            state["sync_status"] = "succeeded"
        except (BadZipFile, OSError, subprocess.SubprocessError, ValueError) as error:
            logger.warning("Metadata sync failed: %s", error)
            state["error"] = str(error)
            state["sync_status"] = "failed"
        self._write_state(state)

    def _backfill_gacha_items(self, publication):
        if not publication or time() < self.web_backfill_retry_at:
            return
        sha256 = publication["sha256"]
        archive = self.archive_path(sha256)
        if (self._gacha_items_path(sha256).is_file() and self._achievement_metadata_path(sha256).is_file()) or not archive.is_file():
            return
        try:
            with TemporaryDirectory(dir=self.data_dir) as temporary:
                self._publish_gacha_items(archive, sha256, Path(temporary))
                self._publish_achievement_metadata(archive, sha256, Path(temporary))
        except (BadZipFile, OSError, ValueError) as error:
            logger.warning("Could not generate web metadata for %s: %s", sha256, error)
            self.web_backfill_retry_at = time() + 60

    def _publish(self, settings, previous):
        repository = self.data_dir / "repository.git"
        if not (repository / "HEAD").is_file():
            self._git("init", "--bare", str(repository))
        git_dir = f"--git-dir={repository}"
        self._git(
            git_dir, "fetch", "--depth=1", "--no-tags", "--",
            settings["repository_url"], f'refs/heads/{settings["branch"]}',
        )
        commit = self._git(git_dir, "rev-parse", "FETCH_HEAD").strip()
        if (previous and previous["version"] == commit and self.archive_path(previous["sha256"]).is_file()
                and self._gacha_items_path(previous["sha256"]).is_file()):
            return previous

        with TemporaryDirectory(dir=self.data_dir) as temporary:
            archive = Path(temporary) / "metadata.zip"
            self._git(git_dir, "archive", "--format=zip", f"--output={archive}", commit, "Genshin")
            with archive.open("rb") as stream:
                sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
            size = archive.stat().st_size
            self._publish_gacha_items(archive, sha256, Path(temporary))
            self._publish_achievement_metadata(archive, sha256, Path(temporary))
            destination = self.archive_path(sha256)
            destination.parent.mkdir(exist_ok=True)
            if not destination.is_file():
                archive.replace(destination)

        return {
            "version": commit,
            "sha256": sha256,
            "size": size,
            "published_at": datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _git(*args):
        result = subprocess.run(
            ["git", "-c", "protocol.allow=never", "-c", "protocol.http.allow=always",
             "-c", "protocol.https.allow=always", *args],
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            capture_output=True, encoding="utf-8", errors="replace", timeout=120,
        )
        if result.returncode:
            raise ValueError(result.stderr.strip()[-1000:] or "Git 命令执行失败")
        return result.stdout

    @staticmethod
    def _validate_settings(settings):
        if not isinstance(settings, dict):
            raise ValueError("配置格式无效")
        validated = {}
        for key, default in DEFAULT_SETTINGS.items():
            value = settings.get(key, default)
            if type(value) is not type(default):
                raise ValueError(f"无效配置项 {key}")
            validated[key] = value.strip() if isinstance(value, str) else value

        for key in ("repository_url", "cdn_base_url"):
            if validated[key]:
                validate_http_url(validated[key], label=key)

        validate_branch(validated["branch"])
        if validated["auto_sync"] and not validated["repository_url"]:
            raise ValueError("开启定时同步前请配置 Git 仓库地址")
        if not 1 <= validated["interval_minutes"] <= 10080:
            raise ValueError("同步间隔须在 1 到 10080 分钟之间")
        if not 0 <= validated["manifest_cache_seconds"] <= 3600:
            raise ValueError("查询缓存须在 0 到 3600 秒之间")
        validated["cdn_base_url"] = validated["cdn_base_url"].rstrip("/")
        return validated
