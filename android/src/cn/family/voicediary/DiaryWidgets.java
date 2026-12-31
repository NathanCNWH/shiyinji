package cn.family.voicediary;

import android.app.Dialog;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.text.Editable;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Switch;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Locale;

/** Native controls shared by the diary and its review sheets. */
class DiaryWidgets {
    static int INK, MUTED, PAGE, BORDER, GREEN, SOFT, GOLD, CREAM, WHITE, RED, SURFACE;
    static int[] SPEAKER_COLORS;
    static void appearance(boolean dark){
        INK=dark?0xfff0f3ff:0xff182034;
        MUTED=dark?0xffb3bfd8:0xff616c80;
        PAGE=dark?0xff101625:0xffffffff;
        WHITE=dark?0xff192238:0xffffffff;
        BORDER=dark?0xff303d57:0xffe8ebf1;
        GREEN=dark?0xffa3b6ff:0xff3654ce;
        SOFT=dark?0xff24355a:0xffeef2ff;
        GOLD=dark?0xffffc778:0xffaf6800;
        CREAM=dark?0xff574116:0xfffff0bf;
        RED=dark?0xffffa9a0:0xffb3372d;
        SURFACE=dark?0xff151e31:0xfff5f7fa;
        SPEAKER_COLORS=dark?new int[]{GREEN,0xff76dfd1,0xffffb789,0xffcbb5ff,0xffffa9c6,0xff93ceff}
                :new int[]{GREEN,0xff008278,0xffb75017,0xff7752ae,0xffa33b61,0xff17659f};
        RecorderUi.INK=INK;RecorderUi.GREY=MUTED;RecorderUi.GREEN=GREEN;
        RecorderUi.WHITE=WHITE;RecorderUi.MINT=SOFT;RecorderUi.PALE=SOFT;
        RecorderUi.PAGE=PAGE;RecorderUi.LINE=BORDER;RecorderUi.DANGER=RED;
    }
    static final int FILL=-1, AUTO=-2, FLEX=0;
    static final ZoneId BEIJING=ZoneId.of("Asia/Shanghai");
    private static final DateTimeFormatter STAMP=DateTimeFormatter.ofPattern("HH:mm:ss",Locale.CHINA).withZone(BEIJING);
    final MainActivity a;
    final int edge;
    final ArrayList<Sheet> sheets=new ArrayList<>();

    DiaryWidgets(MainActivity host) {
        a=host;
        edge=host.getResources().getConfiguration().screenWidthDp<=365?14:19;
    }

    static String clock(long millis){return STAMP.format(Instant.ofEpochMilli(millis));}
    static String monthDay(LocalDate d){return d.getMonthValue()+" 月 "+d.getDayOfMonth()+" 日";}
    static String length(long ms){
        long s=Math.max(1,Math.round(ms/1000d));
        return String.format(Locale.ROOT,"%d:%02d",s/60,s%60);
    }
    static String seconds(long ms){
        return String.format(Locale.ROOT,"%.2f 秒",Math.max(0,ms)/1000d);
    }
    static String elapsed(long ms){
        long s=Math.max(1,Math.round(ms/1000d));
        if(s>=3600)return (s/3600)+" 时 "+(s/60%60)+" 分";
        return s<60?s+" 秒":(s/60)+" 分 "+(s%60)+" 秒";
    }
    int dp(int value){return Math.round(value*a.getResources().getDisplayMetrics().density);}
    void pad(View v,int l,int t,int r,int b){v.setPadding(dp(l),dp(t),dp(r),dp(b));}
    <T extends View> T put(LinearLayout host,T child,int w,int h){
        host.addView(child,new LinearLayout.LayoutParams(w>0?dp(w):w,h>0?dp(h):h,w==FLEX||h==FLEX?1f:0f));
        return child;
    }
    <T extends View> T add(LinearLayout host,T child){return put(host,child,FILL,AUTO);}
    void gap(LinearLayout host,int n){
        if(host.getOrientation()==LinearLayout.VERTICAL)put(host,new View(a),FILL,n);
        else put(host,new View(a),n,1);
    }
    LinearLayout col(){LinearLayout box=new LinearLayout(a);box.setOrientation(LinearLayout.VERTICAL);return box;}
    LinearLayout row(){LinearLayout box=new LinearLayout(a);box.setGravity(Gravity.CENTER_VERTICAL);return box;}
    TextView label(String s,int size,int color,boolean bold){
        TextView v=new TextView(a);
        v.setText(s); v.setTextColor(color);v.setTextSize(size);
        v.getPaint().setFakeBoldText(bold);
        v.setLineSpacing(dp(2),1.05f);
        v.setIncludeFontPadding(false);v.setGravity(Gravity.CENTER_VERTICAL);
        v.setBreakStrategy(0);
        return v;
    }
    TextView shortText(String s,int size,int color,boolean bold){
        TextView t=label(s,size,color,bold);
        t.setSingleLine();t.setEllipsize(TextUtils.TruncateAt.END);
        return t;
    }
    GradientDrawable rounded(int color,int corner){
        GradientDrawable shape=new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(corner));return shape;
    }
    void click(View view,int bg,int radius,Runnable action){
        view.setBackground(new RippleDrawable(android.content.res.ColorStateList.valueOf(0x213654ce),
                rounded(bg,radius),rounded(WHITE,radius)));
        view.setFocusable(true);
        view.setOnClickListener(v->action.run());
    }
    TextView action(String name,int fg,int bg,Runnable run){
        TextView v=label(name,15,fg,true);
        v.setGravity(Gravity.CENTER);v.setMinHeight(dp(46));
        pad(v,13,9,13,9);click(v,bg,24,run);return v;
    }
    TextView button(LinearLayout host,String title,Runnable run){
        gap(host,10);return add(host,action(title,WHITE,GREEN,run));
    }
    TextView link(String name,Runnable run){
        TextView t=action(name,GREEN,Color.TRANSPARENT,run);
        pad(t,6,6,6,6);t.setTextSize(14);
        return t;
    }
    Switch enhanceToggle(Runnable changed){
        Switch toggle=new Switch(a);
        toggle.setText("增强轻声");toggle.setTextSize(14);toggle.setTextColor(INK);
        toggle.setSwitchPadding(dp(8));toggle.setMinHeight(dp(48));
        toggle.setChecked(a.api.enhanced());
        toggle.setOnCheckedChangeListener((button,enabled)->{
            Transport.pref(a).edit().putBoolean(MobileApi.ENHANCE,enabled).apply();
            changed.run();
        });
        return toggle;
    }
    TextView note(LinearLayout host,String s){
        TextView t=add(host,label(s,14,MUTED,false));
        t.setLineSpacing(dp(3),1.15f);pad(t,0,9,0,7);return t;
    }
    TextView quote(LinearLayout host,String s){
        TextView t=add(host,label(s,16,INK,false));
        t.setTextIsSelectable(true); t.setBackground(rounded(SURFACE,13));
        t.setLineSpacing(dp(4),1.14f);pad(t,14,13,14,13);return t;
    }
    void line(LinearLayout host){put(host,new ColorDrawableView(a,BORDER),FILL,1);}
    private static final class ColorDrawableView extends View {
        ColorDrawableView(Context context,int color){super(context);setBackgroundColor(color);}
    }
    EditText field(String value,String hint,int max,boolean multi){
        EditText f=new EditText(a);
        f.setTextSize(16);f.setHint(hint);f.setHintTextColor(MUTED);f.setTextColor(INK);
        f.setSingleLine(!multi);
        f.setInputType(InputType.TYPE_CLASS_TEXT|(multi?InputType.TYPE_TEXT_FLAG_MULTI_LINE:0));
        f.setFilters(new InputFilter[]{new InputFilter.LengthFilter(max)});
        f.setText(value);f.setSelection(f.length());f.setContentDescription(hint);
        f.setBackground(rounded(WHITE,13));f.setMinHeight(dp(48));
        f.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        if(multi){
            f.setMinLines(3);f.setMaxLines(6);f.setGravity(Gravity.TOP|Gravity.START);
            f.setLineSpacing(dp(3),1.06f);
            f.setOnTouchListener((v,event)->{v.getParent().requestDisallowInterceptTouchEvent(true);return false;});
        }
        pad(f,12,11,12,11);
        f.setOnFocusChangeListener((v,focused)->{
            GradientDrawable g=rounded(WHITE,13);
            g.setStroke(dp(focused?2:1),focused?GREEN:0xffcbd4ea);v.setBackground(g);
        });
        f.getOnFocusChangeListener().onFocusChange(f,false);
        return f;
    }
    static void watch(EditText f,Runnable r){
        f.addTextChangedListener(new TextWatcher(){
            public void beforeTextChanged(CharSequence s,int i,int n,int c){}
            public void onTextChanged(CharSequence s,int i,int n,int c){}
            public void afterTextChanged(Editable s){r.run();}
        });
    }
    static void enabled(View v,boolean yes){v.setEnabled(yes);v.setAlpha(yes?1f:0.48f);}

    enum Icon {STAR, BOOKMARK, PLAY, PAUSE, STOP, WAVE, CALENDAR, DOWN, UP, LEFT, RIGHT, SEARCH,
        CLOSE, REFRESH, SPARK, PEN, TRASH, PEOPLE, MORE, BOTTOM, SORT, FILE}
    final class Mark extends View {
        Icon kind;
        int tint,bg,size;
        private final Paint p=new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path=new Path();
        Mark(Icon type,int px,int color){
            super(a);kind=type;size=px;tint=color;
            p.setStrokeCap(Paint.Cap.ROUND);p.setStrokeJoin(Paint.Join.ROUND);
        }
        void set(Icon type,int color,int disk){
            if(kind==type&&tint==color&&bg==disk)return;
            kind=type;tint=color;bg=disk;invalidate();
        }
        void path(Canvas c,boolean fill,float... coords){
            path.reset();path.moveTo(coords[0],coords[1]);
            for(int i=2;i<coords.length;i+=2)path.lineTo(coords[i],coords[i+1]);
            if(fill)path.close();
            p.setStyle(fill?Paint.Style.FILL_AND_STROKE:Paint.Style.STROKE);
            c.drawPath(path,p);
        }
        protected void onDraw(Canvas c){
            float f=dp(size)/24f;
            if(bg!=0){p.setStyle(Paint.Style.FILL);p.setColor(bg);c.drawCircle(getWidth()/2f,getHeight()/2f,Math.min(getWidth(),getHeight())*.41f,p);}
            c.save();c.translate(getWidth()/2f-12*f,getHeight()/2f-12*f);c.scale(f,f);
            p.setColor(tint);p.setStyle(Paint.Style.STROKE);p.setStrokeWidth(1.85f);
            switch(kind){
                case PLAY:path(c,true,7,5,18.5f,12,7,19);break;
                case PAUSE:p.setStrokeWidth(3.2f);c.drawLine(8,6,8,18,p);c.drawLine(16,6,16,18,p);break;
                case STOP:p.setStyle(Paint.Style.FILL);c.drawRoundRect(5,5,19,19,2,2,p);break;
                case CLOSE:c.drawLine(6,6,18,18,p);c.drawLine(6,18,18,6,p);break;
                case STAR:case BOOKMARK:path(c,kind==Icon.BOOKMARK,12,2.5f,15,8.5f,21.5f,9.5f,17,14,18,21,12,18,6,21,7,14,2.5f,9.5f,9,8.5f,12,2.5f);break;
                case LEFT:path(c,false,15,6,9,12,15,18);break;
                case RIGHT:path(c,false,9,6,15,12,9,18);break;
                case DOWN:path(c,false,6,9,12,15,18,9);break;
                case UP:path(c,false,6,15,12,9,18,15);break;
                case MORE:
                    p.setStyle(Paint.Style.FILL);
                    for(int i=5;i<22;i+=7)c.drawCircle(12,i,1.8f,p);
                    break;
                case BOTTOM:
                    path(c,false,5,12,12,19,19,12);c.drawLine(12,2,12,18,p);c.drawLine(4,23,20,23,p);break;
                case SORT:
                    path(c,false,2,16,6,20,10,16);c.drawLine(6,3,6,20,p);
                    path(c,false,14,8,18,4,22,8);c.drawLine(18,4,18,21,p);break;
                case FILE:
                    path(c,false,5,2,14,2,19,7,19,22,5,22,5,2);
                    path(c,false,14,2,14,7,19,7);
                    c.drawLine(9,13,9,15,p);c.drawLine(12,11,12,17,p);c.drawLine(15,13,15,15,p);break;
                case SEARCH:c.drawCircle(10,10,7,p);c.drawLine(15,15,21,21,p);break;
                case CALENDAR:
                    c.drawRoundRect(3,5,21,21,3,3,p);c.drawLine(3,10,21,10,p);
                    c.drawLine(7,2,7,7,p);c.drawLine(17,2,17,7,p);
                    c.drawLine(8,14,9,14,p);c.drawLine(14,14,15,14,p);c.drawLine(8,17,9,17,p);break;
                case REFRESH:c.drawArc(4,4,20,20,-15,275,false,p);path(c,false,20,3,20,9,14,9);c.drawArc(4,4,20,20,-90,65,false,p);break;
                case WAVE:
                    for(int i=0;i<5;i++){int d=10-4*Math.abs(i-2);c.drawLine(4+i*4,12-d,4+i*4,12+d,p);}break;
                case SPARK:
                    path(c,false,10,3,12.5f,9.5f,19,12,12.5f,14.5f,10,21,7.5f,14.5f,1,12,7.5f,9.5f,10,3);
                    c.drawLine(17,4,21,4,p);c.drawLine(19,2,19,6,p);break;
                case PEN:path(c,false,4,16,16,4,20,8,8,20,3,21,4,16);c.drawLine(14,6,18,10,p);break;
                case TRASH:
                    path(c,false,5,7,6,21,18,21,19,7);path(c,false,9,5,9,3,15,3,15,5);
                    c.drawLine(3,6,21,6,p);c.drawLine(10,10,10,17,p);c.drawLine(14,10,14,17,p);break;
                case PEOPLE:
                    c.drawCircle(9,8,4,p);c.drawArc(2,14,16,26,180,180,false,p);
                    c.drawArc(13,4,20,12,-90,180,false,p);c.drawArc(11,14,22,26,-86,86,false,p);break;
            }
            c.restore();
        }
    }
    Mark mark(Icon icon,int size,int color){return new Mark(icon,size,color);}
    Mark tool(Icon icon,String desc,int tint,Runnable action){
        Mark m=mark(icon,23,tint);m.setContentDescription(desc);
        click(m,Color.TRANSPARENT,24,action);return m;
    }
    LinearLayout toolRow(LinearLayout host,Icon icon,String title,String info,int color,Runnable run){
        LinearLayout r=add(host,row());
        r.setMinimumHeight(dp(56));pad(r,2,4,2,4);
        put(r,mark(icon,21,color),30,40);gap(r,6);
        put(r,label(title,16,color,false),FLEX,AUTO);
        if(info!=null&&!info.isEmpty()){
            TextView note=shortText(info,13,MUTED,false);note.setMaxWidth(dp(100));put(r,note,AUTO,AUTO);
        }
        put(r,mark(Icon.RIGHT,16,MUTED),23,36);click(r,0,12,run);return r;
    }

    void confirmRematch(LocalDate day,Runnable refresh){
        Sheet sheet=new Sheet("重新识别讲话人？");
        String scope=day==null?"全部日期":monthDay(day);
        note(sheet.box,"将按当前样本重新检查"+scope+"的录音，包括已有的自动匹配。证据不足时会撤销自动归属。");
        note(sheet.box,"保留手动更正和登记样本，跳过已排除、已隐藏和回收站内容。不会重新转写或上传音频。");
        TextView confirm=button(sheet.box,"确认重新识别"+scope,()->{});
        confirm.setOnClickListener(v->{
            enabled(v,false);
            a.api.post("members/rematch",DiaryRecords.Backfill.request(day==null?null:day.toString()),reply->{
                if(!sheet.isShowing())return;
                JSONObject job=reply.optJSONObject("backfill");
                String state=job==null?"":job.optString("state");
                String message="insufficient".equals(state)?"请先为启用的成员补足两条有效样本":
                        "idle".equals(state)?"请先添加并启用家庭成员":
                        reply.optBoolean("existing")?"已有识别任务在进行中":"已提交讲话人重识别任务";
                sheet.dismiss();a.notice(message);refresh.run();
            },why->{if(sheet.isShowing()){enabled(v,true);a.notice(why);}});
        });
        sheet.open();
    }

    /** Miniature real-audio envelope; if unavailable, draw a progress rail only. */
    final class Wave extends View {
        private final Paint paint=new Paint(Paint.ANTI_ALIAS_FLAG);
        private float[] peaks;
        private final int color,dim;
        private float progress;
        Wave(JSONArray values,boolean gold){
            super(a);
            color=gold?GOLD:GREEN;dim=gold?0xffcaa567:0xff98a9ef;
            bind(values);
            paint.setStrokeCap(Paint.Cap.ROUND);
        }
        void bind(JSONArray values){
            int length=values==null?0:Math.min(values.length(),100);
            if(peaks==null||peaks.length!=length)peaks=new float[length];
            for(int i=0;i<length;i++)peaks[i]=(float)Math.max(0,Math.min(1,values.optDouble(i,0)));
            progress=0;invalidate();
        }
        void setProgress(float f){if(f!=progress){progress=f;invalidate();}}
        protected void onDraw(Canvas c){
            float mid=getHeight()/2f,w=getWidth();
            int n=Math.min(peaks.length,getWidth()/dp(4));
            if(n<2){
                paint.setStrokeWidth(dp(3));paint.setColor(dim);c.drawLine(0,mid,w,mid,paint);
                if(progress>0){paint.setColor(color);c.drawLine(0,mid,w*progress,mid,paint);}
                return;
            }
            float stride=w/n;
            paint.setStrokeWidth(Math.min(dp(3),stride*.66f));
            for(int i=0;i<n;i++){
                float x=(i+.5f)*stride,h=dp(2)+dp(12)*peaks[i*peaks.length/n];
                paint.setColor(x<progress*w?color:dim);
                c.drawLine(x,mid-h,x,mid+h,paint);
            }
        }
    }

    final class Sheet extends Dialog {
        final LinearLayout box;
        Runnable closing, exiting, refreshed;
        Sheet(String title){
            super(a,android.R.style.Theme_Material_Light_Dialog_NoActionBar);
            requestWindowFeature(Window.FEATURE_NO_TITLE);
            ScrollView scroll=new ScrollView(a){
                @Override protected void onMeasure(int w,int h){
                    int max=(int)(a.getResources().getDisplayMetrics().heightPixels*.87f);
                    int bound=MeasureSpec.getMode(h)==MeasureSpec.UNSPECIFIED?max:Math.min(max,MeasureSpec.getSize(h));
                    super.onMeasure(w,MeasureSpec.makeMeasureSpec(bound,MeasureSpec.AT_MOST));
                }
            };
            box=col();pad(box,20,9,20,24);box.setFocusableInTouchMode(true);
            box.setFocusable(true);box.requestFocus();
            GradientDrawable bg=rounded(PAGE,0);float r=dp(24);
            bg.setCornerRadii(new float[]{r,r,r,r,0,0,0,0});scroll.setBackground(bg);
            scroll.setClipToOutline(true);
            scroll.addView(box,new ScrollView.LayoutParams(FILL,AUTO));
            LinearLayout.LayoutParams handle=new LinearLayout.LayoutParams(dp(38),dp(5));
            handle.gravity=Gravity.CENTER_HORIZONTAL;
            View thumb=new View(a);thumb.setBackground(rounded(0xffc3cec6,5));box.addView(thumb,handle);
            gap(box,4);
            LinearLayout bar=add(box,row());
            put(bar,label(title,20,INK,true),FLEX,AUTO);
            put(bar,tool(Icon.CLOSE,"关闭",MUTED,this::cancel),44,44);
            setContentView(scroll);
            Window w=getWindow();
            w.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            w.setGravity(Gravity.BOTTOM);w.setLayout(FILL,AUTO);
            w.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN|WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
            setCanceledOnTouchOutside(true);
            setOnDismissListener(d->{
                sheets.remove(this);
                if(closing!=null)closing.run();
            });
        }
        @Override public void cancel(){if(exiting!=null)exiting.run();else super.cancel();}
        void open(){
            if(a.isFinishing()||a.isDestroyed())return;
            sheets.add(this);show();
            getWindow().setLayout(Math.min(dp(590),a.getResources().getDisplayMetrics().widthPixels),AUTO);
        }
    }
    void dismissAll(){
        for(Sheet s:new ArrayList<>(sheets))s.dismiss();
        sheets.clear();
    }
}
