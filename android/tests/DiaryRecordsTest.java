package cn.family.voicediary;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.time.Instant;

/** Offline fixtures exercise the same selection and path logic used by DiaryPages. */
public final class DiaryRecordsTest {
    private static final long START = Instant.parse("2026-03-01T15:56:30Z").toEpochMilli();
    private static final String SESSION = "2026-03-01/aa-0";

    private static void check(boolean condition, String reason) {
        if (!condition) throw new AssertionError(reason);
    }

    private static JSONObject clip(String id, int n, int count, boolean done) throws JSONException {
        long t = START + 180000L * n;
        return new JSONObject().put("id", id).put("parent", "aa").put("session_id", SESSION)
                .put("start_ms", t).put("end_ms", t + 180000).put("line_count", count)
                .put("done", done ? 1 : 0);
    }

    private static JSONObject sentence(int id, JSONObject clip, String words) throws JSONException {
        long t = clip.getLong("start_ms") + 1000;
        return new JSONObject().put("id", id).put("clip", clip.getString("id"))
                .put("session_id", SESSION).put("start_ms", t).put("end_ms", t + 1000)
                .put("speaker", "讲话人 1").put("text", words);
    }

    private static void cannotDelete(DiaryRecords.Segment part) {
        try {
            part.deletePath();
            throw new AssertionError("ineligible clip produced a delete path");
        } catch (IllegalStateException expected) {
            check(!part.ready(), "invalid readiness flag");
        }
    }

    public static void main(String[] args) throws Exception {
        JSONObject first = clip("aa-0", 0, 1, true);
        JSONObject selected = clip("aa-1", 1, 3, true); // crosses midnight; 1 of 3 lines on this day
        JSONObject removed = sentence(7, selected, "单句已删除");
        JSONObject firstLine = sentence(1, first, "片段甲");
        JSONObject secondLine = sentence(2, selected, "片段乙");
        JSONObject data = new JSONObject().put("clip_delete", true)
                .put("clips", new JSONArray().put(first).put(selected))
                .put("lines", new JSONArray().put(firstLine).put(secondLine))
                .put("hidden", new JSONArray().put(removed));
        DiaryRecords visible = new DiaryRecords(data, "片段乙", 2, "aa-1");
        check(visible.selected.equals(SESSION) && visible.visible.size() == 1, "search and locate");
        DiaryRecords.Session group = visible.visible.get(0);
        check(group.parts.size() == 2 && group.count == 2, "one session, two fragments");
        DiaryRecords.Segment target = group.parts.get(1);
        check("clip/aa-1/delete".equals(target.deletePath()), "only chosen clip id may be sent");
        check(target.lines.size() == 1 && target.lineCount() == 3, "cross-day count");
        check(DiaryRecords.range(selected).equals("3月1日 23:59:30 – 3月2日 00:02:30"), "range");
        System.out.println("PASS distinct per-clip IDs within one session, search, cross-midnight count");

        data.put("hidden_clips", new JSONArray().put(selected));
        DiaryRecords hidden = new DiaryRecords(data, "", -1, null);
        check(hidden.visible.size() == 1 && hidden.visible.get(0).parts.size() == 1, "other clip lost");
        check(hidden.count == 1 && hidden.removedClips.size() == 1 && hidden.removedLines.isEmpty(),
                "line restore enabled while parent clip is hidden");
        check("clip/aa-1/restore".equals(DiaryRecords.restorePath(hidden.removedClips.get(0))),
                "restore must act only on the clip tombstone");
        data.put("hidden_clips", new JSONArray());
        DiaryRecords restored = new DiaryRecords(data, "", -1, null);
        check(restored.count == 2 && restored.removedLines.size() == 1
                && restored.removedLines.get(0).getInt("id") == 7, "lost prior single-line deletion");
        System.out.println("PASS restore without including a separately hidden line");

        JSONObject empty = new JSONObject().put("clip_delete", true).put("clips", new JSONArray()
                .put(clip("aa-0", 0, 0, true)).put(clip("aa-1", 1, 0, false)));
        DiaryRecords noWords = new DiaryRecords(empty, "", -1, null);
        check(noWords.count == 0 && noWords.visible.size() == 1, "wordless clips not visible");
        group = noWords.visible.get(0);
        check(group.parts.get(0).deletePath().equals("clip/aa-0/delete"), "wordless delete failed");
        cannotDelete(group.parts.get(1));
        System.out.println("PASS completed silent clip deletable, unfinished clip ineligible");

        data.remove("clip_delete");
        DiaryRecords legacy = new DiaryRecords(data, "", -1, null);
        check(legacy.count == 2 && legacy.removedLines.size() == 1, "older server lost its line actions");
        for (DiaryRecords.Segment part : legacy.visible.get(0).parts) {
            check(part.data == null, "old server must not expose unsupported clip controls");
            cannotDelete(part);
        }
        System.out.println("PASS legacy server retains per-sentence flow without clip controls");
    }
}
