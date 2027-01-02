"""Three-way merge of JSON values. Missing files/fields are distinct from JSON null."""
from decimal import Decimal

import simplejson as json

MISSING = object()


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 对象含有重复字段")
    return result


def parse(text):
    if text is None:
        return MISSING
    try:
        return json.loads(text, use_decimal=True, object_pairs_hook=_unique)
    except (RecursionError, json.JSONDecodeError) as error:
        raise ValueError(f"JSON 无效：{error}") from error


def encode(value):
    if value is MISSING:
        return None
    return json.dumps(value, ensure_ascii=False, use_decimal=True, separators=(",", ":"))


def same(left, right):
    if left is right:
        return True
    if type(left) is not type(right):
        return type(left) in (int, Decimal) and type(right) in (int, Decimal) and left == right
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    return left == right


def _index(rows, key):
    table = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get(key)) not in (str, int, Decimal) or row[key] in table:
            return None
        table[row[key]] = row
    return table


def _pointer(path, key):
    return path + "/" + str(key).replace("~", "~0").replace("/", "~1")


def _combined_order(primary, secondary):
    # Retain the placement of newly inserted records next to their old neighbours.
    before = {}
    added = []
    for key in secondary:
        if key in primary:
            before[key] = added
            added = []
        else:
            added.append(key)
    for key in primary:
        yield from before.get(key, ())
        yield key
    yield from added


def _shared_insertions(order, shared, old):
    # Compare partitions around common additions. Reordering existing IDs within
    # one partition does not change their position relative to an insertion.
    groups = {}
    anchor = None
    for key in order:
        if key not in shared:
            continue
        if key not in old:
            anchor = key
        groups.setdefault(anchor, set()).add(key)
    return list(groups.items())


def merge(base, incoming, current, conflicts, path=""):
    """Keep the proposed side of overlaps for explicit review, never auto-approve."""
    if same(incoming, base):
        return current
    if same(current, base) or same(incoming, current):
        return incoming
    values = (base, incoming, current)
    if all(isinstance(v, dict) for v in values):
        result = {}
        for key in dict.fromkeys([*current, *incoming]):
            value = merge(*(v.get(key, MISSING) for v in values), conflicts, _pointer(path, key))
            if value is not MISSING:
                result[key] = value
        return result
    if all(isinstance(v, list) for v in values):
        for key in ("Id", "id", "ID"):
            tables = [_index(v, key) for v in values]
            if None in tables:
                continue
            old, proposed, latest = tables
            shared = proposed.keys() & latest.keys()
            common = old.keys() & shared
            orders = [[k for k in table if k in common] for table in tables]
            insertion_conflict = (shared != common and
                                  _shared_insertions(proposed, shared, old) != _shared_insertions(latest, shared, old))
            if insertion_conflict or (orders[1] != orders[0] and orders[1] != orders[2]):
                if insertion_conflict or orders[2] != orders[0]:
                    conflicts.append(path + "/@order")
                primary, secondary = proposed, latest
            else:
                primary, secondary = latest, proposed
            result = []
            for identity in _combined_order(primary, secondary):
                value = merge(*(t.get(identity, MISSING) for t in tables), conflicts,
                              _pointer(path, f"{key}={identity}"))
                if value is not MISSING:
                    result.append(value)
            return result
        # Without identities a structural edit could shift unrelated elements.
        if len(base) == len(incoming) == len(current):
            return [merge(*rows, conflicts, _pointer(path, i)) for i, rows in enumerate(zip(*values))]
    conflicts.append(path or "/")
    return incoming
