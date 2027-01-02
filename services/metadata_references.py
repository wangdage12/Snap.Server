"""Read-only name and image lookups for the developer workspace."""
import json
import re
import sqlite3
from collections import OrderedDict
from decimal import Decimal
from threading import Lock
from zipfile import BadZipFile, ZipFile

from app.extensions import logger
from services.metadata_editor import MetadataEditor, read_text

KINDS = {
    "Avatar": "角色", "Weapon": "武器", "Monster": "怪物", "Material": "物品",
    "DisplayItem": "展示物品", "Item": "物品", "Achievement": "成就",
    "AchievementGoal": "成就辑", "Reliquary": "圣遗物", "ReliquarySet": "圣遗物套装",
    "ProfilePicture": "头像", "NameCard": "名片", "Chapter": "章节", "Furniture": "摆设",
    "FurnitureSuite": "摆设套装", "HyperLinkName": "词条", "GachaEvent": "祈愿活动",
    "TowerSchedule": "深境螺旋", "HardChallengeSchedule": "幽境危战",
}
NESTED = {
    "Skills": "技能", "Inherents": "固有天赋", "Talents": "命之座", "EnergySkill": "元素爆发",
    "Costumes": "装扮", "TraceEffect": "游迹特效", "NameCard": "名片",
}
IMAGES = {
    "Icon": "图标", "SideIcon": "侧面头像", "FrontIcon": "正面头像", "AwakenIcon": "突破后图标",
    "PicturePrefix": "名片背景", "Pictures": "背景图", "Background": "背景图",
    "Banner": "活动海报", "Banner2": "第二张海报", "ImageTitle": "标题图",
    "SerialNumberIcon": "序号图标", "ItemIcon": "物品图标", "MapIcon": "地图图标",
    "EffectIcon": "效果图标", "TabIcon": "分类图标",
}
DIRECTORIES = {
    "角色": "AvatarIcon", "武器": "EquipIcon", "怪物": "MonsterIcon", "物品": "ItemIcon",
    "展示物品": "ItemIcon", "成就": "AchievementIcon", "成就辑": "AchievementIcon",
    "圣遗物": "RelicIcon", "圣遗物套装": "RelicIcon", "名片": "NameCardIcon",
    "装扮": "AvatarIcon", "游迹特效": "TraceEffectIcon", "命之座": "Talent",
    "技能": "Skill", "元素爆发": "Skill", "固有天赋": "Skill", "章节": "ChapterIcon",
}
EXTENSION = re.compile(r"\.(?:png|webp|jpe?g|gif|bmp|ico|avif)$", re.I)


def _stem(path):
    return EXTENSION.sub("", path.split("?")[0].split("#")[0].rsplit("/", 1)[-1])


def _id(value):
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, Decimal) and value > 0 and value.adjusted() < 40 and value == value.to_integral_value():
        return str(int(value))
    if isinstance(value, str) and re.fullmatch(r"[1-9]\d{0,39}", value):
        return value


def _name(row):
    for key in ("Name", "Title", "MonsterName", "BuffName"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:160]
    return ""


class References:
    def __init__(self):
        self.entries = {}
        self.icons = {}

    def _icon(self, category, stem, description):
        if not stem:
            return
        for key in (stem.casefold(), (category + "/" + stem).casefold()):
            matches = self.icons.setdefault(key, [])
            if len(matches) < 3 and description not in matches:
                matches.append(description)

    def _images(self, kind, owner, field, raw):
        stem = _stem(raw)
        category = DIRECTORIES.get(kind, "")
        label = IMAGES.get(field, "图片")
        self._icon(category, stem, f"{owner}的{label}")
        # Derived names follow the desktop metadata icon converters.
        if field == "PicturePrefix":
            self._icon("NameCardPic", stem + "_P", f"{owner}的背景图")
            self._icon("NameCardPicAlpha", stem + "_Alpha", f"{owner}的透明背景图")
        if field not in ("Icon", "FrontIcon"):
            return
        if stem.startswith("UI_AvatarIcon_"):
            suffix = stem.removeprefix("UI_AvatarIcon_")
            self._icon("AvatarIconCircle", stem, f"{owner}的圆形头像")
            self._icon("AvatarCard", stem + "_Card", f"{owner}的角色卡片")
            self._icon("GachaAvatarIcon", "UI_Gacha_AvatarIcon_" + suffix, f"{owner}的祈愿头像")
            self._icon("GachaAvatarImg", "UI_Gacha_AvatarImg_" + suffix, f"{owner}的祈愿立绘")
            self._icon("Costume", "UI_Costume_" + suffix, f"{owner}的装扮立绘")
        elif stem.startswith("UI_EquipIcon_"):
            self._icon("GachaEquipIcon", "UI_Gacha_" + stem[3:], f"{owner}的祈愿图标")

    def _walk(self, node, kind, owner="", field=""):
        if isinstance(node, list):
            for item in node:
                self._walk(item, kind, owner, field)
        elif isinstance(node, dict):
            name = _name(node)
            if field in NESTED:
                kind = NESTED[field]
                owner = f"{owner}的{kind}" + (f"「{name}」" if name else "")
            elif name:
                owner = f"{kind}「{name}」"
            if name:
                keys = ["Id", "id", "ID"]
                if kind == "圣遗物套装":
                    keys.append("SetId")
                if kind == "圣遗物":
                    keys.append("Ids")
                if kind == "怪物":
                    keys.append("DescribeId")
                for key in keys:
                    values = node.get(key)
                    for value in values if isinstance(values, list) else (values,):
                        identifier = _id(value)
                        if identifier:
                            category = "怪物图鉴" if key == "DescribeId" else kind
                            self.entries.setdefault((identifier, category), {
                                "id": identifier, "kind": category, "name": name,
                            })
            if not owner:
                owner = kind + (" #" + str(node["Id"]) if _id(node.get("Id")) else "")
            for key, value in node.items():
                if isinstance(value, (dict, list, str)):
                    self._walk(value, kind, owner, key)
        elif isinstance(node, str) and node and len(node) < 512:
            if field in IMAGES or field.endswith(("Icon", "Image", "Picture")) or node.startswith("UI_"):
                self._images(kind, owner, field, node)

    def load(self, paths, read, locale):
        # Read the requested language first. Fill gaps in partially translated
        # records from CHS (or EN) without replacing localized names.
        chosen = {}
        priorities = (locale.upper(), "CHS", "EN")
        for path in sorted(paths):
            parts = path.split("/")
            if parts[0] != "Genshin" or len(parts) < 2 or not path.lower().endswith(".json"):
                continue
            lang = parts[1].upper() if len(parts) > 2 else ""
            relative = "/".join(parts[2:]) if lang else parts[1]
            rank = priorities.index(lang) if lang in priorities else len(priorities)
            chosen.setdefault(relative, []).append((rank, path))
        for relative, candidates in chosen.items():
            file_type = relative.split("/")[0].rsplit(".", 1)[0]
            for _, path in sorted(candidates):
                try:
                    data = json.loads(read(path), parse_float=Decimal)
                    self._walk(data, KINDS.get(file_type, file_type))
                except (ValueError, RecursionError, BadZipFile):
                    logger.warning("Skipping invalid reference file %s", path)
                    continue
                if locale.upper() == "CHS" or not path.upper().startswith(f"GENSHIN/{locale.upper()}/"):
                    break
        return self

    def describe(self, path):
        folder = path.rsplit("/", 2)[-2]
        stem = _stem(path).casefold()
        matches = self.icons.get(folder.casefold() + "/" + stem) or self.icons.get(stem)
        return "；".join(matches) if matches else ""


class ReferenceCache:
    """Bound the per-worker cache and invalidate on publication or editor revision changes."""
    def __init__(self, metadata):
        self.metadata = metadata
        self.cache = OrderedDict()
        self.lock = Lock()

    def _cached(self, key, build):
        with self.lock:
            if key not in self.cache:
                self.cache[key] = build()
                if len(self.cache) > 4:
                    self.cache.popitem(last=False)
            self.cache.move_to_end(key)
            return self.cache[key]

    def approved(self, locale):
        editor = MetadataEditor(self.metadata)
        with editor.transaction() as db:
            revision, source = db.execute("SELECT revision,source FROM state").fetchone()
            manifest = dict(db.execute("SELECT path,hash FROM files"))
            db.commit()  # Release the snapshot before waiting on the cache lock.
            refs = self._cached(("editor", revision, locale), lambda: References().load(
                manifest, lambda path: read_text(db, manifest[path]), locale))
            return refs, source

    def _published(self, digest):
        def build():
            with ZipFile(self.metadata.archive_path(digest)) as archive:
                return References().load(archive.namelist(), archive.read, "CHS")
        return self._cached(("published", digest), build)

    def descriptions(self, paths):
        if not paths:
            return {}
        sources = []
        # Image work must continue when no metadata has been installed yet.
        try:
            source = None
            if (self.metadata.data_dir / "editor" / "editor.sqlite").is_file():
                approved, source = self.approved("CHS")
                sources.append(approved)
            latest = MetadataEditor(self.metadata).latest()
            if latest and latest != source:
                sources.insert(0, self._published(latest))
        except (OSError, sqlite3.Error, ValueError, BadZipFile):
            logger.warning("Image descriptions partially unavailable", exc_info=True)
        result = {}
        for path in paths:
            for refs in sources:
                description = refs.describe(path)
                if description:
                    result[path] = description
                    break
        return result
