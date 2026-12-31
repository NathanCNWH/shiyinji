package cn.family.voicediary;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.view.MotionEvent;
import android.view.View;
import org.json.JSONArray;
import java.util.Locale;
import java.util.function.LongConsumer;

/** The density ribbon uses only the day's aggregate quarter-hour counts. */
final class DayRibbon extends View {
    private final float scale;
    private final LongConsumer jump;
    private final Paint ink=new Paint(Paint.ANTI_ALIAS_FLAG);
    private final int[] count=new int[96];
    private final boolean[] highlight=new boolean[96];
    private int first,last,largest,minute=-1;
    private long midnight;
    private boolean dragging;
    DayRibbon(Context context,LongConsumer consumer){
        super(context);
        scale=getResources().getDisplayMetrics().density;
        jump=consumer;
        ink.setTextAlign(Paint.Align.CENTER);
        ink.setStrokeCap(Paint.Cap.ROUND);
        setFocusable(true);
        setContentDescription("拖动时间轴定位原话");
    }
    void data(long day,JSONArray bins,JSONArray stars){
        if(day!=midnight)minute=0;
        midnight=day;first=96;last=-1;largest=1;
        for(int i=0;i<96;i++){
            count[i]=bins==null?0:bins.optInt(i);
            highlight[i]=stars!=null&&stars.optInt(i)>0;
            if(count[i]>0){
                first=Math.min(first,i);last=i;
                largest=Math.max(count[i],largest);
            }
        }
        setVisibility(last<0?GONE:VISIBLE);
        if(last<0)return;
        first=Math.max(0,first-2);last=Math.min(96,last+3);
        if(last-first<8){first=Math.max(0,last-8);last=Math.min(96,first+8);}
        invalidate();
    }
    void position(long time) {
        if(!dragging)update((int)((time-midnight)/60000));
    }
    private void update(int m){
        m=Math.min(1439,Math.max(0,m));
        if(m!=minute){minute=m;invalidate();}
    }
    @Override protected void onDraw(Canvas c){
        if(last<=first)return;
        float width=getWidth()/scale-4,step=width/(last-first),height=getHeight()/scale;
        c.save();c.scale(scale,scale);c.translate(2,0);
        ink.setStrokeWidth(Math.max(1.5f,Math.min(step*.52f,3f)));
        for(int i=first;i<last;i++){
            float x=(i-first+.5f)*step,h=(float)Math.sqrt((double)count[i]/largest);
            ink.setColor(highlight[i]?0xffe9aa47:0xffcbd4ea);
            c.drawLine(x,height-24,x,height-25-h*18,ink);
        }
        float x=Math.max(1,Math.min(width-1,(minute/15f-first)*step));
        ink.setColor(DiaryWidgets.GREEN);ink.setStrokeWidth(1.6f);
        c.drawLine(x,6,x,height-22,ink);c.drawCircle(x,6,3,ink);
        float stamp=Math.min(width-16,Math.max(16,x));
        ink.setTypeface(Typeface.DEFAULT_BOLD);ink.setTextSize(11.5f);
        c.drawText(String.format(Locale.ROOT,"%02d:%02d",minute/60,minute%60),stamp,height-6,ink);
        ink.setTypeface(Typeface.DEFAULT);ink.setColor(DiaryWidgets.MUTED);ink.setTextSize(10.5f);
        int stride=step*4>=34?4:step*8>=32?8:12;
        for(int i=first;i<last;i++)if(i%stride==0){
            float h=(i-first)*step;
            if(h>=7&&h<width-6&&Math.abs(h-stamp)>27)c.drawText(Integer.toString(i/4),h,height-7,ink);
        }
        c.restore();
    }
    @Override public boolean onTouchEvent(MotionEvent e){
        if(last<=first)return false;
        if(e.getActionMasked()==MotionEvent.ACTION_CANCEL){dragging=false;invalidate();return true;}
        dragging=true;
        float p=Math.max(0,Math.min(1,e.getX()/Math.max(1,getWidth())));
        update((int)((first+(last-first)*p)*15));
        if(e.getActionMasked()==MotionEvent.ACTION_UP){
            dragging=false;performClick();
        }
        return true;
    }
    @Override public boolean performClick(){
        super.performClick();jump.accept(midnight+minute*60000L);return true;
    }
}
