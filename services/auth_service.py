from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from werkzeug.security import generate_password_hash, check_password_hash
from app.extensions import client, logger, require_unique_email_index
from app.config import Config
from app.config_loader import config_loader
from Crypto.Cipher import PKCS1_OAEP
from Crypto.PublicKey import RSA
from datetime import timezone
from zoneinfo import ZoneInfo
import datetime
import SendEmailTool
import re
import base64

ACTIVE_USER = {"deletion_started_at": {"$exists": False}}

def decrypt_data(encrypted_data: str) -> str:
    """使用RSA私钥解密数据"""
    try:
        private_key_file = config_loader.RSA_PRIVATE_KEY_FILE
        with open(private_key_file, 'r') as f:
            private_key = RSA.import_key(f.read())
        cipher = PKCS1_OAEP.new(private_key)
        decrypted_data = cipher.decrypt(base64.b64decode(encrypted_data))
        return decrypted_data.decode()
    except Exception as e:
        logger.error(f"Decryption error: {e}")
        raise


def send_verification_email(email: str, code: str, ACTION_NAME="注册", EXPIRE_MINUTES=None, REQUEST_TYPE=None, TYPE_LABEL=None) -> bool:
    """发送验证码邮件，并在邮件中标注验证码类型。"""
    try:
        subject = Config.EMAIL_SUBJECT
        APP_NAME = Config.EMAIL_APP_NAME
        OFFICIAL_WEBSITE = Config.EMAIL_OFFICIAL_WEBSITE
        if EXPIRE_MINUTES is None:
            EXPIRE_MINUTES = Config.VERIFICATION_CODE_EXPIRE_MINUTES
        if TYPE_LABEL is None:
            TYPE_LABEL = ACTION_NAME

        type_message = TYPE_LABEL if REQUEST_TYPE is None else f"{TYPE_LABEL}（类型值：{REQUEST_TYPE}）"
        textbody = (
            f"您的验证码是: {code}\n"
            f"当前操作: {ACTION_NAME}\n"
            f"验证码类型: {type_message}\n"
            f"验证码有效期 {EXPIRE_MINUTES} 分钟，请勿泄露给他人。"
        )
        htmlbody = f"""
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <title>验证码邮件</title>
</head>
<body style="margin:0;padding:0;background-color:#f5f6f7;font-family:Arial,Helvetica,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0">
    <tr>
      <td align="center" style="padding:40px 0;">
        <table width="480" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:8px;padding:32px;">
          <tr>
            <td align="center" style="font-size:22px;font-weight:bold;color:#333333;padding-bottom:16px;">
              {APP_NAME}
            </td>
          </tr>
          <tr>
            <td style="font-size:14px;color:#555555;padding-bottom:12px;text-align:center;">
              你正在进行 <strong>{ACTION_NAME}</strong> 操作，请使用以下验证码完成验证：
            </td>
          </tr>
          <tr>
            <td style="font-size:13px;color:#666666;padding-bottom:20px;text-align:center;">
              验证码类型：<strong>{type_message}</strong>
            </td>
          </tr>
          <tr>
            <td align="center" style="padding:20px 0;">
              <div style="display:inline-block;font-size:32px;font-weight:bold;letter-spacing:6px;color:#2e86de;padding:12px 24px;border:1px dashed #2e86de;border-radius:6px;">
                {code}
              </div>
            </td>
          </tr>
          <tr>
            <td style="font-size:13px;color:#888888;text-align:center;padding-top:16px;">
              验证码有效期 {EXPIRE_MINUTES} 分钟，请勿泄露给他人。
            </td>
          </tr>
          <tr>
            <td style="padding:24px 0;">
              <hr style="border:none;border-top:1px solid #eeeeee;">
            </td>
          </tr>
          <tr>
            <td style="font-size:12px;color:#999999;text-align:center;line-height:1.6;">
              本邮件由 {APP_NAME} 系统自动发送，请勿回复<br>
              如非本人操作，请忽略本邮件
            </td>
          </tr>
          <tr>
            <td align="center" style="padding-top:16px;">
              <a href="{OFFICIAL_WEBSITE}" style="font-size:12px;color:#2e86de;text-decoration:none;">
                访问官网
              </a>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
        """
        SendEmailTool.send_email(
            email,
            subject,
            htmlbody,
            app_name=APP_NAME,
            body_type="html",
            text_body=textbody,
        )
        logger.info(f"Verification email sent to {email}, request_type: {REQUEST_TYPE}")
        return True
    except Exception as e:
        logger.error(f"Failed to send email: {e}")
        return False


def verify_user_credentials(email: str, password: str, *, include_pending_deletion=False) -> dict | None:
    """验证用户凭据"""
    query = {"email": email}
    if not include_pending_deletion:
        query.update(ACTIVE_USER)
    user = client.ht_server.users.find_one(query)
    
    if not user or not check_password_hash(user['password'], password):
        return None
    
    return user


def create_user_account(email: str, password: str, *, roles: dict | None = None) -> dict | None:
    """创建新用户账户"""
    require_unique_email_index()
    # 检查用户是否已存在
    existing_user = client.ht_server.users.find_one({"email": email})
    if existing_user:
        return None
    
    # 对密码进行哈希处理
    hashed_password = generate_password_hash(password)
        
    # 创建新用户
    new_user = {
        "email": email,
        "password": hashed_password,
        "NormalizedUserName": email,
        "UserName": email,
        "CreatedAt": datetime.datetime.utcnow(),
        "IsLicensedDeveloper": False,
        "IsMaintainer": False,
        # 现在默认用户的上传权限不过期
        "GachaLogExpireAt": "2099-01-01T00:00:00Z",
        "CdnExpireAt": "2099-01-01T00:00:00Z"
    }
    
    if roles:
        new_user.update(roles)
    try:
        result = client.ht_server.users.insert_one(new_user)
    except DuplicateKeyError:
        return None
    new_user['_id'] = result.inserted_id
    
    return new_user


def get_user_by_id(user_id: str) -> dict | None:
    """根据ID获取用户信息"""
    if not isinstance(user_id, str) or not ObjectId.is_valid(user_id):
        return None
    user = client.ht_server.users.find_one({"_id": ObjectId(user_id), **ACTIVE_USER})
    if user:
        user["_id"] = str(user["_id"])
    return user


def get_user_by_email(email: str) -> dict | None:
    """根据邮箱获取用户信息"""
    return client.ht_server.users.find_one({"email": email})


def update_user_password(email: str, password: str) -> dict | None:
    """根据邮箱更新用户密码并返回更新后的用户信息"""
    hashed_password = generate_password_hash(password)
    return client.ht_server.users.find_one_and_update(
        {"email": email, **ACTIVE_USER},
        {"$set": {"password": hashed_password}},
        return_document=ReturnDocument.AFTER
    )


def update_user_email(email: str, new_email: str) -> tuple[str, dict | None]:
    """更新用户邮箱，并同步客户端依赖的用户名字段"""
    require_unique_email_index()
    if email == new_email:
        return "same_email", None

    existing_user = get_user_by_email(email)
    if not existing_user:
        return "not_found", None

    if get_user_by_email(new_email):
        return "new_email_exists", None

    try:
        updated_user = client.ht_server.users.find_one_and_update(
            {"_id": existing_user["_id"], "email": email, **ACTIVE_USER},
            {"$set": user_email_fields(new_email)},
            return_document=ReturnDocument.AFTER
        )
    except DuplicateKeyError:
        return "new_email_exists", None

    if not updated_user:
        return "update_failed", None

    return "success", updated_user


def delete_user_account(email: str, user_id: ObjectId) -> dict | None:
    """删除用户账号及其关联数据"""
    return delete_user({"email": email, "_id": user_id})


def delete_user(query: dict) -> dict | None:
    db = client.ht_server
    # Keep the email reserved while retries finish deleting related data.
    user = db.users.find_one_and_update(
        {**query, **ACTIVE_USER},
        {"$currentDate": {"deletion_started_at": True}},
        projection={"email": 1, "deletion_started_at": 1},
        return_document=ReturnDocument.AFTER,
    )
    if user is None:
        user = db.users.find_one(
            {**query, "deletion_started_at": {"$exists": True}}, {"email": 1, "deletion_started_at": 1}
        )
    if not user:
        return None

    user_id = str(user["_id"])
    db.GachaLog.delete_many({"user_id": user_id})
    db.Achievement.delete_many({"_id.user_id": user_id})
    if user.get("email"):
        db.verification_codes.delete_many({
            "email": user["email"],
            "$or": [
                {"created_at": {"$lte": user["deletion_started_at"]}},
                {"created_at": {"$exists": False}},
            ],
        })
    db.users.delete_one({"_id": user["_id"], "deletion_started_at": {"$exists": True}})
    return user


def user_email_fields(email):
    return {"email": email, "NormalizedUserName": email, "UserName": email}


def get_users_with_search(query_text="", role=None, email=None, username=None, user_id=None,
                          is_licensed=None, *, page=None, page_size=20):
    """获取用户列表，支持多种筛选条件"""
    # 构建查询条件
    query = {}
    and_conditions = []

    # 通用搜索（q 参数）- 匹配用户名、邮箱、ID
    if query_text:
        or_conditions = []
        # 用户名模糊搜索
        or_conditions.append({
            "UserName": {"$regex": re.escape(query_text), "$options": "i"}
        })
        # 邮箱模糊搜索
        or_conditions.append({
            "email": {"$regex": re.escape(query_text), "$options": "i"}
        })
        # ObjectId 使用完整 ID 匹配。
        if ObjectId.is_valid(query_text):
            or_conditions.append({
                "_id": ObjectId(query_text)
            })
        and_conditions.append({"$or": or_conditions})

    # 按角色筛选
    if role:
        if role == "maintainer":
            and_conditions.append({"IsMaintainer": True})
        elif role == "developer":
            and_conditions.append({"IsLicensedDeveloper": True})
        elif role == "user":
            # user 表示既不是 maintainer 也不是 developer
            and_conditions.append({
                "$and": [
                    {"IsMaintainer": {"$ne": True}},
                    {"IsLicensedDeveloper": {"$ne": True}}
                ]
            })

    # 按邮箱筛选（支持模糊匹配）
    if email:
        and_conditions.append({
            "email": {"$regex": re.escape(email), "$options": "i"}
        })

    # 按用户名筛选（支持模糊匹配）
    if username:
        and_conditions.append({
            "UserName": {"$regex": re.escape(username), "$options": "i"}
        })

    if user_id:
        if ObjectId.is_valid(user_id):
            and_conditions.append({"_id": ObjectId(user_id)})
        else:
            and_conditions.append({"_id": {"$in": []}})

    # 按状态筛选
    if is_licensed:
        if is_licensed == "licensed":
            and_conditions.append({"IsLicensedDeveloper": True})
        elif is_licensed == "not-licensed":
            and_conditions.append({"IsLicensedDeveloper": {"$ne": True}})

    # 构建 AND 查询
    if and_conditions:
        if len(and_conditions) == 1:
            query = and_conditions[0]
        else:
            query = {"$and": and_conditions}

    collection = client.ht_server.users
    cursor = collection.find(query, {
        "email": 1, "UserName": 1, "NormalizedUserName": 1, "CreatedAt": 1,
        "IsMaintainer": 1, "IsLicensedDeveloper": 1, "GachaLogExpireAt": 1, "CdnExpireAt": 1,
    }).sort("_id", -1)
    total = None
    if page is not None:
        total = collection.count_documents(query)
        cursor = cursor.skip((page - 1) * page_size).limit(page_size)

    local_timezone = ZoneInfo("Asia/Shanghai")
    users = list(cursor)
    for u in users:
        u['_id'] = str(u['_id'])
        for key in ("IsMaintainer", "IsLicensedDeveloper"):
            u[key] = u.get(key) is True

        created_at = u.get("CreatedAt")
        if isinstance(created_at, datetime.datetime):
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)

            created_at_cst = created_at.astimezone(local_timezone)
            u["CreatedAt"] = created_at_cst.strftime("%Y-%m-%d %H:%M:%S")

    if page is None:
        return users
    return {"items": users, "total": total, "page": page, "page_size": page_size}
