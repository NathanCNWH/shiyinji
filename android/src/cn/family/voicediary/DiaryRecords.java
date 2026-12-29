package cn.family.voicediary;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.Locale;

/** One day of records. Sessions are display groups; only a real clip ID can be removed. */
final class DiaryRecords {
    private static final ZoneId ZONE = ZoneId.of("Asia/Shanghai");
    private static final DateTimeFormatter TIME = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.CHINA).withZone(ZONE);
    private static final DateTimeFormatter DATE_TIME = DateTimeFormatter.ofPattern("M月d日 HH:mm:ss", Locale.CHINA).withZone(ZONE);

    static final class Segment {
        final String id;
        final JSONObject data; // null when talking to a server without clip actions
        final String name;
        final ArrayList<JSONObject> lines = new ArrayList<>();

        Segment(String id, JSONObject data, String name) {
            this.id = id;
            this.data = data;
            this.name = name;
        }

        boolean ready() {
            return data != null && (data.optBoolean("done") || data.optInt("done") == 1);
        }

        int lineCount() {
            return data == null ? lines.size() : data.optInt("line_count", lines.size());
        }

        String deletePath() {
            if (!ready()) throw new IllegalStateException("未完成的录音不能删除");
            return "clip/" + id + "/delete";
        }
    }

    static final class Session {
        final String id;
        final ArrayList<Segment> parts = new ArrayList<>();
        final LinkedHashSet<String> names = new LinkedHashSet<>();
        boolean matches;
        int count;
        long first = Long.MAX_VALUE, end;

        Session(String id) { this.id = id; }

        void include(JSONObject item, String title, String query) {
            first = Math.min(first, item.optLong("start_ms"));
            end = Math.max(end, item.optLong("end_ms"));
            if (!matches && (query.isEmpty() || (title + " " + range(item)).toLowerCase(Locale.ROOT).contains(query)))
                matches = true;
        }
    }

    final ArrayList<Session> visible = new ArrayList<>();
    final ArrayList<JSONObject> removedClips = new ArrayList<>(), removedLines = new ArrayList<>();
    final LinkedHashMap<String, Session> sessions = new LinkedHashMap<>();
    int count;
    String selected;

    DiaryRecords(JSONObject day, String query, long targetLine, String targetClip) {
        boolean supportsClips = day.optBoolean("clip_delete");
        HashSet<String> removed = new HashSet<>();
        if (supportsClips) {
            for (JSONObject c : objects(day, "hidden_clips")) {
                String id = c.optString("id");
                if (!id.isEmpty() && removed.add(id)) removedClips.add(c);
            }
        }
        // Individual tombstones remain server-side. They can be restored
        // separately once their parent recording has been restored.
        for (JSONObject line : objects(day, "hidden"))
            if (!removed.contains(line.optString("clip"))) removedLines.add(line);

        LinkedHashMap<String, Segment> clips = new LinkedHashMap<>();
        LinkedHashMap<String, String> groupForClip = new LinkedHashMap<>();
        if (supportsClips) {
            LinkedHashMap<String, String> names = new LinkedHashMap<>();
            for (JSONObject rec : objects(day, "recordings"))
                names.put(rec.optString("id"), rec.optString("name"));
            for (JSONObject item : objects(day, "clips")) {
                String id = item.optString("id");
                if (id.isEmpty() || removed.contains(id)) continue;
                clips.put(id, new Segment(id, item, names.getOrDefault(item.optString("parent"), "")));
                String group = item.optString("session_id");
                if (!group.isEmpty()) groupForClip.put(id, group);
            }
        }
        for (JSONObject line : objects(day, "lines")) {
            String id = line.optString("clip");
            if (id.isEmpty() || removed.contains(id)) continue;
            Segment part = clips.get(id);
            if (part == null) {
                part = new Segment(id, null, "");
                clips.put(id, part);
            }
            part.lines.add(line);
            String group = line.optString("session_id");
            if (!group.isEmpty()) groupForClip.putIfAbsent(id, group);
            if (line.optLong("id") == targetLine) targetClip = id;
        }
        for (Segment part : clips.values()) {
            String key = groupForClip.getOrDefault(part.id, part.id);
            Session session = sessions.computeIfAbsent(key, Session::new);
            session.parts.add(part);
            if (part.id.equals(targetClip)) selected = key;
            if (part.data != null) session.include(part.data, part.name, query);
            session.count += part.lines.size();
            for (JSONObject line : part.lines) {
                String who = line.optString("speaker", "待确认");
                session.names.add(who);
                session.include(line, who + " " + line.optString("text"), query);
            }
        }
        for (Session session : sessions.values()) {
            if (session.matches) {
                visible.add(session);
                count += session.count;
            }
        }
        // The server supplies clips and lines in chronological order inside each session.
        visible.sort((left, right) -> Long.compare(right.first, left.first));
    }

    boolean hasRemoved() { return !removedClips.isEmpty() || !removedLines.isEmpty(); }

    private static ArrayList<JSONObject> objects(JSONObject day, String name) {
        ArrayList<JSONObject> result = new ArrayList<>();
        JSONArray data = day.optJSONArray(name);
        if (data != null) for (int i=0; i<data.length(); i++) {
            JSONObject value = data.optJSONObject(i);
            if (value != null) result.add(value);
        }
        return result;
    }

    static String range(JSONObject value) {
        Instant from = Instant.ofEpochMilli(value.optLong("start_ms"));
        Instant to = Instant.ofEpochMilli(value.optLong("end_ms"));
        DateTimeFormatter format = from.atZone(ZONE).toLocalDate().equals(to.atZone(ZONE).toLocalDate()) ? TIME : DATE_TIME;
        return format.format(from) + " – " + format.format(to);
    }

    static String restorePath(JSONObject item) { return "clip/" + item.optString("id") + "/restore"; }
}
