"""Read-only archive of comparisons performed with older diary versions."""

import unicodedata
from datetime import date

from fastapi import HTTPException

from .store import bounds, day_of

SCHEMA = """
CREATE TABLE IF NOT EXISTS trial_refs(
 clip TEXT PRIMARY KEY REFERENCES clips(id), truth TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trials(
 clip TEXT REFERENCES clips(id),engine TEXT,track TEXT,
 state TEXT NOT NULL, transcript TEXT DEFAULT '', error TEXT DEFAULT '', elapsed INTEGER DEFAULT 0,
 PRIMARY KEY(clip,engine,track)
);
UPDATE trials SET state='error',error='旧版对照已停用，未自动重试。' WHERE state IN ('queued','working');
"""


def compact(s):
    return "".join(
        c
        for c in unicodedata.normalize("NFKC", s.replace("<chuckle>", "")).casefold()
        if not c.isspace() and unicodedata.category(c)[0] != "P"
    )


def evaluate(reference, text):
    # Levenshtein over the manually confirmed characters. O(n) memory.
    a, b = compact(reference), compact(text)
    if not a or len(a) * len(b) > 4000000:
        return None
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last = row
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(last[j] + 1, row[-1] + 1, last[j - 1] + (x != y)))
    return {"errors": row[-1], "total": len(a), "cer": round(100 * row[-1] / len(a), 2)}


def lookup(db, clip):
    item = db.execute(
        "SELECT c.*,r.mode FROM clips c JOIN recordings r ON r.id=c.parent WHERE c.id=? AND c.id NOT IN (SELECT clip FROM clip_deletions)",
        (clip,),
    ).fetchone()
    if not item:
        raise HTTPException(404, "找不到音频片段。")
    return item


def report(store, clip):
    with store.db() as db:
        c = lookup(db, clip)
        r = db.execute("SELECT truth FROM trial_refs WHERE clip=?", (clip,)).fetchone()
        answer = r[0] if r else ""
        a, b = bounds(date.fromisoformat(day_of(c["start_ms"])))
        peers = [
            x["clip"]
            for x in db.execute(
                """SELECT clip,truth FROM trial_refs JOIN clips ON clip=clips.id
                   WHERE clip<>? AND clip NOT IN (SELECT clip FROM clip_deletions) AND start_ms>=? AND start_ms<? ORDER BY start_ms DESC""",
                (clip, a, b),
            )
            if compact(answer) and compact(answer) == compact(x["truth"])
        ][:8]
        entries = [
            dict(x) for x in db.execute("SELECT * FROM trials WHERE clip=?", (clip,))
        ]
        if (
            c["done"]
            and not db.execute(
                "SELECT 1 FROM local_transcripts WHERE clip=?", (clip,)
            ).fetchone()
        ):
            entries = [
                x for x in entries if (x["engine"], x["track"]) != ("qwen", c["mode"])
            ]
            words = "".join(
                x[0]
                for x in db.execute(
                    "SELECT text FROM lines WHERE clip=? AND id NOT IN (SELECT line_id FROM line_deletions) AND clip NOT IN (SELECT clip FROM clip_deletions) ORDER BY start_ms,id",
                    (clip,),
                )
            )
            entries.append(
                {
                    "engine": "qwen",
                    "track": c["mode"],
                    "transcript": words,
                    "state": "done",
                    "reused": True,
                }
            )
    for x in entries:
        if x["state"] == "done":
            x["score"] = evaluate(answer, x["transcript"])
    return {
        "truth": answer,
        "peers": peers,
        "items": entries,
        "read_only": True,
    }


def install(app, store):
    @app.get("/api/compare/{clip}")
    def get(clip: str):
        return report(store(), clip)
