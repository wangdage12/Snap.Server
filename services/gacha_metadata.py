import json
from zipfile import ZipFile


TALENT_MATERIAL_TYPE = 20


def build_gacha_items(archive):
    with ZipFile(archive) as package:
        names = set(package.namelist())
        locales = {
            entry.split("/")[1] for entry in names
            if entry.startswith("Genshin/") and entry.count("/") == 2 and entry.endswith("/Material.json")
        }
        for locale in sorted(locales, key=lambda value: (value != "CHS", value != "EN", value)):
            root = f"Genshin/{locale}"
            avatars = sorted(
                name for name in names
                if name.startswith(f"{root}/Avatar/") and name.count("/") == 3 and name.endswith(".json")
            )
            if avatars and f"{root}/Weapon.json" in names:
                return _read_items(package, root, avatars)
    raise ValueError("元数据包缺少完整的角色、武器和材料数据")


def build_achievement_metadata(archive):
    with ZipFile(archive) as package:
        names = set(package.namelist())
        locales = {
            entry.split("/")[1] for entry in names
            if entry.startswith("Genshin/") and entry.count("/") == 2 and entry.endswith("/Achievement.json")
        }
        for locale in sorted(locales, key=lambda value: (value != "CHS", value != "EN", value)):
            root = f"Genshin/{locale}"
            achievement_path = f"{root}/Achievement.json"
            goal_path = f"{root}/AchievementGoal.json"
            if achievement_path in names and goal_path in names:
                achievements = json.loads(package.read(achievement_path))
                goals = json.loads(package.read(goal_path))
                if isinstance(achievements, list) and isinstance(goals, list):
                    return {"achievements": achievements, "goals": goals}
    raise ValueError("元数据包缺少完整的成就数据")


def _read_items(package, root, avatars):
    items = {}

    def add(item, kind, quality_key):
        if not isinstance(item, dict):
            raise ValueError(f"{kind} 元数据格式无效")
        item_id, name, icon, quality = (item.get(key) for key in ("Id", "Name", "Icon", quality_key))
        if (type(item_id) is not int or item_id <= 0 or not isinstance(name, str)
                or not isinstance(icon, str) or type(quality) is not int):
            raise ValueError(f"{kind} 元数据字段无效，物品 ID：{item_id}")
        items[item_id] = {"id": item_id, "name": name, "icon": icon, "quality": quality, "type": kind}

    for kind, filename in (("material", "Material.json"), ("weapon", "Weapon.json")):
        data = json.loads(package.read(f"{root}/{filename}"))
        if not isinstance(data, list) or not data:
            raise ValueError(f"{filename} 元数据格式无效")
        for item in data:
            # The previous web catalogue included talent and constellation materials.
            if kind == "material" and isinstance(item, dict) and item.get("MaterialType") != TALENT_MATERIAL_TYPE:
                continue
            add(item, kind, "RankLevel")
    for avatar in avatars:
        add(json.loads(package.read(avatar)), "avatar", "Quality")
    return items
