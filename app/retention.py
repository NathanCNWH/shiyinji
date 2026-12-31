"""One-time diary migration and bounded, retryable cleanup of clip-owned WAVs."""

import json
import logging
import os
import stat
import time
import unicodedata
from contextlib import contextmanager
from itertools import groupby

log = logging.getLogger("diary")
RETENTION_SECONDS = 30 * 24 * 60 * 60
_BATCH = 32
# recap_cursor already persists marks with the diary across DB copies. Date-based
# recap jobs use ISO dates only. This single non-date key has no audio or text.
_MIGRATION = "retention1"
_FILLER_MIGRATION = "fillers1"
_PUNCT_MIGRATION = "punct1"
_ARTIFACT_MIGRATION = "asr-artifacts-1"
_FILLERS = frozenset("嗯呃啊唔噢哦额哎哼")


def cutoff(now=None):
    return int(time.time() if now is None else now) - RETENTION_SECONDS


def expires_at(deleted_at):
    return deleted_at + RETENTION_SECONDS


def _content(text):
    return "".join(
        c
        for c in text
        if not c.isspace() and not unicodedata.category(c).startswith("P")
    )


def placeholder(text):
    return _content(text).casefold() in {"system", "系统"}


def filler(text):
    """Match the entire sentence. Never drop other single-character answers."""
    content = _content(text)
    return bool(content) and all(ch in _FILLERS for ch in content)


def only_punctuation(text):
    """Punctuation-only historical drafts. Do not remove digits, emoji or real text."""
    return bool(text.strip()) and not _content(text)


def asr_artifact(text):
    """Only full, unedited ASR outputs. Never strip tokens out of actual speech."""
    value = unicodedata.normalize("NFKC", text).casefold().strip()
    value = value.rstrip(".,!?;:。，、… \t\r\n")
    if value in ("huh", "hmm"):
        return True
    # Require a real control token before a role. Plain 'system' and '系统'
    # retain the earlier reversible policy. Do not normalize internal punctuation.
    for marker in ("<asr_text>", "<|endoftext|>"):
        if value.startswith(marker):
            return value[len(marker) :].strip() in ("", "system", "human", "系统")
    return False


def _candidates(db):
    # A restored clip or sentence must stay restored after the next restart.
    if db.execute("SELECT 1 FROM recap_cursor WHERE day=?", (_MIGRATION,)).fetchone():
        return True, [], []
    # Only completed recordings with no draft rows at all can be migrated.
    # Any existing line also protects its edits, speaker labels and member samples.
    empty = [
        r[0]
        for r in db.execute(
            """SELECT c.id FROM clips c JOIN recordings r ON r.id=c.parent
            WHERE c.done=1 AND c.clean<>'' AND r.state='ready'
              AND c.id NOT IN (SELECT clip FROM clip_deletions)
              AND c.id NOT IN (SELECT clip FROM lines)
              AND c.id NOT IN (SELECT target FROM refinements WHERE kind='clip')
              AND c.id NOT IN (SELECT clip FROM highlights)
              AND c.id NOT IN (SELECT clip FROM trial_refs)
              AND c.id NOT IN (SELECT clip FROM trials WHERE clip IS NOT NULL)
              AND c.id NOT IN (SELECT clip FROM speaker_jobs)
              AND c.id NOT IN (SELECT clip FROM member_rematch)"""
        )
    ]
    hidden = [
        lid
        for lid, text in db.execute(
            """SELECT l.id,l.text FROM lines l JOIN clips c ON c.id=l.clip
            WHERE c.done=1 AND l.id NOT IN (SELECT line_id FROM line_deletions)
              AND l.id NOT IN (SELECT line_id FROM line_text_versions)
              AND l.clip NOT IN (SELECT clip FROM clip_deletions)"""
        )
        if placeholder(text)
    ]
    return False, empty, hidden


def _summary(db, initialized, empty, hidden):
    return {
        "initialized": initialized,
        "empty_clips": len(empty),
        "placeholder_lines": len(hidden),
        "already_removed": db.execute("SELECT COUNT(*) FROM clip_deletions").fetchone()[
            0
        ],
        "already_hidden": db.execute("SELECT COUNT(*) FROM line_deletions").fetchone()[
            0
        ],
    }


def preview(db):
    """SELECT only. Accept an already open database, without store startup or media I/O."""
    return _summary(db, *_candidates(db))


def _draft_candidates(db, marker, matches):
    """Read the complete original draft, including previously hidden lines."""
    if db.execute("SELECT 1 FROM recap_cursor WHERE day=?", (marker,)).fetchone():
        return (
            {
                "initialized": True,
                "trash_clips": 0,
                "trash_lines": 0,
                "hide_lines": 0,
                "hide_clips": 0,
                "protected_lines": 0,
            },
            [],
            [],
        )

    # Avoid changing any clip explicitly selected for a highlight, a cloud
    # review, a comparison or a pending speaker task. Completed automatic
    # speaker processing by itself is not evidence of a user decision.
    protected_clips = {
        row[0]
        for row in db.execute(
            """SELECT target FROM refinements WHERE kind='clip'
           UNION SELECT clip FROM trial_refs
           UNION SELECT clip FROM trials
           UNION SELECT clip FROM member_rematch
           UNION SELECT clip FROM speaker_jobs WHERE state<>'done'"""
        )
    }
    protected_lines = {
        row[0]
        for row in db.execute(
            """SELECT line_id FROM line_deletions
           UNION SELECT line_id FROM line_text_versions
           UNION SELECT line_id FROM speaker_manual
           UNION SELECT line_id FROM member_samples
           UNION SELECT line_id FROM member_matches
           UNION SELECT line_id FROM member_exclusions"""
        )
    }
    # Preserve the first and all subsequent sources of a multi-file highlight.
    # For artifact cleanup only, words outside the cited ranges can still be
    # removed without touching the recording or the highlight itself.
    spans = {}
    linked = {}
    for key, value in db.execute(
        "SELECT day,stamp FROM recap_cursor WHERE day LIKE 'sources:%' OR day LIKE 'mark:%'"
    ):
        if key.startswith("sources:"):
            linked[key[8:]] = json.loads(value)
        elif key.startswith("mark:") and key.rsplit(":", 1)[-1].isdigit():
            protected_lines.add(int(key.rsplit(":", 1)[-1]))
    for hid, cid, first, last in db.execute(
        "SELECT id,clip,first_line,last_line FROM highlights"
    ):
        blocks = linked.get(hid) or [dict(clip=cid, first_line=first, last_line=last)]
        if cid not in {block["clip"] for block in blocks}:
            protected_clips.add(cid)
        for block in blocks:
            if marker != _ARTIFACT_MIGRATION or not (
                block.get("first_line") and block.get("last_line")
            ):
                protected_clips.add(block["clip"])
            else:
                spans.setdefault(block["clip"], []).append(
                    (block["first_line"], block["last_line"])
                )
    # The review table uses string targets even for integer line IDs.
    reviewed = {
        row[0] for row in db.execute("SELECT target FROM refinements WHERE kind='line'")
    }
    rows = db.execute(
        """SELECT l.clip,l.id,l.text FROM lines l
           JOIN clips c ON c.id=l.clip JOIN recordings r ON r.id=c.parent
           WHERE c.done=1 AND c.clean<>'' AND r.state='ready'
             AND c.id NOT IN (SELECT clip FROM clip_deletions)
           ORDER BY l.clip,l.start_ms,l.id"""
    )
    trash, hide = [], []
    protected = trash_lines = hide_clips = 0
    for cid, group in groupby(rows, key=lambda row: row[0]):
        eligible = []
        whole_clip = cid not in spans
        if cid in spans:
            group = list(group)
            positions = {row[1]: i for i, row in enumerate(group)}
            for first, last in spans[cid]:
                if (
                    first not in positions
                    or last not in positions
                    or positions[first] > positions[last]
                ):
                    protected_clips.add(cid)
                    break
                protected_lines.update(
                    row[1] for row in group[positions[first] : positions[last] + 1]
                )
        for _, lid, text in group:
            if not matches(text):
                # Includes system placeholders, whether hidden or restored.
                whole_clip = False
            elif (
                cid in protected_clips or lid in protected_lines or str(lid) in reviewed
            ):
                whole_clip = False
                protected += 1
            else:
                eligible.append(lid)
        if not eligible:
            continue
        if whole_clip:
            # No individual tombstones: restoring the clip restores its words.
            trash.append(cid)
            trash_lines += len(eligible)
        else:
            hide.extend(eligible)
            hide_clips += 1
    return (
        {
            "initialized": False,
            "trash_clips": len(trash),
            "trash_lines": trash_lines,
            "hide_lines": len(hide),
            "hide_clips": hide_clips,
            "protected_lines": protected,
        },
        trash,
        hide,
    )


def preview_fillers(db):
    """Read-only counts for the filler migration, never returning IDs or content."""
    return _draft_candidates(db, _FILLER_MIGRATION, filler)[0]


def preview_punctuation(db):
    return _draft_candidates(db, _PUNCT_MIGRATION, only_punctuation)[0]


def preview_artifacts(db):
    """Read-only cross-date preflight. Return aggregate counts, never transcripts."""
    return _draft_candidates(db, _ARTIFACT_MIGRATION, asr_artifact)[0]


def remove_artifacts(store):
    """Explicit, one-time cleanup, before serving requests. Zero is permanent."""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        summary, clips, lines = _draft_candidates(db, _ARTIFACT_MIGRATION, asr_artifact)
        if summary["initialized"]:
            return summary
        _apply(db, _ARTIFACT_MIGRATION, 0, clips, lines)
        # Keep row IDs stable and FK references intact. A removed fragment
        # cannot be restored as a hidden sentence, nor become a new quotation.
        for values, column in ((lines, "id"), (clips, "clip")):
            for i in range(0, len(values), 400):
                group = values[i : i + 400]
                marks = ",".join("?" for _ in group)
                db.execute(
                    f"UPDATE lines SET text='' WHERE {column} IN ({marks})", group
                )
        for i in range(0, len(clips), 400):
            group = clips[i : i + 400]
            marks = ",".join("?" for _ in group)
            db.execute(
                f"""UPDATE recordings SET state='silent'
                    WHERE state='ready'
                      AND id IN (SELECT parent FROM clips WHERE id IN ({marks}))
                      AND NOT EXISTS (
                         SELECT 1 FROM clips c WHERE c.parent=recordings.id
                         AND c.id NOT IN (SELECT clip FROM clip_deletions WHERE deleted_at=0)
                      )""",
                group,
            )
    # Never unlink before the transaction commits. Failed releases are picked
    # up by the existing bounded purge worker, including after a restart.
    released = sum(purge_clip(store, cid) for cid in clips)
    return dict(summary, released=released, pending_release=len(clips) - released)


def _apply(db, marker, stamp, clips, lines):
    for table, key, ids in (
        ("clip_deletions", "clip", clips),
        ("line_deletions", "line_id", lines),
    ):
        for i in range(0, len(ids), 400):
            chunk = ids[i : i + 400]
            values = ",".join("(?,?)" for _ in chunk)
            db.execute(
                f"INSERT INTO {table}({key},deleted_at) VALUES {values}",
                [v for item in chunk for v in (item, stamp)],
            )
            if table == "line_deletions":
                marks = ",".join("?" for _ in chunk)
                db.execute(
                    f"""UPDATE refinements SET state='error',error='该句已隐藏，任务已取消。'
                    WHERE kind='line' AND state IN ('queued','working')
                    AND target IN ({marks})""",
                    [str(lid) for lid in chunk],
                )
    db.execute("INSERT INTO recap_cursor(day,stamp) VALUES(?,?)", (marker, str(stamp)))


def initialize(store, now=None):
    """Apply each rule once, atomically, before starting the worker."""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        initialized, empty, hidden = _candidates(db)
        summary = _summary(db, initialized, empty, hidden)
        stamp = int(time.time() if now is None else now)
        if not initialized:
            # Older public versions promised indefinite soft deletion. Start the
            # first 30-day recovery period on upgrade, never on the old hide date.
            db.execute(
                "UPDATE clip_deletions SET deleted_at=? WHERE deleted_at>0 AND deleted_at<?",
                (stamp, stamp),
            )
            _apply(db, _MIGRATION, stamp, empty, hidden)
        for marker, matches in (
            (_FILLER_MIGRATION, filler),
            (_PUNCT_MIGRATION, only_punctuation),
        ):
            counts, trash, hide = _draft_candidates(db, marker, matches)
            if not counts["initialized"]:
                _apply(db, marker, stamp, trash, hide)
        return summary


def skip_empty(db, cid):
    """Mark only a newly completed, unreferenced draft for immediate release."""
    if db.execute(
        """SELECT 1 FROM clips c WHERE c.id=? AND c.original=''
          AND NOT EXISTS (SELECT 1 FROM lines WHERE clip=c.id)
          AND NOT EXISTS (SELECT 1 FROM highlights WHERE clip=c.id)
          AND NOT EXISTS (SELECT 1 FROM refinements WHERE kind='clip' AND target=c.id)
          AND NOT EXISTS (SELECT 1 FROM trial_refs WHERE clip=c.id)
          AND NOT EXISTS (SELECT 1 FROM trials WHERE clip=c.id)
          AND NOT EXISTS (SELECT 1 FROM speaker_jobs WHERE clip=c.id)
          AND NOT EXISTS (SELECT 1 FROM member_rematch WHERE clip=c.id)""",
        (cid,),
    ).fetchone():
        # Zero is not a recycle-bin date. It stays hidden even if unlink fails
        # after the commit, and allows the periodic worker to retry safely.
        db.execute("INSERT INTO clip_deletions(clip,deleted_at) VALUES(?,0)", (cid,))
        return True
    return False


def _parts(parent, relative):
    pieces = (parent, *relative.split("/"))
    if not relative.lower().endswith(".wav") or any(
        not part
        or part in (".", "..")
        or "/" in part
        or "\\" in part
        or ":" in part
        or "\0" in part
        or part.rstrip(" .") != part
        for part in pieces
    ):
        raise ValueError("无效的片段音频路径。")
    return pieces


def _directory(folder):
    if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
        raise ValueError("无法确认音频目录。")


@contextmanager
def _directory_fd(audio, parts):
    # On Linux, hold the actual directory across stat/unlink and never follow a
    # symlink, even if an intermediate directory is replaced during cleanup.
    if os.name == "posix":
        flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
        fd = os.open(audio, flags)
        try:
            for piece in parts:
                child = os.open(piece, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd
        finally:
            os.close(fd)
    else:
        folder = audio
        for piece in parts:
            folder /= piece
            if (
                not folder.is_symlink()
                and not folder.is_junction()
                and not folder.exists()
            ):
                raise FileNotFoundError
            _directory(folder)
        yield None


def _track(audio, parts, *, remove=False):
    """Return False for a missing track, but never treat I/O failures as absence."""
    try:
        with _directory_fd(audio, parts[:-1]) as fd:
            name = parts[-1] if fd is not None else audio.joinpath(*parts)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("无法确认片段音频独占。")
            if remove:
                os.unlink(name, dir_fd=fd)
            return True
    except FileNotFoundError:
        return False


def restorable(root, clip):
    try:
        audio = root / "audio"
        _directory(audio)
        return bool(clip["clean"]) and all(
            _track(audio, _parts(clip["parent"], clip[key]))
            for key in ("clean", "original")
            if clip[key]
        )
    except (OSError, ValueError):
        return False


def _release(db, root, clip):
    audio = root / "audio"
    _directory(audio)
    parent, cid = clip["parent"], clip["id"]
    # A legacy import can point several clips at one WAV. Leave it for its last
    # owner. Never remove an upload directory or independently cut highlights.
    shared = {
        os.path.normcase(os.path.normpath(track))
        for pair in db.execute(
            "SELECT clean,original FROM clips WHERE parent=? AND id<>?", (parent, cid)
        )
        for track in pair
        if track
    }
    paths = [
        _parts(parent, track)
        for track in {clip["clean"], clip["original"]}
        if track and os.path.normcase(os.path.normpath(track)) not in shared
    ]
    # Validate BOTH before touching either. Absent files count as already removed
    # after an interrupted unlink or a previously interrupted database commit.
    for parts in paths:
        _track(audio, parts)
    for parts in paths:
        _track(audio, parts, remove=True)
    db.execute("UPDATE clips SET clean='',original='' WHERE id=?", (cid,))


def purge_clip(store, cid, now=None):
    """Serialize with restore. Keep the tombstone and all dependent business rows."""
    try:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT c.id,c.parent,c.clean,c.original FROM clips c
                JOIN clip_deletions x ON x.clip=c.id
                WHERE c.id=? AND c.done=1 AND (c.clean<>'' OR c.original<>'')
                  AND (x.deleted_at=0 OR x.deleted_at<=?)
                  AND NOT EXISTS(SELECT 1 FROM speaker_jobs j
                                 WHERE j.clip=c.id AND j.state='working')""",
                (cid, cutoff(now)),
            ).fetchone()
            if not row:
                return False
            _release(db, store.root, row)
        return True
    except (OSError, ValueError) as exc:
        log.warning("片段清理待重试，异常类型 %s", type(exc).__name__)
        return False


def purge_batch(store, after="", now=None):
    """A keyset cursor prevents one invalid path from blocking later batches."""
    with store.db() as db:
        clips = db.execute(
            """SELECT x.clip FROM clip_deletions x JOIN clips c ON c.id=x.clip
            WHERE (x.deleted_at=0 OR x.deleted_at<=?) AND x.clip>? AND c.done=1
              AND (c.clean<>'' OR c.original<>'') ORDER BY x.clip LIMIT ?""",
            (cutoff(now), after, _BATCH),
        ).fetchall()
    for row in clips:
        purge_clip(store, row[0], now)
    return clips[-1][0] if len(clips) == _BATCH else ""
