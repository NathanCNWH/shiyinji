package cn.family.voicediary;

import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.ViewConfiguration;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.AbsListView;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.LocalDate;
import java.util.ArrayDeque;
import java.time.YearMonth;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Locale;

import cn.family.voicediary.DiaryRecords.Segment;
import cn.family.voicediary.DiaryRecords.Backfill;
import cn.family.voicediary.DiaryRecords.Rerun;
import cn.family.voicediary.DiaryRecords.Kind;
import cn.family.voicediary.DiaryRecords.Slice;

import static cn.family.voicediary.MobileApi.obj;

/** One screen instance per visit. No recording token, audio or text is persisted by the UI. */
final class DiaryPages extends DiaryWidgets {
    private static final int STORIES=0, LOG=1;
    private int page=-1, visit, request;
    private LocalDate day, today;
    private JSONObject current;
    // Keep live progress separate from prefetched timeline pages.
    private JSONObject rerunJob;
    private boolean favorites, background, hasLines, legacy, detailLoading, scrolling;
    private Kind kind=Kind.RECORDS;
    private int offset, previousOffset, detailRequest;
    private DiaryRecords.Page records;
    private DiaryRecords.Detail detail;
    private String detailError;
    private String query="", expanded, targetClip;
    private long targetLine=-1, locatedLine=-1, editingLine=-1;
    private LinearLayout root, header, section, undoBar, search, footer;
    private ListView list;
    private DayRibbon ribbon;
    private DiaryTimeline timeline;
    private boolean legacyTimeline, descending, starredOnly, searching, bottomJump;
    private String speakerFilter="";
    private long seekTime=-1;
    private Mark endButton;
    private final HashSet<String> unfolded=new HashSet<>();
    private final HashSet<LogLine> shownLines=new HashSet<>();
    private int linePadding=9,lineSize=16;
    private final Runnable follow=this::followScroll;
    private Rows rows;
    private EditText filter;
    private ArrayList<JSONObject> stories=new ArrayList<>();
    private HashMap<String,JSONObject> byLine=new HashMap<>(), byStory=new HashMap<>();
    private final HashSet<String> pending=new HashSet<>();
    private final Runnable poll=this::pollStatus, find=this::reload;

    DiaryPages(MainActivity host){super(host);}

    View show(int tab){
        visit++;
        page=tab;
        favorites=false;
        kind=Kind.RECORDS;offset=previousOffset=0;
        expanded=null;query="";hasLines=false;
        root=col();root.setBackgroundColor(PAGE);
        root.setFocusableInTouchMode(true);root.requestFocus();
        header=add(root,row());pad(header,edge,7,edge-6,5);
        section=row();
        if(tab==LOG){
            entryPreferences();
            searchBar();
            ribbon=put(root,new DayRibbon(a,t->jumpTo(t,false)),FILL,57);
            ribbon.setVisibility(View.GONE);
            int side=dp(edge);
            ((LinearLayout.LayoutParams)ribbon.getLayoutParams()).setMargins(side,0,side,3);
        }
        add(root,section);
        line(root);
        list=put(root,new ListView(a),FILL,FLEX);
        list.setItemsCanFocus(true);
        list.setDivider(null);
        list.setDividerHeight(0);
        list.setSelector(new ColorDrawable(Color.TRANSPARENT));
        list.setVerticalScrollBarEnabled(false);
        scrolling=false;
        list.setOnScrollListener(new AbsListView.OnScrollListener(){
            @Override public void onScrollStateChanged(AbsListView view,int state){
                if(view==list){
                    scrolling=state!=SCROLL_STATE_IDLE;
                    if(!scrolling)deferScroll();
                }
            }
            @Override public void onScroll(AbsListView view,int first,int visible,int total){if(view==list)deferScroll();}
        });
        rows=new Rows();
        list.setAdapter(rows);
        footer=add(root,row());footer.setVisibility(View.GONE);
        title();
        reload();
        return root;
    }
    void hide(){
        rememberPosition();
        if(root!=null){root.removeCallbacks(poll);root.removeCallbacks(find);}
        visit++;request++;
        clearTimeline();unfolded.clear();shownLines.clear();searching=false;
        if(page==LOG){targetLine=-1;targetClip=null;}
        page=-1;
        stopPlayback();
        dismissAll();
        editingLine=-1;
        pending.clear();
        clearDetail();records=null;byStory.clear();stories.clear();storyPositions.clear();current=null;rerunJob=null;
        visible.clear();allLabel=null;allIcon=null;locatedLine=-1;
        root=header=section=undoBar=search=footer=null;
        list=null;rows=null;filter=null;ribbon=null;endButton=null;
    }
    void reset(){
        hide();
        day=today=null;targetClip=null;targetLine=-1;legacy=legacyTimeline=false;
    }
    void onStop(){
        rememberPosition();background=true;
        stopPlayback();
        if(root!=null){root.removeCallbacks(poll);root.removeCallbacks(find);}
    }
    void onResume(){
        if(!background)return;
        background=false;
        if(page>=0)reload();
    }
    boolean back(){
        if(page<0)return false;
        if(!sheets.isEmpty()){sheets.get(sheets.size()-1).cancel();return true;}
        if(favorites){toggleFavorites();return true;}
        if(kind!=Kind.RECORDS){showKind(Kind.RECORDS);return true;}
        if(expanded!=null){expand(null);return true;}
        if(searching&&filter!=null){toggleSearch();return true;}
        return false;
    }

    private void title(){
        header.removeAllViews();
        boolean records=page==LOG&&kind==Kind.RECORDS;
        if(search!=null)search.setVisibility(records&&searching?View.VISIBLE:View.GONE);
        if(ribbon!=null&&!records)ribbon.setVisibility(View.GONE);
        if(kind==Kind.TRASH||kind==Kind.HIDDEN){
            put(header,tool(Icon.LEFT,"返回记录",GREEN,()->showKind(Kind.RECORDS)),39,44);
            put(header,shortText(kind==Kind.TRASH?"回收站":"已隐藏",20,INK,true),FLEX,48);
            if(kind==Kind.HIDDEN&&day!=null)put(header,link(monthDay(day),this::calendar),AUTO,48);
            return;
        }
        LocalDate d=day==null?LocalDate.now(BEIJING):day;
        LinearLayout date=put(header,row(),FLEX,48);
        if(favorites){
            put(date,shortText("我的收藏",23,INK,true),FLEX,AUTO);
        }else{
            put(date,shortText(d.getMonthValue()+"月"+d.getDayOfMonth()+"日",23,INK,true),AUTO,AUTO);
            gap(date,9);
            put(date,shortText("周"+"一二三四五六日".charAt(d.getDayOfWeek().getValue()-1),13,MUTED,false),AUTO,AUTO);
            put(date,mark(Icon.DOWN,15,MUTED),20,30);
            click(date,0,12,this::calendar);
            date.setContentDescription("选择日期，"+d);
        }
        if(records)put(header,tool(searching?Icon.CLOSE:Icon.SEARCH,searching?"关闭搜索":"搜索原话",INK,this::toggleSearch),44,46);
        put(header,tool(Icon.MORE,"更多操作",INK,this::moreOptions),39,46);
    }
    private void toggleSearch(){
        searching=!searching;title();
        if(searching){
            filter.requestFocus();
            filter.post(()->{if(filter!=null&&searching)((InputMethodManager)a.getSystemService(
                    android.content.Context.INPUT_METHOD_SERVICE)).showSoftInput(filter,InputMethodManager.SHOW_IMPLICIT);});
        }else{hideIme();filter.setText("");}
    }
    private void moreOptions(){
        if(current==null)return;
        hideIme();
        Sheet s=new Sheet(page==LOG?"记录选项":"高光选项");
        toolRow(s.box,Icon.REFRESH,"刷新","",INK,()->{s.dismiss();reload();});
        if(page==STORIES){
            if(!favorites){
                JSONObject dayState=current.optJSONObject("daily");
                if(dayState!=null&&!dayState.optString("state").isEmpty())
                    note(s.box,DiaryRecords.Stories.recap(current,stories.size()));
                if(hasLines){
                    LinearLayout run=toolRow(s.box,Icon.SPARK,stories.isEmpty()?"整理当天高光":"重新整理当天","",GREEN,()->{
                        s.dismiss();runDay();
                    });
                    enabled(run,!busy(dayState));
                }
                String failed=DiaryRecords.Stories.failures(current);
                if(!failed.isEmpty())toolRow(s.box,Icon.REFRESH,failed,"重试",RED,()->{s.dismiss();failedRecordings();});
            }
            toolRow(s.box,Icon.CALENDAR,"整理时间与高光样式","设置",INK,()->{s.dismiss();a.tab(3);});
        }else{
            toolRow(s.box,Icon.PEN,"记录显示","",INK,()->{s.dismiss();a.settings.displaySettings(this::applyDisplay);});
            if(kind==Kind.RECORDS&&rerunJob!=null&&day!=null){
                LocalDate selected=day;
                LinearLayout rerun=toolRow(s.box,Icon.WAVE,"重跑当天录音",monthDay(selected),GREEN,
                        ()->{s.dismiss();rerunSheet(selected);});
                boolean available=rerunJob.optBoolean("available");
                enabled(rerun,available||Rerun.active(rerunJob));
                if(!available&&!Rerun.active(rerunJob))note(s.box,"当前服务器未启用说话人分段。");
            }
            toolRow(s.box,Icon.PEOPLE,"重新识别当天讲话人",monthDay(day),GREEN,()->{s.dismiss();confirmRematch(day,this::reload);});
            JSONObject job=current.optJSONObject("backfill");
            if(job!=null&&!"idle".equals(job.optString("state"))){
                TextView status=note(s.box,"");
                s.refreshed=()->{JSONObject now=current.optJSONObject("backfill");if(now!=null)
                    status.setText(Backfill.title(now)+"\n"+Backfill.summary(now));};
                s.refreshed.run();
            }
            toolRow(s.box,Icon.LEFT,"已隐藏的句子","",INK,()->{s.dismiss();showKind(Kind.HIDDEN);});
            toolRow(s.box,Icon.TRASH,"回收站","",INK,()->{s.dismiss();showKind(Kind.TRASH);});
            add(s.box,enhanceToggle(this::stopPlayback));
        }
        toolRow(s.box,Icon.PEOPLE,"家庭成员与声音样本","",INK,()->{s.dismiss();a.settings.enroll(null,this::reload);});
        s.open();
    }

    private void rerunSheet(LocalDate selected){
        if(!selected.equals(day)||rerunJob==null)return;
        Sheet sheet=new Sheet("重跑当天录音");
        String path=Rerun.path(selected);
        TextView state=add(sheet.box,label("",16,INK,true));
        pad(state,0,10,0,4);
        ProgressBar progress=put(sheet.box,new ProgressBar(a,null,android.R.attr.progressBarStyleHorizontal),FILL,12);
        TextView report=note(sheet.box,"");
        TextView info=note(sheet.box,"");
        TextView submit=button(sheet.box,"",()->{});
        sheet.refreshed=()->{
            if(!selected.equals(day)){sheet.dismiss();return;}
            JSONObject job=rerunJob;
            boolean active=Rerun.active(job),posting=pending.contains(path);
            boolean retry=Rerun.retry(job,selected);
            String headline=Rerun.status(job);
            state.setText(headline.isEmpty()?selected.toString():headline);
            progress.setVisibility(active?View.VISIBLE:View.GONE);
            if(active){
                progress.setIndeterminate(job.optInt("total")<=0);
                progress.setMax(Math.max(1,job.optInt("total")));
                progress.setProgress(job.optInt("processed"));
            }
            String detail=Rerun.summary(job);
            report.setText(detail);report.setVisibility(detail.isEmpty()?View.GONE:View.VISIBLE);
            if(active){
                info.setText(selected.toString().equals(job.optString("day"))
                        ?"可关闭此面板，稍后回到这里查看结果。"
                        :"另一天的任务正在运行，请等它完成后再重跑 "+selected+" 的录音。");
            }else if(!Rerun.canStart(job,selected)){
                info.setText("当前无法重跑，请刷新记录或检查服务器设置。");
            }else{
                info.setText((retry?"仅处理当天失败的录音片段。":"将处理所选日期的全部可用录音，与当前筛选无关。")
                        +"\n服务器会将音频片段送到已配置的说话人模型，只重新分句和匹配讲话人。保留原文、录音和人工修改，跳过已隐藏和回收站内容。");
            }
            submit.setVisibility(active?View.GONE:View.VISIBLE);
            submit.setText(posting?"正在提交…":retry?"确认重试失败片段":"确认重跑 "+monthDay(selected));
            enabled(submit,!posting&&Rerun.canStart(job,selected));
            submit.setOnClickListener(v->{
                if(!selected.equals(day)||job!=rerunJob||!Rerun.canStart(job,selected)||!pending.add(path))return;
                int epoch=visit;
                sheet.refreshed.run();
                a.api.post(path,Rerun.request(retry),reply->{
                    if(epoch!=visit)return;
                    pending.remove(path);
                    if(!selected.equals(day))return;
                    rerunJob=reply.optBoolean("ok")?reply.optJSONObject("rerun"):null;
                    refreshSheets();
                    a.notice(rerunJob==null?"请刷新确认任务状态。":reply.optBoolean("existing")
                            ?"已有重跑任务在进行中":"已提交重跑任务");
                    reload();
                },why->{
                    if(epoch!=visit)return;
                    pending.remove(path);
                    if(!selected.equals(day))return;
                    rerunJob=null;
                    refreshSheets();a.notice(why);reload();
                });
            });
        };
        sheet.refreshed.run();sheet.open();
    }

    private void toggleFavorites(){
        stopPlayback();favorites=!favorites;resetList();
        stories.clear();byStory.clear();byLine.clear();
        title();reload();
    }

    private void searchBar(){
        LinearLayout outer=search=add(root,col());pad(outer,edge,3,edge,6);
        LinearLayout bar=add(outer,row());bar.setBackground(rounded(SURFACE,14));pad(bar,13,0,1,0);
        put(bar,mark(Icon.SEARCH,20,MUTED),22,46);
        filter=put(bar,field("","搜索全天内容、讲话人或时间",100,false),FLEX,AUTO);
        filter.setOnFocusChangeListener(null);filter.setBackground(null);
        filter.setTextSize(15);filter.setImeOptions(EditorInfo.IME_ACTION_SEARCH);
        filter.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        Mark clear=put(bar,tool(Icon.CLOSE,"清空搜索",MUTED,()->filter.setText("")),42,46);
        clear.setVisibility(View.GONE);
        watch(filter,()->{
            if(page!=LOG)return;
            String q=filter.getText().toString().trim();
            clear.setVisibility(filter.length()==0?View.GONE:View.VISIBLE);
            if(query.equals(q))return;
            // The active line and its inline pause control may leave the results.
            stopPlayback();
            query=q;offset=0;
            resetList();
            root.postDelayed(find,300);
        });
        filter.setOnEditorActionListener((v,action,event)->{
            hideIme();if(current==null)reload();return true;
        });
    }
    private void hideIme(){
        if(filter==null)return;
        filter.clearFocus();
        InputMethodManager keyboard=(InputMethodManager)a.getSystemService(android.content.Context.INPUT_METHOD_SERVICE);
        if(keyboard!=null)keyboard.hideSoftInputFromWindow(filter.getWindowToken(),0);
    }

    private void calendar(){
        hideIme();
        Sheet s=new Sheet("选择日期");
        LocalDate selected=day==null?LocalDate.now(BEIJING):day;
        LinearLayout content=add(s.box,col());
        month(content,YearMonth.from(selected),s);
        TextView now=add(s.box,link("回到今天",()->{s.dismiss();selectDate(today==null?LocalDate.now(BEIJING):today);}));
        now.setContentDescription("选择今天");
        s.open();
    }
    private void month(LinearLayout host,YearMonth month,Sheet dialog){
        host.removeAllViews();
        LinearLayout h=add(host,row());
        put(h,tool(Icon.LEFT,"上个月",INK,()->month(host,month.minusMonths(1),dialog)),46,46);
        TextView middle=put(h,label(month.getYear()+" 年 "+month.getMonthValue()+" 月",17,INK,true),FLEX,AUTO);
        middle.setGravity(Gravity.CENTER);
        put(h,tool(Icon.RIGHT,"下个月",INK,()->month(host,month.plusMonths(1),dialog)),46,46);
        LinearLayout week=add(host,row());
        for(String n:new String[]{"一","二","三","四","五","六","日"}){
            put(week,label(n,13,MUTED,false),FLEX,32).setGravity(Gravity.CENTER);
        }
        HashSet<String> dates=new HashSet<>();
        JSONArray days=array(current,"days");
        for(int i=0;i<days.length();i++)dates.add(days.optString(i));
        int offset=month.atDay(1).getDayOfWeek().getValue()-1;
        LinearLayout r=null;
        for(int i=0;i<((offset+month.lengthOfMonth()+6)/7)*7;i++){
            if(i%7==0)r=add(host,row());
            int n=i-offset+1;
            if(n<1||n>month.lengthOfMonth()){put(r,new View(a),FLEX,44);continue;}
            LocalDate date=month.atDay(n);
            boolean active=date.equals(day), exists=dates.contains(date.toString());
            LinearLayout cell=put(r,col(),FLEX,44);cell.setGravity(Gravity.CENTER);
            click(cell,active?GREEN:0,15,()->{dialog.dismiss();selectDate(date);});
            put(cell,label(Integer.toString(n),15,active?WHITE:INK,exists),AUTO,23);
            View dot=put(cell,new View(a),4,4);
            if(exists)dot.setBackground(rounded(active?WHITE:GREEN,4));
            cell.setContentDescription(monthDay(date)+(exists?"，有录音":""));
        }
    }
    private void selectDate(LocalDate date){
        hideUndo();
        rememberPosition();stopPlayback();clearTimeline();unfolded.clear();day=date;
        offset=previousOffset=0;query="";resetList();
        if(filter!=null)filter.setText("");
        if(page==LOG&&kind==Kind.RECORDS)entryPreferences();
        title();reload();
    }

    private static JSONArray array(JSONObject o,String key){
        JSONArray v=o==null?null:o.optJSONArray(key);
        return v==null?new JSONArray():v;
    }
    private static JSONObject draft(JSONObject item){
        JSONObject result=item==null?null:item.optJSONObject("refine");
        return result==null?new JSONObject():result;
    }
    private static boolean busy(JSONObject o){
        if(o==null)return false;
        return DiaryRecords.running(o.optString("state"));
    }
    private static boolean marked(JSONObject h){return h.optBoolean("favorite")||h.optInt("favorite")==1;}
    private static long start(JSONObject x){return x.optLong("start_ms");}
    private static long duration(JSONObject x){return DiaryRecords.duration(x);}
    private static String audio(JSONObject x,boolean highlight){
        return highlight?"audio/"+x.optString("id")+"/highlight":"audio/line/"+x.optLong("id");
    }
    private void clearDetail(){
        if(expanded!=null)stopPlayback();
        detailRequest++;
        expanded=null;locatedLine=-1;detail=null;detailLoading=false;detailError=null;
        byLine=new HashMap<>();
    }
    private void resetList(){
        request++;
        if(root!=null)root.removeCallbacks(follow);
        timeline=null;endButton=null;
        root.removeCallbacks(poll);root.removeCallbacks(find);
        targetLine=-1;targetClip=null;current=null;records=null;clearDetail();
        section.removeAllViews();footer.setVisibility(View.GONE);
        rows.clear();
        rows.add("waiting",()->empty("正在读取日记","",null,null));
        rows.notifyDataSetChanged();
    }
    private void showKind(Kind next){
        if(kind==Kind.RECORDS){rememberPosition();previousOffset=offset;}
        kind=next;
        offset=next==Kind.RECORDS?previousOffset:0;
        hideIme();stopPlayback();resetList();
        if(next==Kind.RECORDS&&query.isEmpty()&&speakerFilter.isEmpty()&&!starredOnly)entryPreferences();
        title();reload();
    }
    private void changePage(int next){
        hideIme();stopPlayback();offset=next;resetList();reload();
    }
    private String oldDay(){return day==null?"day":"day?day="+day;}

    void reload(){
        if(page<0||background)return;
        root.removeCallbacks(poll);root.removeCallbacks(find);
        int ticket=++request;
        if(current==null&&rows.getCount()==0){
            rows.add("waiting",()->empty("正在读取日记","",null,null));
            rows.notifyDataSetChanged();
        }
        MobileApi.Error error=message->{
            if(ticket!=request||page<0)return;
            if(current==null)failed(message);
            else{
                a.notice(message+"，请刷新后重试。");
                connectionError(message);
            }
        };
        if(page==LOG&&kind==Kind.RECORDS&&!legacyTimeline){
            loadTimeline(ticket,error);
            return;
        }
        if(page==STORIES){
            String url=favorites?"favorites":"day?view=summary"+(day==null?"":"&day="+day);
            a.api.page(url,null,DiaryRecords.Stories::new,result->{
                if(ticket!=request||page!=STORIES)return;
                boolean first=current==null;
                setDay(result.raw);
                stories=result.items;byStory=result.byId;hasLines=result.hasLines;
                draw(first);refreshSheets();
                schedule(result.busy||busy(current.optJSONObject("daily")));
            },error);
            return;
        }
        final String d=day==null?null:day.toString(), q=query;
        final Kind mode=kind;
        final int start=offset;
        final String clip=targetClip==null?expanded:targetClip;
        final long line=targetLine;
        String url=DiaryRecords.route(mode,d,start,q,clip,line);
        a.api.page(legacy?oldDay():url,legacy?null:oldDay(),
                data->new DiaryRecords.Page(data,mode,start,q,clip,line),result->{
            if(ticket!=request||page!=LOG)return;
            boolean first=current==null;
            setDay(result.raw);
            records=result;
            offset=result.slice.offset;
            if(offset>result.slice.last()){changePage(result.slice.last());return;}
            if(targetClip!=null||targetLine>0){
                String wanted=result.selected==null?targetClip:result.selected;
                if(wanted!=null&&result.byId.containsKey(wanted)){
                    expanded=wanted;
                    if(result.selectedLine>0)targetLine=result.selectedLine;
                }else{
                    a.notice("当前记录中找不到原对话，可检查已隐藏和回收站。");
                    targetLine=-1;
                }
                targetClip=null;
            }
            if(expanded!=null&&!result.byId.containsKey(expanded))clearDetail();
            if(expanded==null){
                draw(first);refreshSheets();
            }else{
                // Keep the previous detail and live editor until its replacement arrives.
                if(detail==null)draw(first);
                loadDetail(detail==null?0:detail.slice.offset,targetLine,false);
            }
            schedule(result.busy);
        },error);
    }
    private void setDay(JSONObject data)throws Exception{
        if(!favorites){
            if(!data.optBoolean("family")&&!data.optBoolean("paged")&&!data.has("total"))
                throw new IllegalArgumentException("unsupported diary response");
            day=LocalDate.parse(data.getString("day"));
            today=LocalDate.parse(data.getString("today"));
            legacy=!data.optBoolean("paged")&&!data.has("total");
        }
        current=data;rerunJob=data.optJSONObject("rerun");title();
    }
    private void refreshSheets(){
        for(Sheet sheet:new ArrayList<>(sheets))
            if(sheet.isShowing()&&sheet.refreshed!=null)sheet.refreshed.run();
    }
    private void schedule(boolean busy){
        root.removeCallbacks(poll);
        if((busy||Rerun.active(rerunJob))&&!background){
            long ms="waiting".equals(current.optString("voice_compute"))?15000:3500;
            root.postDelayed(poll,ms);
        }
    }
    private void pollStatus(){
        if(page<0||background||current==null)return;
        if(scrolling||detailLoading){root.postDelayed(poll,1200);return;}
        if(legacy||favorites){reload();return;}
        int ticket=request;
        a.api.get("day/status?day="+day,next->{
            if(ticket!=request||page<0||background)return;
            boolean wasRunning=Rerun.active(rerunJob);
            rerunJob=next.optJSONObject("rerun");
            refreshSheets();
            if((wasRunning&&!Rerun.active(rerunJob))||DiaryRecords.Backfill.finished(current,next)
                    ||!current.optString("revision").equals(next.optString("revision"))
                    ||!current.optString("voice_compute").equals(next.optString("voice_compute"))
                    ||(!next.optBoolean("busy")&&!Rerun.active(rerunJob)
                        &&!DiaryRecords.Backfill.active(next.optJSONObject("backfill"))))reload();
            else schedule(true);
        },message->{
            if(ticket==request&&page>=0&&!background)root.postDelayed(poll,12000);
        });
    }
    private String positionKey(){
        return "diary-position/"+Transport.host(a)+"/"+(day==null?LocalDate.now(BEIJING):day);
    }
    private void rememberPosition(){
        if(timeline==null||!query.isEmpty()||!speakerFilter.isEmpty()||starredOnly||day==null)return;
        long id=firstLine();
        if(id>0&&Transport.pref(a).getInt("diary-entry",0)==0)
            Transport.pref(a).edit().putLong(positionKey(),id).apply();
    }
    private void entryPreferences(){
        android.content.SharedPreferences prefs=Transport.pref(a);
        descending=prefs.getBoolean("diary-desc",false);
        int density=prefs.getInt("diary-density",1);
        linePadding=density==0?5:density==2?13:9;
        lineSize=prefs.getInt("diary-font",16);
        if(targetLine>0||targetClip!=null)return;
        int entry=prefs.getInt("diary-entry",0);
        if(entry==0)targetLine=prefs.getLong(positionKey(),-1);
        else bottomJump=entry==2?!descending:descending;
    }
    private void applyDisplay(){
        if(page!=LOG)return;
        rememberPosition();
        stopPlayback();resetList();entryPreferences();
        // Size and padding are set once in a row constructor. Discard old scrap views.
        list.setAdapter(rows);
        reload();
    }
    private void clearTimeline(){
        if(root!=null)root.removeCallbacks(follow);
        timeline=null;seekTime=-1;bottomJump=false;endButton=null;
        speakerFilter="";starredOnly=false;
    }
    private void jumpTo(long instant,boolean bottom){
        hideIme();stopPlayback();
        resetList();
        seekTime=instant;bottomJump=bottom;offset=0;
        reload();
    }
    private String timelinePath(int start,long line,String clip,long instant,boolean bottom){
        return DiaryTimeline.route(day==null?null:day.toString(),start,query,speakerFilter,
                descending,starredOnly,line,clip,instant,bottom);
    }
    private long firstLine(){
        if(timeline==null||list==null||rows==null)return -1;
        for(int i=0;i<list.getChildCount();i++){
            Object tag=list.getChildAt(i).getTag();
            if(tag instanceof LogLine)return ((LogLine)tag).item.optLong("id");
        }
        return -1;
    }
    private void loadTimeline(int ticket,MobileApi.Error error){
        boolean fresh=timeline==null;
        long anchor=firstLine(), wanted=targetLine>0?targetLine:editingLine>0?editingLine:anchor;
        String path=timelinePath(fresh?0:timeline.focus,wanted,targetClip,seekTime,bottomJump);
        // The paired route on pre-timeline servers rejects unknown paths with 403 or 404.
        a.api.page(path,oldDay(),
                data->data.has("timeline_revision")?new DiaryTimeline.Page(data):null,first->{
            if(ticket!=request||page!=LOG)return;
            if(first==null){legacyTimeline=true;clearTimeline();reload();return;}
            boolean bottom=bottomJump,jumping=targetLine>0||targetClip!=null||seekTime>=0||bottom;
            setDay(first.data);
            timeline=new DiaryTimeline(first);
            records=null;detail=null;
            long found=first.data.optLong("target_line",-1);
            if(jumping)locatedLine=bottom?-1:found;
            targetLine=-1;targetClip=null;seekTime=-1;bottomJump=false;
            ribbon.data(day.atStartOfDay(BEIJING).toInstant().toEpochMilli(),current.optJSONArray("bins"),current.optJSONArray("highlight_bins"));
            draw(fresh);refreshSheets();
            if(bottom&&rows.getCount()>0)list.setSelection(rows.getCount()-1);
            else if(jumping&&found>0){
                int position=rows.keys.indexOf("line-"+found);
                if(position>=0)list.setSelectionFromTop(position,0);
            }else if(jumping&&!bottom&&first.total>0)a.notice("未找到原句，已显示附近的记录");
            schedule(current.optBoolean("busy")||Backfill.active(current.optJSONObject("backfill")));
            prefetch();deferScroll();
        },error);
    }

    private void deferScroll(){
        if(timeline==null||root==null)return;
        root.removeCallbacks(follow);
        root.postOnAnimation(follow);
    }
    private void followScroll(){
        if(timeline==null||background||page!=LOG||kind!=Kind.RECORDS)return;
        long anchor=firstLine();
        JSONObject row=byLine.get(Long.toString(anchor));
        if(row!=null){
            ribbon.position(start(row));
            int index=timeline.indexOf(anchor);
            if(index>=0){
                boolean prune=timeline.focus(index);
                current=timeline.pages.get(timeline.focus).data;
                if(prune)draw(false);
                prefetch();
            }
        }
        if(endButton!=null){
            boolean bottom=atBottom();
            endButton.setRotation(bottom?180:0);
            endButton.setContentDescription(bottom?"回到顶部":"直达底部");
        }
    }
    private boolean atBottom(){
        if(timeline==null||!timeline.atEnd()||list.getChildCount()==0||list.getFirstVisiblePosition()<=0)return false;
        return list.getLastVisiblePosition()==rows.getCount()-1&&
                list.getChildAt(list.getChildCount()-1).getBottom()<=list.getHeight()+dp(2);
    }
    private void prefetch(){
        if(timeline==null)return;
        loadAdjacent(timeline.focus-DiaryTimeline.SIZE);
        loadAdjacent(timeline.focus+DiaryTimeline.SIZE);
    }
    private void loadAdjacent(int start){
        DiaryTimeline owner=timeline;
        if(owner==null||!owner.begin(start))return;
        int ticket=request;
        a.api.page(timelinePath(start,-1,null,-1,false),null,DiaryTimeline.Page::new,value->{
            if(timeline!=owner||page!=LOG)return;
            if(ticket!=request){owner.cancel(start);return;}
            try{
                if(owner.add(start,value))draw(false);
            }catch(IllegalStateException changed){
                // Do not splice pages from different revisions. Reload around the visible ID.
                reload();
            }
        },message->{
            if(timeline!=owner)return;
            if(ticket!=request)owner.cancel(start);
            else if(owner.fail(start))draw(false);
        });
    }
    private void retryPage(int position){
        if(!timeline.failed(position))return;
        rows.add("window-"+position,()->link("加载失败，点此重试",()->{
            if(timeline!=null){timeline.retry(position);loadAdjacent(position);}
        }));
    }
    private void timelineRows(){
        footer.setVisibility(View.GONE);
        section.setBackgroundColor(SURFACE);pad(section,edge-3,0,edge-5,0);
        LinearLayout sequence=put(section,row(),AUTO,42);
        put(sequence,mark(Icon.SORT,16,MUTED),18,40);gap(sequence,4);
        put(sequence,label(descending?"从晚到早":"从早到晚",13,INK,true),AUTO,40);
        click(sequence,0,10,()->{
            descending=!descending;
            Transport.pref(a).edit().putBoolean("diary-desc",descending).apply();
            jumpTo(-1,false);
        });
        gap(section,11);put(section,new View(a),1,14).setBackgroundColor(0xffcdd5e3);gap(section,10);
        LinearLayout who=put(section,row(),FLEX,42);
        String tag=speakerFilter.isEmpty()?(starredOnly?"高光和标记":"讲话人"):speakerFilter+(starredOnly?" · 已标记":"");
        TextView label=put(who,shortText(tag,13,speakerFilter.isEmpty()&&!starredOnly?MUTED:GREEN,false),AUTO,AUTO);
        label.setMaxWidth(dp(edge<18?99:140));
        put(who,mark(Icon.DOWN,15,MUTED),21,42);click(who,0,8,this::speakerFilter);
        endButton=put(section,tool(Icon.BOTTOM,"直达底部",GREEN,()->jumpTo(-1,!atBottom())),42,42);
        byLine.clear();
        retryPage(timeline.pages.firstKey()-DiaryTimeline.SIZE);
        for(DiaryTimeline.Page chunk:timeline.pages.values()){
            for(JSONObject item:chunk.lines){
                String key=item.optString("id");
                byLine.put(key,item);
                rows.add("line-"+key,5,v->{
                    LogLine row=v==null?new LogLine():(LogLine)v.getTag();
                    return row.bind(item);
                });
            }
        }
        retryPage(timeline.pages.lastKey()+DiaryTimeline.SIZE);
        if(!query.isEmpty()||!speakerFilter.isEmpty()||starredOnly){
            if(byLine.isEmpty())rows.add("no-results",()->empty("没有匹配的记录","可换一个筛选条件再试。","清除筛选",this::clearFilters));
        }else{
            for(int i=0;i<array(current,"recordings").length();i++){
                JSONObject rec=current.optJSONArray("recordings").optJSONObject(i);
                if(rec==null)continue;
                String state=rec.optString("state");
                if(DiaryRecords.running(state)||"error".equals(state)||"waiting".equals(state))recordStatus(rec);
            }
            JSONArray unlisted=array(current,"unlisted_clips");
            for(int i=0;i<unlisted.length();i++){
                JSONObject c=unlisted.optJSONObject(i);if(c==null)continue;
                Segment part=new Segment(c.optString("id"),c,c.optString("name"));
                rows.add("silent-"+part.id,()->link(clock(start(c))+" · "+(part.ready()?"无可见原话":"等待转写"),()->fileSheet(part)));
            }
            if(rows.getCount()==0)rows.add("no-lines",()->empty("这一天没有原话","可在右上角查看已隐藏的句子和回收站。","选择日期",this::calendar));
        }
    }
    private void clearFilters(){
        speakerFilter="";starredOnly=false;
        if(filter!=null&&!query.isEmpty())filter.setText("");
        else jumpTo(-1,false);
    }
    private void speakerFilter(){
        hideIme();
        Sheet s=new Sheet("筛选记录");
        toolRow(s.box,starredOnly?Icon.BOOKMARK:Icon.STAR,"只看高光和标记",starredOnly?"已开启":"未开启",GREEN,()->{
            s.dismiss();starredOnly=!starredOnly;jumpTo(-1,false);
        });
        note(s.box,"讲话人");
        JSONArray names=array(current,"speakers");
        for(int i=-1;i<names.length();i++){
            String value=i<0?"":names.optString(i);
            if(i>=0&&value.isEmpty())continue;
            String display=i<0?"全部讲话人":value;
            toolRow(s.box,Icon.PEOPLE,display,value.equals(speakerFilter)?"已选":"",INK,()->{
                speakerFilter=value;s.dismiss();jumpTo(-1,false);
            });
        }
        add(s.box,link("清除筛选",()->{s.dismiss();clearFilters();}));
        s.open();
    }

    private void loadDetail(int start,long locate,boolean scroll){
        Segment part=records.byId.get(expanded);
        if(part==null)return;
        int ticket=++detailRequest;
        detailLoading=true;detailError=null;
        if(!records.paged){
            acceptDetail(new DiaryRecords.Detail(part,start,locate),locate,scroll);
            return;
        }
        long anchor=locate>0?locate:editingLine;
        String url=DiaryRecords.detailRoute(day.toString(),part.id,start,anchor);
        a.api.page(url,null,data->new DiaryRecords.Detail(part.id,data),result->{
            if(ticket!=detailRequest||page!=LOG||!part.id.equals(expanded))return;
            if(result.slice.offset>result.slice.last()){
                loadDetail(result.slice.last(),-1,true);return;
            }
            acceptDetail(result,locate,scroll);
        },message->{
            if(ticket!=detailRequest||page!=LOG)return;
            detailLoading=false;detailError=message;
            draw(false);
        });
    }
    private void acceptDetail(DiaryRecords.Detail next,long locate,boolean scroll){
        if(playing!=null&&playing.startsWith("audio/line/")
                &&!next.byId.containsKey(playing.substring("audio/line/".length())))stopPlayback();
        detail=next;byLine=next.byId;detailLoading=false;detailError=null;
        if(locate>0)locatedLine=locate;
        draw(false);refreshSheets();
        if(locate>0){
            int pos=rows.keys.indexOf("line-"+locate);
            if(pos<0){
                a.notice("这句可能已隐藏，已定位到原片段。");
                pos=rows.keys.indexOf("clip-"+next.clip);
            }
            targetLine=-1;
            if(pos>=0)list.setSelectionFromTop(pos,0);
        }else if(scroll){
            int pos=rows.keys.indexOf("clip-"+next.clip);
            if(pos>=0)list.setSelectionFromTop(pos,0);
        }
    }

    private void connectionError(String message){
        section.removeAllViews();pad(section,edge,0,edge,4);
        put(section,shortText(message,13,RED,false),FLEX,AUTO);
        put(section,link("刷新",this::reload),AUTO,AUTO);
    }
    private void failed(String message){
        section.removeAllViews();rows.clear();
        rows.add("failed",()->{
            LinearLayout box=empty("暂时无法读取日记",message,"重试",this::reload);
            add(box,link("去设置",()->a.tab(3)));
            return box;
        });
        rows.notifyDataSetChanged();
    }

    /** ListView keeps one recycling pool for each frequently used row shape. */
    private interface Build { View create(); }
    private interface Bind { View bind(View recycled); }
    private final class Rows extends BaseAdapter {
        final ArrayList<String> keys=new ArrayList<>();
        final ArrayList<Bind> factory=new ArrayList<>();
        final ArrayList<Integer> types=new ArrayList<>();
        void clear(){keys.clear();factory.clear();types.clear();}
        void add(String key,Build make){add(key,IGNORE_ITEM_VIEW_TYPE,v->make.create());}
        void add(String key,int type,Bind bind){keys.add(key);types.add(type);factory.add(bind);}
        @Override public int getViewTypeCount(){return 6;}
        @Override public int getItemViewType(int position){return types.get(position);}
        @Override public int getCount(){return keys.size();}
        @Override public Object getItem(int i){return keys.get(i);}
        @Override public long getItemId(int i){return i;}
        @Override public View getView(int position,View recycled,ViewGroup parent){
            return factory.get(position).bind(recycled);
        }
    }
    private LinearLayout entry(int top,int bottom){
        LinearLayout out=col();pad(out,edge,0,edge,0);
        LinearLayout inside=add(out,col());pad(inside,0,top,0,bottom);
        line(out);return inside;
    }
    private View card(LinearLayout inside){return (View)inside.getParent();}
    private LinearLayout empty(String title,String info,String name,Runnable handler){
        LinearLayout p=col();pad(p,28,48,28,30);p.setGravity(Gravity.CENTER_HORIZONTAL);
        Mark m=put(p,mark(page==LOG?Icon.WAVE:Icon.SPARK,31,GREEN),64,64);m.setBackground(rounded(SOFT,21));
        gap(p,15);put(p,label(title,19,INK,true),AUTO,AUTO).setGravity(Gravity.CENTER);
        if(info!=null&&!info.isEmpty())note(p,info).setGravity(Gravity.CENTER);
        if(handler!=null)put(p,action(name,GREEN,SOFT,handler),AUTO,AUTO);
        return p;
    }

    private void draw(boolean reset){
        if(page<0||current==null)return;
        int before=list.getFirstVisiblePosition();
        String topKey=before>=0&&before<rows.getCount()?rows.keys.get(before):"";
        int y=list.getChildAt(0)==null?0:list.getChildAt(0).getTop();
        rows.clear();section.removeAllViews();
        pad(section,edge,0,edge,7);
        section.setBackgroundColor(PAGE);
        if(page==STORIES)storyList();
        else if(timeline!=null)timelineRows();
        else records();
        rows.notifyDataSetChanged();
        int n=rows.keys.indexOf(topKey);
        if(!reset&&timeline!=null){
            // Two responses can arrive before ListView lays out an inserted page.
            // Anchor against the actual visible item rather than a stale index.
            for(int i=0;i<list.getChildCount();i++){
                View view=list.getChildAt(i);
                Object tag=view.getTag();
                if(!(tag instanceof LogLine))continue;
                int hit=rows.keys.indexOf("line-"+((LogLine)tag).item.optString("id"));
                if(hit<0)continue;
                n=hit;before=list.getFirstVisiblePosition()+i;y=view.getTop();break;
            }
        }
        if(reset)list.setSelectionFromTop(0,0);
        else if(n>=0&&(!scrolling||n!=before))list.setSelectionFromTop(n,y);
        else if(n<0&&rows.getCount()>0)list.setSelectionFromTop(Math.min(before,rows.getCount()-1),y);
    }

    private final HashSet<Track> visible=new HashSet<>();
    private final ArrayDeque<String> playlist=new ArrayDeque<>();
    private final HashMap<String,Integer> storyPositions=new HashMap<>();
    private String playing,retryTrack;
    private boolean waiting,paused,exactPlayback;
    private int audioSerial, seekAfterLoad=-1;
    private Mark allIcon;
    private TextView allLabel;
    private final Runnable pulse=this::syncAudio;

    private final class Track extends LinearLayout {
        String address;
        long ms;
        final int accent,soft;
        final Mark glyph;
        final TextView timer;
        final Wave wave;
        final boolean exact;
        String durationLabel;
        boolean scrubbing;
        float touchX;
        Track(JSONObject value,boolean highlight,boolean gold,boolean compact){
            this(value,audio(value,highlight),gold,compact);
        }
        Track(JSONObject value,String source,boolean gold,boolean compact){
            this(value,source,gold,compact,false);
        }
        Track(JSONObject value,String source,boolean gold,boolean compact,boolean exactWav){
            super(a);
            exact=exactWav;
            address=source;ms=Math.max(1,duration(value));
            durationLabel=source.endsWith("/highlight")?length(ms):DiaryRecords.playbackTime(ms);
            accent=gold?GOLD:GREEN;soft=gold?CREAM:SOFT;
            if(compact){
                setOrientation(VERTICAL);setGravity(Gravity.CENTER);
                glyph=put(this,mark(Icon.PLAY,16,accent),34,34);
                wave=null;
                timer=put(this,shortText("",12,MUTED,false),FILL,20);
                timer.setGravity(Gravity.CENTER);
            }else if(source.endsWith("/clean")){
                setGravity(Gravity.CENTER_VERTICAL);
                glyph=put(this,mark(Icon.PLAY,19,accent),44,44);
                gap(this,7);
                wave=null;
                LinearLayout meta=put(this,col(),FLEX,AUTO);
                add(meta,shortText("回听本段",14,accent,true));
                timer=add(meta,shortText("",13,MUTED,false));
            }else{
                setGravity(Gravity.CENTER_VERTICAL);
                glyph=put(this,mark(Icon.PLAY,17,accent),36,36);
                gap(this,8);
                wave=put(this,new Wave(value.optJSONArray("peaks"),gold),FLEX,44);
                if(source.endsWith("/highlight")){
                    wave.setContentDescription("拖动高光播放进度");
                    wave.setOnTouchListener((v,e)->scrub(e));
                }
                gap(this,9);timer=put(this,label("",14,MUTED,false),AUTO,AUTO);
                timer.setMinWidth(dp(36));timer.setGravity(Gravity.END|Gravity.CENTER_VERTICAL);
            }
            click(this,0,20,()->togglePlay(address,exact));
            update();
        }
        private boolean scrub(MotionEvent e){
            switch(e.getActionMasked()){
                case MotionEvent.ACTION_DOWN:
                    touchX=e.getX();scrubbing=false;return true;
                case MotionEvent.ACTION_CANCEL:
                    scrubbing=false;update();return true;
                case MotionEvent.ACTION_MOVE:
                    if(Math.abs(touchX-e.getX())>ViewConfiguration.get(a).getScaledTouchSlop()){
                        getParent().requestDisallowInterceptTouchEvent(true);scrubbing=true;
                    }
                    break;
                case MotionEvent.ACTION_UP:break;
                default:return true;
            }
            float fraction=Math.min(1,Math.max(0,e.getX()/Math.max(1,wave.getWidth())));
            int pos=(int)Math.min(ms-1,Math.round(fraction*ms));
            if(e.getActionMasked()==MotionEvent.ACTION_UP){
                scrubbing=false;getParent().requestDisallowInterceptTouchEvent(false);
                if(!address.equals(playing)||exactPlayback){playlist.clear();play(address);}
                if(waiting)seekAfterLoad=pos;
                else if(!a.api.seek(pos))a.notice("暂时无法调整播放位置");
                syncAudio();
            }else if(scrubbing){
                wave.setProgress(fraction);timer.setText(String.format(Locale.ROOT,"%02d:%02d",pos/60000,pos/1000%60));
            }
            return true;
        }
        protected void onAttachedToWindow(){super.onAttachedToWindow();visible.add(this);update();}
        protected void onDetachedFromWindow(){visible.remove(this);super.onDetachedFromWindow();}
        void bindLine(JSONObject line){
            address=audio(line,false);ms=Math.max(1,duration(line));
            durationLabel=DiaryRecords.playbackTime(ms);update();
        }
        void bindStory(JSONObject story){
            scrubbing=false;
            address=audio(story,true);ms=Math.max(1,duration(story));
            durationLabel=String.format(Locale.ROOT,"%02d:%02d",ms/60000,ms/1000%60);wave.bind(story.optJSONArray("peaks"));update();
        }
        void update(){
            boolean selected=address.equals(playing)&&exact==exactPlayback;
            boolean running=selected&&!paused;
            boolean retry=address.equals(retryTrack)&&exact==exactPlayback;
            glyph.set(retry?Icon.REFRESH:running?(waiting?Icon.STOP:Icon.PAUSE):Icon.PLAY,
                    retry?RED:running||address.endsWith("/highlight")?WHITE:accent,
                    !retry&&(running||address.endsWith("/highlight"))?accent:soft);
            if(scrubbing)return;
            String description=retry?"重试播放":running?(waiting?"取消加载":"暂停"):selected?"继续播放":"播放";
            description+=(address.endsWith("/clean")?"本段，":"，")+durationLabel;
            if(!description.contentEquals(getContentDescription()==null?"":getContentDescription()))setContentDescription(description);
            int at=selected&&!waiting?Math.max(0,a.api.positionMs()):0;
            if(wave!=null)wave.setProgress(Math.min(1f,(float)at/ms));
            String text=retry?"重试":!selected?durationLabel:waiting?"加载中":
                    address.endsWith("/highlight")||ms>=60000?
                            String.format(Locale.ROOT,"%d:%02d",at/60000,(at/1000)%60):
                            DiaryRecords.playbackTime(Math.min(at,ms));
            if(!text.contentEquals(timer.getText()))timer.setText(text);
            int color=retry?RED:selected?accent:MUTED;
            if(timer.getCurrentTextColor()!=color)timer.setTextColor(color);
        }
    }
    private void syncAudio(){
        if(root==null)return;
        root.removeCallbacks(pulse);
        for(Track t:visible)t.update();
        for(LogLine l:shownLines)l.sync();
        if(allLabel!=null){
            boolean chain=!playlist.isEmpty();
            allIcon.set(chain?Icon.STOP:Icon.PLAY,GREEN,0);
            String next=chain?"停止":"连播";
            if(!next.contentEquals(allLabel.getText()))allLabel.setText(next);
        }
        if(playing!=null&&!waiting&&!paused)root.postDelayed(pulse,130);
    }
    void stopPlayback(){finishPlayback(null);}
    private void finishPlayback(String retry){
        audioSerial++;seekAfterLoad=-1;
        if(playing!=null)a.api.stop();
        playing=null;retryTrack=retry;waiting=paused=false;playlist.clear();syncAudio();
    }
    private void togglePlay(String address,boolean exact){
        playlist.clear();
        if(address.equals(playing)&&exact==exactPlayback){
            if(waiting){stopPlayback();return;}
            if(paused?a.api.resume():a.api.pause()){paused=!paused;syncAudio();return;}
        }
        play(address,exact);
    }
    private void play(String address){play(address,false);}
    private void play(String address,boolean exact){
        int serial=++audioSerial;seekAfterLoad=-1;
        exactPlayback=exact;
        playing=address;retryTrack=null;waiting=true;paused=false;syncAudio();
        a.api.play(address,exact,()->{
            if(audioSerial==serial){
                waiting=false;
                if(!exact){
                    float rate=Float.parseFloat(Transport.pref(a).getString("diary-speed","1"));
                    if(rate!=1f&&!a.api.speed(rate))a.notice("当前音频不支持变速，将按原速播放");
                }
                if(seekAfterLoad>=0){a.api.seek(seekAfterLoad);seekAfterLoad=-1;}
                syncAudio();
            }
        },()->{
            if(audioSerial!=serial)return;
            if(!exact&&timeline!=null&&sheets.isEmpty()&&address.startsWith("audio/line/")
                    &&Transport.pref(a).getBoolean("diary-play-next",false)&&playFollowing(address))return;
            if(!playlist.isEmpty()){
                playlist.removeFirst();
                if(!playlist.isEmpty()){playNext();return;}
            }
            stopPlayback();
        },error->{
            if(audioSerial==serial){finishPlayback(address);a.notice(error);}
        });
    }
    private boolean playFollowing(String address){
        int previous=rows.keys.indexOf("line-"+address.substring("audio/line/".length()));
        int next=previous+1;
        if(previous<0||next>=rows.getCount())return false;
        String key=rows.keys.get(next);
        if(!key.startsWith("line-"))return false;
        if(next<=list.getFirstVisiblePosition()||next>=list.getLastVisiblePosition())list.setSelectionFromTop(next,0);
        play("audio/line/"+key.substring(5));
        return true;
    }
    private void playNext(){
        String id=playlist.getFirst();
        int position=storyPositions.getOrDefault(id,-1);
        if(position>=0&&(position<=list.getFirstVisiblePosition()||position>=list.getLastVisiblePosition()))
            list.setSelectionFromTop(position,0);
        play("audio/"+id+"/highlight");
    }
    private void chain(){
        boolean stop=!playlist.isEmpty();stopPlayback();
        if(stop||stories.isEmpty())return;
        for(JSONObject h:stories)playlist.add(h.optString("id"));
        list.setSelection(0);
        playNext();
    }
    private boolean gold(int i){
        JSONObject p=current.optJSONObject("preferences");
        String style=p==null?a.settings.style():p.optString("style",a.settings.style());
        return "gold".equals(style)||("mix".equals(style)&&i%2==1);
    }
    private void storyTab(String text,boolean chosen){
        LinearLayout tab=put(section,col(),AUTO,AUTO);
        gap(tab,3);put(tab,label(text,15,chosen?GREEN:MUTED,true),AUTO,41);
        View bar=put(tab,new View(a),42,3);bar.setBackground(rounded(chosen?GREEN:0,2));
        tab.setGravity(Gravity.CENTER_HORIZONTAL);tab.setSelected(chosen);
        click(tab,0,6,()->{if(!chosen)toggleFavorites();});
    }
    private void storyList(){
        allLabel=null;allIcon=null;
        storyPositions.clear();
        JSONObject daily=current.optJSONObject("daily");
        boolean working=busy(daily);
        pad(section,edge,0,edge,0);
        storyTab("当日高光",!favorites);gap(section,23);storyTab("我的收藏",favorites);
        put(section,new View(a),FLEX,1);
        if(!stories.isEmpty()){
            LinearLayout all=put(section,row(),AUTO,42);pad(all,8,0,0,0);
            allIcon=put(all,mark(Icon.PLAY,17,GREEN),19,22);gap(all,4);
            allLabel=put(all,label("连播",14,GREEN,true),AUTO,AUTO);
            click(all,0,22,this::chain);syncAudio();
        }
        String recap=DiaryRecords.Stories.recap(current,stories.size());
        String failures=DiaryRecords.Stories.failures(current);
        boolean ready=daily!=null&&"ready".equals(daily.optString("state"));
        if(!favorites&&((!ready&&!recap.isEmpty())||!failures.isEmpty()))rows.add("recap",()->{
            LinearLayout pane=entry(4,4);
            if(!recap.isEmpty()){
                boolean failed=daily!=null&&"error".equals(daily.optString("state"));
                note(pane,recap).setTextColor(failed?RED:working?GREEN:INK);
            }
            if(!failures.isEmpty()){
                note(pane,failures).setTextColor(RED);
                add(pane,link("查看并补转失败录音",this::failedRecordings));
            }
            return card(pane);
        });
        if(!favorites&&(stories.isEmpty()||working||!failures.isEmpty()||daily!=null&&"error".equals(daily.optString("state"))))rows.add("daily",()->{
            LinearLayout r=row();r.setGravity(Gravity.CENTER);pad(r,edge,0,edge,4);
            put(r,link("刷新",this::reload),AUTO,AUTO);
            if(hasLines){
                gap(r,15);
                TextView run=put(r,link(working?"整理中":stories.isEmpty()?"整理高光":"重新整理",this::runDay),AUTO,AUTO);
                enabled(run,!working);
            }
            return r;
        });
        for(int i=0;i<stories.size();i++){
            JSONObject h=stories.get(i);
            boolean warm=gold(i);
            storyPositions.put(h.optString("id"),rows.getCount());
            rows.add("story-"+h.optString("id"),warm?4:3,v->{
                StoryRow row=v==null?new StoryRow(h,warm):(StoryRow)v.getTag();
                return row.bind(h);
            });
        }
        if(stories.isEmpty()&&favorites){
            rows.add("empty",()->empty("还没有收藏","点高光旁边的星标，留住喜欢的声音。","返回高光",this::toggleFavorites));
        }else if(!favorites){
            if(stories.isEmpty())rows.add("empty",()->{
                String info=!recap.isEmpty()||!failures.isEmpty()?"":!hasLines?"还没有可整理的对话，换一天看看。":
                    "可以等服务器按计划整理，或现在用转写文字筛选。";
                if(!hasLines){
                    JSONArray days=array(current,"days");
                    for(int i=0;i<days.length();i++){
                        String date=days.optString(i);
                        if(!date.isEmpty()&&!date.equals(day.toString())){
                            LocalDate recent=LocalDate.parse(date);
                            return empty("这一天还没有高光",info,"查看 "+monthDay(recent),()->selectDate(recent));
                        }
                    }
                }
                return empty("这一天还没有高光",info,"查看记录",()->a.tab(LOG));
            });
        }
    }
    private void failedRecordings(){
        Sheet sheet=new Sheet(monthDay(day)+" · 转写失败");
        note(sheet.box,"只重试所选录音的初次转写，无需重新整理全天。");
        LinearLayout entries=add(sheet.box,col());
        sheet.refreshed=()->{
            JSONArray failed=array(current,"failed_recordings");
            if(failed.length()==0){sheet.dismiss();return;}
            entries.removeAllViews();
            for(int i=0;i<failed.length();i++){
                JSONObject item=failed.optJSONObject(i);
                if(item==null||item.optString("id").isEmpty())continue;
                LinearLayout r=add(entries,row());
                put(r,label(clock(start(item))+" 开始",15,INK,false),FLEX,48);
                put(r,link("重试转写",()->send("retry/"+item.optString("id"),obj(),
                        ()->a.notice("已加入转写队列"))),AUTO,48);
            }
        };
        sheet.refreshed.run();sheet.open();
    }
    private void runDay(){
        Sheet sheet=new Sheet("整理这一天的高光？");
        note(sheet.box,"将 "+monthDay(day)+" 的转写文字按事件整理。讲话人使用角色和代号，不发送音频或声纹。");
        String path="day/"+day+"/run";
        button(sheet.box,"确认整理",()->send(path,obj(),()->{sheet.dismiss();a.notice("已提交整理任务");}));
        sheet.open();
    }
    private Mark star(JSONObject h){
        boolean checked=marked(h);
        return tool(checked?Icon.BOOKMARK:Icon.STAR,checked?"取消收藏":"收藏",checked?0xffb87310:0xff72857a,
                ()->favorite(h));
    }
    private void favorite(JSONObject h){
        boolean next=!marked(h);
        String id=h.optString("id");
        send("highlight/"+id+"/favorite",obj("favorite",next),()->{
            if(favorites&&!next){
                if(!playlist.isEmpty()||audio(h,true).equals(playing))stopPlayback();
            }
            a.notice(next?"已加入收藏":"已取消收藏");
        });
    }
    private void dropStory(JSONObject item){
        Sheet s=new Sheet("从当日高光移除？");
        quote(s.box,item.optString("title"));
        note(s.box,marked(item)?"原始录音、对话和已有收藏都会保留。":"原始录音和对话都会保留。");
        String id=item.optString("id");
        add(s.box,action("从当日高光移除",WHITE,RED,()->send("highlight/"+id+"/remove",obj("confirm",true),()->{
            if(!playlist.isEmpty()||audio(item,true).equals(playing))stopPlayback();
            unfolded.remove(id);s.dismiss();a.notice("已移出当日高光，原记录保留");
        })));
        add(s.box,link("取消",s::dismiss));s.open();
    }
    private void toSource(JSONObject item,JSONObject part,long line){
        targetLine=line;targetClip=part.optString("clip");
        day=LocalDate.parse(item.optString("day"));
        a.tab(LOG);
    }
    private void readStory(JSONObject item){
        ArrayList<JSONObject> parts=DiaryRecords.Stories.sources(item);
        if(parts.isEmpty()){detail(item,false);return;}
        JSONObject part=parts.get(0);
        toSource(item,part,part.optLong("first_line",-1));
    }
    private int personTint(String name,String role){
        if("待确认".equals(name))return MUTED;
        if("爸爸".equals(role))return GREEN;
        if("妈妈".equals(role))return SPEAKER_COLORS[1];
        if("孩子".equals(role))return SPEAKER_COLORS[2];
        return SPEAKER_COLORS[Math.floorMod(name.hashCode(),SPEAKER_COLORS.length)];
    }
    private final class StoryRow {
        final LinearLayout out=col(),pane=add(out,col()),dialogue;
        final TextView time,title;
        final Track track;
        final Mark button,drop,arrow;
        final View divider;
        final boolean warm;
        JSONObject item;
        StoryRow(JSONObject first,boolean warm){
            this.warm=warm;
            LinearLayout top=add(pane,row());
            time=put(top,shortText("",13,MUTED,false),FLEX,42);
            put(top,tool(Icon.MORE,"高光详情、来源与复转",MUTED,()->detail(item,warm)),38,42);
            button=put(top,tool(Icon.STAR,"收藏",MUTED,()->favorite(item)),41,42);
            drop=put(top,tool(Icon.TRASH,"从当日高光移除",MUTED,()->dropStory(item)),41,42);
            LinearLayout caption=add(pane,row());pad(caption,0,2,0,5);
            title=put(caption,label("",18,INK,true),FLEX,AUTO);
            title.setLineSpacing(dp(2),1.15f);
            arrow=put(caption,mark(Icon.DOWN,17,MUTED),20,34);
            dialogue=add(pane,col());
            LinearLayout bar=add(pane,row());
            track=put(bar,new Track(first,true,warm,false),FLEX,46);
            gap(bar,4);put(bar,link("看原话 〉",()->readStory(item)),AUTO,45);
            divider=put(out,new View(a),FILL,1);divider.setBackgroundColor(BORDER);
            out.setTag(this);
        }
        void toggle(){
            String id=item.optString("id");
            if(!unfolded.add(id))unfolded.remove(id);
            expandPreview();
        }
        void expandPreview(){
            boolean open=unfolded.contains(item.optString("id"));
            arrow.set(open?Icon.UP:Icon.DOWN,MUTED,0);
            pane.setContentDescription((open?"收起":"展开")+"高光对话，"+item.optString("title"));
            dialogue.removeAllViews();dialogue.setVisibility(open?View.VISIBLE:View.GONE);
            if(!open)return;
            JSONArray items=array(item,"dialogue");
            if(items.length()==0)note(dialogue,item.optString("quote")).setTextColor(INK);
            for(int i=0;i<items.length();i++){
                JSONObject line=items.optJSONObject(i);if(line==null)continue;
                LinearLayout bar=add(dialogue,row());bar.setGravity(Gravity.TOP);pad(bar,0,5,0,5);
                String name=line.optString("speaker","待确认");
                put(bar,shortText(name,14,personTint(name,line.optString("member_role")),true),65,AUTO);
                TextView text=put(bar,label(line.optString("text"),15,INK,false),FLEX,AUTO);
                text.setLineSpacing(dp(3),1.13f);
                if(line.optLong("id")>0)click(bar,0,8,()->toSource(item,line,line.optLong("id")));
            }

        }
        View bind(JSONObject h){
            item=h;
            boolean first=!stories.isEmpty()&&stories.get(0)==h;
            pad(out,edge,first?15:5,edge,first?5:0);
            pad(pane,first?14:0,first?7:0,first?14:0,first?8:7);
            divider.setVisibility(first?View.GONE:View.VISIBLE);
            click(pane,first?(warm?CREAM:SOFT):0,17,this::toggle);
            String stamp=clock(start(h)).substring(0,5);
            if(favorites)stamp=h.optString("day").replace("-","/")+" · "+stamp;
            time.setText(stamp+"   ·   "+h.optString("category"));
            time.setTextColor(first?warm?GOLD:GREEN:MUTED);
            title.setText(h.optString("title"));
            boolean saved=marked(h);
            button.set(saved?Icon.BOOKMARK:Icon.STAR,saved?GOLD:first?GREEN:MUTED,0);
            button.setContentDescription(saved?"取消收藏":"收藏");
            drop.setVisibility(!favorites||h.optBoolean("active")||h.optInt("active")==1?View.VISIBLE:View.GONE);
            track.bindStory(h);expandPreview();return out;
        }
    }
    private void detail(JSONObject original,boolean warm){
        String id=original.optString("id");
        Sheet sheet=new Sheet(original.optString("title"));
        note(sheet.box,original.optString("day")+" · "+clock(start(original))+" · "+original.optString("category"));
        LinearLayout tools=add(sheet.box,row());
        put(tools,new Track(original,true,warm,false),FLEX,AUTO);
        LinearLayout starBox=put(tools,row(),46,46);
        LinearLayout drafts=add(sheet.box,col());
        boolean[] cloud={"done".equals(draft(original).optString("state"))};
        sheet.refreshed=()->{
            JSONObject h=byStory.get(id);
            if(h==null){sheet.dismiss();return;}
            JSONObject d=draft(h);String state=d.optString("state");
            starBox.removeAllViews();put(starBox,star(h),46,46);drafts.removeAllViews();
            if("done".equals(state)){
                LinearLayout choice=add(drafts,row());pad(choice,0,6,0,8);
                for(int i=0;i<2;i++){
                    final boolean selected=i==1;
                    TextView t=action(selected?"千问 3.1 复转稿":"高光原文",GREEN,cloud[0]==selected?SOFT:WHITE,()->{
                        cloud[0]=selected;sheet.refreshed.run();
                    });
                    t.setTextSize(14);put(choice,t,FLEX,AUTO);
                }
            }
            String words="done".equals(state)&&cloud[0]?d.optString("text"):h.optString("quote");
            quote(drafts,words.trim().isEmpty()?"未识别到文字":words);
            gap(drafts,13);add(drafts,label("入选理由",14,GREEN,true));note(drafts,h.optString("reason"));
            ArrayList<JSONObject> parts=DiaryRecords.Stories.sources(h);
            for(int i=0;i<parts.size();i++){
                JSONObject part=parts.get(i);
                String name=parts.size()>1?"查看原对话 · 第 "+(i+1)+" 段":"查看原对话";
                toolRow(drafts,Icon.WAVE,name,clock(start(part)),GREEN,()->{
                    toSource(h,part,part.optLong("first_line",-1));
                });
            }
            if(!"done".equals(state)){
                if(!d.optString("error").isEmpty())note(drafts,d.optString("error")).setTextColor(RED);
                TextView send=button(drafts,busy(d)?"正在复转高光":"千问 3.1 重新转写",()->confirmCloud(h,true,()->cloud[0]=true));
                enabled(send,!busy(d));
            }
        };
        sheet.refreshed.run();sheet.open();
    }

    private void send(String path,JSONObject body,Runnable success){
        if(page<0||!pending.add(path))return;
        int epoch=visit;
        a.api.post(path,body,result->{
            if(epoch!=visit||page<0)return;
            pending.remove(path);
            success.run();
            reload();
        },error->{
            if(epoch!=visit||page<0)return;
            pending.remove(path);a.notice(error);reload();
        });
    }
    private void confirmCloud(JSONObject item,boolean high,Runnable accepted){
        confirmCloud(item,high?"highlight":"line",accepted);
    }
    private void confirmCloud(JSONObject item,String kind,Runnable accepted){
        boolean high="highlight".equals(kind),clip="clip".equals(kind);
        stopPlayback();
        String target=clip?"段录音":high?"高光":"句";
        Sheet sheet=new Sheet(clip?"复转整段录音？":high?"只重新转写这条高光？":"只重新转写这句话？");
        String span=high?seconds(duration(item)):DiaryRecords.playbackTime(duration(item));
        note(sheet.box,"从 "+clock(start(item))+" 开始，时长 "+span+"。");
        if(!clip)quote(sheet.box,item.optString(high?"quote":"text"));
        String pathToAudio=clip?"audio/"+item.optString("id")+"/clean":audio(item,high);
        add(sheet.box,new Track(item,pathToAudio,false,false,true));
        note(sheet.box,clip?"只向千问 3.1 发送本段降噪音频，可能产生费用。已有文字和人工修改保留。":high?"只发送这条高光音频给千问 3.1，按量计费。原稿仍会保留。":
                "仅发送这句话的降噪音频给千问 3.1，按量计费。结果作为候选，采用并保存后才更新正文。");
        if("error".equals(draft(item).optString("state")))note(sheet.box,"上次请求可能已计费，请先核对调用记录。").setTextColor(RED);
        if(!favorites&&!current.optBoolean("cloud_asr")){
            note(sheet.box,"请先在服务器的网页设置中配置百炼密钥。").setTextColor(RED);
        }else{
            String path="refine/"+kind+"/"+item.optString("id");
            button(sheet.box,"确认只发送本"+target,()->{
                if(pending.contains(path))return;
                stopPlayback();sheet.dismiss();
                send(path,obj("confirm",true),accepted);
            });
        }
        add(sheet.box,link("取消",sheet::dismiss));
        sheet.closing=()->{if(exactPlayback)stopPlayback();};
        sheet.open();
    }

    private void expand(String key){
        if(records==null||kind!=Kind.RECORDS||(key!=null&&!records.byId.containsKey(key)))return;
        hideIme();stopPlayback();
        String previous=expanded;
        clearDetail();targetLine=-1;
        expanded=key!=null&&!key.equals(previous)?key:null;
        if(expanded!=null){
            Segment part=records.byId.get(expanded);
            long match=part.data==null?-1:part.data.optLong("match_line_id",-1);
            loadDetail(0,match,!records.paged);
            if(!records.paged)return;
        }
        draw(false);
        int pos=rows.keys.indexOf("clip-"+(expanded==null?previous:expanded));
        if(pos>=0)list.setSelectionFromTop(pos,0);
    }
    private void pageControls(LinearLayout host,Slice area,boolean lines){
        host.removeAllViews();
        host.setGravity(Gravity.CENTER);
        pad(host,edge,2,edge,2);
        TextView prev=put(host,link("上一页",()->jump(area.previous(),lines)),AUTO,44);
        enabled(prev,area.offset>0);
        TextView pos=put(host,shortText(area.label(),14,MUTED,true),FLEX,44);
        pos.setGravity(Gravity.CENTER);
        pos.setContentDescription((lines?"本段文字":"列表")+"第 "+area.label()+" 页，点此跳转");
        click(pos,0,12,()->choosePage(area,lines));
        TextView next=put(host,link("下一页",()->jump(area.next(),lines)),AUTO,44);
        enabled(next,area.offset<area.last());
    }
    private void choosePage(Slice area,boolean lines){
        Sheet s=new Sheet(lines?"跳转到本段文字":"跳转到指定页");
        int pages=1+area.last()/area.limit;
        EditText input=add(s.box,field("","输入 1 到 "+pages+" 之间的页码",8,false));
        input.setInputType(InputType.TYPE_CLASS_NUMBER);
        button(s.box,"跳转",()->{
            int number;
            try{number=Integer.parseInt(input.getText().toString());}
            catch(NumberFormatException e){number=0;}
            if(number<1||number>pages){input.setError("请输入有效页码");return;}
            s.dismiss();
            if(lines&&detail==null)return;
            jump((number-1)*area.limit,lines);
        });
        s.open();
    }
    private void jump(int next,boolean lines){
        if(lines){
            if(detailLoading||expanded==null)return;
            stopPlayback();locatedLine=-1;
            loadDetail(next,-1,true);draw(false);
        }else changePage(next);
    }
    private void records(){
        if(records==null)return;
        Slice area=records.slice;
        footer.setVisibility(area.last()>0?View.VISIBLE:View.GONE);
        if(area.last()>0)pageControls(footer,area,false);
        if(kind!=Kind.RECORDS){
            removedRecords();
            return;
        }
        String count=!query.isEmpty()?area.total+" 条匹配":
                records.paged?current.optInt("session_count")+" 场 · "+current.optInt("line_count")+" 句":
                area.total+" 段";
        put(section,shortText(count,14,MUTED,true),FLEX,44);
        if(records.hiddenCount>0)
            put(section,link("已隐藏",()->showKind(Kind.HIDDEN)),AUTO,44)
                    .setContentDescription("已隐藏 "+records.hiddenCount+" 句");
        if(records.paged||records.trashCount>0)
            put(section,link(records.paged?"回收站":"已移除",()->showKind(Kind.TRASH)),AUTO,44)
                    .setContentDescription((records.paged?"回收站":"已移除")+records.trashCount+" 段");
        put(section,tool(Icon.REFRESH,"刷新记录",GREEN,this::reload),44,44);
        JSONObject job=current.optJSONObject("backfill");
        if(job!=null)rows.add("day-match",()->{
            LinearLayout pane=entry(0,3),bar=add(pane,row());
            boolean active=Backfill.active(job);
            boolean same=day.toString().equals(job.optString("day"));
            boolean report=active||same||"insufficient".equals(job.optString("state"));
            String title=report?Backfill.title(job):"家庭成员";
            put(bar,shortText(title,14,MUTED,true),FLEX,44);
            TextView run=put(bar,link("重新识别当天讲话人",()->confirmRematch(day,this::reload)),AUTO,44);
            enabled(run,!active);
            if(report)note(pane,Backfill.summary(job));
            return card(pane);
        });
        for(DiaryRecords.Entry entry:records.entries){
            Segment part=entry.segment;
            if(part==null){recordStatus(entry.item);continue;}
            rows.add("clip-"+part.id,0,v->{
                ClipRow row=v==null?new ClipRow():(ClipRow)v.getTag();
                return row.bind(part);
            });
            if(!part.id.equals(expanded))continue;
            if(part.ready()){
                rows.add("manage-"+part.id,()->{
                    LinearLayout controls=entry(0,6),commands=add(controls,row());
                    put(commands,shortText(DiaryRecords.range(part.data),13,MUTED,false),FLEX,44);
                    put(commands,action(records.paged?"移入回收站":"移除本段",RED,0,()->deleteSegment(part)),AUTO,44);
                    LinearLayout bar=add(controls,row());
                    put(bar,new Track(part.data,part.cleanPath(),false,false),FLEX,48);
                    put(bar,enhanceToggle(()->{
                        if(playing!=null&&!paused)play(playing);
                        else stopPlayback();
                    }),AUTO,48);
                    return card(controls);
                });
            }
            if(detailError!=null){
                rows.add("detail-error",()->{
                    LinearLayout message=entry(3,6);
                    note(message,detailError);
                    add(message,link("重新加载",()->{
                        loadDetail(detail==null?0:detail.slice.offset,targetLine,false);draw(false);
                    }));
                    return card(message);
                });
            }else if(detailLoading||detail==null){
                rows.add("detail-loading",()->{
                    LinearLayout message=entry(2,4);note(message,"正在读取本段文字");return card(message);
                });
            }
            if(detail==null)continue;
            Slice range=detail.slice;
            if(range.last()>0)linePager("lines-top",range);
            for(JSONObject line:detail.lines){
                rows.add("line-"+line.optLong("id"),1,v->{
                    SentenceRow row=v==null?new SentenceRow(line):(SentenceRow)v.getTag();
                    return row.bind(line);
                });
            }
            if(range.last()>0)linePager("lines-bottom",range);
            if(detail.lines.isEmpty())rows.add("no-words",()->{
                LinearLayout message=entry(5,9);
                note(message,part.data!=null&&!part.ready()?"等待转写完成":
                        part.lineCount()>0?"本段文字在相邻日期":"本段暂无可显示的文字");
                return card(message);
            });
            if(!detail.lines.isEmpty())
                rows.add("collapse-"+part.id,()->link("收起本段",()->expand(null)));
        }
        if(records.entries.isEmpty()){
            if(!query.isEmpty())rows.add("empty",()->empty("没找到匹配的对话","可搜索当天的讲话人、文字或时间。","清空搜索",()->filter.setText("")));
            else rows.add("empty",()->empty("这一天没有对话记录",
                    records.hiddenCount>0?"可从「已隐藏」恢复单句。":"有新的录音上传后，可以刷新查看。","选择日期",this::calendar));
        }
    }
    private void recordStatus(JSONObject r){
        String key=r.optString("state");
        boolean issue=key.equals("waiting")||key.equals("error");
        rows.add("status-"+r.optString("id"),()->{
            LinearLayout pane=entry(10,9);
            String status=key.equals("waiting")||("queued".equals(key)&&"waiting".equals(current.optString("voice_compute")))
                    ?"等待语音识别服务就绪":key.equals("error")?r.optString("error","录音处理失败"):
                    key.equals("matching")?"正在匹配讲话人":key.equals("queued")?"录音排队处理中":"正在处理录音";
            note(pane,clock(start(r))+" · "+status);
            if(issue)add(pane,link("重试处理",()->send("retry/"+r.optString("id"),obj(),()->a.notice("已排队"))));
            return card(pane);
        });
    }
    private void linePager(String key,Slice range){
        rows.add(key,()->{
            LinearLayout bar=row();pageControls(bar,range,true);bar.setBackgroundColor(SURFACE);return bar;
        });
    }
    private final class ClipRow {
        final LinearLayout pane=entry(0,0), bar=add(pane,row());
        final Mark lead=put(bar,mark(Icon.WAVE,22,GREEN),40,40);
        final TextView title,info,preview;
        final Mark arrow;
        Segment item;
        ClipRow(){
            bar.setMinimumHeight(dp(86));pad(bar,0,11,0,11);gap(bar,12);
            LinearLayout mid=put(bar,col(),FLEX,AUTO);
            title=add(mid,shortText("",17,INK,true));gap(mid,5);
            info=add(mid,shortText("",13,MUTED,false));
            preview=add(mid,shortText("",14,MUTED,false));pad(preview,0,5,0,0);
            arrow=put(bar,mark(Icon.DOWN,19,MUTED),26,42);
            click(bar,0,12,()->expand(item.id));
            card(pane).setTag(this);
        }
        View bind(Segment part){
            item=part;
            boolean open=item.id.equals(expanded);
            JSONObject c=part.data==null?part.lines.get(0):part.data;
            String names=joinNames(c.optJSONArray("speakers"));
            String titleText=!names.isEmpty()?names:part.name.isEmpty()?"录音片段":part.name;
            title.setText(titleText);title.setTextColor(open?GREEN:INK);
            String group=c.optInt("session_size")>1?"  ·  会话 "+c.optInt("session_number")
                    +"（"+c.optInt("session_index")+"/"+c.optInt("session_size")+"）":"";
            info.setText(clock(start(c))+"  ·  "+span(c,c.optInt("day_line_count",part.lineCount()))+group);
            String snippet=c.optString("preview");
            if(snippet.isEmpty()&&!part.lines.isEmpty())snippet=part.lines.get(0).optString("text");
            if(part.data!=null&&!part.ready())snippet="等待转写完成";
            preview.setVisibility(snippet.isEmpty()||open?View.GONE:View.VISIBLE);
            preview.setText(snippet);
            lead.set(Icon.WAVE,open?WHITE:GREEN,open?GREEN:SOFT);
            arrow.set(open?Icon.UP:Icon.DOWN,MUTED,0);bar.setSelected(open);
            return card(pane);
        }
        String joinNames(JSONArray names){
            if(names==null||names.length()==0)return "";
            ArrayList<String> shown=new ArrayList<>();
            for(int i=0;i<names.length();i++)shown.add(names.optString(i));
            return TextUtils.join("、",shown);
        }
    }
    private static String span(JSONObject clip,int count){
        long length=duration(clip);
        return (length<1000?seconds(length):elapsed(length))+"  ·  "+count+" 句";
    }
    private void deleteSegment(Segment part){
        if(!part.ready()||(timeline==null&&(records==null||(!records.paged&&!current.optBoolean("clip_delete")))))return;
        hideIme();stopPlayback();
        boolean trash=timeline!=null||records.paged;
        Sheet s=new Sheet(trash?"将这段录音放入回收站？":"只移除这段记录？");
        if(!part.name.isEmpty())note(s.box,part.name);
        add(s.box,label(DiaryRecords.range(part.data),17,INK,true));
        note(s.box,elapsed(duration(part.data)));
        note(s.box,trash?"30 天内可以恢复。到期将自动清理这段的降噪和原声音频，之后无法恢复。"
                :"本段可在当天的「已移除」中恢复。");
        note(s.box,"同一会话的其他片段、已有高光、收藏和成员样本都会保留。单独隐藏的句子在恢复本段后仍会隐藏。");
        gap(s.box,9);
        add(s.box,action(trash?"移入回收站":"移除本段",WHITE,RED,()->send(part.deletePath(),part.deleteRequest(trash),()->{
            s.dismiss();clearDetail();
            offerUndo(trash?"本段已移入回收站":"已移除本段记录",()->restoreSegment(part.data));
        })));
        add(s.box,link("取消",s::dismiss));
        s.open();
    }
    private void restoreSegment(JSONObject clip){
        send(DiaryRecords.restorePath(clip),obj("confirm",true),()->{
            hideUndo();a.notice("已恢复本段，单独隐藏的句子仍保留在已隐藏中");
        });
    }
    private void removedRecords(){
        boolean trash=kind==Kind.TRASH;
        put(section,shortText((trash&&records.paged?"全部日期 · ":"")+records.slice.total+(trash?" 段":" 句"),14,MUTED,true),FLEX,44);
        put(section,link("返回记录",()->showKind(Kind.RECORDS)),AUTO,44);
        put(section,tool(Icon.REFRESH,"刷新",GREEN,this::reload),44,44);
        rows.add("removal-note",()->{
            LinearLayout message=entry(6,6);
            note(message,trash?records.paged?"整段录音保留 30 天。恢复后，单独隐藏的句子仍会隐藏。":
                    "这里只显示当天已移除的片段。":"隐藏的句子可以随时恢复。隐藏全部文字也会保留该段音频。");
            return card(message);
        });
        for(JSONObject entry:records.removed){
            rows.add("removed-"+entry.optString("id"),2,v->{
                RestoreRow row=v==null?new RestoreRow():(RestoreRow)v.getTag();
                return row.bind(entry,trash);
            });
        }
        if(records.removed.isEmpty()){
            rows.add("empty",()->empty(trash?"回收站是空的":"当天没有隐藏的句子","","返回记录",()->showKind(Kind.RECORDS)));
        }
    }
    private final class RestoreRow {
        final LinearLayout pane=entry(12,12),bar=add(pane,row()),meta=put(bar,col(),FLEX,AUTO);
        final TextView stamp=add(meta,shortText("",14,INK,true));
        final TextView time=add(meta,shortText("",13,MUTED,false));
        final TextView words;
        JSONObject item;
        boolean clip;
        RestoreRow(){
            put(bar,link("恢复",()->{if(clip)restoreSegment(item);else restore(item);}),AUTO,46);
            words=add(pane,label("",15,INK,false));
            card(pane).setTag(this);
        }
        View bind(JSONObject value,boolean trash){
            item=value;clip=trash;
            if(trash){
                LocalDate d=java.time.Instant.ofEpochMilli(start(item)).atZone(BEIJING).toLocalDate();
                stamp.setText(d+"  "+clock(start(item)));
                int left=item.optInt("remaining_days",-1);
                String expiry=left<0?"":left==0?"  ·  今天到期":"  ·  剩 "+left+" 天";
                time.setText(span(item,item.optInt("line_count"))+expiry);
                words.setText(item.optString("name"));words.setMaxLines(1);
            }else{
                stamp.setText(clock(start(item))+" · "+item.optString("speaker","待确认"));
                time.setText("");words.setText(item.optString("text"));words.setMaxLines(Integer.MAX_VALUE);
            }
            time.setVisibility(trash?View.VISIBLE:View.GONE);
            words.setVisibility(words.length()==0?View.GONE:View.VISIBLE);
            return card(pane);
        }
    }
    private String fileLabel(JSONObject row){
        return String.format(Locale.ROOT,"录音 %02d",row.optInt("file_number"));
    }
    private void fileSheet(Segment part){
        if(part==null||part.data==null)return;
        hideIme();stopPlayback();
        JSONObject clip=part.data;
        Sheet sheet=new Sheet(fileLabel(clip));
        note(sheet.box,(part.name.isEmpty()?"":part.name+"\n")+DiaryRecords.range(clip)+" · "+elapsed(duration(clip)));
        if(part.ready()){
            Track track=new Track(clip,part.cleanPath(),false,false);
            add(sheet.box,track);
            add(sheet.box,enhanceToggle(this::stopPlayback));
            LinearLayout transcript=add(sheet.box,col());
            sheet.refreshed=()->{
                Segment latest=timeline==null?null:timeline.clip(part.id);
                JSONObject value=latest==null?clip:latest.data,d=draft(value);
                transcript.removeAllViews();
                if(!d.optString("text").isEmpty()){
                    note(transcript,"整段复转稿");quote(transcript,d.optString("text"));
                }else if("done".equals(d.optString("state")))note(transcript,"本次复转没有识别到文字。");
                else if(busy(d))note(transcript,"整段录音正在复转。");
                else{
                    if(!d.optString("error").isEmpty())note(transcript,d.optString("error")).setTextColor(RED);
                    toolRow(transcript,Icon.WAVE,"复转整段","需确认",GREEN,()->confirmCloud(value,"clip",()->a.notice("已提交整段复转")));
                }
            };
            sheet.refreshed.run();
            if(current.optBoolean("speaker_ready"))
                toolRow(sheet.box,Icon.PEOPLE,"重新匹配本次会话","",INK,()->{
                    Sheet confirm=new Sheet("重新匹配本次会话？");
                    note(confirm.box,"保留手动更正，不重新转写或上传音频。");
                    button(confirm.box,"确认匹配",()->send("speakers/"+part.id,obj(),()->{
                        confirm.dismiss();sheet.dismiss();a.notice("已加入讲话人匹配队列");
                    }));
                    confirm.open();
                });
            toolRow(sheet.box,Icon.TRASH,"整段移入回收站","30 天可恢复",RED,()->{sheet.dismiss();deleteSegment(part);});
            sheet.closing=()->{if(part.cleanPath().equals(playing))stopPlayback();};
        }else note(sheet.box,"正在等待转写，完成后可以回听和管理这段录音。");
        sheet.open();
    }

    private final class LogLine {
        final LinearLayout rootRow=col(),tagRow=add(rootRow,row()),body=add(rootRow,row());
        final LinearLayout who=put(body,col(),edge<18?63:68,AUTO),content=put(body,col(),FLEX,AUTO);
        final TextView person,time,words,status,tag;
        JSONObject item;
        String address;
        LogLine(){
            pad(tagRow,12,4,edge,0);
            LinearLayout file=put(tagRow,row(),AUTO,30);pad(file,8,0,6,0);
            put(file,mark(Icon.FILE,13,GREEN),14,24);gap(file,4);
            tag=put(file,label("",12,GREEN,true),AUTO,AUTO);
            put(file,mark(Icon.DOWN,13,GREEN),18,24);
            click(file,SOFT,8,()->{if(timeline!=null)fileSheet(timeline.clip(item.optString("clip")));});
            gap(tagRow,9);put(tagRow,new View(a),FLEX,1).setBackgroundColor(BORDER);
            pad(body,edge,0,4,0);body.setMinimumHeight(dp(35+linePadding*2));
            who.setGravity(Gravity.CENTER_VERTICAL);who.setMinimumHeight(dp(42));pad(who,0,2,4,2);
            person=add(who,shortText("",14,GREEN,true));gap(who,2);
            time=add(who,shortText("",11,MUTED,false));
            time.setFontFeatureSettings("tnum");
            click(who,0,7,()->speaker(item));
            content.setMinimumHeight(dp(33+linePadding*2));content.setGravity(Gravity.CENTER_VERTICAL);pad(content,0,linePadding,3,linePadding);
            words=put(content,label("",lineSize,INK,false),AUTO,AUTO);words.setLineSpacing(dp(2),1.08f);
            status=add(content,label("",11,GREEN,false));
            click(content,0,7,()->togglePlay(address,false));
            put(body,tool(Icon.PEN,"编辑原话与管理录音",0xff7c8799,()->new Editor(item).open()),39,48);
            line(rootRow);rootRow.setTag(this);
            rootRow.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener(){
                public void onViewAttachedToWindow(View v){shownLines.add(LogLine.this);sync();}
                public void onViewDetachedFromWindow(View v){shownLines.remove(LogLine.this);}
            });
        }
        View bind(JSONObject line){
            item=line;address=audio(item,false);
            String name=item.optString("speaker","待确认");
            person.setText(name);
            person.setTextColor(personTint(name,item.optString("member_role")));
            who.setContentDescription("维护讲话人，"+name);
            time.setText(clock(start(item)));
            words.setText(item.optString("text"));
            boolean marked=item.optBoolean("marked")||item.optBoolean("is_highlight");
            words.getPaint().setFakeBoldText(marked);
            words.setBackground(marked?rounded(CREAM,4):null);
            tag.setText(fileLabel(item));
            tagRow.setVisibility(item.optBoolean("file_start")?View.VISIBLE:View.GONE);
            sync();return rootRow;
        }
        void sync(){
            if(item==null)return;
            boolean chosen=address.equals(playing),retry=address.equals(retryTrack);
            int color=chosen||item.optLong("id")==locatedLine?SOFT:PAGE;
            body.setBackgroundColor(color);
            String message="";
            if(chosen)message=waiting?"加载中…":(paused?"已暂停 · ":"播放中 · ")+
                    DiaryRecords.playbackTime(Math.max(0,a.api.positionMs()))+" / "+DiaryRecords.playbackTime(duration(item));
            else if(retry)message="回听失败，点原话重试";
            else if(item.has("refine")){
                JSONObject d=draft(item);
                if(busy(d))message="复转中";
                else if("error".equals(d.optString("state")))message="复转未完成，点铅笔查看";
                else if(item.optInt("text_version")==0&&!d.optString("text").isEmpty()
                        &&!d.optString("text").equals(item.optString("text")))message="有复转候选，点铅笔核对";
            }
            if(!message.contentEquals(status.getText()))status.setText(message);
            status.setTextColor(retry?RED:GREEN);status.setVisibility(message.isEmpty()?View.GONE:View.VISIBLE);
        }
    }

    private final class SentenceRow {
        final LinearLayout pane=entry(6,9),meta=add(pane,row()),person=put(meta,row(),AUTO,44);
        final TextView avatar,name,stamp,source,words,review;
        final Track track;
        JSONObject item;
        SentenceRow(JSONObject first){
            avatar=put(person,label("",15,GREEN,true),31,31);
            avatar.setGravity(Gravity.CENTER);gap(person,9);
            name=put(person,shortText("",15,GREEN,true),AUTO,AUTO);name.setMaxWidth(dp(106));
            click(person,0,12,()->speaker(item));gap(meta,10);
            stamp=put(meta,label("",13,MUTED,false),AUTO,AUTO);gap(meta,7);
            source=put(meta,shortText("",12,MUTED,false),FLEX,AUTO);
            LinearLayout pair=add(pane,row());pair.setGravity(Gravity.TOP);pad(pair,edge==20?40:31,0,0,0);
            words=put(pair,label("",16,INK,false),FLEX,AUTO);
            words.setLineSpacing(dp(5),1.13f);words.setMinHeight(dp(44));pad(words,0,6,7,7);
            click(words,0,9,()->new Editor(item).open());
            track=put(pair,new Track(first,false,false,true),60,56);
            review=add(pane,label("",12,GREEN,false));pad(review,40,0,0,5);
            card(pane).setTag(this);
        }
        View bind(JSONObject l){
            item=l;
            pane.setBackground(l.optLong("id")==locatedLine?rounded(SOFT,9):null);
            String who=l.optString("speaker","待确认");
            boolean gold=(who.hashCode()&1)==0;
            int color=gold?GOLD:GREEN;
            avatar.setText(who.isEmpty()?"?":who.substring(0,who.offsetByCodePoints(0,1)));
            avatar.setTextColor(color);avatar.setBackground(rounded(gold?CREAM:SOFT,18));
            name.setText(who);name.setTextColor(color);
            person.setContentDescription("更正讲话人或登记声音样本，"+who);
            stamp.setText(clock(start(l)));
            String origin=l.optString("speaker_source");
            source.setText("auto".equals(origin)?"自动匹配":"sample".equals(origin)?"已登记":"manual".equals(origin)?"已更正":"");
            words.setText(l.optString("text"));track.bindLine(l);
            JSONObject d=l.optJSONObject("refine");
            String text=d==null?"":busy(d)?"本句复转中":"error".equals(d.optString("state"))?"复转未完成，点文字查看":
                    l.optInt("text_version")==0&&!d.optString("text").isEmpty()&&!d.optString("text").equals(l.optString("text"))?"有复转候选，点文字核对":"";
            review.setText(text);review.setVisibility(text.isEmpty()?View.GONE:View.VISIBLE);
            return card(pane);
        }
    }
    private void speaker(JSONObject line){
        stopPlayback();hideIme();
        Sheet s=new Sheet("这句话是谁说的？");
        quote(s.box,line.optString("text"));
        add(s.box,new Track(line,false,false,false));
        String path="line/"+line.optLong("id")+"/speaker";
        ArrayList<JSONObject> options=DiaryRecords.memberOptions(line);
        if(!options.isEmpty()){
            note(s.box,"点选家庭成员即可更正本句，不会添加声音样本。");
            for(int i=0;i<options.size();i+=2){
                LinearLayout pair=add(s.box,row());
                for(int j=i;j<Math.min(i+2,options.size());j++){
                    if(j>i)gap(pair,8);
                    JSONObject member=options.get(j);
                    long id=member.optLong("id");
                    boolean chosen=id==line.optLong("member_id");
                    TextView pick=put(pair,action(DiaryRecords.memberTitle(member),chosen?WHITE:GREEN,
                            chosen?GREEN:SOFT,()->send(path,obj("member_id",id),()->{
                                s.dismiss();a.notice("已更正为"+member.optString("name"));
                            })),FLEX,AUTO);
                    pick.setSelected(chosen);
                }
                gap(s.box,7);
            }
            note(s.box,"也可以选择本次会话的讲话人编号，或手动填写称呼。");
        }else note(s.box,"只更正这句话的讲话人，不会添加声音样本。");
        String who=line.optString("speaker");
        EditText field=add(s.box,field("待确认".equals(who)||line.optLong("member_id")>0?"":who,
                "手动填写称呼",16,false));
        field.setSelectAllOnFocus(true);
        JSONArray numbers=array(line,"speaker_options");
        if(numbers.length()>0){
            if(options.isEmpty())note(s.box,"本次会话的讲话人编号");
            android.widget.HorizontalScrollView scroll=add(s.box,new android.widget.HorizontalScrollView(a));
            scroll.setHorizontalScrollBarEnabled(false);
            LinearLayout picks=row();scroll.addView(picks);
            for(int i=0;i<numbers.length();i++){
                String name=numbers.optString(i);
                put(picks,link(name,()->{field.setText(name);field.setSelection(field.length());}),AUTO,AUTO);gap(picks,5);
            }
        }
        button(s.box,"仅更正这一句",()->{
            String value=field.getText().toString().trim();
            if(value.isEmpty()){a.notice("请输入讲话人的称呼");return;}
            send(path,obj("label",value),()->{s.dismiss();a.notice("已更正讲话人");});
        });
        if(line.optBoolean("speaker_manual")){
            add(s.box,link("撤销手动更正",()->send(path,obj("label",""),()->{s.dismiss();a.notice("已撤销更正");})));
        }
        gap(s.box,9);
        if(!"sample".equals(line.optString("speaker_source")))
            add(s.box,link("管理家庭成员与样本",()->{s.dismiss();a.settings.enroll(null,this::reload);}));
        add(s.box,action("sample".equals(line.optString("speaker_source"))?"查看登记的家庭成员":"将这句话登记为声音样本",GREEN,SOFT,()->{
            stopPlayback();s.dismiss();
            a.settings.enroll("sample".equals(line.optString("speaker_source"))?null:line,this::reload);
        }));
        if(current.optBoolean("speaker_ready")){
            add(s.box,link("重新匹配本次会话",()->{
                Sheet verify=new Sheet("重新匹配讲话人？");
                note(verify.box,"会在本机服务上重新匹配这次会话，保留手动更正。不会重新转写或向云端发送录音。");
                button(verify.box,"确认匹配",()->send("speakers/"+line.optString("clip"),obj(),()->{
                    verify.dismiss();s.dismiss();a.notice("已加入讲话人匹配队列");
                }));
                verify.open();
            }));
        }
        s.closing=()->{if(audio(line,false).equals(playing))stopPlayback();};
        s.open();
    }
    private void restore(JSONObject line){
        send("line/"+line.optLong("id")+"/restore",obj("confirm",true),()->{
            hideUndo();a.notice("已恢复这句话");
        });
    }
    private void hideUndo(){
        if(undoBar!=null&&root!=null)root.removeView(undoBar);
        undoBar=null;
    }
    private void offerUndo(String message,Runnable undo){
        hideUndo();
        LinearLayout bar=undoBar=add(root,row());
        pad(bar,edge,3,edge,3);bar.setBackgroundColor(INK);
        put(bar,label(message,15,WHITE,false),FLEX,AUTO);
        put(bar,action("撤销",0xffffe4a3,0,undo),AUTO,AUTO);
        bar.postDelayed(()->{if(undoBar==bar)hideUndo();},6500);
    }
    private void delete(JSONObject l){
        Sheet s=new Sheet("隐藏这句话？");
        quote(s.box,l.optString("text"));
        note(s.box,"今后整理高光时会跳过这句话。音频、已有高光和收藏都会保留。可随时在当天的「已隐藏」中恢复。");
        gap(s.box,9);
        add(s.box,action("隐藏这句",WHITE,RED,()->send("line/"+l.optLong("id")+"/delete",obj("confirm",true),()->{
            if(audio(l,false).equals(playing))stopPlayback();
            s.dismiss();offerUndo("已隐藏这句话",()->restore(l));
        })));
        add(s.box,link("取消",s::dismiss));
        s.open();
    }

    /** The active edit buffer is never re-inflated when a queued cloud result arrives. */
    private final class Editor {
        final String key;
        final Sheet sheet;
        final EditText field;
        final TextView save,status,remove;
        final LinearLayout extra;
        JSONObject latest;
        String baseline;
        int version;
        boolean saving;

        Editor(JSONObject line){
            latest=line;key=line.optString("id");baseline=line.optString("text");version=line.optInt("text_version");
            sheet=new Sheet("这句话");
            LinearLayout summary=add(sheet.box,row());pad(summary,0,0,0,8);
            put(summary,label(line.optString("speaker")+" · "+clock(start(line))+" · "+DiaryRecords.playbackTime(duration(line)),
                    14,MUTED,false),FLEX,AUTO);
            remove=put(summary,action("隐藏这句",RED,SURFACE,()->{
                JSONObject chosen=latest;
                if(chosen!=null)leave(()->delete(chosen));
            }),AUTO,AUTO);
            add(sheet.box,new Track(line,false,false,false));
            field=add(sheet.box,field(baseline,"编辑这句话",2000,true));
            LinearLayout controls=add(sheet.box,row());pad(controls,0,7,0,8);
            status=put(controls,label("",13,MUTED,false),FLEX,AUTO);
            save=put(controls,action("保存修改",WHITE,GREEN,this::save),AUTO,AUTO);
            extra=add(sheet.box,col());
            watch(field,this::sync);
            sheet.refreshed=this::refresh;
            sheet.exiting=()->leave(()->{});
            sheet.closing=()->{
                editingLine=-1;
                if(audio(line,false).equals(playing))stopPlayback();
            };
        }
        void open(){hideIme();stopPlayback();editingLine=latest.optLong("id");refresh();sheet.open();}
        String value(){return field.getText().toString().trim();}
        boolean dirty(){return !baseline.equals(value());}
        boolean conflict(){return latest==null||latest.optInt("text_version")!=version;}
        void sync(){
            String v=value();
            status.setText(saving?"正在保存":conflict()?"正文已有变化":v.isEmpty()?"内容不能为空":dirty()?"有未保存的修改":"仅更改日记文字");
            enabled(save,!saving&&!conflict()&&!v.isEmpty()&&dirty());
            enabled(remove,!saving&&latest!=null);
        }
        void refresh(){
            latest=byLine.get(key);sync();extra.removeAllViews();
            if(latest==null){note(extra,"当前列表中已找不到这句。请先复制未保存的文字。").setTextColor(RED);return;}
            if(conflict()){
                note(extra,"另一处已修改正文。当前输入已保留，请先核对。").setTextColor(RED);
                quote(extra,latest.optString("text"));
                add(extra,link("载入最新正文",()->replace(latest.optString("text"),true)));
            }
            JSONObject d=draft(latest);String state=d.optString("state");
            if("done".equals(state)){
                String candidate=d.optString("text");
                if(candidate.trim().isEmpty())note(extra,"本次复转未识别到文字，初稿已保留。");
                else{
                    note(extra,"千问 3.1 候选");
                    quote(extra,candidate);
                    add(extra,link("采用复转稿",()->replace(candidate,false)));
                    note(extra,"采用后仍可编辑，点「保存修改」才会更新日记。");
                }
            }else if(busy(d))note(extra,"仅本句在复转中。可以继续编辑，候选不会覆盖输入。");
            else{
                if(!d.optString("error").isEmpty())note(extra,d.optString("error")).setTextColor(RED);
                toolRow(extra,Icon.WAVE,"千问 3.1 重新转写",DiaryRecords.playbackTime(duration(latest)),GREEN,()->confirmCloud(latest,false,()->{}));
            }
            if(version!=0||"done".equals(state)){
                toolRow(extra,Icon.LEFT,"查看转写初稿","",GREEN,()->{
                    Sheet first=new Sheet("转写初稿");
                    String initial=latest.optString("initial_text");
                    quote(first.box,initial);
                    button(first.box,"使用初稿",()->{first.dismiss();replace(initial,false);});
                    first.open();
                });
            }
            if(timeline!=null){
                if(!"sample".equals(latest.optString("speaker_source")))
                    toolRow(extra,Icon.WAVE,"登记为声音样本","",INK,()->leave(()->a.settings.enroll(latest,DiaryPages.this::reload)));
                boolean marked=latest.optBoolean("marked");
                toolRow(extra,marked?Icon.BOOKMARK:Icon.STAR,marked?"取消这句标记":"标记这句","",GREEN,
                        ()->leave(()->send("line/"+key+"/mark",obj("marked",!marked),
                                ()->a.notice(marked?"已取消标记":"已标记这句"))));
                Segment part=timeline.clip(latest.optString("clip"));
                if(part!=null)toolRow(extra,Icon.FILE,"所属文件 · "+fileLabel(latest),"回听与管理",INK,
                        ()->leave(()->fileSheet(part)));
            }
            toolRow(extra,Icon.PEN,"更正讲话人",latest.optString("speaker"),INK,()->leave(()->speaker(latest)));
        }
        void replace(String words,boolean newer){
            if(saving||latest==null||words.isEmpty())return;
            final int snapshot=latest.optInt("text_version");
            Runnable apply=()->{
                if(newer){baseline=words;version=snapshot;}
                field.setText(words);field.setSelection(field.length());refresh();
            };
            if(!dirty()){apply.run();return;}
            Sheet guard=new Sheet("替换未保存的文字？");
            quote(guard.box,value());
            note(guard.box,"替换后仍可编辑，保存前不会改写日记。");
            button(guard.box,"继续编辑当前文字",guard::dismiss);
            add(guard.box,link("替换文字",()->{guard.dismiss();apply.run();}));
            guard.open();
        }
        void save(){
            if(saving||conflict()||!dirty()||value().isEmpty())return;
            saving=true;field.setEnabled(false);sync();
            int epoch=visit;
            a.api.post("line/"+key+"/text",obj("text",value(),"version",version),result->{
                if(epoch!=visit)return;
                saving=false;sheet.dismiss();a.notice("已保存这句话，初稿仍会保留。");reload();
            },error->{
                if(epoch!=visit)return;
                saving=false;field.setEnabled(true);sync();a.notice(error);reload();
            });
        }
        void leave(Runnable next){
            if(saving)return;
            if(!dirty()){sheet.dismiss();next.run();return;}
            Sheet guard=new Sheet("放弃未保存的修改？");
            note(guard.box,"你可以继续编辑，也可以放弃这次修改。");
            button(guard.box,"继续编辑",guard::dismiss);
            add(guard.box,link("放弃修改",()->{guard.dismiss();sheet.dismiss();next.run();}));
            guard.open();
        }
    }
}
