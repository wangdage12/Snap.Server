import re

from bson import ObjectId
from flask import Blueprint, jsonify, request
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.security import generate_password_hash

from app import extensions
from app.decorators import require_full_admin_permission
from services.auth_service import ACTIVE_USER, create_user_account, delete_user, get_users_with_search, user_email_fields


users_bp = Blueprint("users", __name__, url_prefix="/web-api/users")
ROLE_FIELDS = ("IsMaintainer", "IsLicensedDeveloper")
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


@users_bp.errorhandler(extensions.EmailWritesUnavailable)
def email_writes_unavailable(_error):
    return jsonify(code=1, message="邮箱写入暂不可用，请联系运维"), 503


@users_bp.errorhandler(PyMongoError)
def user_database_unavailable(error):
    extensions.logger.warning("User management database request failed: %s", type(error).__name__)
    return jsonify(code=1, message="用户服务暂不可用，请重试"), 503


def user_fields(data, *, creating=False):
    if not isinstance(data, dict):
        raise ValueError("用户资料格式无效")

    fields = {}
    if creating or "email" in data:
        email = data.get("email")
        if not isinstance(email, str) or len(email.strip()) > 254 or not EMAIL_PATTERN.fullmatch(email.strip()):
            raise ValueError("请输入有效的邮箱地址")
        fields.update(user_email_fields(email.strip()))

    if creating or "password" in data:
        password = data.get("password")
        if not isinstance(password, str) or not 6 <= len(password) <= 256:
            raise ValueError("密码长度须在 6 到 256 个字符之间")
        fields["password"] = password

    for role in ROLE_FIELDS:
        if role in data:
            if not isinstance(data[role], bool):
                raise ValueError("角色字段必须为布尔值")
            fields[role] = data[role]
    return fields


@users_bp.get("")
@require_full_admin_permission
def list_users():
    args = request.args
    filters = [args.get(key, "").strip() for key in ("q", "role", "email", "username", "id", "is")]
    if "page" not in args and "page_size" not in args:
        # Preserve the list shape for callers that do not request pagination.
        return jsonify(code=0, message="OK", data=get_users_with_search(*filters))

    page = args.get("page", "1")
    page_size = args.get("page_size", "20")
    if not re.fullmatch(r"[0-9]{1,9}", page) or not re.fullmatch(r"[0-9]{1,3}", page_size):
        return jsonify(code=1, message="分页参数无效"), 400
    page, page_size = int(page), int(page_size)
    if page < 1 or not 1 <= page_size <= 100:
        return jsonify(code=1, message="分页参数无效"), 400

    data = get_users_with_search(*filters, page=page, page_size=page_size)
    return jsonify(code=0, message="OK", data=data)


@users_bp.post("")
@require_full_admin_permission
def create_user():
    try:
        fields = user_fields(request.get_json(silent=True), creating=True)
    except ValueError as error:
        return jsonify(code=1, message=str(error)), 400

    roles = {role: fields[role] for role in ROLE_FIELDS if role in fields}
    user = create_user_account(fields["email"], fields["password"], roles=roles)
    if user is None:
        return jsonify(code=1, message="该邮箱已被使用"), 409
    return jsonify(code=0, message="OK", data={"id": str(user["_id"])}), 201


@users_bp.put("/<user_id>")
@require_full_admin_permission
def edit_user(user_id):
    if not ObjectId.is_valid(user_id):
        return jsonify(code=1, message="用户不存在"), 404
    try:
        fields = user_fields(request.get_json(silent=True))
    except ValueError as error:
        return jsonify(code=1, message=str(error)), 400

    if ObjectId(user_id) == request.current_user["_id"] and any(fields.get(role) is False for role in ROLE_FIELDS):
        return jsonify(code=1, message="不能移除自己的管理员权限"), 409
    if not fields:
        return jsonify(code=1, message="请提供要更新的资料"), 400

    collection = extensions.client.ht_server.users
    if "email" in fields:
        extensions.require_unique_email_index()
    if "password" in fields:
        fields["password"] = generate_password_hash(fields["password"])
    try:
        result = collection.update_one({"_id": ObjectId(user_id), **ACTIVE_USER}, {"$set": fields})
    except DuplicateKeyError:
        return jsonify(code=1, message="该邮箱已被使用"), 409
    if not result.matched_count:
        return jsonify(code=1, message="用户不存在"), 404
    return jsonify(code=0, message="OK", data=None)


@users_bp.delete("/<user_id>")
@require_full_admin_permission
def remove_user(user_id):
    if not ObjectId.is_valid(user_id):
        return jsonify(code=1, message="用户不存在"), 404
    if ObjectId(user_id) == request.current_user["_id"]:
        return jsonify(code=1, message="不能删除自己的账号"), 409
    if delete_user({"_id": ObjectId(user_id)}) is None:
        return jsonify(code=1, message="用户不存在"), 404
    return jsonify(code=0, message="OK", data=None)
