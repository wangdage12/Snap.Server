from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
from pymongo.errors import PyMongoError

from app.extensions import logger
from app.config import Config
from app.utils.jwt_utils import verify_token
from services.auth_service import get_user_by_id
from services.share_service import create_share, get_share


share_bp = Blueprint("share", __name__)


def current_user():
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    user_id = verify_token(token) if scheme.lower() == "bearer" else None
    return get_user_by_id(user_id) if user_id else None


def has_cloud_access(user):
    if user.get("IsLicensedDeveloper") is True:
        return True
    try:
        expires_at = datetime.fromisoformat(user.get("GachaLogExpireAt", ""))
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at > datetime.now(timezone.utc)
    except (ValueError, TypeError):
        return False


@share_bp.post("/Share/Create")
def create_share_link():
    user = current_user()
    if user is None:
        return jsonify(retcode=1, message="登录无效，请重新登录\nPlease login again", data=None), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(retcode=2, message="分享参数无效", data=None), 400
    if data.get("Type") == "achievement" and not has_cloud_access(user):
        return jsonify(retcode=1, message="成就云服务未开通或已到期", data=None), 403

    try:
        result = create_share(user, data)
    except ValueError as error:
        return jsonify(retcode=2, message=str(error), data=None), 400
    except PyMongoError as error:
        logger.warning("Could not create share link: %s", type(error).__name__)
        return jsonify(retcode=1, message="分享服务暂不可用，请重试", data=None), 503

    result["Url"] = f"{Config.WEB_BASE_URL}/share/{result['Id']}"
    return jsonify(retcode=0, message="success", data=result)


@share_bp.get("/Share/<share_id>")
def read_share_link(share_id):
    try:
        data = get_share(share_id)
    except PyMongoError as error:
        logger.warning("Could not read share link: %s", type(error).__name__)
        return jsonify(retcode=1, message="分享服务暂不可用，请重试", data=None), 503
    if data is None:
        return jsonify(retcode=2, message="分享链接不存在或已过期", data=None), 404
    response = jsonify(retcode=0, message="success", data=data)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response
