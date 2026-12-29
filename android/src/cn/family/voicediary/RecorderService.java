package cn.family.voicediary;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.os.*;
import java.io.*;
import java.util.concurrent.*;
import java.util.UUID;

public class RecorderService extends Service implements AudioEngine.Listener {
    static final String CHANNEL="listen", STOP="END", CANCEL="CANCEL";
    static volatile boolean running,writing,ending;
    static volatile int level;
    static volatile long levelSequence;
    static volatile long start;
    static volatile String mode="",problem="";
    private volatile AudioEngine engine;
    private PowerManager.WakeLock wake;
    private ScheduledFuture<?> periodic;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private final Runnable restart=this::begin;
    private int restarts;
    @Override public IBinder onBind(Intent i){return null;}
    @Override public void onCreate(){
        super.onCreate();
        NotificationChannel ch=new NotificationChannel(CHANNEL,"麦克风状态",NotificationManager.IMPORTANCE_LOW);
        ch.setShowBadge(false);
        getSystemService(NotificationManager.class).createNotificationChannel(ch);
    }
    private Notification notice(String msg) {
        Intent open=new Intent(this,MainActivity.class).putExtra("showRecorder", true)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent main=PendingIntent.getActivity(this,1,open,PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop=PendingIntent.getService(this,2,new Intent(this,RecorderService.class).setAction(STOP),PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this,CHANNEL).setSmallIcon(R.drawable.mic)
            .setContentTitle("拾音记 · 常驻收音中")
            .setContentText(msg).setContentIntent(main).setOngoing(true).setOnlyAlertOnce(true)
            .addAction(new Notification.Action.Builder(null,"停止录音",stop).build()).build();
    }
    @Override public int onStartCommand(Intent intent,int flags,int id){
        String action=intent==null?null:intent.getAction();
        if(STOP.equals(action)||CANCEL.equals(action)){
            if(running) finish();else stopSelf();
            return START_NOT_STICKY;
        }
        if(running)return START_NOT_STICKY;
        if(intent==null||Transport.switching||Transport.token(this).isEmpty()){stopSelf();return START_NOT_STICKY;}
        Notification n=notice("麦克风已开启，有声音时保存并上传");
        try{
            if(Build.VERSION.SDK_INT>=30)startForeground(413,n,ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            else startForeground(413,n);
        }catch(RuntimeException e){problem="系统没有允许启动录音，请确认权限后在前台重试";stopSelf();return START_NOT_STICKY;}
        start=SystemClock.elapsedRealtime();
        running=true;ending=false;problem="";mode="";restarts=0;
        Transport.pref(this).edit().putBoolean("interrupted",true).apply();
        wake=getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"voice:recording");
        wake.acquire();
        periodic=Transport.NET.scheduleWithFixedDelay(()->{
            Transport.flush(this);
            Transport.pulse(this,writing?"recording":"listening");
        },5,300,TimeUnit.SECONDS);
        begin();
        return START_NOT_STICKY;
    }
    private void begin(){
        if(!running||ending)return;
        if(!Transport.room(this)){problem="缓存或剩余空间不足，已停止。请恢复网络并补传";complete();return;}
        AudioEngine current=new AudioEngine(getFilesDir(),this);
        engine=current;
        new Thread(()->{
            String error="";
            try { current.run(); }
            catch(Exception ex){error="录音中断，请检查麦克风和可用空间";}
            final String result=error;
            handler.post(()->{
                if(engine!=current||!running)return;
                engine=null;
                if(!result.isEmpty()){
                    if(!ending&&Transport.room(this)&&restarts++<3){
                        problem="麦克风中断，正在重连";
                        handler.postDelayed(restart,5000L*restarts);return;
                    }
                    problem=result;
                }
                complete();
            });
        },"diary-voice").start();
    }
    private void finish(){
        ending=true;handler.removeCallbacks(restart);
        AudioEngine ae=engine;
        if(ae!=null)ae.stop(false);else complete();
    }
    private void complete(){
        if(!running)return;
        handler.removeCallbacks(restart);
        if(periodic!=null)periodic.cancel(false);
        if(wake!=null&&wake.isHeld())wake.release();
        level=0;writing=false;running=false;ending=false;
        Transport.pref(this).edit().putBoolean("interrupted",false).apply();
        String result=problem.isEmpty()?"stopped":"error";
        Transport.NET.execute(()->Transport.pulse(this,result));
        stopForeground(STOP_FOREGROUND_REMOVE);stopSelf();
    }
    @Override public void onDestroy(){
        handler.removeCallbacksAndMessages(null);
        if(engine!=null)engine.stop(false);
        if(periodic!=null)periodic.cancel(false);
        if(wake!=null&&wake.isHeld())wake.release();
        running=false;ending=false;writing=false;level=0;
        super.onDestroy();
    }
    @Override public void onMode(String active){mode=active;problem="";}
    @Override public void onLevel(int v,boolean w){level=v;writing=w;levelSequence++;}
    @Override public void onClip(File wav,long when,String active){
        File dir=Transport.queue(this);
        if(!dir.isDirectory()&&!dir.mkdirs())throw new IllegalStateException("无法建立待传目录");
        String prefix=when+"-"+active+"-continuous-";
        if(!wav.renameTo(new File(dir,prefix+UUID.randomUUID()+".wav")))throw new IllegalStateException("无法写入上传队列");
        Transport.kick(this,false);
        if(!Transport.room(this))throw new IllegalStateException("待传队列已满");
    }
}
