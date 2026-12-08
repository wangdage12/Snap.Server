from datetime import datetime, timedelta, timezone
import secrets

from app.extensions import client


def parse_share_time(value, label):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label}格式无效")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{label}格式无效") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{label}必须包含时区")
    return parsed.astimezone(timezone.utc)


def _as_utc(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def create_share(user, data):
    kind = data.get("Type")
    archive = data.get("Archive")
    days = data.get("ExpireDays", 7)
    if kind not in ("gacha", "achievement"):
        raise ValueError("分享类型无效")
    if not isinstance(archive, str) or not archive.strip() or len(archive) > 100:
        raise ValueError("存档名称无效")
    archive = archive.strip()
    if type(days) is not int or not 1 <= days <= 30:
        raise ValueError("过期时间须在 1 至 30 天之间")

    if kind == "gacha":
        items, start, end = _gacha_share_data(user["_id"], archive, data)
    else:
        items = _achievement_share_data(user["_id"], archive)
        start, end = None, None

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=days)
    share_id = secrets.token_urlsafe(24)
    client.ht_server.shares.insert_one({
        "_id": share_id,
        "type": kind,
        "archive": archive,
        "owner_email": user.get("email", ""),
        "created_at": now,
        "expires_at": expires_at,
        "start_time": start,
        "end_time": end,
        "data": items,
    })
    return {"Id": share_id, "ExpiresAt": expires_at.isoformat()}


def _gacha_share_data(user_id, uid, data):
    start = parse_share_time(data.get("StartTime"), "开始时间")
    end = parse_share_time(data.get("EndTime"), "结束时间")
    if start and end and start > end:
        raise ValueError("开始时间不能晚于结束时间")

    entry = client.ht_server.GachaLog.find_one({"user_id": user_id, "Uid": uid}, {"data": 1})
    if not entry:
        raise ValueError("祈愿记录存档不存在")

    items = []
    for item in entry.get("data", []):
        if not isinstance(item, dict):
            continue
        raw_time = item.get("Time")
        try:
            item_time = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
        except ValueError:
            continue
        if item_time.tzinfo is None:
            item_time = item_time.replace(tzinfo=timezone.utc)
        item_time = item_time.astimezone(timezone.utc)
        if start and item_time < start:
            continue
        if end and item_time > end:
            continue
        items.append({key: item.get(key) for key in ("GachaType", "Id", "ItemId", "QueryType", "Time")})
    items.sort(key=lambda item: item.get("Id", 0))
    return items, start, end


def _achievement_share_data(user_id, name):
    entry = client.ht_server.Achievement.find_one({"_id": {"user_id": user_id, "name": name}}, {"items": 1})
    if not entry:
        raise ValueError("成就存档不存在")
    items = []
    for item in entry.get("items", []):
        if not isinstance(item, dict):
            continue
        if all(type(item.get(key)) is int for key in ("id", "current", "status", "timestamp")):
            items.append({key: item[key] for key in ("id", "current", "status", "timestamp")})
    items.sort(key=lambda item: item["id"])
    return items


def get_share(share_id):
    if not isinstance(share_id, str) or not 20 <= len(share_id) <= 80:
        return None
    share = client.ht_server.shares.find_one({
        "_id": share_id,
        "expires_at": {"$gt": datetime.now(timezone.utc)},
    })
    if not share:
        return None
    start = share.get("start_time")
    end = share.get("end_time")
    items = share["data"]
    if share["type"] == "gacha":
        items = sorted(items, key=lambda item: int(item.get("Id", 0)))
    return {
        "Type": share["type"],
        "Archive": share["archive"],
        "OwnerEmail": share["owner_email"],
        "CreatedAt": _as_utc(share["created_at"]).isoformat(),
        "ExpiresAt": _as_utc(share["expires_at"]).isoformat(),
        "StartTime": _as_utc(start).isoformat() if start else None,
        "EndTime": _as_utc(end).isoformat() if end else None,
        "Items": items,
    }
