package cn.family.voicediary;

import org.json.JSONArray;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.TreeMap;

/** A window of at most three server-ordered pages. The UI anchors by sentence ID. */
final class DiaryTimeline {
    static final int SIZE=100;
    static final class Page {
        final JSONObject data;
        final int offset,total;
        final String revision;
        final ArrayList<JSONObject> lines=new ArrayList<>();
        final HashMap<String,DiaryRecords.Segment> clips=new HashMap<>();
        Page(JSONObject result) {
            data=result;
            offset=result.optInt("offset");
            total=result.optInt("total");
            revision=result.optString("timeline_revision");
            JSONArray a=result.optJSONArray("lines");
            if(a==null||total<0||offset<0||offset%SIZE!=0||offset>Math.max(0,total-1)||
                    result.optInt("limit",SIZE)!=SIZE||a.length()!=Math.min(SIZE,total-offset))
                throw new IllegalArgumentException("记录窗口已变化");
            HashMap<String,String> names=new HashMap<>();
            JSONArray list=data.optJSONArray("recordings");
            if(list!=null)for(int i=0;i<list.length();i++){
                JSONObject r=list.optJSONObject(i);
                if(r!=null)names.put(r.optString("id"),r.optString("name"));
            }
            for(String key:new String[]{"clips","unlisted_clips"}){
                list=data.optJSONArray(key);
                if(list==null)continue;
                for(int i=0;i<list.length();i++){
                    JSONObject c=list.optJSONObject(i);
                    if(c==null)continue;
                    String id=c.optString("id");
                    clips.put(id,new DiaryRecords.Segment(id,c,names.getOrDefault(c.optString("parent"),"")));
                }
            }
            for(int i=0;i<a.length();i++){
                JSONObject line=a.optJSONObject(i);
                if(line==null||line.optLong("id")<=0)throw new IllegalArgumentException("无效分句");
                lines.add(line);
            }
        }
    }
    final TreeMap<Integer,Page> pages=new TreeMap<>();
    private final HashSet<Integer> loading=new HashSet<>(),failed=new HashSet<>();
    final String revision;
    final int total;
    int focus;
    DiaryTimeline(Page first) {
        revision=first.revision;total=first.total;focus=first.offset;
        pages.put(focus,first);
    }
    static String route(String date,int offset,String query,String speaker,boolean descending,boolean starred,
                        long target,String clip,long at,boolean last) {
        StringBuilder s=new StringBuilder("timeline?limit=100&offset=").append(offset)
                .append("&order=").append(descending?"desc":"asc");
        if(date!=null)s.append("&day=").append(date);
        if(!query.isEmpty())s.append("&q=").append(DiaryRecords.encoded(query));
        if(!speaker.isEmpty())s.append("&speaker=").append(DiaryRecords.encoded(speaker));
        if(starred)s.append("&starred=true");
        if(last)s.append("&last=true");
        else if(at>=0)s.append("&at_ms=").append(at);
        else if(target>0)s.append("&target_line=").append(target);
        else if(clip!=null&&!clip.isEmpty())s.append("&target_clip=").append(DiaryRecords.encoded(clip));
        return s.toString();
    }
    boolean focus(int index) {
        int next=Math.max(0,index)/SIZE*SIZE;
        if(next==focus||!pages.containsKey(next))return false;
        focus=next;
        failed.clear();
        return pages.keySet().removeIf(n->Math.abs(n-focus)>SIZE);
    }
    boolean begin(int offset) {
        return offset>=0&&offset<total&&Math.abs(offset-focus)==SIZE&&!pages.containsKey(offset)
                &&!failed.contains(offset)&&loading.add(offset);
    }
    void cancel(int offset){ loading.remove(offset); }
    boolean fail(int offset) {
        loading.remove(offset);
        return Math.abs(offset-focus)==SIZE&&failed.add(offset);
    }
    void retry(int offset) { failed.remove(offset); }
    boolean failed(int offset) { return failed.contains(offset); }
    boolean relevant(int offset) { return Math.abs(offset-focus)==SIZE; }
    boolean add(int offset,Page value) {
        loading.remove(offset);
        if(!relevant(offset))return false;
        if(value.total!=total||value.offset!=offset||!revision.equals(value.revision))
            throw new IllegalStateException("当天记录有更新");
        pages.put(offset,value);
        return true;
    }
    boolean atEnd() { return pages.lastKey()+SIZE>=total; }
    int indexOf(long id) {
        for(Page p:pages.values())for(int i=0;i<p.lines.size();i++)
            if(p.lines.get(i).optLong("id")==id)return p.offset+i;
        return -1;
    }
    DiaryRecords.Segment clip(String id) {
        for(Page p:pages.values())if(p.clips.containsKey(id))return p.clips.get(id);
        return null;
    }
}
