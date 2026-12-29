package cn.family.voicediary;

import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.BaseAdapter;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.LocalDate;
import java.time.YearMonth;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Locale;

import cn.family.voicediary.DiaryRecords.Segment;
import cn.family.voicediary.DiaryRecords.Session;

import static cn.family.voicediary.MobileApi.obj;

/** One screen instance per visit. No recording token, audio or text is persisted by the UI. */
final class DiaryPages extends DiaryWidgets {
    private static final int STORIES=0, LOG=1;
    private int page=-1, visit, request;
    private LocalDate day, today;
    private JSONObject current;
    private boolean favorites, removed, background;
    private String query="", expanded, targetClip;
    private long targetLine=-1, locatedLine=-1;
    private LinearLayout root, header, section, undoBar;
    private ListView list;
    private Rows rows;
    private EditText filter;
    private final ArrayList<JSONObject> stories=new ArrayList<>();
    private final HashMap<String,JSONObject> byLine=new HashMap<>(), byStory=new HashMap<>();
    private final HashSet<String> pending=new HashSet<>();
    private final Runnable poll=this::reload;

    DiaryPages(MainActivity host){super(host);}

    View show(int tab){
        visit++;
        page=tab;
        favorites=false;
        removed=false;
        expanded=null;query="";
        root=col();root.setBackgroundColor(PAGE);
        root.setFocusableInTouchMode(true);root.requestFocus();
        header=add(root,row());pad(header,edge,7,edge-6,5);
        section=row();
        if(tab==LOG)searchBar();
        add(root,section);
        line(root);
        list=put(root,new ListView(a),FILL,FLEX);
        list.setItemsCanFocus(true);
        list.setDivider(null);
        list.setDividerHeight(0);
        list.setSelector(new ColorDrawable(Color.TRANSPARENT));
        list.setVerticalScrollBarEnabled(false);
        rows=new Rows();
        list.setAdapter(rows);
        title();
        reload();
        return root;
    }
    void hide(){
        if(root!=null)root.removeCallbacks(poll);
        visit++;request++;
        page=-1;
        stopPlayback();
        dismissAll();
        pending.clear();
        byLine.clear();byStory.clear();stories.clear();current=null;
        visible.clear();allLabel=null;allIcon=null;locatedLine=-1;
        root=header=section=undoBar=null;
        list=null;rows=null;filter=null;
    }
    void reset(){
        hide();
        day=today=null;targetClip=null;targetLine=-1;
    }
    void onStop(){
        background=true;
        stopPlayback();
        if(root!=null)root.removeCallbacks(poll);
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
        if(removed){removed=false;draw(true);return true;}
        if(expanded!=null){expand(null);return true;}
        if(filter!=null&&!query.isEmpty()){filter.setText("");return true;}
        return false;
    }

    private void title(){
        header.removeAllViews();
        boolean home=page==STORIES;
        put(header,shortText(favorites?"我的收藏":home?"拾音记":"对话记录",edge<20?24:27,INK,true),FLEX,52);
        if(!favorites){
            LinearLayout date=put(header,row(),AUTO,48);
            put(date,mark(Icon.CALENDAR,18,MUTED),23,36);gap(date,3);
            put(date,label(monthDay(day!=null?day:LocalDate.now(BEIJING)),14,MUTED,true),AUTO,AUTO);
            put(date,mark(Icon.DOWN,15,MUTED),22,36);
            click(date,0,15,this::calendar);
            date.setContentDescription("选择日期，"+(day!=null?day:LocalDate.now(BEIJING)));
        }
        if(home)put(header,tool(favorites?Icon.CLOSE:Icon.STAR,favorites?"返回高光":"我的收藏",INK,this::toggleFavorites),46,48);
    }

    private void toggleFavorites(){
        stopPlayback();favorites=!favorites;current=null;
        stories.clear();byStory.clear();byLine.clear();
        title();reload();
    }

    private void searchBar(){
        LinearLayout outer=add(root,col());pad(outer,edge,3,edge,6);
        LinearLayout bar=add(outer,row());bar.setBackground(rounded(SURFACE,14));pad(bar,13,0,1,0);
        put(bar,mark(Icon.SEARCH,20,MUTED),22,46);
        filter=put(bar,field("","搜索讲话人、内容或时间",140,false),FLEX,AUTO);
        filter.setOnFocusChangeListener(null);filter.setBackground(null);
        filter.setTextSize(15);filter.setImeOptions(EditorInfo.IME_ACTION_SEARCH);
        filter.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        Mark clear=put(bar,tool(Icon.CLOSE,"清空搜索",MUTED,()->filter.setText("")),42,46);
        clear.setVisibility(View.GONE);
        watch(filter,()->{
            if(page!=LOG)return;
            String q=filter.getText().toString().trim().toLowerCase(Locale.ROOT);
            clear.setVisibility(filter.length()==0?View.GONE:View.VISIBLE);
            if(query.equals(q))return;
            query=q;removed=false;expanded=null;locatedLine=-1;targetLine=-1;targetClip=null;
            if(current!=null)draw(true);
        });
        filter.setOnEditorActionListener((v,action,event)->{hideIme();return true;});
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
        stopPlayback();day=date;current=null;expanded=null;
        query="";removed=false;targetLine=-1;locatedLine=-1;targetClip=null;
        if(filter!=null)filter.setText("");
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
        String s=o.optString("state");
        return "queued".equals(s)||"working".equals(s)||"matching".equals(s)||"transcribing".equals(s);
    }
    private static boolean marked(JSONObject h){return h.optBoolean("favorite")||h.optInt("favorite")==1;}
    private static long start(JSONObject x){return x.optLong("start_ms");}
    private static long duration(JSONObject x){return x.optLong("end_ms")-start(x);}
    private static String audio(JSONObject x,boolean highlight){
        return highlight?"audio/"+x.optString("id")+"/highlight":"audio/line/"+x.optLong("id");
    }
    private String route(){return favorites?"favorites":day==null?"day":"day?day="+day;}

    void reload(){
        if(page<0||background)return;
        root.removeCallbacks(poll);
        int ticket=++request;
        if(current==null){
            section.removeAllViews();rows.clear();
            rows.add("waiting",()->empty("正在读取日记","",null,null));
            rows.notifyDataSetChanged();
        }
        a.api.get(route(),data->{
            if(ticket!=request||page<0)return;
            if(!favorites && (!data.optBoolean("family") || !data.has("hidden"))){
                failed("这台服务器需要升级到支持安卓日记的版本。");return;
            }
            boolean initial=current==null;
            if(!favorites){
                day=LocalDate.parse(data.getString("day"));
                today=LocalDate.parse(data.getString("today"));
            }
            current=data;title();
            boolean waiting=index(data);
            draw(initial);
            for(Sheet sheet:new ArrayList<>(sheets))if(sheet.isShowing()&&sheet.refreshed!=null)sheet.refreshed.run();
            if(waiting&&!background)root.postDelayed(poll,2400);
        },message->{
            if(ticket!=request||page<0)return;
            if(current==null)failed(message);
            else{
                a.notice(message+"，请刷新后重试。");
                connectionError(message);
            }
        });
    }
    private boolean index(JSONObject data){
        byStory.clear();byLine.clear();stories.clear();
        boolean waiting=busy(data.optJSONObject("daily"));
        JSONArray hh=array(data,"highlights");
        for(int i=0;i<hh.length();i++){
            JSONObject h=hh.optJSONObject(i);
            if(h==null)continue;
            byStory.put(h.optString("id"),h);stories.add(h);
            waiting|=busy(draft(h));
        }
        Collections.sort(stories,(l,r)->Long.compare(start(r),start(l)));
        JSONArray ll=array(data,"lines");
        for(int i=0;i<ll.length();i++){
            JSONObject l=ll.optJSONObject(i);
            if(l==null)continue;
            byLine.put(l.optString("id"),l);
            waiting|=busy(draft(l));
        }
        JSONArray rr=array(data,"recordings");
        for(int i=0;i<rr.length();i++)waiting|=busy(rr.optJSONObject(i));
        JSONArray clips=array(data,"clips");
        for(int i=0;i<clips.length();i++){
            JSONObject c=clips.optJSONObject(i);
            if(c!=null&&("queued".equals(c.optString("speaker_state"))||"working".equals(c.optString("speaker_state"))))waiting=true;
        }
        return waiting;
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

    /** Rows hold lightweight factories, including expanded conversations with thousands of lines. */
    private interface Build { View create(); }
    private final class Rows extends BaseAdapter {
        final ArrayList<String> keys=new ArrayList<>();
        final ArrayList<Build> factory=new ArrayList<>();
        void clear(){keys.clear();factory.clear();}
        void add(String key,Build make){keys.add(key);factory.add(make);}
        @Override public int getCount(){return keys.size();}
        @Override public Object getItem(int i){return keys.get(i);}
        @Override public long getItemId(int i){return i;}
        @Override public View getView(int position,View recycled,ViewGroup parent){
            return factory.get(position).create();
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
        if(page==STORIES)storyList();
        else records();
        rows.notifyDataSetChanged();
        int n=rows.keys.indexOf(topKey);
        if(targetLine>=0 && page==LOG){
            int match=rows.keys.indexOf("line-"+targetLine);
            locatedLine=match>=0?targetLine:-1;
            if(match<0&&expanded!=null)match=rows.keys.indexOf("group-"+expanded);
            if(match<0)a.notice("当天已找不到这段对话，可查看已移除记录。");
            list.setSelectionFromTop(Math.max(0,match),0);targetLine=-1;targetClip=null;
        }else if(reset)list.setSelectionFromTop(0,0);
        else if(n>=0)list.setSelectionFromTop(n,y);
    }

    private final HashSet<Track> visible=new HashSet<>();
    private final ArrayList<String> playlist=new ArrayList<>();
    private String playing;
    private boolean waiting,paused;
    private int audioSerial;
    private Mark allIcon;
    private TextView allLabel;
    private final Runnable pulse=this::syncAudio;

    private final class Track extends LinearLayout {
        final String address;
        final long ms;
        final int accent,soft;
        final Mark glyph;
        final TextView timer;
        final Wave wave;
        Track(JSONObject value,boolean highlight,boolean gold,boolean compact){
            super(a);
            address=audio(value,highlight);ms=Math.max(1,duration(value));
            accent=gold?GOLD:GREEN;soft=gold?CREAM:SOFT;
            setGravity(Gravity.CENTER_VERTICAL);
            glyph=put(this,mark(Icon.PLAY,compact?16:19,accent),compact?42:47,compact?42:47);
            if(compact){timer=null;wave=null;}
            else{
                gap(this,9);
                wave=put(this,new Wave(value.optJSONArray("peaks"),gold),FLEX,36);
                gap(this,9);timer=put(this,label(length(ms),14,MUTED,false),AUTO,AUTO);
                timer.setMinWidth(dp(36));timer.setGravity(Gravity.END|Gravity.CENTER_VERTICAL);
            }
            click(this,0,20,()->togglePlay(address));
            update();
        }
        protected void onAttachedToWindow(){super.onAttachedToWindow();visible.add(this);update();}
        protected void onDetachedFromWindow(){visible.remove(this);super.onDetachedFromWindow();}
        void update(){
            boolean selected=address.equals(playing);
            boolean running=selected&&!paused;
            glyph.set(running?(waiting?Icon.STOP:Icon.PAUSE):Icon.PLAY,
                    running?WHITE:accent,running?accent:soft);
            String description=running?(waiting?"取消加载":"暂停"):selected?"继续播放":"播放";
            if(!description.contentEquals(getContentDescription()==null?"":getContentDescription()))setContentDescription(description);
            if(wave!=null){
                int at=selected?Math.max(0,a.api.positionMs()):0;
                wave.setProgress(Math.min(1f,(float)at/ms));
                String text=selected?waiting?"加载中":String.format(Locale.ROOT,"%d:%02d",at/60000,(at/1000)%60):length(ms);
                if(!text.contentEquals(timer.getText()))timer.setText(text);
                timer.setTextColor(selected?accent:MUTED);
            }
        }
    }
    private void syncAudio(){
        if(root==null)return;
        root.removeCallbacks(pulse);
        for(Track t:visible)t.update();
        if(allLabel!=null){
            boolean chain=!playlist.isEmpty();
            allIcon.set(chain?Icon.STOP:Icon.PLAY,WHITE,0);
            String next=chain?"停止连播":"全部播放";
            if(!next.contentEquals(allLabel.getText()))allLabel.setText(next);
        }
        if(playing!=null&&!waiting&&!paused)root.postDelayed(pulse,130);
    }
    void stopPlayback(){
        audioSerial++;
        if(playing!=null)a.api.stop();
        playing=null;waiting=paused=false;playlist.clear();syncAudio();
    }
    private void togglePlay(String address){
        playlist.clear();
        if(address.equals(playing)){
            if(waiting){stopPlayback();return;}
            if(paused?a.api.resume():a.api.pause()){paused=!paused;syncAudio();return;}
        }
        play(address);
    }
    private void play(String address){
        int serial=++audioSerial;
        playing=address;waiting=true;paused=false;syncAudio();
        a.api.play(address,()->{
            if(audioSerial==serial){waiting=false;syncAudio();}
        },()->{
            if(audioSerial!=serial)return;
            if(!playlist.isEmpty()){
                playlist.remove(0);
                if(!playlist.isEmpty()){playNext();return;}
            }
            stopPlayback();
        },error->{
            if(audioSerial==serial){stopPlayback();a.notice(error);}
        });
    }
    private void playNext(){
        String id=playlist.get(0);
        int position=rows.keys.indexOf("story-"+id);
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
    private void heading(String title,String count,int size){
        put(section,shortText(title,size,INK,true),AUTO,44);
        gap(section,8);
        put(section,shortText(count,13,MUTED,false),FLEX,44);
    }
    private boolean gold(int i){
        JSONObject p=current.optJSONObject("preferences");
        String style=p==null?a.settings.style():p.optString("style",a.settings.style());
        return "gold".equals(style)||("mix".equals(style)&&i%2==1);
    }
    private void storyList(){
        allLabel=null;allIcon=null;
        heading(favorites?"收藏的高光":day.equals(today)?"今日高光":day.equals(today.minusDays(1))?"昨日高光":"当天高光",
                stories.size()+" 条",18);
        if(!stories.isEmpty()){
            LinearLayout all=put(section,row(),AUTO,42);pad(all,13,0,14,0);
            allIcon=put(all,mark(Icon.PLAY,17,WHITE),19,22);gap(all,4);
            allLabel=put(all,label("全部播放",14,WHITE,true),AUTO,AUTO);
            click(all,GREEN,22,this::chain);syncAudio();
        }
        for(int i=0;i<stories.size();i++){
            JSONObject h=stories.get(i);
            boolean warm=gold(i);
            rows.add("story-"+h.optString("id"),()->story(h,warm));
        }
        if(stories.isEmpty()&&favorites){
            rows.add("empty",()->empty("还没有收藏","点高光旁边的星标，留住喜欢的声音。","返回高光",this::toggleFavorites));
        }else if(!favorites){
            JSONObject daily=current.optJSONObject("daily");
            boolean hasLines=!byLine.isEmpty();
            boolean working=busy(daily);
            if(stories.isEmpty())rows.add("empty",()->{
                String info=working?"正在根据当天的转写文字整理高光。":!hasLines?"还没有可整理的对话，换一天看看。":
                    daily!=null&&!daily.optString("error").isEmpty()?daily.optString("error"):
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
            rows.add("daily",()->{
                LinearLayout r=row();r.setGravity(Gravity.CENTER);pad(r,edge,9,edge,12);
                put(r,link("刷新",this::reload),AUTO,AUTO);
                if(hasLines){
                    gap(r,15);
                    TextView run=put(r,link(working?"整理中":stories.isEmpty()?"整理高光":"重新整理",this::runDay),AUTO,AUTO);
                    enabled(run,!working);
                }
                return r;
            });
        }
    }
    private void runDay(){
        Sheet sheet=new Sheet("整理这一天的高光？");
        note(sheet.box,"将 "+monthDay(day)+" 的转写文字发送给已配置的文字模型筛选高光。此操作不会发送音频。");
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
    private View story(JSONObject h,boolean warm){
        LinearLayout pane=entry(12,10), top=add(pane,row());
        LinearLayout heading=put(top,col(),FLEX,AUTO);
        LinearLayout meta=add(heading,row());
        String stamp=clock(start(h)).substring(0,5);
        if(favorites)stamp=h.optString("day").replace("-","/")+" · "+stamp;
        put(meta,label(stamp,14,MUTED,false),AUTO,24);
        gap(meta,8);put(meta,mark(warm?Icon.SPARK:Icon.WAVE,15,warm?GOLD:GREEN),18,20);
        gap(meta,4);
        put(meta,shortText(h.optString("category"),13,warm?GOLD:GREEN,true),FLEX,24);
        TextView title=add(heading,label(h.optString("title"),17,INK,true));
        title.setMaxLines(2);title.setEllipsize(TextUtils.TruncateAt.END);pad(title,0,4,0,3);
        click(heading,0,10,()->detail(h,warm));
        top.setGravity(Gravity.TOP);put(top,star(h),43,44);
        gap(pane,3);add(pane,new Track(h,true,warm,false));
        return card(pane);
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
            toolRow(drafts,Icon.WAVE,"查看原对话","",GREEN,()->{
                targetLine=h.optLong("first_line",0);
                targetClip=h.optString("clip");
                day=LocalDate.parse(h.optString("day"));
                a.tab(LOG);
            });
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
        String target=high?"高光":"句";
        Sheet sheet=new Sheet(high?"只重新转写这条高光？":"只重新转写这句话？");
        note(sheet.box,"从 "+clock(start(item))+" 开始，时长 "+seconds(duration(item))+"。");
        quote(sheet.box,item.optString(high?"quote":"text"));
        add(sheet.box,new Track(item,high,false,false));
        note(sheet.box,high?"只发送这条高光音频给千问 3.1，按量计费。原稿仍会保留。":
                "仅发送这句话的降噪音频给千问 3.1，按量计费。结果作为候选，采用并保存后才更新正文。");
        if("error".equals(draft(item).optString("state")))note(sheet.box,"上次请求可能已计费，请先核对调用记录。").setTextColor(RED);
        if(!favorites&&!current.optBoolean("cloud_asr")){
            note(sheet.box,"请先在服务器的网页设置中配置百炼密钥。").setTextColor(RED);
        }else{
            String path="refine/"+(high?"highlight/":"line/")+item.optString("id");
            button(sheet.box,"确认只发送本"+target,()->{
                if(pending.contains(path))return;
                stopPlayback();sheet.dismiss();
                send(path,obj("confirm",true),accepted);
            });
        }
        add(sheet.box,link("取消",sheet::dismiss));
        sheet.closing=()->{if(audio(item,high).equals(playing))stopPlayback();};
        sheet.open();
    }

    private void expand(String key){
        hideIme();stopPlayback();
        locatedLine=-1;
        String before=expanded;
        expanded=key!=null&&!key.equals(expanded)?key:null;
        draw(false);
        int pos=rows.keys.indexOf("group-"+(expanded==null?before:expanded));
        if(pos>=0)list.setSelectionFromTop(pos,0);
    }
    private void records(){
        DiaryRecords data=new DiaryRecords(current,query,targetLine,targetClip);
        if(!data.hasRemoved())removed=false;
        if(removed){
            removedRecords(data);
            return;
        }
        if(data.selected!=null)expanded=data.selected;
        if(expanded!=null&&!data.sessions.containsKey(expanded))expanded=null;
        heading(!query.isEmpty()?"搜索结果":day.equals(today)?"今日记录":"当天记录",
                data.visible.size()+" 场 · "+data.count+" 句",16);
        if(data.hasRemoved()){
            put(section,link("已移除",()->{
                hideIme();stopPlayback();removed=true;draw(true);
            }),AUTO,44);
            gap(section,4);
        }
        if(expanded!=null)put(section,link("收起记录",()->expand(null)),AUTO,44);
        else put(section,tool(Icon.REFRESH,"刷新记录",GREEN,this::reload),44,44);

        for(Session g:data.visible){
            boolean open=g.id.equals(expanded);
            rows.add("group-"+g.id,()->group(g,open));
            if(!open)continue;
            for(int i=0;i<g.parts.size();i++){
                Segment part=g.parts.get(i);
                final int number=i+1;
                if(part.data!=null)rows.add("clip-"+part.id,()->segment(part,number));
                for(JSONObject l:part.lines)rows.add("line-"+l.optLong("id"),()->sentence(l));
            }
        }
        if(data.visible.isEmpty()){
            if(!query.isEmpty())rows.add("empty",()->empty("没找到匹配的对话","可搜索当天的讲话人、文字或时间。","清空搜索",()->filter.setText("")));
            else rows.add("empty",()->empty("这一天没有对话记录",
                    data.hasRemoved()?"可从上方「已移除」恢复记录。":"有新的录音上传后，可以刷新查看。","选择日期",this::calendar));
        }
        if(query.isEmpty()){
            JSONArray rr=array(current,"recordings");
            for(int i=rr.length()-1;i>=0;i--){
                JSONObject r=rr.optJSONObject(i);
                if(r==null)continue;
                String key=r.optString("state");
                boolean issue=key.equals("waiting")||key.equals("error");
                if(!issue&&!busy(r))continue;
                rows.add("status-"+r.optString("id"),()->{
                    LinearLayout pane=entry(10,9);
                    String status=key.equals("waiting")?"等待服务器上的本地转写模型就绪":
                            key.equals("error")?r.optString("error","录音处理失败"):
                            key.equals("matching")?"正在匹配讲话人":key.equals("queued")?"录音排队处理中":"正在处理录音";
                    note(pane,clock(start(r))+" · "+status);
                    if(issue)add(pane,link("重试本地处理",()->send("retry/"+r.optString("id"),obj(),()->a.notice("已排队"))));
                    return card(pane);
                });
            }
        }
    }
    private View group(Session g,boolean open){
        LinearLayout panel=entry(0,0),r=add(panel,row());
        r.setMinimumHeight(dp(86));pad(r,0,11,0,11);
        Mark lead=put(r,mark(Icon.WAVE,22,open?WHITE:GREEN),40,40);
        lead.setBackground(rounded(open?GREEN:SOFT,12));gap(r,13);
        LinearLayout mid=put(r,col(),FLEX,AUTO);
        String title=g.names.isEmpty()?g.parts.get(0).name:TextUtils.join("、",g.names);
        add(mid,shortText(title.isEmpty()?"录音片段":title,17,open?GREEN:INK,true));
        gap(mid,5);
        String counts=g.parts.size()+" 段 · "+g.count+" 句";
        add(mid,label(clock(g.first).substring(0,5)+"  ·  "+elapsed(g.end-g.first)+"  ·  "+counts,13,MUTED,false));
        if(open&&g.count>0){
            gap(mid,5);add(mid,label("点正文可编辑或删除单句",12,MUTED,false));
        }
        put(r,mark(open?Icon.UP:Icon.DOWN,19,MUTED),25,40);
        click(r,0,12,()->expand(g.id));
        r.setSelected(open);
        return card(panel);
    }
    private static String span(JSONObject clip,int count){
        long length=duration(clip);
        return (length<1000?seconds(length):elapsed(length))+"  ·  "+count+" 句";
    }
    private View segment(Segment part,int number){
        LinearLayout pane=entry(8,8);
        LinearLayout bar=add(pane,row());
        bar.setBackground(rounded(SURFACE,12));
        pad(bar,12,6,7,6);
        LinearLayout meta=put(bar,col(),FLEX,AUTO);
        String range=DiaryRecords.range(part.data);
        add(meta,label(range,14,INK,true));
        gap(meta,4);
        add(meta,label("片段 "+number+"  ·  "+span(part.data,part.lineCount()),13,MUTED,false));
        if(part.ready()){
            TextView delete=put(bar,action("删除本段",RED,0x00ffffff,()->deleteSegment(part)),AUTO,AUTO);
            delete.setContentDescription("删除本段，"+range);
            if(part.lines.isEmpty()){
                gap(meta,3);
                add(meta,label(part.lineCount()==0?"暂无可显示的文字":"本段文字在相邻日期",12,MUTED,false));
            }
        }else{
            put(bar,label("待转写完成",13,MUTED,false),AUTO,44);
        }
        return card(pane);
    }
    private void deleteSegment(Segment part){
        if(!part.ready()||!current.optBoolean("clip_delete"))return;
        hideIme();
        stopPlayback();
        Sheet s=new Sheet("只删除这段记录？");
        if(!part.name.isEmpty())note(s.box,part.name);
        add(s.box,label(DiaryRecords.range(part.data),17,INK,true));
        note(s.box,span(part.data,part.lineCount()));
        note(s.box,"只移除这个时间范围的录音片段，其他片段不变。今后整理高光会跳过本段。录音文件、已有高光、收藏、成员样本和手动修改都会保留。");
        note(s.box,"可在「已移除」恢复本段。之前单独删除的句子仍会保持移除。");
        gap(s.box,9);
        add(s.box,action("删除本段",WHITE,RED,()->send(part.deletePath(),obj("confirm",true),()->{
            s.dismiss();
            offerUndo("已移除本段记录",()->restoreSegment(part.data));
        })));
        add(s.box,link("取消",s::dismiss));
        s.open();
    }
    private void restoreSegment(JSONObject clip){
        send(DiaryRecords.restorePath(clip),obj("confirm",true),()->{
            hideUndo();a.notice("已恢复本段，单独删除的句子未恢复");
        });
    }
    private void removedRecords(DiaryRecords data){
        heading("已移除",data.removedClips.size()+" 段 · "+data.removedLines.size()+" 句",16);
        put(section,link("返回记录",()->{removed=false;draw(true);}),AUTO,44);
        if(!data.removedClips.isEmpty()){
            rows.add("removed-clips",()->{
                LinearLayout pane=entry(13,10);
                add(pane,label("录音片段",16,INK,true));
                note(pane,"恢复一段不会恢复之前单独删除的句子。");
                return card(pane);
            });
            for(JSONObject clip:data.removedClips){
                rows.add("removed-clip-"+clip.optString("id"),()->{
                    LinearLayout pane=entry(10,10),bar=add(pane,row());
                    LinearLayout meta=put(bar,col(),FLEX,AUTO);
                    add(meta,label(DiaryRecords.range(clip),14,INK,true));
                    gap(meta,4);
                    add(meta,label(span(clip,clip.optInt("line_count")),13,MUTED,false));
                    put(bar,link("恢复本段",()->restoreSegment(clip)),AUTO,46);
                    String name=clip.optString("name");
                    if(!name.isEmpty())add(pane,label(name,14,MUTED,false));
                    return card(pane);
                });
            }
        }
        if(!data.removedLines.isEmpty()){
            rows.add("removed-lines",()->{
                LinearLayout pane=entry(16,10);
                add(pane,label("单独移除的句子",16,INK,true));
                return card(pane);
            });
            for(JSONObject l:data.removedLines){
                rows.add("removed-line-"+l.optLong("id"),()->{
                    LinearLayout pane=entry(12,12),h=add(pane,row());
                    put(h,shortText(clock(start(l))+" · "+l.optString("speaker"),14,MUTED,false),FLEX,AUTO);
                    put(h,link("恢复这句",()->restore(l)),AUTO,44);
                    add(pane,label(l.optString("text"),16,INK,false));return card(pane);
                });
            }
        }
    }
    private View sentence(JSONObject l){
        LinearLayout pane=entry(6,9),meta=add(pane,row());
        if(l.optLong("id")==locatedLine)pane.setBackground(rounded(SOFT,9));
        String who=l.optString("speaker","待确认");
        boolean gold=(who.hashCode()&1)==0;
        int color=gold?GOLD:GREEN;
        LinearLayout person=put(meta,row(),AUTO,44);
        TextView avatar=put(person,label(who.isEmpty()?"?":who.substring(0,who.offsetByCodePoints(0,1)),15,color,true),31,31);
        avatar.setGravity(Gravity.CENTER);avatar.setBackground(rounded(gold?CREAM:SOFT,18));
        gap(person,9);
        TextView name=put(person,shortText(who,15,color,true),AUTO,AUTO);name.setMaxWidth(dp(106));
        click(person,0,12,()->speaker(l));
        person.setContentDescription("更正讲话人或登记声音样本，"+who);
        gap(meta,10);
        put(meta,label(clock(start(l)),13,MUTED,false),AUTO,AUTO);
        String source=l.optString("speaker_source");
        String tag="auto".equals(source)?"自动匹配":"sample".equals(source)?"已登记":"manual".equals(source)?"已更正":"";
        if(!tag.isEmpty()){gap(meta,7);put(meta,shortText(tag,12,MUTED,false),FLEX,AUTO);}
        LinearLayout pair=add(pane,row());pair.setGravity(Gravity.TOP);pad(pair,edge==20?40:31,0,0,0);
        TextView words=put(pair,label(l.optString("text"),16,INK,false),FLEX,AUTO);
        words.setLineSpacing(dp(5),1.13f);words.setMinHeight(dp(44));pad(words,0,6,7,7);
        click(words,0,9,()->new Editor(l).open());
        put(pair,new Track(l,false,false,true),46,46);
        JSONObject d=l.optJSONObject("refine");
        if(d!=null&&d.has("state")){
            String state=d.optString("state");
            String label=busy(d)?"本句复转中":"error".equals(state)?"复转未完成，点文字查看":
                    l.optInt("text_version")==0&&!d.optString("text").isEmpty()&&!d.optString("text").equals(l.optString("text"))?"有复转候选，点文字核对":"";
            if(!label.isEmpty())pad(add(pane,label(label,12,GREEN,false)),40,0,0,5);
        }
        return card(pane);
    }
    private void speaker(JSONObject line){
        stopPlayback();hideIme();
        Sheet s=new Sheet("这句话是谁说的？");
        quote(s.box,line.optString("text"));
        add(s.box,new Track(line,false,false,false));
        note(s.box,"只更正这句话的讲话人，不会添加声音样本。");
        String who=line.optString("speaker");
        EditText field=add(s.box,field("待确认".equals(who)?"":who,"修改这句话的讲话人",16,false));
        field.setSelectAllOnFocus(true);
        JSONArray options=line.optJSONArray("speaker_options");
        if(options!=null&&options.length()>0){
            android.widget.HorizontalScrollView scroll=add(s.box,new android.widget.HorizontalScrollView(a));
            scroll.setHorizontalScrollBarEnabled(false);
            LinearLayout picks=row();scroll.addView(picks);
            for(int i=0;i<options.length();i++){
                String name=options.optString(i);
                put(picks,link(name,()->{field.setText(name);field.setSelection(field.length());}),AUTO,AUTO);gap(picks,5);
            }
        }
        String path="line/"+line.optLong("id")+"/speaker";
        button(s.box,"仅更正这一句",()->{
            String value=field.getText().toString().trim();
            if(value.isEmpty()){a.notice("请输入讲话人的称呼");return;}
            send(path,obj("label",value),()->{s.dismiss();a.notice("已更正讲话人");});
        });
        if(line.optBoolean("speaker_manual")){
            add(s.box,link("撤销手动更正",()->send(path,obj("label",""),()->{s.dismiss();a.notice("已撤销更正");})));
        }
        gap(s.box,9);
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
        Sheet s=new Sheet("删除这句记录？");
        quote(s.box,l.optString("text"));
        note(s.box,"这句文字将从日记中移除，今后整理高光时会跳过。录音、已有高光和收藏仍会保留，可在当天记录中恢复。");
        gap(s.box,9);
        add(s.box,action("删除这句",WHITE,RED,()->send("line/"+l.optLong("id")+"/delete",obj("confirm",true),()->{
            if(audio(l,false).equals(playing))stopPlayback();
            s.dismiss();offerUndo("已移除这句记录",()->restore(l));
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
            put(summary,label(line.optString("speaker")+" · "+clock(start(line))+" · "+seconds(duration(line)),
                    14,MUTED,false),FLEX,AUTO);
            remove=put(summary,action("删除这句",RED,0xffffece8,()->{
                JSONObject chosen=latest;
                if(chosen!=null)leave(()->delete(chosen));
            }),AUTO,AUTO);
            field=add(sheet.box,field(baseline,"编辑这句话",2000,true));
            LinearLayout controls=add(sheet.box,row());pad(controls,0,7,0,8);
            status=put(controls,label("",13,MUTED,false),FLEX,AUTO);
            save=put(controls,action("保存修改",WHITE,GREEN,this::save),AUTO,AUTO);
            extra=add(sheet.box,col());
            watch(field,this::sync);
            sheet.refreshed=this::refresh;
            sheet.exiting=()->leave(()->{});
            sheet.closing=()->{if(audio(line,false).equals(playing))stopPlayback();};
        }
        void open(){hideIme();stopPlayback();refresh();sheet.open();}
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
            if(latest==null){note(extra,"这句已被移除。请先复制未保存的文字。").setTextColor(RED);return;}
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
                toolRow(extra,Icon.WAVE,"千问 3.1 重新转写",seconds(duration(latest)),GREEN,()->confirmCloud(latest,false,()->{}));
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
