from datetime import datetime, timezone
from flask import Blueprint, g, jsonify, request
from pymongo.errors import PyMongoError
from app.extensions import logger
from app.utils.jwt_utils import verify_token
from services.auth_service import get_user_by_id
from services.achievement_service import ConcurrentUploadError, delete_archive, get_archive_entries, get_items, upload_items

achievement_bp = Blueprint("achievement", __name__, url_prefix="/Achievement")


@achievement_bp.before_request
def authorize_achievement_cloud():
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    user_id = verify_token(token)
    user = get_user_by_id(user_id) if user_id else None
    if user is None:
        return jsonify(retcode=1, message="登录无效，请重新登录\nPlease login again", data=None), 401

    if user.get("IsLicensedDeveloper") is not True:
        try:
            expires_at = datetime.fromisoformat(user.get("GachaLogExpireAt", ""))
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            allowed = expires_at > datetime.now(timezone.utc)
        except (ValueError, TypeError):
            allowed = False
        if not allowed:
            return jsonify(retcode=1, message="云服务未开通或已到期\nCloud access is unavailable or expired", data=None), 403

    g.achievement_user_id = user["_id"]


@achievement_bp.errorhandler(PyMongoError)
def achievement_database_unavailable(error):
    logger.warning("Achievement cloud database request failed: %s", type(error).__name__)
    return jsonify(retcode=1, message="成就云服务暂不可用，请重试\nAchievement cloud service unavailable, please retry", data=None), 503


def parse_archive_request():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, None
    name = data.get("Name")
    if not isinstance(name, str) or not name.strip():
        return None, None
    return name, data


def is_valid_item(item):
    if not isinstance(item, dict):
        return False
    bounds = {
        "id": (1, 2**32 - 1),
        "current": (0, 2**32 - 1),
        "status": (-1, 3),
        "timestamp": (-62135596800, 253402300799),
    }
    return all(type(item.get(key)) is int and low <= item[key] <= high for key, (low, high) in bounds.items())


@achievement_bp.get("/Entries")
def achievement_entries():
    return jsonify(retcode=0, message="success", data=get_archive_entries(g.achievement_user_id))


@achievement_bp.post("/Retrieve")
def achievement_retrieve():
    name, _ = parse_archive_request()
    if name is None:
        return jsonify(retcode=2, message="存档名称无效\nInvalid archive name", data=None), 400
    items = get_items(g.achievement_user_id, name)
    if items is None:
        return jsonify(retcode=2, message="未找到云端存档\nCloud archive not found", data=None)
    return jsonify(retcode=0, message="success", data=items)


@achievement_bp.post("/Delete")
def achievement_delete():
    name, _ = parse_archive_request()
    if name is None:
        return jsonify(retcode=2, message="存档名称无效\\nInvalid archive name", data=None), 400
    if not delete_archive(g.achievement_user_id, name):
        return jsonify(retcode=2, message="未找到云端存档\\nCloud archive not found", data=None)
    return jsonify(retcode=0, message="云端成就存档已删除\\nCloud achievement archive deleted", data=None)


@achievement_bp.post("/Upload")
@achievement_bp.post("/Sync")
def achievement_upload():
    name, data = parse_archive_request()
    items = data.get("Items") if data is not None else None
    if name is None or not isinstance(items, list) or not all(map(is_valid_item, items)):
        return jsonify(retcode=2, message="上传数据无效\nInvalid upload data", data=None), 400

    records = [{key: item[key] for key in ("id", "current", "status", "timestamp")} for item in items]
    try:
        merged = upload_items(g.achievement_user_id, name, records)
    except ConcurrentUploadError:
        return jsonify(retcode=1, message="云端存档正在更新，请重试\nCloud archive changed, please retry", data=None)
    is_sync = request.path.endswith("/Sync")
    message = "成就已同步\nAchievements synchronized" if is_sync else "成就已上传\nAchievements uploaded"
    return jsonify(retcode=0, message=message, data=merged if is_sync else None)
