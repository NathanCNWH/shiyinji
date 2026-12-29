"""Opt-in local speakers. Only explicitly approved lines can become reference samples."""

import math
import struct
import unicodedata
from collections import defaultdict

from fastapi import HTTPException

from . import speakers

# Reference the existing acoustic cache instead of persisting a second copy of
# someone's voice. Snapshot eligibility at import, including recordings that
# may sit unprocessed in the queue for days before their turn.
SCHEMA = """
CREATE TABLE IF NOT EXISTS family_members(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 name TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS member_samples(
 line_id INTEGER PRIMARY KEY REFERENCES speaker_features(line_id) ON DELETE CASCADE,
 member_id INTEGER NOT NULL REFERENCES family_members(id) ON DELETE CASCADE,
 confirmed_at INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS samples_by_member ON member_samples(member_id);
CREATE TABLE IF NOT EXISTS member_matches(
 line_id INTEGER PRIMARY KEY REFERENCES speaker_features(line_id) ON DELETE CASCADE,
 member_id INTEGER NOT NULL REFERENCES family_members(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS matches_by_member ON member_matches(member_id);
CREATE TABLE IF NOT EXISTS member_exclusions(
 line_id INTEGER PRIMARY KEY REFERENCES lines(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS member_scope(
 recording TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
 member_id INTEGER NOT NULL REFERENCES family_members(id) ON DELETE CASCADE,
 PRIMARY KEY(recording,member_id)
);
CREATE TABLE IF NOT EXISTS member_rematch(
 clip TEXT PRIMARY KEY REFERENCES clips(id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS member_capture_eligibility AFTER INSERT ON recordings BEGIN
 INSERT INTO member_scope(recording, member_id)
 SELECT NEW.id, s.member_id FROM member_samples s JOIN family_members m ON m.id=s.member_id
 WHERE m.enabled=1 GROUP BY s.member_id HAVING COUNT(*)>=2;
END;
CREATE TRIGGER IF NOT EXISTS member_sample_removed AFTER DELETE ON member_samples BEGIN
 DELETE FROM member_matches WHERE member_id=OLD.member_id;
 DELETE FROM member_scope WHERE member_id=OLD.member_id
     AND (SELECT COUNT(*) FROM member_samples WHERE member_id=OLD.member_id)<2;
END;
CREATE TRIGGER IF NOT EXISTS member_profile_disabled AFTER UPDATE OF enabled ON family_members
 WHEN NEW.enabled=0 BEGIN
 DELETE FROM member_matches WHERE member_id=NEW.id;
 DELETE FROM member_scope WHERE member_id=NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS member_feature_changed
 AFTER UPDATE OF signature,embedding,voiced_ms ON speaker_features
 WHEN OLD.signature<>NEW.signature OR OLD.embedding IS NOT NEW.embedding
      OR OLD.voiced_ms<>NEW.voiced_ms BEGIN
 DELETE FROM member_samples WHERE line_id=NEW.line_id;
 DELETE FROM member_matches WHERE line_id=NEW.line_id;
END;
"""

MIN_VOICE_MS = 1800
MIN_SECOND = 0.55
MIN_SCORE = 0.65
MIN_MARGIN = 0.10


def _installed(db):
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='family_members'"
        ).fetchone()
        is not None
    )


def aliases(db) -> list[str]:
    """Local redaction inputs only. Never include these in outbound prompts."""
    labels = {r[0] for r in db.execute("SELECT DISTINCT label FROM speaker_manual")}
    if _installed(db):
        labels.update(r[0] for r in db.execute("SELECT name FROM family_members"))
    return sorted(labels, key=lambda s: (-len(s), s))


def mark_rematch(db, cid: str):
    if _installed(db):
        db.execute("INSERT OR IGNORE INTO member_rematch(clip) VALUES(?)", (cid,))


def corrected(db, lid: int, label: str):
    """An explicit correction vetoes automatic naming even after a manual undo."""
    if _installed(db):
        sample = db.execute(
            """SELECT m.name FROM member_samples s JOIN family_members m ON m.id=s.member_id
               WHERE s.line_id=?""",
            (lid,),
        ).fetchone()
        if sample and sample["name"] != label:
            raise HTTPException(
                409, "这句已登记为家庭成员样本，请先移除原样本，再更正讲话人。"
            )
        db.execute("DELETE FROM member_matches WHERE line_id=?", (lid,))
        db.execute("INSERT OR IGNORE INTO member_exclusions VALUES(?)", (lid,))


def _feature(row):
    if row["voiced_ms"] < MIN_VOICE_MS or not row["embedding"]:
        return None
    try:
        return speakers._unit(speakers.VECTOR.unpack(row["embedding"]))
    except (ValueError, TypeError, struct.error):
        return None


def _identify(voice, profiles, eligible):
    """Require two agreeing samples, absolute confidence and separation from runners-up."""
    if not voice:
        return None
    ranks = []
    for mid, examples in profiles.items():
        similarities = sorted((math.sumprod(voice, x) for x in examples), reverse=True)
        if not similarities:
            continue
        # A single reference can block an ambiguous match but cannot name a line.
        ranks.append(
            (sum(similarities[:2]) / min(2, len(similarities)), mid, similarities)
        )
    if not ranks:
        return None
    ranks.sort(reverse=True)
    score, mid, hits = ranks[0]
    if (
        mid not in eligible
        or len(hits) < 2
        or hits[1] < MIN_SECOND
        or score < MIN_SCORE
    ):
        return None
    if len(ranks) > 1 and score - ranks[1][0] < MIN_MARGIN:
        return None
    return mid


def match_clip(store, cid):
    """Only an imported-after-enrollment clip or an explicit rematch may acquire names."""
    with store.db() as db:
        if not _installed(db):
            return
        db.execute("BEGIN IMMEDIATE")
        manual = db.execute("DELETE FROM member_rematch WHERE clip=?", (cid,)).rowcount
        profiles = defaultdict(list)
        for row in db.execute(
            """SELECT s.member_id, f.voiced_ms,f.embedding FROM member_samples s
               JOIN family_members m ON s.member_id=m.id
               JOIN speaker_features f ON s.line_id=f.line_id WHERE m.enabled=1"""
        ):
            voice = _feature(row)
            if voice:
                profiles[row["member_id"]].append(voice)
        if not profiles:
            return
        eligible = (
            set(profiles)
            if manual
            else {
                r[0]
                for r in db.execute(
                    """SELECT ms.member_id FROM member_scope ms
                   JOIN clips c ON c.parent=ms.recording WHERE c.id=?""",
                    (cid,),
                )
            }
        )
        if not eligible:
            return
        db.execute(
            "DELETE FROM member_matches WHERE line_id IN (SELECT id FROM lines WHERE clip=?)",
            (cid,),
        )
        matches = []
        for row in db.execute(
            """SELECT l.id,f.voiced_ms,f.embedding FROM lines l
               JOIN speaker_features f ON f.line_id=l.id WHERE l.clip=?
               AND l.id NOT IN (SELECT line_id FROM member_samples)
               AND l.id NOT IN (SELECT line_id FROM speaker_manual)
               AND l.id NOT IN (SELECT line_id FROM member_exclusions)""",
            (cid,),
        ):
            member = _identify(_feature(row), profiles, eligible)
            if member is not None:
                matches.append((row["id"], member))
        db.executemany(
            "INSERT INTO member_matches(line_id,member_id) VALUES(?,?)", matches
        )


def annotate(db, lines):
    """Overlay the display name on an already annotated session. No feature columns."""
    for row in lines:
        row["member_id"] = None
        row["speaker_source"] = "manual" if row["speaker_manual"] else "session"
    if not lines or not _installed(db):
        return
    for i in range(0, len(lines), 400):
        subset = {r["id"]: r for r in lines[i : i + 400] if not r["speaker_manual"]}
        if not subset:
            continue
        marks = ",".join("?" for _ in subset)
        for item in db.execute(
            f"""SELECT l.id,m.id AS mid,m.name,s.line_id AS sample
                FROM lines l LEFT JOIN member_samples s ON s.line_id=l.id
                LEFT JOIN member_matches a ON a.line_id=l.id
                JOIN family_members m ON m.id=COALESCE(s.member_id,a.member_id)
                WHERE l.id IN ({marks}) AND (s.line_id IS NOT NULL OR m.enabled=1)""",
            tuple(subset),
        ):
            row = subset[item["id"]]
            row["member_id"] = item["mid"]
            row["speaker"] = item["name"]
            row["speaker_source"] = "sample" if item["sample"] is not None else "auto"
            row["speaker_linked"] = True


def _member(db, mid):
    if not db.execute("SELECT 1 FROM family_members WHERE id=?", (mid,)).fetchone():
        raise HTTPException(404, "找不到该家庭成员。")


def _name(db, value, mid=None):
    if not isinstance(value, str) or any(
        unicodedata.category(c).startswith("C") for c in value
    ):
        raise HTTPException(400, "请输入有效的成员名称。")
    name = value.strip()
    if not 1 <= len(name) <= 16:
        raise HTTPException(400, "家庭成员名称需为 1 至 16 个字符。")
    key = "".join(name.split())
    for row in db.execute("SELECT id,name FROM family_members"):
        if row["id"] != mid and "".join(row["name"].split()) == key:
            raise HTTPException(409, "已存在同名的家庭成员，请换一个容易区分的名称。")
    return name


def _confirmed(body):
    if body.get("confirm") is not True:
        raise HTTPException(400, "请先确认本次操作。")


def _candidate(db, lid, mid):
    _member(db, mid)
    row = db.execute(
        """SELECT l.id,l.clip,l.start_ms,l.end_ms,c.start_ms AS clip_start_ms,
                  c.end_ms AS clip_end_ms, f.signature,f.voiced_ms,f.embedding,s.member_id
           FROM lines l JOIN clips c ON l.clip=c.id
           LEFT JOIN speaker_features f ON f.line_id=l.id
           LEFT JOIN member_samples s ON s.line_id=l.id
           WHERE l.id=? AND c.done=1 AND l.id NOT IN (SELECT line_id FROM line_deletions) AND l.clip NOT IN (SELECT clip FROM clip_deletions)""",
        (lid,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到已完成转写的这句录音。")
    if (
        row["member_id"] is None
        and db.execute(
            """SELECT 1 FROM speaker_manual s JOIN family_members m ON m.id=?
           WHERE s.line_id=? AND s.label<>m.name""",
            (mid, lid),
        ).fetchone()
    ):
        raise HTTPException(
            409, "这句已手动标给其他讲话人，请先核对并更正或撤销原标注。"
        )
    if row["member_id"] not in (None, mid):
        raise HTTPException(409, "这句录音已登记给另一位成员，请先核对并移除原样本。")
    if (
        not row["clip_start_ms"]
        <= row["start_ms"]
        < row["end_ms"]
        <= row["clip_end_ms"]
    ):
        raise HTTPException(400, "这句时间超出录音范围，请换一句。")
    if not MIN_VOICE_MS <= row["end_ms"] - row["start_ms"] <= 30000:
        raise HTTPException(400, "这句太短或太长，请选择 3 到 10 秒的清晰单人录音。")
    return row


def _prepare(store, lid, mid):
    """If needed, compute just the chosen line's feature outside the write lock."""
    with store.db() as db:
        row = _candidate(db, lid, mid)
        if not speakers.available():
            if row["signature"] is not None:
                return None
            raise HTTPException(409, "本机讲话人模型尚未就绪，请先检查模型目录。")
        python, model = speakers._files()
        path, version, windows = speakers._snapshot(store, db, row["clip"], model)
        target = next(w for w in windows if w[0] == lid)
        if row["signature"] == f"{version}:{target[1]}:{target[2]}":
            return None
    duration, vector = speakers._extract(python, model, path, [target])[lid]
    return path, version, target, duration, vector


def _enroll(store, mid, lid):
    try:
        prepared = _prepare(store, lid, mid)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = _candidate(db, lid, mid)
            if row["member_id"] == mid and not prepared:
                return
            if prepared:
                original, revision, target, duration, vector = prepared
                path, version, windows = speakers._snapshot(
                    store, db, row["clip"], speakers._files()[1]
                )
                if original != path or revision != version or target not in windows:
                    raise HTTPException(409, "录音已发生变化，请重新回听并确认。")
                db.execute(
                    """INSERT INTO speaker_features(line_id,signature,voiced_ms,embedding)
                       VALUES(?,?,?,?) ON CONFLICT(line_id) DO UPDATE SET signature=excluded.signature,
                       voiced_ms=excluded.voiced_ms, embedding=excluded.embedding, number=NULL
                       WHERE speaker_features.signature <> excluded.signature""",
                    (lid, f"{version}:{target[1]}:{target[2]}", duration, vector),
                )
                row = _candidate(db, lid, mid)
            if row["signature"] is None or not _feature(row):
                raise HTTPException(
                    400, "这句有效人声不足或有混声，请换一段清晰、连续的单人录音。"
                )
            # Do not count the same sound twice when old ASR spans overlap.
            if db.execute(
                """SELECT 1 FROM member_samples s JOIN lines l ON l.id=s.line_id
                   WHERE l.clip=? AND l.start_ms<? AND l.end_ms>? LIMIT 1""",
                (row["clip"], row["end_ms"], row["start_ms"]),
            ).fetchone():
                raise HTTPException(
                    409, "这句和已登记的样本有重叠，请选另一句独立录音。"
                )
            db.execute(
                "INSERT INTO member_samples(line_id,member_id) VALUES(?,?)", (lid, mid)
            )
            db.execute("DELETE FROM member_matches WHERE line_id=?", (lid,))
    except (OSError, ValueError, StopIteration):
        raise HTTPException(
            409, "未能从这句录音提取声音特征，请核对音频和本机模型。"
        ) from None


def _list(db):
    members = {
        r["id"]: {
            "id": r["id"],
            "name": r["name"],
            "enabled": bool(r["enabled"]),
            "samples": [],
        }
        for r in db.execute("SELECT id,name,enabled FROM family_members ORDER BY id")
    }
    for row in db.execute(
        """SELECT s.member_id,s.line_id,l.clip,l.start_ms,l.end_ms,c.start_ms AS clip_start_ms
           FROM member_samples s JOIN lines l ON l.id=s.line_id JOIN clips c ON l.clip=c.id
           ORDER BY l.start_ms DESC,l.id DESC"""
    ):
        sample = dict(row)
        members[sample.pop("member_id")]["samples"].append(sample)
    for profile in members.values():
        profile["sample_count"] = len(profile["samples"])
        profile["ready"] = profile["enabled"] and profile["sample_count"] >= 2
    return list(members.values())


def install(app, store):
    @app.get("/api/members")
    def list_members():
        with store().db() as db:
            db.execute("BEGIN")
            return {"members": _list(db), "available": speakers.available()}

    @app.post("/api/members")
    def create_member(data: dict):
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            name = _name(db, data.get("name"))
            mid = db.execute(
                "INSERT INTO family_members(name) VALUES(?)", (name,)
            ).lastrowid
        return {"ok": True, "id": mid}

    @app.post("/api/members/{mid}")
    def change_member(mid: int, data: dict):
        if not data or set(data) - {"name", "enabled"}:
            raise HTTPException(400, "请提供新的名称或匹配开关。")
        if "enabled" in data and type(data["enabled"]) is not bool:
            raise HTTPException(400, "匹配开关必须为布尔值。")
        with store().db() as db:
            db.execute("BEGIN IMMEDIATE")
            _member(db, mid)
            if "name" in data:
                db.execute(
                    "UPDATE family_members SET name=? WHERE id=?",
                    (_name(db, data["name"], mid), mid),
                )
            if "enabled" in data:
                db.execute(
                    "UPDATE family_members SET enabled=? WHERE id=?",
                    (data["enabled"], mid),
                )
        return {"ok": True}

    @app.post("/api/members/{mid}/delete")
    def delete_member(mid: int, data: dict):
        _confirmed(data)
        with store().db() as db:
            if not db.execute("DELETE FROM family_members WHERE id=?", (mid,)).rowcount:
                raise HTTPException(404, "该成员已不存在。")
        return {"ok": True}

    @app.post("/api/members/{mid}/samples")
    def add_sample(mid: int, data: dict):
        lid = data.get("line_id")
        if data.get("confirm") is not True:
            raise HTTPException(
                400, "请回听确认这句话是该成员本人所说，并确认已征得本人同意。"
            )
        if type(lid) is not int or not 0 < lid < 2**63:
            raise HTTPException(400, "请选择一句有效的录音。")
        _enroll(store(), mid, lid)
        return {"ok": True}

    @app.post("/api/members/{mid}/samples/{lid}/remove")
    def remove_sample(mid: int, lid: int, data: dict):
        _confirmed(data)
        with store().db() as db:
            if not db.execute(
                "DELETE FROM member_samples WHERE line_id=? AND member_id=?", (lid, mid)
            ).rowcount:
                raise HTTPException(404, "找不到该成员的这条样本。")
            db.execute("INSERT OR IGNORE INTO member_exclusions VALUES(?)", (lid,))
        return {"ok": True}
