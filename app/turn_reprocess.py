"""Re-evaluate one diary clip. Inference runs outside the caller's write lock."""

import re
from collections import defaultdict
from dataclasses import dataclass, field

from . import (
    highlights,
    local_asr,
    member_backfill,
    members,
    retention,
    speakers,
    turn_groups,
    turns,
)
from .store import day_of


@dataclass(repr=False)
class _Plan:
    store: object
    cid: str
    lo: int
    hi: int
    snapshot: tuple | None = None
    audio: tuple | None = None
    windows: dict = field(default_factory=dict)
    features: dict = field(default_factory=dict)
    protected: int = 0


def _highlights(db, cid, ids):
    # Include inactive/favorited highlights and their secondary source files.
    items = [
        dict(r)
        for r in db.execute(
            "SELECT id,clip,first_line,last_line,start_ms,end_ms FROM highlights"
        )
    ]
    highlights.decorate(db, items, dialogue=False)
    positions = {lid: i for i, lid in enumerate(ids)}
    locked = set()
    for item in items:
        for source in item["sources"]:
            if source["clip"] != cid:
                continue
            i = positions.get(source["first_line"])
            j = positions.get(source["last_line"])
            if i is None or j is None or i > j:
                return set(ids)
            locked.update(ids[i : j + 1])
    return locked


def _read(db, cid):
    clip = db.execute(
        """SELECT c.start_ms,c.end_ms,c.clean,c.parent,c.done,r.state
           FROM clips c JOIN recordings r ON r.id=c.parent
           WHERE c.id=? AND c.id NOT IN (SELECT clip FROM clip_deletions)""",
        (cid,),
    ).fetchone()
    if not clip:
        return None
    if (
        not clip["done"]
        or clip["state"] != "ready"
        or db.execute(
            "SELECT 1 FROM speaker_jobs WHERE clip=? AND state IN ('working','queued')",
            (cid,),
        ).fetchone()
    ):
        raise ValueError("录音还在处理中，请稍后重试。")
    rows = {
        r["id"]: dict(r)
        for r in db.execute(
            """SELECT l.id,l.start_ms,l.end_ms,l.speaker,l.text,
                   f.signature,f.embedding,f.voiced_ms,f.number,m.member_id,
                   (EXISTS(SELECT 1 FROM speaker_manual WHERE line_id=l.id)
                   OR EXISTS(SELECT 1 FROM line_text_versions WHERE line_id=l.id)
                   OR EXISTS(SELECT 1 FROM line_deletions WHERE line_id=l.id)
                   OR EXISTS(SELECT 1 FROM member_samples WHERE line_id=l.id)
                   OR EXISTS(SELECT 1 FROM member_exclusions WHERE line_id=l.id)) AS held
               FROM lines l LEFT JOIN speaker_features f ON f.line_id=l.id
               LEFT JOIN member_matches m ON m.line_id=l.id
               WHERE l.clip=? ORDER BY l.start_ms,l.id""",
            (cid,),
        )
    }
    locked = _highlights(db, cid, list(rows))
    if db.execute(
        "SELECT 1 FROM refinements WHERE kind='clip' AND target=?", (cid,)
    ).fetchone():
        locked.update(rows)
    for (key,) in db.execute("SELECT day FROM recap_cursor WHERE day LIKE 'mark:%'"):
        lid = key.rsplit(":", 1)[-1]
        if lid.isdecimal() and int(lid) in rows:
            locked.add(int(lid))
    for (target,) in db.execute(
        "SELECT target FROM refinements WHERE kind IN ('line','turn_source')"
    ):
        if target.isdecimal() and int(target) in rows:
            locked.add(int(target))
    evidence = turn_groups.evidence(db, cid)
    groups = defaultdict(list)
    prev = None
    for lid, row in rows.items():
        a, b, who = row["start_ms"], row["end_ms"], row["speaker"]
        if lid in evidence:
            _, source, label = evidence[lid]
            groups[source].append((lid, a, b, label))
        if (
            row["held"]
            or not row["text"].strip()
            or (
                who not in ("", "未确认", speakers.UNKNOWN, "未知", speakers.MULTIPLE)
                and not re.fullmatch(r"(?:讲话人|说话人) [0-9]+", who)
            )
        ):
            locked.add(lid)
        if prev and a < prev["end_ms"]:
            locked.update((prev["id"], lid))
        if not prev or b > prev["end_ms"]:
            prev = row
    for group in groups.values():
        # A warning is one unsplit window. Only this kind may be upgraded.
        if len(group) > 1 or rows[group[0][0]]["speaker"] != speakers.MULTIPLE:
            locked.update(item[0] for item in group)
    return dict(clip), rows, locked, groups


def _decide(client, pcm, base, row):
    a, b, who, text = (row[k] for k in ("start_ms", "end_ms", "speaker", "text"))
    parts = turns._clauses(text)
    found = None
    if parts or (
        b - a >= 3000 and not retention.filler(text) and not retention.placeholder(text)
    ):
        found = turns._split(client, pcm, base, (a, b, who, text), parts)
    if not found:
        return [(a, b, who, text, None)]
    if len(found) == 1:
        if tuple(found[0]) != (a, b, speakers.MULTIPLE, text, None):
            raise ValueError("多人标记与原句不符。")
        return found
    cursor = a
    for start, end, actor, word, label in found:
        if (
            type(start) is not int
            or type(end) is not int
            or start != cursor
            or not start < end <= b
            or actor != "未确认"
            or not word.strip()
            or type(label) is not int
            or label < 0
        ):
            raise ValueError("分句时间或讲话人不可靠。")
        cursor = end
    if (
        cursor != b
        or "".join(p[3] for p in found) != text
        or len({p[4] for p in found}) < 2
    ):
        raise ValueError("分句与原文不一致。")
    return found


def prepare(store, cid, lo, hi, *, client):
    """Read a stable proposal source, then compute changes without writing."""
    plan = _Plan(store, cid, lo, hi)
    with store.db() as db:
        plan.snapshot = _read(db, cid)
        if not plan.snapshot:
            return plan
        clip, rows, locked, _ = plan.snapshot
        selected = []
        for lid, r in rows.items():
            if not lo <= r["start_ms"] < hi:
                continue
            if lid in locked or r["end_ms"] > hi:
                plan.protected += 1
                continue
            selected.append(lid)
        if not selected:
            return plan
        python, model = speakers._files()
        if not speakers.available():
            raise ValueError("讲话人模型不可用。")
        plan.audio = speakers._snapshot(store, db, cid, model)
    path, version, _ = plan.audio
    pcm = local_asr.read_pcm(path)
    base = clip["start_ms"]
    requests, keys = [], []
    for lid in selected:
        row = rows[lid]
        if (
            not base <= row["start_ms"] < row["end_ms"] <= clip["end_ms"]
            or (row["end_ms"] - base) * turns._BYTES_MS > len(pcm) + turns._BYTES_MS - 2
        ):
            raise ValueError("原句时间超出录音。")
        found = _decide(client, pcm, base, row)
        plan.windows[lid] = found
        for i, (a, b, who, _, _) in enumerate(found):
            if who == speakers.MULTIPLE:
                continue
            sig = f"{version}:{a - base}:{b - base}"
            if len(found) == 1 and row["signature"] == sig:
                plan.features[lid, i] = (sig, row["voiced_ms"], row["embedding"])
            elif not 1200 <= b - a <= 30000:
                plan.features[lid, i] = (sig, 0, None)
            else:
                requests.append((len(keys), a - base, b - base))
                keys.append((lid, i, sig))
    if requests:
        measured = speakers._extract(python, model, path, requests)
        for index, (lid, i, sig) in enumerate(keys):
            plan.features[lid, i] = (sig, *measured[index])
    return plan


def _occupied(db, cid, lo, hi):
    session = speakers._groups(db, day_of(lo))[cid]
    used = set()
    for i in range(0, len(session), 400):
        chunk = session[i : i + 400]
        marks = ",".join("?" for _ in chunk)
        for number, manual, old in db.execute(
            f"""SELECT DISTINCT f.number,m.label,l.speaker FROM lines l
                LEFT JOIN speaker_features f ON f.line_id=l.id
                LEFT JOIN speaker_manual m ON m.line_id=l.id
                WHERE l.clip IN ({marks}) AND l.start_ms>=? AND l.start_ms<?""",
            (*chunk, lo, hi),
        ):
            if number:
                used.add(number)
            for label in (manual, old):
                if match := re.fullmatch(r"(?:讲话人|说话人) ([0-9]+)", label or ""):
                    used.add(int(match[1]))
    return used


def _save(db, plan, stats):
    _, rows, _, groups = plan.snapshot
    groups = dict(groups)
    used = None
    changed = False
    eligible = set()
    for source, parts in plan.windows.items():
        row = rows[source]
        split = len(parts) > 1
        if not split and parts[0][2] == speakers.MULTIPLE:
            if row["speaker"] != speakers.MULTIPLE:
                db.execute(
                    "UPDATE lines SET speaker=? WHERE id=?", (speakers.MULTIPLE, source)
                )
                # Presence of even an empty feature masks the warning in the UI.
                db.execute(
                    """DELETE FROM speaker_features WHERE line_id=?
                           AND NOT EXISTS(SELECT 1 FROM member_samples WHERE line_id=?)""",
                    (source, source),
                )
                groups[source] = [(source, row["start_ms"], row["end_ms"], None)]
                stats["multiple"] += 1
                changed = True
            continue
        if split:
            if used is None:
                used = _occupied(db, plan.cid, plan.lo, plan.hi)
            groups[source] = []
            changed = True
            stats["splits"] += 1
            stats["added"] += len(parts) - 1
        numbers = {}
        for index, (a, b, who, text, label) in enumerate(parts):
            lid = source
            if index:
                lid = db.execute(
                    "INSERT INTO lines(clip,start_ms,end_ms,speaker,text) VALUES(?,?,?,?,?)",
                    (plan.cid, a, b, who, text),
                ).lastrowid
            elif split:
                db.execute(
                    "UPDATE lines SET start_ms=?,end_ms=?,speaker=?,text=? WHERE id=?",
                    (a, b, who, text, lid),
                )
            number = row["number"]
            if split:
                groups[source].append((lid, a, b, label))
                if label not in numbers:
                    n = 1
                    while n in used:
                        n += 1
                    used.add(n)
                    numbers[label] = n
                number = numbers[label]
            eligible.add(lid)
            feature = plan.features[source, index]
            if not split and (
                row["signature"] == feature[0]
                or (row["signature"] is None and not feature[2])
            ):
                continue
            if (
                db.execute(
                    """INSERT INTO speaker_features(line_id,signature,voiced_ms,embedding,number)
                   VALUES(?,?,?,?,?) ON CONFLICT(line_id) DO UPDATE SET
                   signature=excluded.signature,voiced_ms=excluded.voiced_ms,
                   embedding=excluded.embedding,number=excluded.number
                   WHERE NOT EXISTS(SELECT 1 FROM member_samples WHERE line_id=?)""",
                    (lid, *feature, number, lid),
                ).rowcount
                != 1
            ):
                raise ValueError("检测到新声纹样本，请重试。")
    if changed:
        turn_groups.save(db, plan.cid, list(groups.values()))
    if eligible:
        profiles = members.profiles(db)
        active = {mid for mid, voices in profiles.items() if len(voices) >= 2}
        targets = [
            r
            for r in member_backfill.candidates(
                db, " AND l.clip=?", (plan.cid,), recheck=True
            )
            if r["id"] in eligible
        ]
        scores = members._predictions(
            targets, profiles, active, turn_groups.evidence(db, plan.cid), {}, {}
        )
        accepted = [(lid, mid) for lid, (mid, _) in scores.items() if mid is not None]
        db.executemany(
            "DELETE FROM member_matches WHERE line_id=? AND member_id=?",
            [
                (r["id"], r["previous_id"])
                for r in targets
                if r["previous_id"] and scores[r["id"]][0] is None
            ],
        )
        member_backfill.save_matches(db, accepted)
        stats["matched"] = len(accepted)


def apply(db, prepared):
    """Caller holds BEGIN IMMEDIATE and commits progress with these changes."""
    plan = prepared
    stats = {
        "scanned": 0,
        "splits": 0,
        "added": 0,
        "multiple": 0,
        "matched": 0,
        "protected": plan.protected,
        "skipped": 0,
    }
    if not plan.windows:
        stats["skipped"] = 1
        return stats
    current = _read(db, plan.cid)
    if current is None:
        stats["skipped"] = 1
        return stats
    if (
        current != plan.snapshot
        or speakers._snapshot(plan.store, db, plan.cid, speakers._files()[1])
        != plan.audio
    ):
        raise ValueError("录音、标记或文稿已变化，请重试。")
    stats["scanned"] = len(plan.windows)
    _save(db, plan, stats)
    after = db.execute(
        "SELECT text FROM lines WHERE clip=? ORDER BY start_ms,id", (plan.cid,)
    ).fetchall()
    rows = plan.snapshot[1]
    if len(after) != len(rows) + stats["added"] or "".join(
        r[0] for r in after
    ) != "".join(r["text"] for r in rows.values()):
        raise ValueError("分句与原文不一致，请回滚本段。")
    return stats
