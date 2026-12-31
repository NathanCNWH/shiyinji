package cn.family.voicediary;

import android.app.AlertDialog;
import android.app.TimePickerDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.view.Gravity;
import android.widget.*;
import java.time.Instant;
import java.util.Locale;
import java.util.TreeSet;
import org.json.JSONArray;
import org.json.JSONObject;
import cn.family.voicediary.DiaryRecords.Backfill;
import static cn.family.voicediary.MobileApi.obj;

/** Native controls. The handset never receives a database password or speech API key. */
final class DiarySettings extends DiaryWidgets {
    private final MobileApi api;
    private LinearLayout body;
    private int generation;
    private JSONObject prefs,storage;
    private String name,problem;
    private boolean connected;
    private int count=-1;
    private String style="mix";
    private boolean background;
    private int matchTicket;
    private Sheet familySheet;
    private TextView progressTitle,progressReport,rematchAll;
    private ProgressBar progressBar;
    private JSONObject backfill;
    private final Runnable pollMatch=this::readProgress;

    DiarySettings(MainActivity owner){super(owner);api=a.api;}
    String style(){return style;}
    void reset(){hide();prefs=storage=null;name=problem=null;count=-1;style="mix";connected=false;}
    void hide(){generation++;body=null;stopPreview();stopMonitor();dismissAll();}
    void onStop(){
        background=true;stopPreview();
        if(progressReport!=null){matchTicket++;progressReport.removeCallbacks(pollMatch);}
    }
    void onResume(){
        if(!background)return;
        background=false;
        if(familySheet!=null&&familySheet.isShowing()&&Backfill.active(backfill))readProgress();
    }
    boolean back(){
        if(sheets.isEmpty())return false;
        sheets.get(sheets.size()-1).cancel();return true;
    }
    View show(){
        LinearLayout bg=col();bg.setBackgroundColor(SURFACE);
        LinearLayout head=add(bg,row());pad(head,edge,6,edge,6);
        put(head,label("设置",24,INK,true),FLEX,52);
        put(head,tool(Icon.REFRESH,"刷新设置",GREEN,this::refresh),48,48);
        ScrollView pane=put(bg,new ScrollView(a),FILL,FLEX);
        pane.setFillViewport(true);body=col();pad(body,edge,2,edge,36);
        pane.addView(body,new ScrollView.LayoutParams(FILL,AUTO));
        refresh();return bg;
    }
    private void refresh(){
        if(body==null)return;
        int seq=++generation;
        connected=false;problem=null;paint();
        if(Transport.token(a).isEmpty())return;
        api.get("handset",o->{
            if(seq!=generation)return;
            name=o.getString("name");prefs=o.getJSONObject("preferences");style=prefs.optString("style","mix");
            connected=true;paint();
            api.get("members",m->{if(seq==generation){count=m.getJSONArray("members").length();paint();}},e->{if(seq==generation)a.notice(e);});
            api.get("storage",s->{if(seq==generation){storage=s;paint();}},e->{if(seq==generation)a.notice(e);});
        },why->{if(seq==generation){problem=why;paint();}});
    }
    private LinearLayout card(String caption){
        TextView h=add(body,label(caption,14,MUTED,true));pad(h,3,17,3,7);
        LinearLayout group=add(body,col());group.setBackground(rounded(WHITE,16));pad(group,12,0,9,0);return group;
    }
    private String cadence(){
        if(prefs==null)return "";
        int h=prefs.optInt("interval");
        if(h>0)return h==1?"每小时":"每 "+h+" 小时";
        JSONArray t=prefs.optJSONArray("times");
        return t==null?"":t.length()==1?"每天 "+t.optString(0):"每天 "+t.length()+" 次";
    }
    private void paint(){
        if(body==null)return;
        body.removeAllViews();
        boolean paired=!Transport.token(a).isEmpty();
        LinearLayout server=add(body,col());
        server.setBackground(rounded(GREEN,17));pad(server,17,14,17,4);
        add(server,label(!paired?"等待配对":connected?"服务器已连接":problem==null?"正在连接":"暂时无法读取日记",13,WHITE,true));
        gap(server,5);add(server,label(paired?"日记服务器":"连接你的服务器",21,WHITE,true));
        add(server,label(paired?Transport.host(a):"使用服务器网页生成的一次性配对码",14,WHITE,false));
        gap(server,11);View bar=put(server,new View(a),FILL,1);bar.setBackgroundColor(0x35ffffff);
        LinearLayout connect=add(server,row());
        put(connect,label(paired?"切换服务器":"连接服务器",15,WHITE,true),FLEX,48);put(connect,mark(Icon.RIGHT,19,WHITE),24,48);
        click(connect,0,12,a::pairServer);
        if(problem!=null){note(body,problem).setTextColor(RED);add(body,link("重新连接",this::refresh));}
        if(connected){
            LinearLayout diary=card("家庭");
            toolRow(diary,Icon.PEOPLE,"家庭成员",count>=0?count+" 人":"管理",INK,()->family(null,null));line(diary);
            toolRow(diary,Icon.CALENDAR,"整理高光",cadence(),INK,this::schedule);line(diary);
            toolRow(diary,Icon.SPARK,"高光样式",style.equals("gold")?"麦芽黄":style.equals("green")?"靛蓝":"轮换模板",INK,this::themes);
        }
        LinearLayout reading=card("阅读与回听");
        android.content.SharedPreferences options=Transport.pref(a);
        toolRow(reading,Icon.PEN,"记录显示",options.getInt("diary-font",16)+" 号",INK,()->displaySettings(this::paint));
        line(reading);
        preference(reading,"夜间模式","diary-night",true);
        add(reading,enhanceToggle(this::stopPreview));
        note(reading,"仅增强单句和降噪录音的回听音量，保留原始录音。");
        line(reading);
        preference(reading,"连续播放下一句","diary-play-next",false);
        toolRow(reading,Icon.PLAY,"播放速度",options.getString("diary-speed","1")+"×",INK,this::speed);
        LinearLayout phone=card("设备与数据");
        if(connected){toolRow(phone,Icon.PEN,"设备名称",name,INK,this::rename);line(phone);}
        toolRow(phone,Icon.WAVE,"收音与上传","常规麦克风",INK,()->a.tab(2));line(phone);
        toolRow(phone,Icon.UP,"待传队列",Transport.files(a).length+" 段",INK,a::showQueue);line(phone);
        toolRow(phone,Icon.BOOKMARK,"后台运行","查看设置",INK,this::background);
        if(connected){
            LinearLayout backend=card("服务器存储");
            JSONObject active=storage==null?null:storage.optJSONObject("active");
            toolRow(backend,Icon.BOOKMARK,"录音与高光",active==null?"读取配置":location(active),INK,()->storageForm(false));line(backend);
            toolRow(backend,Icon.BOOKMARK,"数据库",active==null?"读取配置":engine(active),INK,()->storageForm(true));
            if(storage!=null&&storage.optJSONObject("pending")!=null){
                line(backend);toolRow(backend,Icon.REFRESH,"待管理员切换","查看方案",GOLD,this::pending);
            }
            note(body,"录音和转写结果保存在日记服务器。初转默认离线处理，启用转发后会发送降噪语音片段到配置的服务。整理高光会把文字发给配置的文字模型。手动确认复转才会把选中的音频发给百炼。");
        }
        LinearLayout updates=card("应用更新");
        toolRow(updates,Icon.REFRESH,"检查更新","当前 "+a.updater.label(),INK,()->a.updater.check(true));
        line(updates);
        Switch every=new Switch(a);every.setText("每天打开时检查一次");every.setTextSize(15);
        every.setTextColor(INK);every.setMinHeight(dp(51));pad(every,4,2,4,2);
        every.setChecked(Transport.pref(a).getBoolean("checkDaily",true));
        every.setOnCheckedChangeListener((b,ok)->Transport.pref(a).edit().putBoolean("checkDaily",ok).apply());
        add(updates,every);
        note(body,"从当前服务器检查版本，仅在确认后下载。更新前请停止并保存录音。");
    }
    private void background(){
        Sheet d=new Sheet("后台运行");
        note(d.box,"常驻收音需要麦克风和通知权限。小米手机请允许后台运行，并在应用省电策略中选择「无限制」。锁屏时保留录音通知，重启后需手动启动收音。");
        button(d.box,"打开系统应用设置",()->{
            try{a.startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,Uri.parse("package:"+a.getPackageName())));}
            catch(RuntimeException e){a.notice("请在系统设置中打开应用管理");}
        });d.open();
    }
    private void rename(){
        Sheet d=new Sheet("设备名称");EditText f=add(d.box,field(name,"例如 客厅手机",32,false));
        button(d.box,"保存",()->api.post("handset",obj("name",value(f)),o->{d.dismiss();refresh();},a::notice));d.open();
    }
    private void save(Sheet d,JSONObject body){
        api.post("preferences",body,v->{prefs=v;style=v.optString("style","mix");d.dismiss();paint();a.notice("设置已保存到服务器");},a::notice);
    }
    private TextView chip(String title,boolean selected,Runnable run){
        TextView v=action(title,selected?WHITE:GREEN,selected?GREEN:SOFT,run);v.setSelected(selected);pad(v,5,8,5,8);return v;
    }
    private void preference(LinearLayout group,String label,String key,boolean recreate){
        Switch toggle=add(group,new Switch(a));toggle.setText(label);toggle.setTextColor(INK);
        toggle.setMinHeight(dp(50));toggle.setChecked(Transport.pref(a).getBoolean(key,false));
        toggle.setOnCheckedChangeListener((v,on)->{
            Transport.pref(a).edit().putBoolean(key,on).apply();
            if(recreate)a.recreate();
        });
        line(group);
    }
    private void speed(){
        Sheet s=new Sheet("播放速度");
        note(s.box,"只影响日记回听，登记样本和复转前的试听保持原速。");
        for(String rate:new String[]{"0.75","1","1.25","1.5","2"}){
            boolean active=rate.equals(Transport.pref(a).getString("diary-speed","1"));
            toolRow(s.box,Icon.PLAY,rate+"×",active?"当前":"",active?GREEN:INK,()->{
                Transport.pref(a).edit().putString("diary-speed",rate).apply();s.dismiss();paint();
            });
        }
        s.open();
    }
    void displaySettings(Runnable applied){
        Sheet sheet=new Sheet("记录显示");
        android.content.SharedPreferences p=Transport.pref(a);
        String[] titles={"阅读密度","正文字号","时间顺序","再次查看同一天"};
        String[][] values={{"紧凑","标准","宽松"},{"15","16","18","20"},{"从早到晚","从晚到早"},{"接着上次读","当天第一句","最新一句"}};
        int[] selected={p.getInt("diary-density",1),0,p.getBoolean("diary-desc",false)?1:0,p.getInt("diary-entry",0)};
        for(int i=0;i<values[1].length;i++)
            if(Integer.parseInt(values[1][i])==p.getInt("diary-font",16))selected[1]=i;
        LinearLayout choices=add(sheet.box,col());
        Runnable draw=new Runnable(){
            public void run(){
                choices.removeAllViews();
                for(int i=0;i<titles.length;i++){
                    note(choices,titles[i]);
                    LinearLayout bar=add(choices,row());
                    for(int j=0;j<values[i].length;j++){
                        int row=i,index=j;
                        if(j>0)gap(bar,5);
                        put(bar,chip(values[i][j],selected[i]==j,()->{selected[row]=index;run();}),FLEX,AUTO);
                    }
                }
            }
        };
        draw.run();
        button(sheet.box,"保存",()->{
            p.edit().putInt("diary-density",selected[0]).putInt("diary-font",Integer.parseInt(values[1][selected[1]]))
                    .putBoolean("diary-desc",selected[2]==1).putInt("diary-entry",selected[3]).apply();
            sheet.dismiss();applied.run();
        });
        sheet.open();
    }
    private void themes(){
        Sheet d=new Sheet("高光样式");
        note(d.box,"高光按录音波形绘制，使用固定配色，无需生成图片。");
        String[] values={"mix","green","gold"},labels={"轮换模板","靛蓝","麦芽黄"};
        for(int i=0;i<3;i++){
            int pos=i;
            toolRow(d.box,i==0?Icon.REFRESH:Icon.WAVE,labels[i],style.equals(values[i])?"使用中":"",i==2?GOLD:GREEN,
                ()->save(d,obj("style",values[pos])));
        }
        d.open();
    }
    private void schedule(){
        Sheet d=new Sheet("整理高光");
        final int[] selected={prefs.optInt("interval")};
        TreeSet<String> times=new TreeSet<>();JSONArray src=prefs.optJSONArray("times");
        if(src!=null)for(int i=0;i<src.length();i++)times.add(src.optString(i));
        if(times.isEmpty())times.add("07:00");
        note(d.box,"按北京时间执行。优先使用已配置的主用模型，失败时尝试备用模型。没有新内容时跳过。");
        LinearLayout box=add(d.box,col());
        Runnable draw=new Runnable(){
            public void run(){
                box.removeAllViews();
                for(int[] cols:new int[][]{{1,3},{6,12},{0}}){
                    LinearLayout r=add(box,row());
                    for(int h:cols){
                        if(r.getChildCount()>0)gap(r,8);
                        put(r,chip(h==0?"每天定点":h==1?"每小时":"每 "+h+" 小时",selected[0]==h,()->{selected[0]=h;run();}),FLEX,48);
                    }
                    gap(box,9);
                }
                if(selected[0]==0){
                    for(String when:times){
                        LinearLayout r=add(box,row());
                        put(r,action(when,GREEN,WHITE,()->pickTime(when)),FLEX,48);
                        if(times.size()>1)put(r,tool(Icon.TRASH,"移除 "+when,RED,()->{times.remove(when);run();}),48,48);
                        gap(box,6);
                    }
                    if(times.size()<8)add(box,link("添加时间",()->pickTime(null)));
                    note(box,"单独设置 07:00 时，沿用每天早上整理前一天的规则。其他时点整理截至该时刻的新增对话。");
                }else note(box,"从每天 00:00 起按整点间隔整理，服务器离线时会在恢复后补处理。");
            }
            void pickTime(String old){
                String v=old==null?"19:00":old;
                new TimePickerDialog(a,(view,h,m)->{
                    if(old!=null)times.remove(old);
                    times.add(String.format(Locale.ROOT,"%02d:%02d",h,m));run();
                },Integer.parseInt(v.substring(0,2)),Integer.parseInt(v.substring(3,5)),true).show();
            }
        };
        draw.run();button(d.box,"保存频率",()->save(d,obj("interval",selected[0],"times",new JSONArray(times))));d.open();
    }

    private static String value(EditText f){return f.getText().toString().trim();}
    private static String location(JSONObject cfg){
        String t=cfg.optString("location");return t.equals("nas")?"NAS 共享":t.equals("docker")?"容器挂载":"本机目录";
    }
    private static String engine(JSONObject cfg){
        String t=cfg.optString("engine");return t.equals("postgresql")?"PostgreSQL":t.equals("mysql")?"MySQL":"SQLite";
    }
    private void pending(){
        JSONObject cfg=storage.optJSONObject("pending");if(cfg==null)return;
        Sheet d=new Sheet("待管理员切换");
        quote(d.box,describe(cfg));note(d.box,"没有改动现用数据库或媒体。管理员须核对并批准该方案，再做检查和迁移。不要在手机输入密码。");
        String fp=storage.optString("fingerprint","");
        if(!fp.isEmpty()){
            TextView id=note(d.box,fp);id.setTextIsSelectable(true);
            add(d.box,link("复制方案指纹",()->{
                ClipboardManager c=(ClipboardManager)a.getSystemService(Context.CLIPBOARD_SERVICE);
                if(c!=null)c.setPrimaryClip(ClipData.newPlainText("存储方案",fp));
            }));
        }
        button(d.box,"检查已批准目标",()->api.post("storage/check",obj(),result->a.notice("服务器已完成连接检查"),a::notice));
        d.open();
    }
    private String describe(JSONObject v){
        return location(v)+"　"+v.optString("root")+"\n"+engine(v)+"　"+
            (v.optString("engine").equals("sqlite")?v.optString("sqlite"):v.optString("host")+":"+v.optInt("port")+" / "+v.optString("database"));
    }
    private EditText input(LinearLayout parent,String label,String value,String hint,int max){
        note(parent,label);return add(parent,field(value,hint,max,false));
    }
    private void storageForm(boolean database){
        if(storage==null){api.get("storage",s->{storage=s;if(body!=null)storageForm(database);},a::notice);return;}
        JSONObject active=storage.optJSONObject("active"),candidate=storage.optJSONObject("pending");
        if(active==null){a.notice("服务器未返回存储配置");return;}
        JSONObject seed=candidate==null?active:candidate;
        Sheet d=new Sheet(database?"数据库":"录音与高光目录");
        note(d.box,"使用中");quote(d.box,describe(active));
        note(d.box,candidate==null?"编辑服务器存储方案。":"编辑待管理员确认的方案，保留另一项设置。");
        LinearLayout form=add(d.box,col());
        String[] ids=database?new String[]{"sqlite","mysql","postgresql"}:new String[]{"local","nas","docker"};
        String[] words=database?new String[]{"SQLite","MySQL","PostgreSQL"}:new String[]{"本机目录","NAS 共享","容器挂载"};
        String key=database?"engine":"location";
        JSONObject plan;
        try{plan=new JSONObject(seed.toString());}catch(Exception e){a.notice("配置无法读取");return;}
        final String[] selected={plan.optString(key,ids[0])};
        final EditText[] fields=new EditText[5];
        Runnable draw=new Runnable(){
            public void run(){
                form.removeAllViews();
                LinearLayout buttons=add(form,row());
                for(int i=0;i<ids.length;i++){
                    if(i>0)gap(buttons,5);
                    int index=i;
                    TextView t=chip(words[i],selected[0].equals(ids[i]),()->{
                        if(selected[0].equals(ids[index]))return;
                        selected[0]=ids[index];run();
                    });
                    t.setTextSize(13);put(buttons,t,FLEX,48);
                }
                String k=selected[0];boolean same=k.equals(plan.optString(key));
                if(!database){
                    fields[0]=input(form,k.equals("docker")?"容器内目录":"服务器可读写的绝对路径",same?plan.optString("root"):"",k.equals("nas")?"Z:\\拾音记 或 /mnt/nas/拾音记":k.equals("docker")?"/data/media":"D:\\拾音记",1024);
                    if(k.equals("docker"))fields[1]=input(form,"NAS 宿主机目录",plan.optString("host_dir"),"/mnt/storage/diary",1024);
                }else if(k.equals("sqlite")){
                    fields[0]=input(form,"服务端本地数据库文件",plan.optString("sqlite","diary.sqlite"),"diary.sqlite",1024);
                    note(form,"SQLite 请放在服务器的本地磁盘，勿放在网络共享。");
                }else{
                    fields[0]=input(form,"主机",plan.optString("host"),"数据库主机名或 IP",253);
                    fields[1]=input(form,"端口",same?plan.optString("port"):k.equals("mysql")?"3306":"5432","端口",5);
                    fields[1].setInputType(InputType.TYPE_CLASS_NUMBER);
                    fields[2]=input(form,"数据库名",plan.optString("database"),"voice_diary",64);
                    fields[3]=input(form,"用户",plan.optString("user"),"数据库连接用户",64);
                }
            }
        };
        draw.run();
        note(d.box,"提交仅保存待切换方案。NAS 共享应挂载为服务器本地路径。密码由管理员在服务端配置，验证和迁移后才会生效。");
        button(d.box,"提交待确认方案",()->{
            String k=selected[0];
            try{
                plan.put(key,k);
                if(!database){
                    plan.put("root",value(fields[0]));plan.put("host_dir",k.equals("docker")?value(fields[1]):"");
                }else if(k.equals("sqlite"))plan.put("sqlite",value(fields[0]));
                else plan.put("host",value(fields[0])).put("port",Integer.parseInt(value(fields[1]))).put("database",value(fields[2])).put("user",value(fields[3]));
            }catch(Exception e){a.notice("请检查填写的连接参数和端口");return;}
            new AlertDialog.Builder(a).setTitle("提交到当前服务器？").setMessage(describe(plan)+"\n不会立即切换或搬移数据。")
                .setNegativeButton("取消",null).setPositiveButton("提交",(x,y)->api.post("storage",plan,s->{storage=s;d.dismiss();paint();a.notice("已保存待管理员确认的方案");},a::notice)).show();
        });
        d.open();
    }

    private void stopMonitor(){
        matchTicket++;
        if(progressReport!=null)progressReport.removeCallbacks(pollMatch);
        familySheet=null;backfill=null;progressTitle=progressReport=rematchAll=null;progressBar=null;
    }
    private void watchHistory(Sheet sheet,LinearLayout panel,JSONObject job){
        if(job==null)return;
        familySheet=sheet;
        LinearLayout box=add(panel,col());
        box.setBackground(rounded(SURFACE,12));pad(box,14,12,14,12);
        progressTitle=add(box,label("",15,GREEN,true));
        progressBar=put(box,new ProgressBar(a,null,android.R.attr.progressBarStyleHorizontal),FILL,18);
        progressReport=add(box,label("",14,MUTED,false));pad(progressReport,0,5,0,0);
        rematchAll=add(box,link("重新识别全部日期",()->confirmRematch(null,this::readProgress)));
        updateProgress(job);
    }
    private void updateProgress(JSONObject job){
        backfill=job;
        progressTitle.setText(Backfill.title(job));
        progressTitle.setTextColor("error".equals(job.optString("state"))?RED:GREEN);
        progressReport.setText(Backfill.summary(job));
        int total=job.optInt("total");
        boolean active=Backfill.active(job);
        enabled(rematchAll,!active||"day".equals(job.optString("scope")));
        progressBar.setVisibility(active&&total>0?View.VISIBLE:View.GONE);
        progressBar.setMax(Math.max(1,total));
        progressBar.setProgress(job.optInt("scanned"));
        progressReport.removeCallbacks(pollMatch);
        if(active&&!background)progressReport.postDelayed(pollMatch,3000);
    }
    private void readProgress(){
        if(background||familySheet==null||!familySheet.isShowing())return;
        int ticket=++matchTicket;
        api.get("day/status",payload->{
            if(ticket!=matchTicket||!familySheet.isShowing())return;
            JSONObject next=payload.getJSONObject("backfill");
            updateProgress(next);
        },error->{
            if(ticket!=matchTicket||!familySheet.isShowing())return;
            progressTitle.setText("讲话人识别 · 暂时无法刷新");
            progressReport.postDelayed(pollMatch,10000);
        });
    }
    private void memberRow(LinearLayout panel,JSONObject member,boolean enroll,Runnable action){
        LinearLayout bar=add(panel,row());pad(bar,3,11,3,11);
        put(bar,mark(Icon.PEOPLE,20,GREEN),28,40);gap(bar,8);
        LinearLayout meta=put(bar,col(),FLEX,AUTO);
        add(meta,shortText(DiaryRecords.memberTitle(member),16,INK,true));gap(meta,3);
        add(meta,label(Backfill.samples(member),13,MUTED,false));
        if(enroll)put(bar,label("加入样本",14,GREEN,true),AUTO,AUTO);
        put(bar,mark(Icon.RIGHT,17,MUTED),20,42);
        click(bar,0,12,action);line(panel);
    }
    void enroll(JSONObject line,Runnable changed){
        api.stop();
        family(line,changed);
    }
    private void family(JSONObject target,Runnable changed){
        Sheet dialog=new Sheet(target==null?"家庭成员":"登记声音样本");
        LinearLayout panel=add(dialog.box,col());
        note(panel,"正在读取成员…");
        dialog.closing=()->{
            if(familySheet==dialog)stopMonitor();
            stopPreview();
            if(target==null&&changed!=null)changed.run();
        };
        dialog.open();
        loadFamily(dialog,panel,target,changed);
    }
    private void loadFamily(Sheet dialog,LinearLayout panel,JSONObject target,Runnable changed){
        stopMonitor();
        int ticket=matchTicket;
        api.get("members",payload->{
            if(ticket!=matchTicket||!dialog.isShowing())return;
            JSONArray members=payload.getJSONArray("members");
            count=members.length();paint();
            panel.removeAllViews();
            if(target==null){
                note(panel,"在记录里点讲话人即可登记样本。每人至少需要 2 条独立、有效的单人录音。");
                if(payload.has("backfill")){
                    note(panel,"调整样本后会重新检查自动归属和未确认的分句，保留手动更正。");
                    watchHistory(dialog,panel,payload.optJSONObject("backfill"));
                }
                for(int i=0;i<members.length();i++){
                    JSONObject m=members.getJSONObject(i);
                    memberRow(panel,m,false,()->profile(m,()->loadFamily(dialog,panel,null,changed)));
                }
            }else{
                quote(panel,target.optString("text"));
                TextView play=add(panel,link("回听本句 · "+DiaryRecords.playbackTime(target.optLong("end_ms")-target.optLong("start_ms")),()->{}));
                preview(play,target.optLong("id"));
                note(panel,"请选一句约 3 到 10 秒的清晰单人讲话，避免短句、电视声和多人抢话。");
                for(int i=0;i<members.length();i++){
                    JSONObject m=members.getJSONObject(i);
                    memberRow(panel,m,true,()->consent(m,target,()->{
                        dialog.dismiss();if(changed!=null)changed.run();
                    }));
                }
            }
            if(members.length()==0)note(panel,"还没有家庭成员，先添加一个称呼。");
            button(panel,"添加成员",()->memberName(null,()->loadFamily(dialog,panel,target,changed)));
            note(panel,payload.optBoolean("available")?"声音特征仅在本机服务使用。识别结果不确定时可手动更正。":"服务器尚未就绪，请检查本地讲话人模型。");
        },why->{if(ticket==matchTicket&&dialog.isShowing()){panel.removeAllViews();note(panel,why);button(panel,"重新加载",()->loadFamily(dialog,panel,target,changed));}});
    }
    private TextView listening;
    void stopPreview(){
        if(listening==null)return;
        api.stop();
        listening.setText(listening.getTag().toString());
        listening=null;
    }
    private void preview(TextView v,long lid){
        String caption=v.getText().toString();
        v.setTag(caption);
        v.setOnClickListener(view->{
            boolean same=listening==v;
            stopPreview();
            if(same)return;
            listening=v;v.setText("加载中 · 取消");
            api.play("audio/line/"+lid,true,()->{if(listening==v)v.setText("停止回听");},()->{
                if(listening==v){listening=null;v.setText(caption);}
            },why->{
                if(listening==v){listening=null;v.setText("重试回听");a.notice(why);}
            });
        });
    }
    private void memberName(JSONObject member,Runnable done){
        Sheet d=new Sheet(member==null?"添加家庭成员":"修改称呼和角色");
        EditText f=input(d.box,"称呼",member==null?"":member.optString("name"),"例如 爸爸、奶奶",16);
        note(d.box,"家庭角色用于整理高光，可不设置。保存资料不会登记声音样本。");
        String[] roles={"","爸爸","妈妈","孩子","爷爷","奶奶","外公","外婆","其他家人"};
        String[] selected={member==null?"":member.optString("role")};
        LinearLayout choices=add(d.box,col());
        Runnable draw=new Runnable(){
            public void run(){
                choices.removeAllViews();
                for(int i=0;i<roles.length;i+=3){
                    LinearLayout bar=add(choices,row());
                    for(int j=i;j<i+3;j++){
                        String role=roles[j];
                        if(j>i)gap(bar,6);
                        put(bar,chip(role.isEmpty()?"未设置":role,role.equals(selected[0]),
                                ()->{selected[0]=role;run();}),FLEX,48);
                    }
                    gap(choices,6);
                }
            }
        };
        draw.run();
        TextView submit=button(d.box,"保存",()->{});
        submit.setOnClickListener(v->{
            if(value(f).isEmpty()){a.notice("请填写成员称呼");return;}
            enabled(v,false);
            api.post(member==null?"members":"members/"+member.optInt("id"),obj("name",value(f),"role",selected[0]),r->{d.dismiss();done.run();},
               e->{enabled(v,true);a.notice(e);});
        });
        d.open();
    }
    private void consent(JSONObject m,JSONObject line,Runnable done){
        Sheet d=new Sheet("加入「"+m.optString("name")+"」的样本？");
        quote(d.box,line.optString("text"));
        long lid=line.optLong("id");
        stopPreview();
        preview(add(d.box,link("回听本句 · "+DiaryRecords.playbackTime(line.optLong("end_ms")-line.optLong("start_ms")),()->{})),lid);
        d.closing=this::stopPreview;
        note(d.box,m.has("valid_samples")?"启用匹配并有至少 2 条有效独立样本后，系统将识别新录音并重新核对历史自动归属。请先试听原始音频。":
                "确认后将用这句声音的特征匹配以后的新录音。错误样本会影响识别，请先试听。");
        CheckBox check=add(d.box,new CheckBox(a));check.setText("已征得本人或监护人同意，且确认这句只有该成员在说话。");
        check.setTextColor(INK);check.setMinHeight(dp(52));check.setTextSize(15);
        TextView submit=button(d.box,"确认登记",()->{});enabled(submit,false);
        check.setOnCheckedChangeListener((b,ok)->enabled(submit,ok));
        submit.setOnClickListener(v->{
            if(!check.isChecked())return;
            stopPreview();enabled(check,false);enabled(v,false);
            api.post("members/"+m.optInt("id")+"/samples",obj("line_id",lid,"confirm",true),
              r->{d.dismiss();a.notice("样本已登记");done.run();},why->{enabled(check,true);enabled(v,true);a.notice(why);});
        });
        d.open();
    }
    private void profile(JSONObject member,Runnable updated){
        Sheet d=new Sheet(DiaryRecords.memberTitle(member));
        String path="members/"+member.optInt("id");
        boolean on=member.optBoolean("enabled");
        Runnable finish=()->{d.dismiss();updated.run();};
        note(d.box,Backfill.samples(member));
        if(member.has("valid_samples"))
            note(d.box,"至少需要 2 条独立有效样本。调整样本或重新启用时，系统会重新检查自动归属和未确认的分句。");
        toolRow(d.box,Icon.PEN,"修改称呼和角色","",GREEN,()->memberName(member,finish));
        toolRow(d.box,Icon.WAVE,"自动匹配",on?"已开启":"已暂停",GREEN,()->
                confirm(on?"暂停匹配？":"启用匹配？",on?"该成员已有自动匹配将撤销，样本和人工标注保留。":
                        member.has("valid_samples")?"有两条有效独立样本后，将自动匹配新录音并补查历史分句。":"样本足够后，新录音会自动尝试匹配该成员。",path,obj("enabled",!on),finish));
        button(d.box,"去记录选择样本",()->{dismissAll();a.tab(1);a.notice("展开记录，点讲话人或文字登记样本。");});
        JSONArray samples=member.optJSONArray("samples");
        if(samples!=null)for(int i=0;i<samples.length();i++){
            JSONObject s=samples.optJSONObject(i);if(s==null)continue;
            long start=s.optLong("start_ms"),lid=s.optLong("line_id");
            gap(d.box,12);line(d.box);
            note(d.box,monthDay(Instant.ofEpochMilli(start).atZone(BEIJING).toLocalDate())+"  "+clock(start));
            LinearLayout r=add(d.box,row());
            preview(put(r,link("回听 · "+DiaryRecords.playbackTime(s.optLong("end_ms")-start),()->{}),FLEX,AUTO),lid);
            put(r,action("移除",RED,0,()->confirm("移除样本？","移除后会撤销该成员的已有自动匹配。原录音和人工标注保留。",path+"/samples/"+lid+"/remove",obj("confirm",true),finish)),AUTO,AUTO);
        }
        gap(d.box,10);
        add(d.box,action("删除成员档案",RED,CREAM,()->confirm("删除这个成员？","将移除登记样本关联和自动匹配，原录音与人工标注保留。",path+"/delete",obj("confirm",true),finish)));
        d.closing=this::stopPreview;d.open();
    }
    private void confirm(String title,String reason,String path,JSONObject data,Runnable done){
        ServerBook source=ServerBook.current(a);
        new AlertDialog.Builder(a).setTitle(title).setMessage(reason).setNegativeButton("取消",null)
            .setPositiveButton("确认",(d,w)->{if(source==ServerBook.current(a))api.post(path,data,r->done.run(),a::notice);}).show();
    }
}
