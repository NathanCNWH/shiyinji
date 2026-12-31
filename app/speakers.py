"""Local conversation matching with a separate, opt-in family name overlay."""

import base64
import json
import math
import os
import re
import struct
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from . import turn_groups
from .store import bounds, day_of

SCHEMA = """
CREATE TABLE IF NOT EXISTS speaker_features(
    line_id INTEGER PRIMARY KEY REFERENCES lines(id) ON DELETE CASCADE,
    signature TEXT NOT NULL, voiced_ms INTEGER NOT NULL, embedding BLOB,
    number INTEGER
);
CREATE TABLE IF NOT EXISTS speaker_manual(
    line_id INTEGER PRIMARY KEY REFERENCES lines(id) ON DELETE CASCADE,
    label TEXT NOT NULL
);
"""

UNKNOWN = "待确认"
MULTIPLE = "多人待确认"
GAP = 90_000
VECTOR = struct.Struct("<192f")
WORKER = Path(__file__).with_name("speaker_worker.py")
REVISION = "campplus-2"


def _files():
    default = WORKER.resolve().parents[1] / "private" / "local-asr"
    root = Path(os.getenv("DIARY_LOCAL_ASR_ROOT", "").strip() or default).absolute()
    exe = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    return root / "qwen" / ".venv" / exe, root / "speakers" / "campplus.onnx"


def available() -> bool:
    try:
        return all(
            not str(p).startswith(("\\\\", "//"))
            and p.is_file()
            and p.stat().st_size > 0
            for p in (WORKER, *_files())
        )
    except (OSError, ValueError):
        return False


def _groups(db, day):
    """Index all clips by recording time, not upload/analysis order."""
    lo, hi = bounds(date.fromisoformat(day))
    clips = db.execute(
        """SELECT c.id,c.parent,c.start_ms,c.end_ms,i.kind,i.device,i.source
           FROM clips c LEFT JOIN incoming i ON i.recording=c.parent
           WHERE c.start_ms<? AND c.end_ms>? ORDER BY c.start_ms,c.id""",
        (hi, lo),
    )
    current, index = {}, {}
    for c in clips:
        if c["kind"] == "continuous" and c["device"] and c["source"]:
            key = ("device", c["device"], c["source"])
        else:
            key = ("file", c["parent"])
        last_end, members = current.get(key, (0, []))
        if c["start_ms"] > last_end + GAP:
            members = []
        members.append(c["id"])
        index[c["id"]] = members
        current[key] = max(last_end, c["end_ms"]), members
    return index


def _days(db, cid):
    clip = db.execute("SELECT start_ms,end_ms FROM clips WHERE id=?", (cid,)).fetchone()
    if not clip:
        raise ValueError("找不到对应录音片段。")
    return sorted({day_of(clip["start_ms"]), day_of(clip["end_ms"] - 1)})


def session_clips(db, cid: str) -> list[str]:
    # A clip straddling midnight may need work on both sides. The actual
    # matching and label options are still computed separately for each day.
    return list(
        dict.fromkeys(
            member for day in _days(db, cid) for member in _groups(db, day)[cid]
        )
    )


def annotate(db, lines: list[dict]) -> None:
    """Hydrate speaker names only. The caller never receives any embedding."""
    by_day = defaultdict(list)
    for row in lines:
        by_day[day_of(row["start_ms"])].append(row)
    for day, items in by_day.items():
        groups = _groups(db, day)
        labels, options = {}, defaultdict(dict)
        for r in db.execute(
            """SELECT l.id,l.clip,l.speaker,f.line_id,f.number,m.label FROM lines l
               LEFT JOIN speaker_features f ON f.line_id=l.id
               LEFT JOIN speaker_manual m ON m.line_id=l.id
               WHERE l.start_ms>=? AND l.start_ms<? AND l.id NOT IN (SELECT line_id FROM line_deletions) AND l.clip NOT IN (SELECT clip FROM clip_deletions) ORDER BY l.start_ms,l.id""",
            bounds(date.fromisoformat(day)),
        ):
            prior = r["speaker"] if r["line_id"] is None else ""
            if prior in ("未确认", "未知"):
                prior = ""
            automatic = f"讲话人 {r['number']}" if r["number"] else prior
            speaker = r["label"] or automatic or UNKNOWN
            labels[r["id"]] = (
                speaker,
                bool(r["label"]),
                bool(r["label"] or r["number"]),
            )
            if speaker not in (UNKNOWN, MULTIPLE) and r["clip"] in groups:
                options[groups[r["clip"]][0]][speaker] = None
        for item in items:
            cid = item.get("clip") or item["recording_id"]
            first = groups.get(cid, (cid,))[0]
            item["speaker"], item["speaker_manual"], item["speaker_linked"] = (
                labels.get(item["id"], (UNKNOWN, False, False))
            )
            item["session_id"] = day + "/" + first
            item["speaker_options"] = list(options[first])
    from . import members

    members.annotate(db, lines)


def correct(store, line_id: int, label: str, *, member_id=None):
    from . import members

    if not isinstance(label, str) or any(
        unicodedata.category(c).startswith("C") for c in label
    ):
        raise ValueError("请输入有效的讲话人名称。")
    label = label.strip()
    if len(label) > 16:
        raise ValueError("讲话人名称最多 16 个字符。")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "SELECT 1 FROM lines WHERE id=? AND id NOT IN (SELECT line_id FROM line_deletions) AND clip NOT IN (SELECT clip FROM clip_deletions)",
            (line_id,),
        ).fetchone():
            raise ValueError("找不到这句录音。")
        if member_id is not None:
            profile = members._member(db, member_id)
            if not profile["enabled"]:
                from fastapi import HTTPException

                raise HTTPException(409, "该成员已停用，请重新选择。")
            label = profile["name"]
        if label:
            members.corrected(db, line_id, label, member_id)
            db.execute(
                """INSERT INTO speaker_manual VALUES(?,?)
                   ON CONFLICT(line_id) DO UPDATE SET label=excluded.label""",
                (line_id, label),
            )
            if member_id is not None:
                db.execute(
                    """INSERT INTO manual_members(line_id,member_id) VALUES(?,?)
                       ON CONFLICT(line_id) DO UPDATE SET member_id=excluded.member_id""",
                    (line_id, member_id),
                )
            elif members._installed(db):
                db.execute("DELETE FROM manual_members WHERE line_id=?", (line_id,))
        else:
            db.execute("DELETE FROM speaker_manual WHERE line_id=?", (line_id,))


def _unit(values):
    norm = math.sqrt(math.sumprod(values, values))
    if not math.isfinite(norm) or norm < 1e-6:
        raise ValueError("讲话人特征不可用。")
    return tuple(x / norm for x in values)


def _assign(features, reserved=()):
    """Conservative incremental clustering, then retain established display numbers."""
    centers, sums, existing, members = [], [], [], []
    # Cached anchors precede newly arrived speech, so a late arrival before
    # the first recording cannot renumber all speakers. Short lines never seed.
    ordered = sorted(
        features,
        key=lambda r: (r["voiced_ms"] < 1800, not r["number"], r["start_ms"], r["id"]),
    )
    for r in ordered:
        if not r["embedding"] or r["voiced_ms"] < 1200:
            continue
        x = _unit(VECTOR.unpack(r["embedding"]))
        scores = sorted(
            ((math.sumprod(x, v), i) for i, v in enumerate(centers)), reverse=True
        )
        short = r["voiced_ms"] < 1800
        if not scores or scores[0][0] < 0.30:
            if short:
                continue
            idx = len(centers)
            centers.append(x)
            sums.append(x)
            existing.append(Counter())
            members.append([])
        else:
            best, idx = scores[0]
            if best < (0.62 if short else 0.48) or (
                len(scores) > 1 and best - scores[1][0] < 0.08
            ):
                continue
            if not short:
                sums[idx] = tuple(a + b for a, b in zip(sums[idx], x))
                centers[idx] = _unit(sums[idx])
        members[idx].append(r["id"])
        if r["number"]:
            existing[idx][r["number"]] += 1

    # Two previously separate sessions may each have a speaker 1. Keep each
    # number for its strongest prior cluster. New voices take unused numbers.
    votes = sorted(
        (-n, index, num)
        for index, counts in enumerate(existing)
        for num, n in counts.items()
    )
    numbers, taken = {}, set(reserved)
    for _, idx, num in votes:
        if idx not in numbers and num not in taken:
            numbers[idx] = num
            taken.add(num)
    next_number = 1
    assigned = {}
    for idx, ids in enumerate(members):
        if idx not in numbers:
            while next_number in taken:
                next_number += 1
            numbers[idx] = next_number
            taken.add(next_number)
        assigned.update(dict.fromkeys(ids, numbers[idx]))
    return assigned


def _session_numbers(rows, groups):
    """Honor local changes of speaker without treating them as voiceprints."""
    ordinary, windows, occupied = [], defaultdict(list), set()
    for row in rows:
        for label in (row["manual_label"], row["legacy_label"]):
            match = re.fullmatch(r"(?:讲话人|说话人) ([0-9]{1,10})", label or "")
            if match:
                occupied.add(int(match[1]))
        if row["voiced_ms"] is None:
            continue  # another upload in this session is awaiting extraction
        group = groups.get(row["id"])
        if group is None:
            ordinary.append(row)
        elif group[2] is not None:
            windows[group].append(row)
        # A deliberately uncertain interval must stay unassigned.

    # A late upload can join two sessions which used the same display number.
    # Keep the earliest window's number, leaving later windows free to move.
    assigned, reserved, pending = {}, set(), []
    for items in sorted(
        windows.values(), key=lambda g: min((r["start_ms"], r["id"]) for r in g)
    ):
        votes = Counter(r["number"] for r in items if r["number"])
        number = next((n for n, _ in votes.most_common() if n not in reserved), None)
        if number:
            reserved.add(number)
            assigned.update((r["id"], number) for r in items)
        else:
            pending.append(items)
    assigned.update(_assign(ordinary, reserved))
    occupied.update(assigned.values())
    number = 1
    for items in pending:
        while number in occupied:
            number += 1
        assigned.update((r["id"], number) for r in items)
        number += 1
    return assigned


def _regroup(db, cid):
    for day in _days(db, cid):
        member_ids = _groups(db, day)[cid]
        lo, hi = bounds(date.fromisoformat(day))
        rows = []
        for i in range(0, len(member_ids), 400):
            chunk = member_ids[i : i + 400]
            marks = ",".join("?" for _ in chunk)
            rows.extend(
                db.execute(
                    f"""SELECT l.id,l.start_ms,f.embedding,f.voiced_ms,f.number,
                           m.label AS manual_label,
                           CASE WHEN f.line_id IS NULL THEN l.speaker END AS legacy_label
                    FROM lines l LEFT JOIN speaker_features f ON f.line_id=l.id
                    LEFT JOIN speaker_manual m ON m.line_id=l.id
                    WHERE l.start_ms>=? AND l.start_ms<? AND l.clip IN ({marks})""",
                    (lo, hi, *chunk),
                )
            )
        groups = turn_groups.evidence(db, member_ids, remember=True)
        assigned = _session_numbers(rows, groups)
        db.executemany(
            "UPDATE speaker_features SET number=? WHERE line_id=?",
            [
                (assigned.get(r["id"]), r["id"])
                for r in rows
                if r["number"] != assigned.get(r["id"])
            ],
        )


def _extract(python, model, path, lines):
    """Pass only local paths and time windows, never DB access or transcript text."""
    env = {
        k: os.environ[k]
        for k in ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH")
        if k in os.environ
    }
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="2")
    payload = {"model": str(model), "wav": str(path), "lines": lines}
    packet = json.dumps(payload).encode("ascii") + b"\n"
    try:
        proc = subprocess.run(
            [str(python), "-I", "-B", "-X", "utf8", str(WORKER.resolve())],
            input=packet,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=240,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = json.loads(proc.stdout)
        result = {}
        for line_id, start, end in lines:
            item = output[str(line_id)]
            if item is None:
                result[line_id] = (0, None)
                continue
            duration, encoded = item
            vector = base64.b64decode(encoded, validate=True)
            if len(vector) != VECTOR.size or not 0 < duration <= end - start:
                raise ValueError
            result[line_id] = (duration, vector)
        return result
    except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError):
        raise ValueError("本机讲话人识别失败，请检查模型及降噪录音后重试。") from None


def _snapshot(store, db, cid, model):
    clip = db.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
    if not clip:
        raise ValueError("找不到对应录音片段。")
    audio_root = (store.root / "audio").resolve()
    folder = (audio_root / clip["parent"]).resolve()
    if not folder.is_relative_to(audio_root):
        raise ValueError("找不到对应的降噪录音。")
    raw = Path(clip["clean"])
    if raw.is_absolute() or raw.drive or ".." in raw.parts:
        raise ValueError("找不到对应的降噪录音。")
    path = (folder / raw).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError("找不到对应的降噪录音。")
    signature = [REVISION]
    for file in (path, model):
        st = file.stat()
        signature.extend([str(st.st_size), str(st.st_mtime_ns)])
    base = clip["start_ms"]
    windows = [
        (r["id"], r["start_ms"] - base, r["end_ms"] - base)
        for r in db.execute(
            "SELECT id,start_ms,end_ms FROM lines WHERE clip=? AND speaker<>? ORDER BY id",
            (cid, MULTIPLE),
        )
    ]
    return path, ":".join(signature), windows


def analyze(store, cid: str) -> int:
    """Extract once per unchanged window, then reconcile the whole local conversation."""
    python, model = _files()
    if not available():
        raise ValueError("本机讲话人模型尚未就绪。")
    with store.db() as db:
        snapshot = _snapshot(store, db, cid, model)
        path, version, windows = snapshot
        cached = dict(
            db.execute(
                """SELECT f.line_id,f.signature FROM speaker_features f
               JOIN lines l ON l.id=f.line_id WHERE l.clip=?""",
                (cid,),
            )
        )
    signatures = {i: f"{version}:{start}:{end}" for i, start, end in windows}
    pending = [row for row in windows if cached.get(row[0]) != signatures[row[0]]]
    # Never hold a SQLite write transaction during model inference.
    features = _extract(python, model, path, pending) if pending else {}
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _snapshot(store, db, cid, model) != snapshot:
            raise ValueError("录音或分句已变化，请重新整理讲话人。")
        db.executemany(
            """INSERT INTO speaker_features(line_id,signature,voiced_ms,embedding)
               VALUES(?,?,?,?) ON CONFLICT(line_id) DO UPDATE SET
               signature=excluded.signature,voiced_ms=excluded.voiced_ms,embedding=excluded.embedding""",
            [
                (i, signatures[i], active, vector)
                for i, (active, vector) in features.items()
            ],
        )
        _regroup(db, cid)
    from . import members

    members.match_clip(store, cid)
    return len(windows)
