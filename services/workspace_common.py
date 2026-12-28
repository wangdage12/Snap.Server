import re


class Conflict(ValueError):
    """The viewed state is no longer current."""


def checked_path(path, prefix):
    if not isinstance(path, str) or not path.startswith(prefix) or len(path) > 512:
        raise ValueError(f"路径须以 {prefix} 开头")
    for part in path.split("/"):
        if (not part or part.endswith((" ", ".")) or len(part.encode()) > 240
                or re.search(r'[\x00-\x1f<>:"\\|?*]', part)
                or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", part)):
            raise ValueError("路径包含无效的目录或文件名")
    return path
