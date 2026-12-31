"""Clip-local evidence for changes of speaker. No audio, text or family names."""

import json
from collections import defaultdict

_KEY = "turn-groups:v1:"
_HISTORY = "turns:________:"  # SQL LIKE pattern for turns:YYYYMMDD:<clip>.
_BATCH = 400


def _rows(db, cids):
    marks = ",".join("?" for _ in cids)
    current = defaultdict(dict)
    for cid, lid, start, end, number in db.execute(
        f"""SELECT l.clip,l.id,l.start_ms,l.end_ms,f.number
            FROM lines l LEFT JOIN speaker_features f ON f.line_id=l.id
            WHERE l.clip IN ({marks})""",
        cids,
    ):
        current[cid][lid] = (start, end, number)
    return current


def _valid(group, rows, used):
    if not isinstance(group, (tuple, list)) or not group:
        return False
    stop = None
    for item in group:
        if not isinstance(item, (tuple, list)) or len(item) != 4:
            return False
        lid, start, end, label = item
        if (
            type(lid) is not int
            or lid in used
            or lid not in rows
            or type(start) is not int
            or type(end) is not int
            or start >= end
            or (stop is not None and start < stop)
            or (start, end) != rows[lid][:2]
            or (label is not None and (type(label) is not int or label < 0))
        ):
            return False
        stop = end
    return True


def save(db, cid, groups):
    """Persist all split windows with their lines, inside the caller's transaction."""
    if not groups:
        return
    current = _rows(db, [cid])[cid]
    used = set()
    for group in groups:
        if not _valid(group, current, used):
            raise ValueError("分句的讲话人分组与录音不符。")
        used.update(item[0] for item in group)
    db.execute(
        """INSERT INTO recap_cursor(day,stamp) VALUES(?,?)
           ON CONFLICT(day) DO UPDATE SET stamp=excluded.stamp""",
        (_KEY + cid, json.dumps(groups, separators=(",", ":"))),
    )


def _legacy(record, rows, known):
    # Early history runs recorded the child IDs but only the *parent's*
    # former number. Snapshot each child's own number before reclustering.
    if not isinstance(record, dict):
        return []
    ids = record.get("child_ids")
    if (
        not isinstance(ids, list)
        or len(ids) < 2
        or any(type(lid) is not int or lid not in rows for lid in ids)
        or record.get("source_id") != ids[0]
        or ids[0] in known
    ):
        return []
    start, end = record.get("start_ms"), record.get("end_ms")
    if (
        type(start) is not int
        or type(end) is not int
        or rows[ids[0]][0] < start
        or rows[ids[-1]][1] > end
    ):
        return []
    return [(lid, *rows[lid]) for lid in ids]


def _batch(db, cids, remember):
    active = defaultdict(list)
    history = defaultdict(list)
    marks = ",".join("?" for _ in cids)
    for key, value in db.execute(
        f"""SELECT day,stamp FROM recap_cursor WHERE day IN ({marks})
            OR (day LIKE ? AND substr(day,{len(_HISTORY) + 1}) IN ({marks})) ORDER BY day""",
        (*(_KEY + cid for cid in cids), _HISTORY + "%", *cids),
    ):
        try:
            data = json.loads(value)
        except (ValueError, RecursionError, TypeError):
            continue
        if key.startswith(_KEY) and isinstance(data, list):
            active[key[len(_KEY) :]] = data
        elif (
            isinstance(data, dict)
            and isinstance(data.get("undo"), list)
            and data["undo"]
        ):
            history[key[len(_HISTORY) :]].extend(data["undo"])
    needed = sorted(active.keys() | history.keys())
    if not needed:
        return {}
    current = _rows(db, needed)
    result = {}
    for cid in needed:
        rows = current[cid]
        known = set()
        for group in active[cid]:
            # Do not re-import stale labels for a previously pinned window
            # whose source timings have since changed.
            if (
                isinstance(group, list)
                and group
                and isinstance(group[0], list)
                and group[0]
                and type(group[0][0]) is int
            ):
                known.add(group[0][0])
        old = [_legacy(record, rows, known) for record in history[cid]]
        groups = []
        for group in active[cid] + old:
            if _valid(group, rows, result):
                groups.append(group)
                for lid, _, _, label in group:
                    result[lid] = (cid, group[0][0], label)
        if remember and len(groups) > len(active[cid]):
            save(db, cid, groups)
    return result


def evidence(db, cids, *, remember=False):
    """Map line ID to (clip, source window, anonymous label or None).

    Labels may repeat in unrelated windows. Zero is a valid model label.
    Include hidden and corrected rows for stable grouping; the caller owns
    eligibility for display and family matching. Only regroup may materialize
    a legacy checkpoint under the diary writer lock.
    """
    keys = [cids] if isinstance(cids, str) else list(dict.fromkeys(cids))
    out = {}
    for i in range(0, len(keys), _BATCH):
        out.update(_batch(db, keys[i : i + _BATCH], remember))
    return out
