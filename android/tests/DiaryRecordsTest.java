package cn.family.voicediary;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.time.Instant;
import java.time.LocalDate;
import cn.family.voicediary.DiaryRecords.Rerun;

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

    private static void paged() throws Exception {
        String day="2026-03-01", id="aa-825";
        String url=DiaryRecords.route(DiaryRecords.Kind.RECORDS,day,820,"妈妈 & +?",id,8238);
        check(url.equals("records?offset=820&limit=20&day="+day+
                "&q=%E5%A6%88%E5%A6%88+%26+%2B%3F&target_clip=aa-825&target_line=8238"),
                "day-wide UTF-8 search and highlight location");
        check(DiaryRecords.detailRoute(day,id,50,8238).equals(
                "records/lines?clip=aa-825&day=2026-03-01&offset=50&limit=50&target_line=8238"),
                "detail route");
        JSONObject segment=clip(id,0,118,true).put("day_line_count",116)
                .put("session_size",25).put("session_index",21).put("preview","先到的那句话")
                .put("match_line_id",8238);
        JSONObject adjacent=clip("aa-826",0,12,true);
        JSONObject source=new JSONObject().put("paged",true).put("busy",true)
                .put("total",1441).put("offset",820).put("limit",20)
                .put("target_clip",id).put("target_line",8238)
                .put("recordings",new JSONArray().put(new JSONObject().put("id","pending")
                        .put("state","queued").put("start_ms",START-1000)))
                .put("clips",new JSONArray().put(segment).put(adjacent))
                .put("hidden_count",2169).put("trash_count",1227);
        DiaryRecords.Page page=new DiaryRecords.Page(source,DiaryRecords.Kind.RECORDS,0,
                "不在当前预览中的文字",id,8238);
        check(page.paged && page.busy && page.parts.size()==2,"no local filtering of paged results");
        check(page.parts.get(0).id.equals(id)&&page.parts.get(1).id.equals("aa-826"),"preserve server ties");
        check(page.entries.get(0).segment==null&&page.entries.get(1).segment.id.equals(id),
                "pending task interleaved with summaries in timestamp order");
        check(page.parts.get(0).lines.isEmpty()&&page.parts.get(0).lineCount()==118,"summary only");
        check(page.slice.offset==820 && page.slice.next()==840 && page.slice.previous()==800 &&
                page.slice.last()==1440 && page.slice.label().equals("42 / 73"), "page metadata");
        check(page.selected.equals(id)&&page.selectedLine==8238,"deep link");
        check(page.hiddenCount==2169&&page.trashCount==1227,"different scopes");
        JSONObject sentence=sentence(8238,segment,"目标语句");
        JSONObject detail=new JSONObject().put("clip",segment).put("total",116)
                .put("offset",100).put("limit",50).put("lines",new JSONArray().put(sentence));
        DiaryRecords.Detail lines=new DiaryRecords.Detail(id,detail);
        check(lines.byId.get("8238")==sentence&&lines.slice.label().equals("3 / 3"),"target in long clip");
        check(lines.slice.next()==100&&lines.slice.previous()==50,"last page");
        try{
            new DiaryRecords.Detail("aa-826",detail);
            throw new AssertionError("wrong clip accepted");
        }catch(IllegalArgumentException expected){}
        System.out.println("PASS day-wide UTF-8 search, same-time clips, deep link, bounded detail pages");

        JSONObject bin=clip("aa-99",1,1,true).put("remaining_days",1).put("deleted_at",100);
        JSONObject hidden=sentence(77,segment,"system");
        source.put("hidden_clips",new JSONArray().put(bin)).put("hidden",new JSONArray().put(hidden));
        DiaryRecords.Page trash=new DiaryRecords.Page(source,DiaryRecords.Kind.TRASH,0,"",null,-1);
        DiaryRecords.Page invisible=new DiaryRecords.Page(source,DiaryRecords.Kind.HIDDEN,0,"",null,-1);
        check(trash.removed.size()==1&&trash.removed.get(0).optInt("remaining_days")==1,"trash expiry");
        check(DiaryRecords.restorePath(trash.removed.get(0)).equals("clip/aa-99/restore"),"restore clip");
        check(invisible.removed.size()==1&&invisible.removed.get(0)==hidden,"hidden lines only");
        check(DiaryRecords.route(DiaryRecords.Kind.TRASH,day,20,"old",id,8238)
                .equals("trash?offset=20&limit=20&day="+day),"trash ignores previous filters");
        check(DiaryRecords.route(DiaryRecords.Kind.HIDDEN,day,40,"old",id,8238)
                .equals("hidden?offset=40&limit=20&day="+day),"hidden scoped to day");
        System.out.println("PASS separate hidden sentences and cross-date bin, restore IDs, retention metadata");

        JSONObject older=new JSONObject().put("id","older").put("start_ms",START);
        JSONObject newer=new JSONObject().put("id","newer").put("start_ms",START+1000);
        DiaryRecords.Stories highlights=new DiaryRecords.Stories(new JSONObject()
                .put("paged",true).put("line_count",6509).put("lines",new JSONArray())
                .put("highlights",new JSONArray().put(older).put(newer)));
        check(highlights.hasLines&&highlights.items.get(0)==newer&&highlights.byId.get("older")==older,
                "summary supports highlight generation without all sentences");
        System.out.println("PASS highlighter availability and descending order without transcript fetch");
    }

    private static void recap() throws Exception {
        JSONObject daily = new JSONObject().put("state","working");
        JSONArray stories = new JSONArray()
                .put(new JSONObject().put("id","current").put("active",1))
                .put(new JSONObject().put("id","archived").put("active",0).put("favorite",1));
        JSONObject summary = new JSONObject().put("day","2026-12-30").put("daily",daily)
                .put("line_count",9).put("highlights",stories);
        DiaryRecords.Stories card = new DiaryRecords.Stories(summary);
        check(card.items.size()==1 && card.byId.containsKey("current"),"only active stories for the day");
        check(new DiaryRecords.Stories(new JSONObject().put("highlights",stories)).byId.containsKey("archived"),
                "inactive favorite is still available from favorites");
        check(DiaryRecords.Stories.recap(summary,1).contains("正在整理"),"running despite old cards");
        daily.put("state","error").put("error","超时");
        String error = DiaryRecords.Stories.recap(summary,1);
        check(error.contains("超时") && error.contains("1 条"),"failed rerun keeps previous card");
        daily.put("state","partial").put("error","");
        check(DiaryRecords.Stories.recap(summary,1).contains("部分完成"),"partial status");
        check(DiaryRecords.Stories.failures(summary).isEmpty(),"old server has no failed list");
        summary.put("failed_recordings",new JSONArray()
                .put(new JSONObject().put("id","aa").put("start_ms",Instant.parse("2026-12-30T14:03:22Z").toEpochMilli()))
                .put(new JSONObject().put("id","bb").put("start_ms",Instant.parse("2026-12-30T14:27:23Z").toEpochMilli())));
        String failures = DiaryRecords.Stories.failures(summary);
        check(failures.contains("2 段") && failures.contains("22:03:22") && failures.contains("22:27:23"),
                "local start times for both failed recordings");
        summary.put("failed_recordings",new JSONArray());
        daily.put("state","ready");
        check(DiaryRecords.Stories.failures(summary).isEmpty()
                        && DiaryRecords.Stories.recap(summary,1).contains("已完成"),
                "retry clears the failure notice after completion");
        System.out.println("PASS daily status, active vs favorite and failed recording details");
    }

    private static void multiPart() throws Exception {
        JSONObject older = new JSONObject().put("clip","a-1").put("first_line",3)
                .put("start_ms",START).put("end_ms",START+5000);
        check(DiaryRecords.Stories.sources(older).get(0)==older&&DiaryRecords.duration(older)==5000,
                "single source legacy playback and navigation");
        JSONObject second = new JSONObject().put("clip","a-2").put("first_line",15)
                .put("start_ms",START+6000).put("end_ms",START+13000);
        JSONObject joined = new JSONObject().put("start_ms",START).put("end_ms",START+13000)
                .put("duration_ms",12000).put("sources",new JSONArray().put(older).put(second));
        check(DiaryRecords.duration(joined)==12000,"use actual joined audio duration");
        JSONObject target=DiaryRecords.Stories.sources(joined).get(1);
        check("a-2".equals(target.optString("clip")) && target.optLong("first_line")==15,
                "jump to second clip and first selected sentence");
        JSONArray many=new JSONArray();
        for(int i=0;i<150;i++)many.put(new JSONObject().put("id","event-"+i).put("active",1).put("start_ms",START+i));
        DiaryRecords.Stories result = new DiaryRecords.Stories(new JSONObject().put("day","2026-03-01")
                .put("highlights",many));
        check(result.items.size()==150 && result.byId.get("event-149")==result.items.get(0),
                "no client-side highlight cap");
        System.out.println("PASS joined highlight times, source links and unlimited events");
    }

    private static void assignment() throws Exception {
        JSONObject child=new JSONObject().put("id",12).put("name","小山").put("role","孩子").put("ready",false);
        JSONObject father=new JSONObject().put("id",15).put("name","爸爸").put("role","爸爸");
        JSONObject line=new JSONObject().put("member_options",new JSONArray().put(child).put(father));
        check(DiaryRecords.memberOptions(line).get(0).getInt("id")==12,"hand assignment without samples");
        check("小山 · 孩子".equals(DiaryRecords.memberTitle(child))&&"爸爸".equals(DiaryRecords.memberTitle(father)),
                "role without duplicate label");
        check(DiaryRecords.memberOptions(new JSONObject()).isEmpty(),"legacy free-form speaker");
        JSONObject day=DiaryRecords.Backfill.request("2026-12-30"),all=DiaryRecords.Backfill.request(null);
        check(day.length()==2 && "day".equals(day.getString("scope")) && "2026-12-30".equals(day.getString("day")),
                "selected day used across midnight");
        check(all.length()==1 && "all".equals(all.getString("scope")) && !all.has("day"),"all dates rematch");
        day.put("state","running").put("matched",10).put("corrected",4).put("revoked",2)
                .put("feature_added",11).put("insufficient_voice",7).put("uncertain",8)
                .put("unchanged",5).put("unavailable",1);
        check(DiaryRecords.Backfill.title(day).contains("2026-12-30"),"identify matching scope");
        String report=DiaryRecords.Backfill.summary(day);
        for(String expected:new String[]{"已匹配 10","修正 4","撤销 2","特征 11","特征 7","证据不足 8","无法提取声纹 1"})
            check(report.contains(expected),"missing "+expected);
        System.out.println("PASS family labels, hand assignment, rematch requests, corrections and exclusions");
    }

    private static void backfill() throws Exception {
        JSONObject member=new JSONObject().put("enabled",true).put("sample_count",3)
                .put("valid_samples",1).put("ready",false);
        String insufficient=DiaryRecords.Backfill.samples(member);
        check(insufficient.contains("有效 1 条")&&insufficient.contains("共 3 条")
                &&insufficient.contains("待补充"),"total samples are not interchangeable with valid samples");
        member.put("valid_samples",2).put("ready",true);
        check(DiaryRecords.Backfill.samples(member).contains("可匹配"),"two valid samples");
        member.put("enabled",false);
        check(DiaryRecords.Backfill.samples(member).contains("已暂停"),"paused member");
        member.remove("valid_samples");
        check(!DiaryRecords.Backfill.samples(member).contains("有效"),"no fabricated eligibility on legacy server");
        System.out.println("PASS distinct registered and effective samples, readiness and disabled status");
        JSONObject state=new JSONObject().put("state","queued");
        check(DiaryRecords.Backfill.active(state)&&DiaryRecords.Backfill.title(state).contains("排队"),"queued");
        state.put("state","running").put("total",500).put("scanned",300).put("matched",230)
                .put("pending",200).put("skipped",70).put("insufficient_voice",17).put("uncertain",53);
        String report=DiaryRecords.Backfill.summary(state);
        for(String expected:new String[]{"300 / 500","待查 200","新匹配 230","跳过 70",
                "声音特征 17","匹配证据不足 53"})check(report.contains(expected),"missing "+expected);
        JSONObject current=new JSONObject().put("paged",true).put("backfill",state);
        DiaryRecords.Page page=new DiaryRecords.Page(current,DiaryRecords.Kind.RECORDS,0,"",null,-1);
        check(page.busy&&new DiaryRecords.Stories(current).busy,"poll while historical matching is active");
        JSONObject done=new JSONObject().put("state","done");
        JSONObject next=new JSONObject().put("busy",true).put("backfill",done);
        check(DiaryRecords.Backfill.finished(current,next),"refresh open page despite other pending work");
        check(!DiaryRecords.Backfill.finished(next,next)&&!DiaryRecords.Backfill.active(done),"no endless polling");
        check(!DiaryRecords.Backfill.finished(current,new JSONObject()),"legacy payload");
        check(DiaryRecords.Backfill.title(done.put("state","error")).contains("未完成"),"error state");
        check(DiaryRecords.Backfill.summary(done.put("state","insufficient")).contains("有效独立样本"),"missing samples");
        System.out.println("PASS backfill progress, skip reasons and active-to-finished refresh");
    }

    private static void rerun() throws Exception {
        LocalDate day=LocalDate.of(2026,12,30);
        check("day/2026-12-30/rerun".equals(Rerun.path(day)),"uses selected day");
        JSONObject first=Rerun.request(false),retry=Rerun.request(true);
        check(first.length()==1&&Boolean.TRUE.equals(first.get("confirm")),"confirmed date rerun");
        check(retry.length()==2&&retry.getBoolean("confirm")&&Boolean.TRUE.equals(retry.get("retry")),"retry failure only");
        check(!Rerun.canStart(null,day)&&!Rerun.active(null),"legacy server");
        JSONObject job=new JSONObject().put("state","idle").put("available",false);
        check(!Rerun.canStart(job,day),"unavailable model");
        job.put("available",true);
        check(Rerun.canStart(job,day)&&!Rerun.canStart(job,null),"require selected date");
        System.out.println("PASS selected day, explicit rerun and failure retry, legacy and disabled server");
        job.put("state","queued").put("day",day.toString());
        check(Rerun.active(job)&&!Rerun.canStart(job,day),"duplicate queued request");
        check(Rerun.status(job).contains("2026-12-30")&&Rerun.summary(job).contains("统计"),"queued scope");
        job.put("state","running").put("processed",4).put("total",8).put("failed",1)
                .put("splits",3).put("added",5).put("matched",9).put("multiple",10)
                .put("protected",2).put("skipped",1);
        check(!Rerun.canStart(job,day.plusDays(1))&&!Rerun.retry(job,day),"another date in progress");
        String text=Rerun.summary(job);
        for(String expected:new String[]{"4 / 8 个片段","失败 1 个","拆分 3 句","新增 5 句","已匹配 9 句",
                "多人待确认 10 句","保护 2 句","已跳过 1 个片段"})check(text.contains(expected),"missing "+expected);
        JSONObject current=new JSONObject().put("paged",true).put("rerun",job);
        check(new DiaryRecords.Page(current,DiaryRecords.Kind.RECORDS,0,"",null,-1).busy
                &&new DiaryRecords.Stories(current).busy,"poll while original day is active");
        System.out.println("PASS single active request and clip versus sentence counts");
        for(String terminal:new String[]{"error","done"}){
            job.put("state",terminal);
            check(!Rerun.active(job)&&Rerun.retry(job,day),"retry after "+terminal);
            check(!Rerun.retry(job,day.plusDays(1)),"failure retry cannot move to another day");
        }
        job.put("failed",0);
        check(Rerun.canStart(job,day)&&!Rerun.retry(job,day)&&Rerun.status(job).contains("已完成"),"no failed clips");
        job.put("available",false).put("failed",1);
        check(!Rerun.retry(job,day)&&!Rerun.canStart(job,day),"disabled after task");
        System.out.println("PASS rerun completion, disabled model, same-day retries only");
    }

    public static void main(String[] args) throws Exception {
        recap();
        assignment();
        multiPart();
        backfill();
        rerun();
        check("0.9 秒".equals(DiaryRecords.playbackTime(900)), "short line under one second");
        check("0.64 秒".equals(DiaryRecords.playbackTime(640)), "precision under one second");
        check("6.94 秒".equals(DiaryRecords.playbackTime(6940)), "normal sentence");
        check("3:00".equals(DiaryRecords.playbackTime(180000)), "long clip");
        check("0.0 秒".equals(DiaryRecords.playbackTime(0)), "initial position");
        System.out.println("PASS compact playback durations including 0.9s and 0.64s");
        paged();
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
        DiaryRecords.Segment ready = group.parts.get(0);
        check(ready.cleanPath().equals("audio/aa-0/clean"), "wordless clip must use the actual clip ID");
        JSONObject keep = ready.deleteRequest(true), old = ready.deleteRequest(false);
        check(keep.length()==2 && keep.getBoolean("confirm") && Integer.valueOf(30).equals(keep.get("retention_days")),
                "explicit 30-day retention confirmation");
        check(old.length()==1 && old.getBoolean("confirm") && !old.has("retention_days"), "legacy hide only");
        try {
            group.parts.get(1).cleanPath();
            throw new AssertionError("ineligible clip offered playback");
        } catch (IllegalStateException expected) {}
        System.out.println("PASS wordless clip playback and explicit retention consent only for paged clients");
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

        JSONObject single=clip("aa-0",0,124,true);
        JSONArray many=new JSONArray();
        for(int i=1;i<=124;i++)many.put(sentence(i,single,"第"+i+"句"));
        JSONObject legacyDay=new JSONObject().put("clip_delete",true)
                .put("clips",new JSONArray().put(single)).put("lines",many);
        DiaryRecords.Page fallback=new DiaryRecords.Page(
                legacyDay, DiaryRecords.Kind.RECORDS,0,"第114句",null,114);
        DiaryRecords.Detail end=new DiaryRecords.Detail(fallback.parts.get(0),0,114);
        check(!fallback.paged&&fallback.selected.equals("aa-0")&&end.lines.size()==24&&
                end.slice.offset==100&&end.byId.containsKey("114"),"legacy detail slicing");
        System.out.println("PASS new UI can paginate a legacy day and locate the requested line");
    }
}
