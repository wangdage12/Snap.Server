from bson import ObjectId
from filelock import Timeout
from flask import Blueprint, current_app, jsonify, request, send_file

from app.decorators import require_maintainer_permission
from services.git_metadata_repositories import PUBLIC_METADATA_FILTER, PUBLIC_FIELDS, collection, mirror_fields
from services.metadata_service import ARCHIVE_HASH


metadata_bp = Blueprint("metadata", __name__)


def _service():
    return current_app.extensions["metadata"]


@metadata_bp.get("/metadata/latest")
def latest_metadata():
    data, cache_seconds = _service().latest()
    if data is None:
        return jsonify(code=1, message="暂无已发布的元数据", data=None), 503, {"Cache-Control": "no-store"}
    return jsonify(code=0, message="OK", data=data), 200, {
        "Cache-Control": f"public, max-age={cache_seconds}, must-revalidate",
    }


@metadata_bp.get("/metadata/zip/<sha256>.zip")
def download_metadata(sha256):
    if not ARCHIVE_HASH.fullmatch(sha256):
        return jsonify(code=1, message="元数据包不存在"), 404, {"Cache-Control": "no-store"}
    archive = _service().archive_path(sha256)
    if not archive.is_file():
        return jsonify(code=1, message="元数据包不存在"), 404, {"Cache-Control": "no-store"}
    response = send_file(archive, mimetype="application/zip", as_attachment=True,
                         conditional=True, etag=sha256, max_age=31536000)
    response.cache_control.immutable = True
    return response


@metadata_bp.get("/metadata/gacha-items")
def gacha_items():
    path, cache_seconds = _service().gacha_items()
    if path is None:
        return jsonify(code=1, message="暂无已发布的祈愿元数据"), 503, {"Cache-Control": "no-store"}
    response = send_file(path, mimetype="application/json", conditional=True, max_age=cache_seconds)
    response.cache_control.public = True
    response.cache_control.must_revalidate = True
    return response


@metadata_bp.get("/metadata/achievements")
def achievement_metadata():
    path, cache_seconds = _service().achievement_metadata()
    if path is None:
        return jsonify(code=1, message="暂无已发布的成就元数据"), 503, {"Cache-Control": "no-store"}
    response = send_file(path, mimetype="application/json", conditional=True, max_age=cache_seconds)
    response.cache_control.public = True
    response.cache_control.must_revalidate = True
    return response


@metadata_bp.get("/web-api/metadata")
@require_maintainer_permission
def metadata_status():
    return jsonify(code=0, message="OK", data=_service().status())


@metadata_bp.put("/web-api/metadata")
@require_maintainer_permission
def update_metadata_settings():
    try:
        return jsonify(code=0, message="OK", data=_service().save_settings(request.get_json(silent=True)))
    except ValueError as error:
        return jsonify(code=1, message=str(error)), 400
    except Timeout:
        return jsonify(code=1, message="元数据正在同步，请稍后再试"), 409


@metadata_bp.post("/web-api/metadata/sync")
@require_maintainer_permission
def sync_metadata():
    try:
        return jsonify(code=0, message="OK", data=_service().request_sync()), 202
    except ValueError as error:
        return jsonify(code=1, message=str(error)), 400
    except Timeout:
        return jsonify(code=1, message="元数据正在同步，请稍后再试"), 409


@metadata_bp.get("/web-api/metadata/git-repositories")
@require_maintainer_permission
def list_git_repositories():
    mirrors = list(collection().find(PUBLIC_METADATA_FILTER, PUBLIC_FIELDS).sort("_id", 1))
    for mirror in mirrors:
        mirror["id"] = str(mirror.pop("_id"))
    return jsonify(code=0, message="OK", data=mirrors)


@metadata_bp.post("/web-api/metadata/git-repositories")
@require_maintainer_permission
def add_git_repository():
    try:
        fields = mirror_fields(request.get_json(silent=True))
    except ValueError as error:
        return jsonify(code=1, message=str(error)), 400
    result = collection().insert_one(fields)
    return jsonify(code=0, message="OK", data={"id": str(result.inserted_id)}), 201


@metadata_bp.put("/web-api/metadata/git-repositories/<mirror_id>")
@require_maintainer_permission
def edit_git_repository(mirror_id):
    if not ObjectId.is_valid(mirror_id):
        return jsonify(code=1, message="Git 镜像不存在"), 404
    try:
        fields = mirror_fields(request.get_json(silent=True))
    except ValueError as error:
        return jsonify(code=1, message=str(error)), 400
    result = collection().update_one(
        {**PUBLIC_METADATA_FILTER, "_id": ObjectId(mirror_id)},
        {"$set": fields},
    )
    if not result.matched_count:
        return jsonify(code=1, message="Git 镜像不存在"), 404
    return jsonify(code=0, message="OK", data=None)


@metadata_bp.delete("/web-api/metadata/git-repositories/<mirror_id>")
@require_maintainer_permission
def delete_git_repository(mirror_id):
    if not ObjectId.is_valid(mirror_id) or not collection().delete_one(
        {**PUBLIC_METADATA_FILTER, "_id": ObjectId(mirror_id)}
    ).deleted_count:
        return jsonify(code=1, message="Git 镜像不存在"), 404
    return jsonify(code=0, message="OK", data=None)
