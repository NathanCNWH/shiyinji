package cn.family.voicediary;

import org.json.JSONArray;
import org.json.JSONObject;
import java.util.HashSet;
import java.util.Locale;

/** Synthetic, overlapping files. No device, network or family data required. */
public final class DiaryTimelineTest {
    static final int N=5825;
    static void check(boolean yes,String message){if(!yes)throw new AssertionError(message);}
    static DiaryTimeline.Page page(int start,int count,boolean reverse,String version)throws Exception{
        JSONObject data=new JSONObject().put("offset",start).put("limit",100).put("total",count)
                .put("timeline_revision",version);
        JSONArray lines=new JSONArray(),clips=new JSONArray();
        HashSet<String> ids=new HashSet<>();
        for(int i=start;i<Math.min(start+100,count);i++){
            int n=reverse?count-1-i:i;
            String cid="clip-"+(n/12%4);
            if(ids.add(cid))clips.put(new JSONObject().put("id",cid).put("parent","aa").put("done",true));
            lines.put(new JSONObject().put("id",n+1).put("start_ms",1700000000000L+n/2*1500L)
                .put("clip",cid).put("text","原话 "+n).put("file_number",1+(n/12%4)));
        }
        return new DiaryTimeline.Page(data.put("lines",lines).put("clips",clips)
                .put("recordings",new JSONArray().put(new JSONObject().put("id","aa").put("name","路上"))));
    }
    static DiaryTimeline.Page page(int start)throws Exception{return page(start,N,false,"a");}
    static void walk(boolean reverse)throws Exception{
        DiaryTimeline w=new DiaryTimeline(page(0,N,reverse,"a"));
        for(int step=0;step<117;step++){
            int start=(step<=58?step:116-step)*100;
            w.focus(start+1);
            for(int adjacent:new int[]{start-100,start+100}){
                if(w.begin(adjacent)){
                    check(!w.begin(adjacent),"duplicate prefetch");
                    check(w.add(adjacent,page(adjacent,N,reverse,"a")),"missing adjacent");
                }
            }
            check(w.pages.size()<=3&&w.focus==start,"page bound or focus");
            check(w.pages.containsKey(start)&&(start==0||w.pages.containsKey(start-100))
                    &&(start==5800||w.pages.containsKey(start+100)),"lost neighbor");
            int next=Math.max(0,start-100);
            for(DiaryTimeline.Page part:w.pages.values())for(JSONObject item:part.lines){
                long id=reverse?N-next:next+1;
                check(item.optLong("id")==id,"gap/duplicate/tie order");
                check(w.indexOf(id)==next,"anchor changed on prepend");
                check(w.clip(item.optString("clip")).name.equals("路上"),"file tag decoded");
                next++;
            }
            if(start==5800)check(w.atEnd()&&w.pages.get(start).lines.size()==25&&!w.begin(5900),"last batch");
        }
        check(w.pages.size()==2,"stale last page resident");
        System.out.println("PASS "+(reverse?"descending":"ascending")+" 5,825 lines, both directions, 3-page bound");
    }
    public static void main(String[] args)throws Exception{
        Locale.setDefault(Locale.US);
        walk(false);walk(true);
        DiaryTimeline w=new DiaryTimeline(page(100));
        check(w.begin(0)&&w.begin(200),"bidirectional prefetch");
        w.add(200,page(200));w.focus(220);
        check(!w.add(0,page(0))&&!w.pages.containsKey(0),"stale fetch leaked");
        check(w.begin(300)&&w.fail(300)&&!w.begin(300),"failed page spinning");
        w.retry(300);check(w.begin(300),"manual retry");
        try{w.add(300,page(300,N,false,"changed"));throw new AssertionError("revision conflict not caught");}
        catch(IllegalStateException expected){}
        check(!w.pages.containsKey(300),"mixed snapshots");
        System.out.println("PASS stale requests, manual retry and changed day revision");
        DiaryTimeline empty=new DiaryTimeline(page(0,0,false,"z"));
        check(!empty.begin(100)&&empty.indexOf(1)<0&&empty.atEnd(),"empty timeline");
        try{page(101);throw new AssertionError("not aligned");}catch(IllegalArgumentException expected){}
        System.out.println("PASS empty page and invalid offset");
        String filter=DiaryTimeline.route("2026-12-30",100,"早 & A","妈妈",true,true,-1,null,-1,false);
        check(filter.equals("timeline?limit=100&offset=100&order=desc&day=2026-12-30&q=%E6%97%A9+%26+A&speaker=%E5%A6%88%E5%A6%88&starred=true"),"filter encoding");
        check(DiaryTimeline.route(null,0,"","",false,false,22,"cc",500,true).endsWith("order=asc&last=true"),"last");
        check(DiaryTimeline.route(null,0,"","",false,false,22,"cc",500,false).endsWith("order=asc&at_ms=500"),"ribbon");
        check(DiaryTimeline.route(null,0,"","",false,false,22,"cc",-1,false).endsWith("order=asc&target_line=22"),"story link");
        check(DiaryTimeline.route(null,0,"","",false,false,0,"cc",-1,false).endsWith("order=asc&target_clip=cc"),"file link");
        System.out.println("PASS filter, last, timeline, sentence and clip links");
    }
}
