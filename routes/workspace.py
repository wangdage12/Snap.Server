import re
import sqlite3
from io import BytesIO
from time import time

from bson import ObjectId
from filelock import Timeout
from flask import Blueprint, current_app, jsonify, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

from app import extensions
from app.decorators import require_developer_permission, require_full_admin_permission
from services.image_project import ImageProject, image_path, parse_log
from services.metadata_editor import EXPORT_SECONDS, EXPORT_TOKEN, MetadataEditor
from services.workspace_common import Conflict

workspace_bp = Blueprint("workspace", __name__)


def ok(data=None):
    return jsonify(code=0, message="OK", data=data)


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("请求须为 JSON 对象")
    return data


def image_author(user):
    return f'{(user.get("UserName") or "").split("@")[0][:3]}…#{str(user["_id"])[-6:]}'


def author():
    user = request.current_user
    return user.get("UserName") or user.get("email") or str(user["_id"])


def expand_legacy_names(changes):
    # Older releases stored only the masked label for reviewers, but kept author IDs.
    def masked(name):
        return bool(re.fullmatch(r"[^@]{0,3}…#[0-9a-f]{6}", name or ""))

    ids = {ObjectId(c["author_id"]) for c in changes
           if masked(c["author"]) and ObjectId.is_valid(c["author_id"])}
    labels = {c["reviewer"] for c in changes if masked(c["reviewer"])}
    if not ids and not labels:
        return
    filters = [{"_id": {"$in": list(ids)}}]
    if labels:
        suffix = {"$substrBytes": [{"$toString": "$_id"}, 18, 6]}
        filters.append({"$expr": {"$in": [suffix, [label[-6:] for label in labels]]}})
    names, reviewers = {}, {}
    for user in extensions.client.ht_server.users.find({"$or": filters}, {"UserName": 1}):
        if not user.get("UserName"):
            continue
        names[str(user["_id"])] = user["UserName"]
        label = image_author(user)
        reviewers[label] = user["UserName"] if label not in reviewers else None
    for change in changes:
        if masked(change["author"]):
            change["author"] = names.get(change["author_id"], change["author"])
        change["reviewer"] = reviewers.get(change["reviewer"]) or change["reviewer"]


def admin():
    return request.current_user.get("IsMaintainer") is True


def images():
    return ImageProject(current_app.extensions["metadata"].data_dir)


def editor():
    return MetadataEditor(current_app.extensions["metadata"])


@workspace_bp.before_request
def size_limit():
    request.max_content_length = 128 * 1024 * 1024


@workspace_bp.errorhandler(ValueError)
def invalid(error):
    return jsonify(code=1, message=str(error)), 409 if isinstance(error, Conflict) else 400


@workspace_bp.errorhandler(RequestEntityTooLarge)
def too_large(_error):
    return jsonify(code=1, message="请求超过大小限制"), 413


@workspace_bp.errorhandler(Timeout)
@workspace_bp.errorhandler(sqlite3.OperationalError)
def busy(error):
    if isinstance(error, sqlite3.OperationalError) and "locked" not in str(error):
        raise error
    return jsonify(code=1, message="工作区繁忙，请稍后重试"), 503


def upload():
    file = request.files.get("file")
    if file is None:
        raise ValueError("请选择上传文件")
    return file


@workspace_bp.get("/images")
@require_developer_permission
def image_list():
    project = images().status(admin())
    descriptions = current_app.extensions["metadata"].references.descriptions(project["items"])
    for path, item in project["items"].items():
        item["description"] = descriptions.get(path, "")
    return ok(project)


@workspace_bp.post("/images/<project>/log")
@require_full_admin_permission
def image_log(project):
    paths = parse_log(upload().stream)
    images().add(project, paths)
    return ok(len(paths))


@workspace_bp.post("/images/<project>/entries")
@require_full_admin_permission
def image_entry(project):
    data = body()
    path = image_path(data.get("path"))
    if data.get("action") == "add":
        images().add(project, {path: 0}, manual=True)
    elif data.get("action") in ("rename", "clear", "delete"):
        images().update(project, path, data.get("version"), data["action"], target=data.get("target"), admin=True)
    else:
        raise ValueError("无效操作")
    return ok()


@workspace_bp.post("/images/<project>/upload")
@require_developer_permission
def image_upload(project):
    request.max_content_length = 17 * 1024 * 1024
    data = upload().read()
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("图片不能超过 16 MiB")
    images().update(project, request.form.get("path"), request.form.get("version"), "upload",
                    image_author(request.current_user), data, admin=admin())
    return ok()


@workspace_bp.get("/images/<project>/preview")
@require_developer_permission
def image_preview(project):
    path = image_path(request.args.get("path"))
    response = send_file(BytesIO(images().preview(project, path)), download_name=path.split("/")[-1])
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@workspace_bp.post("/images/<project>/clear-missing")
@require_full_admin_permission
def clear_missing_images(project):
    return ok(images().clear_missing(project, body().get("revision")))


@workspace_bp.post("/images/<project>/finish")
@require_full_admin_permission
def image_finish(project):
    return ok(images().finish(project, body().get("revision")))


@workspace_bp.get("/images/archives/<project>")
@require_full_admin_permission
def image_archive(project):
    path = images().root / f"{project}.zip"
    if not re.fullmatch("[0-9a-f]{32}", project) or not path.is_file():
        return jsonify(code=1, message="归档不存在"), 404
    return send_file(path, as_attachment=True, download_name=f"static-{project}.zip")


@workspace_bp.get("/metadata")
@require_developer_permission
def metadata_index():
    data = editor().index()
    expand_legacy_names(data["changes"])
    return ok(data)


@workspace_bp.get("/metadata/file")
@require_developer_permission
def metadata_file():
    return ok(editor().document(request.args.get("path")))


@workspace_bp.get("/metadata/references")
@require_developer_permission
def metadata_references():
    locale = request.args.get("locale", "CHS").upper()
    if not re.fullmatch(r"[A-Z0-9_-]{1,32}", locale):
        raise ValueError("语言代码无效")
    refs, _ = current_app.extensions["metadata"].references.approved(locale)
    return ok(list(refs.entries.values()))


@workspace_bp.post("/metadata/changes")
@require_developer_permission
def metadata_submit():
    return ok(editor().submit(body(), str(request.current_user["_id"]), author()))


@workspace_bp.get("/metadata/changes/<int:change_id>")
@require_developer_permission
def metadata_detail(change_id):
    data = editor().detail(change_id, request.args.get("peer", type=int))
    expand_legacy_names([data])
    return ok(data)


@workspace_bp.post("/metadata/changes/<int:change_id>/review")
@require_full_admin_permission
def metadata_review(change_id):
    editor().review(change_id, body(), author())
    return ok()


@workspace_bp.post("/metadata/overwrite")
@require_full_admin_permission
def metadata_overwrite():
    editor().overwrite(body())
    return ok()


@workspace_bp.post("/metadata/exports")
@require_developer_permission
def metadata_export():
    queue = current_app.extensions["metadata"].exports
    revision = body().get("revision") if request.is_json else None
    return ok(queue.enqueue(revision)), 202


@workspace_bp.get("/metadata/exports/<job_id>/status")
@require_developer_permission
def metadata_export_status(job_id):
    job = current_app.extensions["metadata"].exports.get(job_id)
    if not job:
        return jsonify(code=1, message="导出任务已过期，请重新打包"), 410
    return ok(job)


@workspace_bp.get("/metadata/exports/<token>")
@require_developer_permission
def metadata_download(token):
    service = editor()
    path = service.exports / f"{token}.zip"
    try:
        if (not EXPORT_TOKEN.fullmatch(token) or int(token[:10]) <= time()
                or path.stat().st_mtime + EXPORT_SECONDS <= time() or not path.is_file()):
            return jsonify(code=1, message="下载已过期，请重新打包"), 410
        return send_file(path, as_attachment=True, download_name="Genshin.zip")
    except FileNotFoundError:
        return jsonify(code=1, message="下载已过期，请重新打包"), 410
