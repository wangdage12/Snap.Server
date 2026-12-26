from bson import ObjectId
from pymongo.errors import DuplicateKeyError
from app.extensions import client


class ConcurrentUploadError(Exception):
    pass


def get_archive_entries(user_id):
    entries = client.ht_server.Achievement.find({"_id.user_id": user_id}, {"_id": 1, "items": 1})
    return sorted(
        ({"Name": entry["_id"]["name"], "ItemCount": len(entry.get("items", []))} for entry in entries),
        key=lambda entry: entry["Name"],
    )


def get_items(user_id, name):
    entry = client.ht_server.Achievement.find_one({"_id": {"user_id": user_id, "name": name}})
    return entry["items"] if entry else None


def delete_archive(user_id, name):
    result = client.ht_server.Achievement.delete_one({"_id": {"user_id": user_id, "name": name}})
    return result.deleted_count > 0


def achievement_progress(item):
    return item["status"], item["current"], item["timestamp"]


def upload_items(user_id, name, items):
    collection = client.ht_server.Achievement
    archive_id = {"user_id": user_id, "name": name}

    for _ in range(5):
        entry = collection.find_one({"_id": archive_id})
        merged = {item["id"]: item for item in entry["items"]} if entry else {}
        for item in items:
            previous = merged.get(item["id"])
            if previous is None or achievement_progress(item) > achievement_progress(previous):
                merged[item["id"]] = item

        records = list(merged.values())
        revision = ObjectId()
        if entry is None:
            try:
                collection.insert_one({"_id": archive_id, "items": records, "revision": revision})
                return records
            except DuplicateKeyError:
                continue

        if records == entry["items"]:
            return records

        result = collection.update_one(
            {"_id": archive_id, "revision": entry["revision"]},
            {"$set": {"items": records, "revision": revision}},
        )
        if result.matched_count:
            return records

    raise ConcurrentUploadError
