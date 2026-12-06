import re
from urllib.parse import urlsplit

from app import extensions


METADATA_REPOSITORY = "Snap.Metadata"
# Legacy metadata mirrors used their mirror names (e.g. "github"), with no repository field.
METADATA_FILTER = {
    "$or": [
        {"repository": METADATA_REPOSITORY},
        {"repository": {"$exists": False}, "name": {"$ne": "Snap.ContentDelivery"},
         "https_url": re.compile(r"/Snap\.Metadata(?:\.git)?/?$", re.IGNORECASE)},
        {"repository": {"$exists": False}, "name": METADATA_REPOSITORY},
    ],
}
PUBLIC_FIELDS = {"name": 1, "https_url": 1, "web_url": 1, "branch": 1, "type": 1}
PUBLIC_METADATA_FILTER = {**METADATA_FILTER, "type": "Public"}


def collection():
    return extensions.client.ht_server.git_repository


def validate_http_url(value, *, label):
    url = urlsplit(value)
    if (len(value) > 2048 or any(char.isspace() or ord(char) < 32 for char in value)
            or url.scheme not in ("https", "http") or not url.hostname
            or "@" in url.netloc or "\\" in value or url.port == 0 or url.query or url.fragment):
        raise ValueError(f"{label} 必须使用 HTTP(S) 地址")


def validate_branch(branch):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}", branch) or any(
        not part or part.startswith(".") or part.endswith((".", ".lock")) or ".." in part
        for part in branch.split("/")
    ):
        raise ValueError("Git 分支名称无效")


def mirror_fields(data):
    if not isinstance(data, dict):
        raise ValueError("Git 镜像格式无效")
    fields = {}
    for key in ("name", "https_url", "web_url", "branch"):
        value = data.get(key, "")
        if key == "branch" and value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError(f"无效配置项 {key}")
        fields[key] = value.strip()
    if not 1 <= len(fields["name"]) <= 100:
        raise ValueError("镜像名称须在 1 到 100 个字符之间")
    validate_http_url(fields["https_url"], label="Git 克隆地址")
    fields["web_url"] = fields["web_url"] or fields["https_url"]
    validate_http_url(fields["web_url"], label="仓库主页")
    if fields["branch"]:
        validate_branch(fields["branch"])
    else:
        fields["branch"] = None
    return {**fields, "repository": METADATA_REPOSITORY, "type": "Public"}


def client_mirrors(settings=None):
    mirrors = []
    for mirror in collection().find(PUBLIC_METADATA_FILTER, {**PUBLIC_FIELDS, "_id": 0}).sort("_id", 1):
        clone_url = mirror.get("https_url")
        if not isinstance(clone_url, str) or not clone_url.strip():
            continue
        mirror["web_url"] = mirror.get("web_url") or clone_url
        mirrors.append(mirror)
    if settings is None:
        return mirrors

    source, branch = settings["repository_url"], settings["branch"]
    if source and not any(
        mirror["https_url"] == source and mirror.get("branch") == branch for mirror in mirrors
    ):
        mirrors.append({
            "name": METADATA_REPOSITORY, "https_url": source, "web_url": source,
            "branch": branch, "type": "Public",
        })
    return mirrors
