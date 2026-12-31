package cn.family.voicediary;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.UnsupportedEncodingException;
import java.net.URLEncoder;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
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

        JSONObject deleteRequest(boolean trash) {
            HashMap<String,Object> fields = new HashMap<>();
            fields.put("confirm", true);
            if (trash) fields.put("retention_days", 30);
            return new JSONObject(fields);
        }

        String cleanPath() {
            if (!ready()) throw new IllegalStateException("该片段尚不可回听");
            return "audio/" + id + "/clean";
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

    static long duration(JSONObject item) {
        long recorded = item.optLong("duration_ms");
        return recorded > 0 ? recorded : item.optLong("end_ms") - item.optLong("start_ms");
    }

    static String memberTitle(JSONObject member) {
        String name = member.optString("name"), role = member.optString("role");
        return role.isEmpty() || role.equals(name) ? name : name + " · " + role;
    }

    static ArrayList<JSONObject> memberOptions(JSONObject line) {
        ArrayList<JSONObject> options = objects(line, "member_options");
        options.removeIf(m -> m.optLong("id") <= 0 || m.optString("name").isEmpty());
        return options;
    }

    static String playbackTime(long millis) {
        if (millis >= 60000) {
            long seconds = millis / 1000;
            return String.format(Locale.ROOT, "%d:%02d", seconds / 60, seconds % 60);
        }
        long cs = millis <= 0 ? 0 : Math.max(1, (millis + 5) / 10);
        String extra = cs % 10 == 0 ? "" : Long.toString(cs % 10);
        return cs / 100 + "." + cs / 10 % 10 + extra + " 秒";
    }

    static String restorePath(JSONObject item) { return "clip/" + item.optString("id") + "/restore"; }

    enum Kind { RECORDS, HIDDEN, TRASH }
    static final int PAGE = 20, LINES = 50;
    static String encoded(String value) {
        try { return URLEncoder.encode(value, "UTF-8"); }
        catch (UnsupportedEncodingException impossible) { throw new AssertionError(impossible); }
    }

    static String route(Kind kind, String day, int offset, String query, String clip, long line) {
        String path = kind.name().toLowerCase(Locale.ROOT) + "?offset=" + offset + "&limit=" + PAGE;
        if (day != null) path += "&day=" + day;
        if (kind == Kind.RECORDS) {
            if (!query.isEmpty()) path += "&q=" + encoded(query);
            if (clip != null && !clip.isEmpty()) path += "&target_clip=" + encoded(clip);
            if (line > 0) path += "&target_line=" + line;
        }
        return path;
    }

    static String detailRoute(String day, String clip, int offset, long line) {
        String path = "records/lines?clip=" + encoded(clip) + "&day=" + day
                + "&offset=" + offset + "&limit=" + LINES;
        return line > 0 ? path + "&target_line=" + line : path;
    }

    static final class Slice {
        final int offset, limit, total;
        Slice(JSONObject data, int fallback) {
            offset = Math.max(0, data.optInt("offset"));
            limit = Math.max(1, data.optInt("limit", fallback));
            total = Math.max(0, data.optInt("total"));
        }
        Slice(int start, int size, int count) {
            limit = size;
            total = count;
            offset = Math.min(last(), Math.max(0, start));
        }
        int last() { return Math.max(0, total - 1) / limit * limit; }
        int previous() { return Math.max(0, offset - limit); }
        int next() { return Math.min(last(), offset + limit); }
        String label() { return (1 + offset / limit) + " / " + (1 + last() / limit); }
    }

    static final class Entry {
        final Segment segment;
        final JSONObject item;
        Entry(Segment part, JSONObject data) { segment=part; item=data; }
    }

    /** A server page already contains global search results. Never re-filter this slice. */
    static final class Page {
        final JSONObject raw;
        final boolean paged;
        final Slice slice;
        final ArrayList<Segment> parts = new ArrayList<>();
        final HashMap<String, Segment> byId = new HashMap<>();
        final ArrayList<JSONObject> removed = new ArrayList<>();
        final ArrayList<Entry> entries = new ArrayList<>();
        final int hiddenCount, trashCount;
        final String selected;
        final long selectedLine;
        final boolean busy;

        Page(JSONObject data, Kind kind, int offset, String query, String clip, long line) {
            raw = data;
            paged = data.optBoolean("paged") || data.has("offset") && data.has("total");
            boolean active = data.optBoolean("busy") || Backfill.active(data.optJSONObject("backfill"))
                    || Rerun.active(data.optJSONObject("rerun"));
            if (paged) {
                slice = new Slice(data, PAGE);
                selected = data.isNull("target_clip") ? null : data.optString("target_clip");
                selectedLine = data.optLong("target_line", -1);
                hiddenCount = data.optInt("hidden_count");
                trashCount = data.optInt("trash_count");
                if (kind == Kind.RECORDS) {
                    for (JSONObject c : objects(data, "clips"))
                        parts.add(new Segment(c.optString("id"), c, c.optString("name")));
                } else {
                    removed.addAll(objects(data, kind == Kind.TRASH ? "hidden_clips" : "hidden"));
                }
            } else {
                // Compatibility with the original non-paged server only.
                DiaryRecords old = new DiaryRecords(data, query.toLowerCase(Locale.ROOT), line, clip);
                hiddenCount = old.removedLines.size();
                trashCount = old.removedClips.size();
                ArrayList<Segment> all = new ArrayList<>();
                String found = null;
                if (kind == Kind.RECORDS) {
                    for (Session session : old.visible) for (Segment segment : session.parts) {
                        if (segment.id.equals(clip)) found = segment.id;
                        for (JSONObject l : segment.lines) {
                            if (l.optLong("id") == line) found = segment.id;
                            active |= reviewing(l);
                        }
                        if (segment.data != null) active |= reviewing(segment.data)
                                || running(segment.data.optString("speaker_state"));
                        if (segment.id.equals(found)) offset = all.size() / PAGE * PAGE;
                        all.add(segment);
                    }
                    slice = new Slice(offset, PAGE, all.size());
                    parts.addAll(all.subList(slice.offset, Math.min(all.size(), slice.offset + PAGE)));
                } else {
                    ArrayList<JSONObject> items = kind == Kind.TRASH ? old.removedClips : old.removedLines;
                    slice = new Slice(offset, PAGE, items.size());
                    removed.addAll(items.subList(slice.offset, Math.min(items.size(), slice.offset + PAGE)));
                }
                selected = found;
                selectedLine = line;
            }
            for (Segment part : parts) {
                byId.put(part.id, part);
                entries.add(new Entry(part, part.data == null ? part.lines.get(0) : part.data));
            }
            if (kind == Kind.RECORDS) for (JSONObject r : objects(data, "recordings")) {
                String state = r.optString("state");
                if (!paged) active |= running(state);
                if (running(state) || state.equals("waiting") || state.equals("error"))
                    entries.add(new Entry(null,r));
            }
            if (paged && entries.size() > parts.size()) entries.sort((a,b) -> {
                int order = Long.compare(a.item.optLong("start_ms"), b.item.optLong("start_ms"));
                return order != 0 ? order : a.item.optString("id").compareTo(b.item.optString("id"));
            });
            busy = active;
        }
    }

    static boolean running(String key) {
        return "queued".equals(key) || "working".equals(key) || "matching".equals(key)
                || "transcribing".equals(key);
    }

    static boolean reviewing(JSONObject item) {
        JSONObject review = item.optJSONObject("refine");
        return review != null && running(review.optString("state"));
    }

    /** A day run is separate from the family-only rematch and daily highlights. */
    static final class Rerun {
        static String path(LocalDate selected) {
            if (selected == null) throw new IllegalArgumentException("请选择录音日期");
            return "day/" + selected + "/rerun";
        }

        static JSONObject request(boolean retry) {
            HashMap<String, Boolean> fields = new HashMap<>();
            fields.put("confirm", true);
            if (retry) fields.put("retry", true);
            return new JSONObject(fields);
        }

        static boolean active(JSONObject job) {
            return job != null && ("queued".equals(job.optString("state"))
                    || "running".equals(job.optString("state")));
        }

        static boolean canStart(JSONObject job, LocalDate day) {
            if (day == null || job == null || !Boolean.TRUE.equals(job.opt("available"))) return false;
            String state = job.optString("state");
            return "idle".equals(state) || (day.toString().equals(job.optString("day"))
                    && ("done".equals(state) || "error".equals(state)));
        }

        static boolean retry(JSONObject job, LocalDate day) {
            return canStart(job, day) && !"idle".equals(job.optString("state"))
                    && job.optInt("failed") > 0;
        }

        static String status(JSONObject job) {
            if (job == null) return "";
            String state = job.optString("state");
            if ("idle".equals(state)) return "";
            String title;
            switch (state) {
                case "queued": title = "排队中"; break;
                case "running": title = "重跑中"; break;
                case "done": title = job.optInt("failed") > 0 ? "部分失败" : "已完成"; break;
                case "error": title = "未完成"; break;
                default: return "";
            }
            return job.optString("day") + " · " + title;
        }

        static String summary(JSONObject job) {
            if (status(job).isEmpty()) return "";
            if ("queued".equals(job.optString("state")) && job.optInt("total") == 0)
                return "正在统计当天录音片段";
            String progress = "已处理 " + job.optInt("processed") + " / " + job.optInt("total") + " 个片段";
            if (job.optInt("failed") > 0) progress += " · 失败 " + job.optInt("failed") + " 个";
            return progress + "\n已拆分 " + job.optInt("splits") + " 句 · 新增 " + job.optInt("added") + " 句"
                    + "\n已匹配 " + job.optInt("matched") + " 句 · 多人待确认 " + job.optInt("multiple") + " 句"
                    + "\n已保护 " + job.optInt("protected") + " 句 · 已跳过 " + job.optInt("skipped") + " 个片段";
        }
    }

    /** All history counters come from the server, never from a single page of clips. */
    static final class Backfill {
        static JSONObject request(String day) {
            HashMap<String,String> fields = new HashMap<>();
            fields.put("scope", day == null ? "all" : "day");
            if (day != null) fields.put("day", day);
            return new JSONObject(fields);
        }

        static boolean active(JSONObject job) {
            if (job == null) return false;
            String state = job.optString("state");
            return "queued".equals(state) || "running".equals(state);
        }

        static boolean finished(JSONObject previous, JSONObject next) {
            JSONObject job = next.optJSONObject("backfill");
            return job != null && active(previous.optJSONObject("backfill")) && !active(job);
        }

        static String samples(JSONObject member) {
            int total = member.optInt("sample_count");
            String count = member.has("valid_samples")
                    ? "有效 " + member.optInt("valid_samples") + " 条 / 共 " + total + " 条"
                    : "已登记 " + total + " 条样本";
            String state = !member.optBoolean("enabled") ? "已暂停"
                    : member.optBoolean("ready") ? "可匹配" : "待补充";
            return count + " · " + state;
        }

        static String title(JSONObject job) {
            String range = "day".equals(job.optString("scope")) ? job.optString("day") : "全部日期";
            switch (job.optString("state")) {
                case "queued": return range + " · 排队中";
                case "running": return range + " · 识别中";
                case "done": return range + " · 已完成";
                case "error": return range + " · 未完成";
                case "insufficient": return "讲话人识别 · 样本不足";
                default: return "讲话人识别";
            }
        }

        static String summary(JSONObject job) {
            String state = job.optString("state");
            if ("insufficient".equals(state)) return "暂无已启用且有两条有效独立样本的成员。";
            if ("idle".equals(state)) return "暂无待检查的记录。";
            if ("queued".equals(state) && job.optInt("total") == 0) return "正在准备待检查的录音。";
            String progress = "已检查 " + job.optInt("scanned") + " / " + job.optInt("total") + " 句";
            if (job.optInt("pending") > 0) progress += " · 待查 " + job.optInt("pending") + " 句";
            String result = (job.has("unchanged") ? "已匹配 " : "新匹配 ") + job.optInt("matched") + " 句";
            if (job.has("corrected") || job.has("revoked"))
                result += " · 修正 " + job.optInt("corrected") + " 句 · 撤销 " + job.optInt("revoked") + " 句";
            else result += " · 跳过 " + job.optInt("skipped") + " 句";
            if (job.optInt("feature_added") > 0) result += "\n补提声音特征 " + job.optInt("feature_added") + " 句";
            String why = "";
            if (job.optInt("insufficient_voice") > 0)
                why += "\n有效语音不足或缺少声音特征 " + job.optInt("insufficient_voice") + " 句";
            if (job.optInt("uncertain") > 0)
                why += "\n匹配证据不足 " + job.optInt("uncertain") + " 句";
            if (job.optInt("unavailable") > 0)
                why += "\n暂时无法提取声纹 " + job.optInt("unavailable") + " 句";
            if ("error".equals(state)) why += "\n请稍后重新识别讲话人。";
            return progress + "\n" + result + why;
        }
    }

    static final class Detail {
        final String clip;
        final Slice slice;
        final ArrayList<JSONObject> lines = new ArrayList<>();
        final HashMap<String,JSONObject> byId = new HashMap<>();

        Detail(String clip, JSONObject data) {
            this.clip = clip;
            JSONObject parent = data.optJSONObject("clip");
            if (parent == null || !clip.equals(parent.optString("id")) || !data.has("lines"))
                throw new IllegalArgumentException("片段已变化");
            slice = new Slice(data, LINES);
            lines.addAll(objects(data, "lines"));
            index();
        }

        Detail(Segment part, int offset, long target) {
            clip = part.id;
            if (target > 0) for (int i = 0; i < part.lines.size(); i++) {
                if (part.lines.get(i).optLong("id") == target) {
                    offset = i / LINES * LINES;
                    break;
                }
            }
            slice = new Slice(offset, LINES, part.lines.size());
            lines.addAll(part.lines.subList(slice.offset, Math.min(slice.total, slice.offset + LINES)));
            index();
        }

        private void index() {
            for (JSONObject line : lines) {
                if (!clip.equals(line.optString("clip"))) throw new IllegalArgumentException("片段已变化");
                byId.put(line.optString("id"), line);
            }
        }
    }

    static final class Stories {
        final JSONObject raw;
        final ArrayList<JSONObject> items;
        final HashMap<String,JSONObject> byId = new HashMap<>();
        final boolean busy, hasLines;
        Stories(JSONObject data) {
            raw = data;
            items = objects(data, "highlights");
            // A day can include older favorites. The separate favorites feed has no day.
            if (data.has("day")) items.removeIf(h -> h.has("active")
                    && !h.optBoolean("active") && h.optInt("active") != 1);
            Collections.sort(items, (l,r) -> Long.compare(r.optLong("start_ms"), l.optLong("start_ms")));
            boolean waiting = data.optBoolean("busy") || Backfill.active(data.optJSONObject("backfill"))
                    || Rerun.active(data.optJSONObject("rerun"));
            for (JSONObject h : items) {
                byId.put(h.optString("id"), h);
                waiting |= reviewing(h);
            }
            if (!data.optBoolean("paged")) for (JSONObject r : objects(data, "recordings"))
                waiting |= running(r.optString("state"));
            JSONArray lines = data.optJSONArray("lines");
            hasLines = data.optInt("line_count", lines == null ? 0 : lines.length()) > 0;
            busy = waiting;
        }

        static String recap(JSONObject day, int count) {
            JSONObject daily = day.optJSONObject("daily");
            if (daily == null) return "";
            String old = count > 0 ? "，保留原有 " + count + " 条高光" : "";
            String error = daily.optString("error");
            switch (daily.optString("state")) {
                case "queued": return "高光整理已排队" + old;
                case "working": return "正在整理高光" + old;
                case "error": return "本次整理失败" + old + (error.isEmpty() ? "" : "\n" + error);
                case "partial": return "部分完成，已整理 " + count + " 条高光，仍有录音尚未转写";
                case "pending": return "等待录音转写完成" + old;
                case "waiting": return "等待配置文字模型" + old;
                case "empty": return "已完成整理，未发现合适的高光";
                case "ready": return "已完成整理，共 " + count + " 条高光";
                default: return error;
            }
        }

        static String failures(JSONObject day) {
            ArrayList<JSONObject> failed = objects(day, "failed_recordings");
            if (failed.isEmpty()) return "";
            StringBuilder message = new StringBuilder().append(failed.size()).append(" 段录音转写失败");
            for (int i = 0; i < Math.min(3, failed.size()); i++) {
                message.append(i == 0 ? " · " : "、")
                        .append(TIME.format(Instant.ofEpochMilli(failed.get(i).optLong("start_ms"))));
            }
            if (failed.size() > 3) message.append(" 等");
            return message.toString();
        }

        static ArrayList<JSONObject> sources(JSONObject story) {
            ArrayList<JSONObject> parts = objects(story, "sources");
            parts.removeIf(source -> source.optString("clip").isEmpty());
            if (parts.isEmpty() && !story.optString("clip").isEmpty()) parts.add(story);
            return parts;
        }
    }
}
