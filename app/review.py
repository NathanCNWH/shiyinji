"""Explicit, scope-limited cloud reviews and append-only manual text revisions."""

import io
import json
import logging
import re
import tempfile
import wave
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request

from . import audio, cloud, highlight_asr, playback, speakers

log = logging.getLogger("diary")

SCHEMA = """
CREATE TABLE IF NOT EXISTS local_transcripts(
 clip TEXT PRIMARY KEY REFERENCES clips(id)
);
CREATE TABLE IF NOT EXISTS clean_highlights(
 highlight TEXT PRIMARY KEY REFERENCES highlights(id)
);
CREATE TABLE IF NOT EXISTS refinements(
 kind TEXT NOT NULL, target TEXT NOT NULL, state TEXT NOT NULL,
 error TEXT NOT NULL DEFAULT '', result TEXT NOT NULL DEFAULT '[]',
 PRIMARY KEY(kind,target)
);
CREATE TABLE IF NOT EXISTS line_text_versions(
 line_id INTEGER NOT NULL REFERENCES lines(id) ON DELETE CASCADE,
 version INTEGER NOT NULL, text TEXT NOT NULL,
 saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(line_id,version)
);
CREATE TABLE IF NOT EXISTS speaker_jobs(
 clip TEXT PRIMARY KEY REFERENCES clips(id),
 state TEXT NOT NULL, error TEXT NOT NULL DEFAULT ''
);
UPDATE refinements SET state='error',error='上次转写被中断，可能已扣费，请核实用量再手动重试。'
 WHERE state='working';
UPDATE speaker_jobs SET state='queued' WHERE state='working';
"""


def queue_previous_conversations(db):
    """Backfill old continuous recordings once, locally. Keep source labels and text."""
    if not speakers.available():
        return
    # An interrupted upload may have arrived before its neighbours. Process in
    # recording order. A completed/failed job is never silently queued again.
    db.execute("""
        INSERT OR IGNORE INTO speaker_jobs(clip,state)
        SELECT c.id,'queued' FROM clips c
        JOIN incoming i ON c.parent=i.recording
        LEFT JOIN local_transcripts t ON t.clip=c.id
        LEFT JOIN speaker_jobs j ON j.clip=c.id
        WHERE i.kind='continuous' AND c.done=1 AND c.id NOT IN (SELECT clip FROM clip_deletions) AND c.original<>''
          AND t.clip IS NULL AND j.clip IS NULL
          AND EXISTS (SELECT 1 FROM lines WHERE clip=c.id)
        ORDER BY c.start_ms,c.id""")


def _line_id(target):
    # A TEXT task key and an INTEGER line id must have a one-to-one encoding.
    if not re.fullmatch(r"[1-9][0-9]{0,18}", target) or int(target) >= 2**63:
        raise HTTPException(400, "无效的语句编号。")
    return int(target)


def _clean_path(store, row):
    """Only the selected line's parent clean track is eligible for export."""
    try:
        if Path(row["parent"]).name != row["parent"] or row["parent"] in ("", ".."):
            raise ValueError
        root = (store.root / "audio").resolve()
        folder = (root / row["parent"]).resolve()
        relative = Path(row["clean"])
        if (
            folder.parent != root
            or relative.anchor
            or ".." in relative.parts
            or not relative.name
        ):
            raise ValueError
        path = (folder / relative).resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            raise ValueError
        if row["original"]:
            raw = Path(row["original"])
            if raw.anchor or ".." in raw.parts:
                raise ValueError
            original = (folder / raw).resolve()
            if not original.is_relative_to(folder) or (
                original.is_file() and path.samefile(original)
            ):
                raise ValueError
        return path
    except (ValueError, OSError, RuntimeError):
        raise cloud.CloudError("无法确认本句的降噪录音，请检查文件。") from None


def _line_audio(row, path, dest=None):
    """Preflight or extract the exact [start, end) samples, without playback padding."""
    if any(
        type(row[k]) is not int
        for k in ("start_ms", "end_ms", "clip_start", "clip_end")
    ):
        raise cloud.CloudError("本句时间无效，已停止复转。")
    first = (row["start_ms"] - row["clip_start"]) * audio.SAMPLES_PER_MS
    stop = (row["end_ms"] - row["clip_start"]) * audio.SAMPLES_PER_MS
    if not 0 <= first < stop or row["end_ms"] > row["clip_end"]:
        raise cloud.CloudError("本句时间超出所属录音，已停止复转。")
    try:
        with wave.open(str(path), "rb") as src:
            if src.getparams()[:3] != (1, 2, audio.RATE):
                raise ValueError
            # The last millisecond can have fewer than 16 samples. No other
            # overrun is permitted, even if the DB claims the clip is longer.
            n = src.getnframes()
            if first >= n or stop - n >= audio.SAMPLES_PER_MS:
                raise ValueError
            stop = min(n, stop)
            if dest is None:
                src.setpos(stop - 1)
                if len(src.readframes(1)) != 2:
                    raise ValueError
                return
            src.setpos(first)
            with wave.open(str(dest) if isinstance(dest, Path) else dest, "wb") as out:
                out.setparams((1, 2, audio.RATE, 0, "NONE", ""))
                left = stop - first
                while left:
                    count = min(left, audio.RATE * 4)
                    chunk = src.readframes(count)
                    if len(chunk) != count * 2:
                        raise ValueError
                    out.writeframesraw(chunk)
                    left -= count
    except (OSError, EOFError, wave.Error, ValueError):
        raise cloud.CloudError(
            "本句降噪录音的格式、时长或内容不完整，已停止复转。"
        ) from None


@contextmanager
def _payload(store, kind, row, path):
    if kind != "line":
        yield path
        return
    with tempfile.TemporaryDirectory(dir=store.root / "inbox") as tmp:
        dest = Path(tmp) / "sentence.wav"
        _line_audio(row, path, dest)
        yield dest


def _target(store, db, kind, target):
    if kind == "line":
        row = db.execute(
            """SELECT l.start_ms,l.end_ms,c.start_ms AS clip_start,c.end_ms AS clip_end,
                      c.parent,c.clean,c.original
               FROM lines l JOIN clips c ON c.id=l.clip WHERE l.id=? AND c.done=1 AND l.id NOT IN (SELECT line_id FROM line_deletions) AND l.clip NOT IN (SELECT clip FROM clip_deletions)""",
            (_line_id(target),),
        ).fetchone()
        if row:
            return row, _clean_path(store, row)
    if kind == "clip":
        row = db.execute(
            "SELECT * FROM clips WHERE id=? AND done=1 AND id NOT IN (SELECT clip FROM clip_deletions)",
            (target,),
        ).fetchone()
        if row:
            return row, store.root / "audio" / row["parent"] / row["clean"]
    if kind == "highlight":
        row = db.execute("SELECT * FROM highlights WHERE id=?", (target,)).fetchone()
        if row:
            return row, store.root / "highlights" / row["day"] / (target + ".wav")
    raise cloud.CloudError("找不到可复转的片段，请等初次转写完成。")


def install(app, store):
    @app.get("/api/audio/line/{lid}")
    def listen(
        lid: str,
        request: Request,
        enhance: bool = False,
        format: Literal["wav", "mp3"] = "wav",
    ):
        with store().db() as db:
            try:
                row, path = _target(store(), db, "line", lid)
            except cloud.CloudError as exc:
                raise HTTPException(404, str(exc)) from None
        data = io.BytesIO()
        try:
            _line_audio(row, path, data)
        except cloud.CloudError as exc:
            raise HTTPException(400, str(exc)) from None
        return playback.listen(
            request, data.getvalue(), enhance=enhance, compact=format == "mp3"
        )

    @app.post("/api/refine/{kind}/{target}")
    def refine(kind: str, target: str, data: dict):
        if data.get("confirm") is not True:
            scope = "这一句" if kind == "line" else "当前片段"
            raise HTTPException(400, f"请确认只发送{scope}给千问 3.1。")
        if not store().config()["DASHSCOPE_API_KEY"]:
            raise HTTPException(409, "请先在设置中填写百炼语音密钥。")
        with store().db() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                row, path = _target(store(), db, kind, target)
            except cloud.CloudError as exc:
                raise HTTPException(404, str(exc)) from None
            if not path.is_file():
                raise HTTPException(404, "找不到对应音频。")
            if kind == "line":
                try:
                    _line_audio(row, path)
                except cloud.CloudError as exc:
                    raise HTTPException(400, str(exc)) from None
            if kind == "highlight" and db.execute(
                "SELECT 1 FROM refinements WHERE kind='highlight' AND target=? AND state=?",
                (target,highlight_asr.BLOCKED),
            ).fetchone():
                raise HTTPException(409, "此高光曾因来源异常被保护，不会自动重新收费。")
            if kind == "highlight" and highlight_asr.enabled():
                try:
                    highlight_asr._bounds(db, highlight_asr._source(db, target))
                except highlight_asr.Excluded:
                    raise HTTPException(409, highlight_asr.PROTECTED) from None
                db.execute(
                    """INSERT INTO refinements(kind,target,state) VALUES(?,?,'auto_queued')
                       ON CONFLICT(kind,target) DO UPDATE SET state='auto_queued',error=''
                       WHERE state='error'""",
                    (kind, target),
                )
                return {"ok": True}
            # Complete, queued or in-flight results are idempotent.
            db.execute(
                """INSERT INTO refinements(kind,target,state) VALUES(?,?,'queued')
                       ON CONFLICT(kind,target) DO UPDATE SET state='queued',error=''
                       WHERE state='error'""",
                (kind, target),
            )
        return {"ok": True}

    @app.post("/api/line/{lid}/text")
    def save_text(lid: str, data: dict):
        line_id = _line_id(lid)
        text, version = data.get("text"), data.get("version")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
            raise HTTPException(400, "请填写 1 至 2000 字的文稿。")
        if type(version) is not int or version < 0:
            raise HTTPException(400, "请提供当前文稿的版本号。")
        text = text.strip()
        with store().db() as db:
            # Read the current version and append under the same SQLite writer lock.
            db.execute("BEGIN IMMEDIATE")
            line = db.execute(
                "SELECT text FROM lines WHERE id=? AND id NOT IN (SELECT line_id FROM line_deletions) AND clip NOT IN (SELECT clip FROM clip_deletions)",
                (line_id,),
            ).fetchone()
            if not line:
                raise HTTPException(404, "找不到对应语句。")
            current = db.execute(
                """SELECT version,text FROM line_text_versions
                   WHERE line_id=? ORDER BY version DESC LIMIT 1""",
                (line_id,),
            ).fetchone()
            if version != (current["version"] if current else 0):
                raise HTTPException(409, "文稿已变化，请刷新后核对再保存。")
            if text != (current or line)["text"]:
                if current is None:
                    db.execute(
                        "INSERT INTO line_text_versions(line_id,version,text) VALUES(?,0,?)",
                        (line_id, line["text"]),
                    )
                db.execute(
                    "INSERT INTO line_text_versions(line_id,version,text) VALUES(?,?,?)",
                    (line_id, version + 1, text),
                )
                from .store import day_of

                day = day_of(
                    db.execute(
                        "SELECT start_ms FROM lines WHERE id=?", (line_id,)
                    ).fetchone()["start_ms"]
                )
                # Mark an interval dirty, without sending text during the edit itself.
                db.execute(
                    "UPDATE daily SET state='partial' WHERE day=? AND state IN ('ready','empty') AND EXISTS (SELECT 1 FROM diary_preferences WHERE id=1 AND (interval_hours<>0 OR times_json<>?))",
                    (day, '["07:00"]'),
                )
        return {"ok": True}

    @app.post("/api/speakers/{cid}")
    def rematch(cid: str):
        from . import members

        if not speakers.available():
            raise HTTPException(409, "本机讲话人模型未就绪。")
        with store().db() as db:
            if not db.execute(
                "SELECT 1 FROM clips WHERE id=? AND done=1 AND id NOT IN (SELECT clip FROM clip_deletions)",
                (cid,),
            ).fetchone():
                raise HTTPException(404, "该片段还没有完成转写。")
            for clip in speakers.session_clips(db, cid):
                job = db.execute(
                    """INSERT INTO speaker_jobs(clip,state)
                    SELECT id,'queued' FROM clips WHERE id=? AND done=1 AND id NOT IN (SELECT clip FROM clip_deletions)
                    ON CONFLICT(clip) DO UPDATE SET state='queued', error=''
                    WHERE state NOT IN ('queued','working')""",
                    (clip,),
                )
                if job.rowcount:
                    members.mark_rematch(db, clip)
        return {"ok": True}

    @app.post("/api/line/{lid}/speaker")
    def correct(lid: int, data: dict):
        if not 0 < lid < 2**63:
            raise HTTPException(400, "无效的语句编号。")
        if set(data) == {"member_id"}:
            mid = data["member_id"]
            if type(mid) is not int or not 0 < mid < 2**63:
                raise HTTPException(400, "请选择有效的家庭成员。")
            name = ""
        elif set(data) == {"label"}:
            name, mid = data["label"], None
        else:
            raise HTTPException(400, "请选择家庭成员或填写讲话人名称。")
        if not isinstance(name, str) or len(name.strip()) > 16:
            raise HTTPException(400, "请填写不超过 16 字的讲话人名称。")
        try:
            speakers.correct(store(), lid, name.strip(), member_id=mid)
        except (ValueError, LookupError):
            raise HTTPException(400, "请检查句子和讲话人名称。") from None
        return {"ok": True}


def _refine_view(row):
    if not row or not row["state"]:
        return {}
    lines = json.loads(row["result"])
    return {
        "state": row["state"],
        "error": row["error"],
        "lines": lines,
        "text": "\n".join(x["text"] for x in lines),
    }


def _texts(db, lines, include_review):
    # Keep DB queries bounded even for a full day of short sentences. Only the
    # browser needs the initial draft or the opt-in cloud review.
    for start in range(0, len(lines), 400):
        batch = lines[start : start + 400]
        ids = [line["id"] for line in batch]
        marks = ",".join("?" for _ in ids)
        current = {
            r["id"]: r
            for r in db.execute(
                f"""SELECT l.id, l.text AS initial_text, COALESCE(v.version,0) AS version,
                       COALESCE(v.text,l.text) AS text
                FROM lines l LEFT JOIN line_text_versions v ON v.line_id=l.id
                AND v.version=(SELECT MAX(version) FROM line_text_versions WHERE line_id=l.id)
                WHERE l.id IN ({marks})""",
                ids,
            )
        }
        if include_review:
            reviews = {
                r["target"]: r
                for r in db.execute(
                    f"""SELECT target,state,error,result FROM refinements
                    WHERE kind='line' AND target IN ({marks})""",
                    [str(i) for i in ids],
                )
            }
        for line in batch:
            row = current[line["id"]]
            line["text"] = row["text"]
            if include_review:
                line["initial_text"] = row["initial_text"]
                line["text_version"] = row["version"]
                line["refine"] = _refine_view(reviews.get(str(line["id"])))


def effective_texts(db, lines):
    _texts(db, lines, False)


def decorate_lines(db, lines):
    _texts(db, lines, True)


def decorate(db, clips, highlights, *, summary=False):
    """Fetch review metadata in batches. Full transcripts only belong in details."""
    for kind, items in (("clip", clips), ("highlight", highlights)):
        for start in range(0, len(items), 400):
            batch = items[start : start + 400]
            ids = [x["id"] for x in batch]
            marks = ",".join("?" for _ in ids)
            columns = "target,state,error" if summary else "target,state,error,result"
            results = {
                r["target"]: r
                for r in db.execute(
                    f"SELECT {columns} FROM refinements WHERE kind=? AND target IN ({marks})",
                    (kind, *ids),
                )
            }
            if kind == "highlight":
                clean = {
                    r[0]
                    for r in db.execute(
                        f"SELECT highlight FROM clean_highlights WHERE highlight IN ({marks})",
                        ids,
                    )
                }
            for item in batch:
                r = results.get(item["id"])
                if summary:
                    item["refine"] = (
                        {"state": r["state"], "error": r["error"]} if r else {}
                    )
                else:
                    item["refine"] = (
                        highlight_asr.view(r) if kind == "highlight" else None
                    ) or _refine_view(r)
                if kind == "highlight":
                    item["has_original"] = item["id"] not in clean
                else:
                    item["has_original"] = bool(item["has_original"])
                    if not item["done"]:
                        item["engine"] = "pending"


def match(store, clip):
    """Run local speaker matching independently of the ASR relay."""
    with store.db() as db:
        if not db.execute(
            """UPDATE speaker_jobs SET state='working',error=''
               WHERE clip=? AND state='queued'
               AND clip NOT IN (SELECT clip FROM clip_deletions)""",
            (clip,),
        ).rowcount:
            return True
    state, error = "done", ""
    try:
        speakers.analyze(store, clip)
    except Exception as exc:  # noqa: BLE001 - never leak raw model errors
        log.warning("讲话人匹配未完成，异常类型 %s", type(exc).__name__)
        state, error = "error", "讲话人匹配未完成，请检查本机模型和降噪音频后重试。"
    with store.db() as db:
        db.execute(
            "UPDATE speaker_jobs SET state=?,error=? WHERE clip=? AND state='working'",
            (state, error, clip),
        )
    return True


def run_one(store) -> bool:
    """Handle one explicit review or pending local speaker job."""
    with store.db() as db:
        task = db.execute(
            "SELECT kind,target FROM refinements WHERE state='queued' ORDER BY rowid LIMIT 1"
        ).fetchone()
        if not task:
            pending = db.execute(
                """SELECT clip FROM speaker_jobs WHERE state='queued'
                   AND clip NOT IN (SELECT clip FROM clip_deletions) ORDER BY rowid LIMIT 1"""
            ).fetchone()
        elif not db.execute(
            "UPDATE refinements SET state='working' WHERE kind=? AND target=? AND state='queued'",
            tuple(task),
        ).rowcount:
            return True
    if not task:
        if not pending:
            return False
        return match(store, pending["clip"])
    kind, target = task
    state, error, lines = "error", "", []
    try:
        with store.db() as db:
            row, path = _target(store, db, kind, target)
            if kind == "highlight":
                item = highlight_asr._source(db, target)
                if highlight_asr._bounds(db, item) != (0, item["duration_ms"]):
                    raise highlight_asr.Excluded
                path = highlight_asr._path(store, item)
        if not path.is_file():
            raise cloud.CloudError("找不到对应音频。")
        key = store.config()["DASHSCOPE_API_KEY"]
        if not key:
            raise cloud.CloudError("请先配置百炼语音密钥。")
        origin = row["start_ms"]
        with _payload(store, kind, row, path) as payload:
            transcript = cloud.transcribe(payload, key)
        for line in transcript:
            start = origin + line["start_ms"]
            end = min(row["end_ms"], origin + line["end_ms"])
            if origin <= start < end and line["text"].strip():
                # Cloud-local speaker numbers must never override the session.
                lines.append({"text": line["text"], "start_ms": start, "end_ms": end})
        state = "done"
    except highlight_asr.Excluded:
        state, error = highlight_asr.BLOCKED, highlight_asr.PROTECTED
    except cloud.CloudError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - never leak raw model errors
        log.warning("复转中断，异常类型 %s", type(exc).__name__)
        error = "未获得完整结果，请核对用量后再决定是否重试。"
    with store.db() as db:
        db.execute(
            """UPDATE refinements SET state=?,error=?,result=?
                   WHERE kind=? AND target=? AND state='working'""",
            (
                state,
                error,
                json.dumps(lines if state == "done" else [], ensure_ascii=False),
                kind,
                target,
            ),
        )
    return True
