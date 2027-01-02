from functools import wraps

from flask import request, jsonify, make_response
from bson import ObjectId
from app import extensions
from app.utils.jwt_utils import verify_token
from services.auth_service import ACTIVE_USER


def _require_roles(*roles):
    def decorate(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            scheme, _, token = request.headers.get("Authorization", "").partition(" ")
            user_id = verify_token(token) if scheme.lower() == "bearer" else None
            if not isinstance(user_id, str) or not ObjectId.is_valid(user_id):
                return jsonify(code=1, message="登录无效，请重新登录"), 401

            user = extensions.client.ht_server.users.find_one(
                {"_id": ObjectId(user_id), **ACTIVE_USER}, {"password": 0}
            )
            if not user:
                return jsonify(code=1, message="登录无效，请重新登录"), 401
            if not all(user.get(role) is True for role in roles):
                return jsonify(code=2, message="权限不足"), 403

            request.current_user = user
            response = make_response(view(*args, **kwargs))
            response.cache_control.no_store = True
            return response

        return wrapper
    return decorate


require_maintainer_permission = _require_roles("IsMaintainer")
require_developer_permission = _require_roles("IsLicensedDeveloper")
require_full_admin_permission = _require_roles("IsMaintainer", "IsLicensedDeveloper")
