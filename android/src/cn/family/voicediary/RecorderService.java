package cn.family.voicediary;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.os.*;
import java.io.*;
import java.util.concurrent.*;
import java.util.UUID;
import java.time.ZoneId;

public class RecorderService extends Service implements AudioEngine.Listener {
    static final String CHANNEL="listen", START="LISTEN", STOP="END", CANCEL="CANCEL";
    private static final String CHECK="cn.family.voicediary.SCHEDULE_CHECK";
    static volatile boolean running,writing,ending,paused;
    static volatile int level;
    static volatile long levelSequence;
    private static volatile long start,pauseStart;
    private static volatile String transition="";
    private SharedPreferences prefs;
    private PendingIntent checkAlarm;
    private final Runnable recheck=this::reconcile;
    private final SharedPreferences.OnSharedPreferenceChangeListener changes=(p,key)->{
        if(PauseSchedule.KEY.equals(key))reconcile();
    };
    private final BroadcastReceiver clockChanges=new BroadcastReceiver(){
        @Override public void onReceive(Context context,Intent intent){reconcile();}
    };
    static volatile String mode="",problem="";
    private volatile AudioEngine engine;
    private PowerManager.WakeLock wake;
    private ScheduledFuture<?> periodic;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private boolean reconnecting;
    private final Runnable restart=()->{reconnecting=false;reconcile();};
    private int restarts;
    static long elapsed(){
        return running?Math.max(0,(paused?pauseStart:SystemClock.elapsedRealtime())-start):0;
    }
    static PauseSchedule schedule(Context context){
        return PauseSchedule.decode(Transport.pref(context).getString(PauseSchedule.KEY,PauseSchedule.DEFAULT));
    }
    static String nextChange(){return transition;}
    static boolean precise(Context context){
        if(Build.VERSION.SDK_INT<31)return true;
        try{return context.getSystemService(AlarmManager.class).canScheduleExactAlarms();}
        catch(SecurityException denied){return false;}
    }
    static void recheckIfRunning(Context context){
        if(running&&!ending)
            context.sendBroadcast(new Intent(CHECK).setPackage(context.getPackageName()));
    }
    @Override public IBinder onBind(Intent i){return null;}
    @Override public void onCreate(){
        super.onCreate();
        NotificationChannel ch=new NotificationChannel(CHANNEL,"麦克风状态",NotificationManager.IMPORTANCE_LOW);
        ch.setShowBadge(false);
        getSystemService(NotificationManager.class).createNotificationChannel(ch);
        prefs=Transport.pref(this);
        prefs.registerOnSharedPreferenceChangeListener(changes);
        IntentFilter times=new IntentFilter(CHECK);
        times.addAction(Intent.ACTION_TIME_CHANGED);
        times.addAction(Intent.ACTION_TIMEZONE_CHANGED);
        times.addAction(Intent.ACTION_DATE_CHANGED);
        times.addAction(Intent.ACTION_SCREEN_ON);
        if(Build.VERSION.SDK_INT>=31)
            times.addAction(AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED);
        if(Build.VERSION.SDK_INT>=33)registerReceiver(clockChanges,times,Context.RECEIVER_NOT_EXPORTED);
        else registerReceiver(clockChanges,times);
        // Only the running service listens. An alarm cannot create a recorder after a manual stop.
        checkAlarm=PendingIntent.getBroadcast(this,3,new Intent(CHECK).setPackage(getPackageName()),PendingIntent.FLAG_IMMUTABLE);
    }
    private Notification notice(PauseSchedule.Phase phase) {
        String msg=phase.paused?"麦克风已关闭，待传录音继续上传":"有声音时保存并上传";
        if(!phase.transition.isEmpty())msg=phase.transition+" · "+msg;
        Intent open=new Intent(this,MainActivity.class).putExtra("showRecorder", true)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent main=PendingIntent.getActivity(this,1,open,PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop=PendingIntent.getService(this,2,new Intent(this,RecorderService.class).setAction(STOP),PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this,CHANNEL).setSmallIcon(R.drawable.mic)
            .setContentTitle(phase.paused?"拾音记 · 定时暂停":"拾音记 · 常驻收音中")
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
        if(!START.equals(action)||Transport.switching||Transport.token(this).isEmpty()){stopSelf();return START_NOT_STICKY;}
        Notification n=notice(schedule(this).at(System.currentTimeMillis(),ZoneId.systemDefault()));
        try{
            if(Build.VERSION.SDK_INT>=30)startForeground(413,n,ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            else startForeground(413,n);
        }catch(RuntimeException e){problem="系统没有允许启动录音，请确认权限后在前台重试";stopSelf();return START_NOT_STICKY;}
        start=SystemClock.elapsedRealtime();
        running=true;ending=false;paused=false;problem="";mode="";restarts=0;reconnecting=false;
        Transport.pref(this).edit().putBoolean("interrupted",true).apply();
        wake=getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"voice:recording");
        wake.setReferenceCounted(false);
        periodic=Transport.NET.scheduleWithFixedDelay(()->{
            Transport.flush(this);
            report();
        },5,300,TimeUnit.SECONDS);
        reconcile();
        return START_NOT_STICKY;
    }
    private void report(){
        if(running&&!ending)Transport.pulse(this,paused?"paused":writing?"recording":"listening");
    }
    private void keepAwake(boolean needed){
        if(wake==null||wake.isHeld()==needed)return;
        if(needed)wake.acquire();else wake.release();
    }
    private void wakeAt(AlarmManager alarms,long boundary){
        try{
            if(precise(this)){
                alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP,boundary,checkAlarm);
                return;
            }
        }catch(SecurityException ignored){
            // Access can change after the permission check. Keep ordinary recording available.
        }
        alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP,boundary,checkAlarm);
    }
    private void cancelSchedule(){
        handler.removeCallbacks(recheck);
        handler.removeCallbacks(restart);
        reconnecting=false;
        getSystemService(AlarmManager.class).cancel(checkAlarm);
    }
    private void reconcile(){
        if(!running||ending)return;
        long tick=SystemClock.elapsedRealtime(),wall=System.currentTimeMillis();
        PauseSchedule.Phase phase=schedule(this).at(wall,ZoneId.systemDefault());
        boolean changed=paused!=phase.paused;
        if(changed){
            if(phase.paused)pauseStart=tick;
            else start+=tick-pauseStart;
            paused=phase.paused;
            restarts=0;
            problem="";
        }
        transition=phase.transition;
        if(paused){
            handler.removeCallbacks(restart);
            reconnecting=false;
            if(engine!=null)engine.schedule(tick,tick);
            level=0;writing=false;mode="";
        }else if(engine!=null){
            engine.schedule(tick,phase.cutoff(wall,tick));
        }
        handler.removeCallbacks(recheck);
        AlarmManager alarms=getSystemService(AlarmManager.class);
        alarms.cancel(checkAlarm);
        if(phase.next!=Long.MAX_VALUE){
            // Monotonic handler for ordinary use, RTC wakeup as a fallback during device idle.
            handler.postDelayed(recheck,Math.max(1,phase.next-System.currentTimeMillis()));
            wakeAt(alarms,phase.next);
        }
        // During pause keep the lock only until the last WAV has finished publishing.
        // A full-day pause has no alarm; settings and clock broadcasts still reach this service.
        keepAwake(!paused||engine!=null);
        getSystemService(NotificationManager.class).notify(413,notice(phase));
        if(changed)Transport.NET.execute(this::report);
        if(!paused&&engine==null&&!reconnecting)begin(phase.cutoff(wall,tick));
    }
    private void begin(long cutoff){
        if(!Transport.room(this)){problem="缓存或剩余空间不足，已停止。请恢复网络并补传";complete();return;}
        if(SystemClock.elapsedRealtime()>=cutoff){handler.post(recheck);return;}
        AudioEngine current=new AudioEngine(getFilesDir(),this,cutoff);
        engine=current;
        new Thread(()->{
            String error="";
            try { current.run(); }
            catch(Exception ex){error="录音中断，请检查麦克风和可用空间";}
            final String result=error;
            handler.post(()->{
                if(engine!=current||!running)return;
                engine=null;
                if(ending){if(!result.isEmpty())problem=result;complete();return;}
                // Never overlap engines. The schedule may have changed again while the WAV finished.
                if(result.isEmpty()){reconcile();return;}
                if(paused){problem=result;reconcile();return;}
                if(Transport.room(this)&&restarts++<3){
                    reconnecting=true;
                    problem="麦克风中断，正在重连";
                    handler.postDelayed(restart,5000L*restarts);return;
                }
                problem=result;
                complete();
            });
        },"diary-voice").start();
    }
    private void finish(){
        ending=true;cancelSchedule();
        AudioEngine ae=engine;
        if(ae!=null)ae.stop(false);else complete();
    }
    private void complete(){
        if(!running)return;
        cancelSchedule();
        if(periodic!=null)periodic.cancel(false);
        keepAwake(false);
        level=0;writing=false;running=false;ending=false;paused=false;transition="";
        Transport.pref(this).edit().putBoolean("interrupted",false).apply();
        String result=problem.isEmpty()?"stopped":"error";
        Transport.NET.execute(()->Transport.pulse(this,result));
        stopForeground(STOP_FOREGROUND_REMOVE);stopSelf();
    }
    @Override public void onDestroy(){
        prefs.unregisterOnSharedPreferenceChangeListener(changes);
        unregisterReceiver(clockChanges);
        cancelSchedule();
        handler.removeCallbacksAndMessages(null);
        AudioEngine current=engine;
        engine=null;
        if(current!=null)current.stop(false);
        if(periodic!=null)periodic.cancel(false);
        keepAwake(false);
        running=false;ending=false;writing=false;paused=false;transition="";level=0;
        super.onDestroy();
    }
    @Override public void onMode(String active){if(running&&!paused){mode=active;problem="";}}
    @Override public void onLevel(int v,boolean w){if(running&&!paused){level=v;writing=w;levelSequence++;}}
    @Override public void onClip(File wav,long when,String active){
        File dir=Transport.queue(this);
        if(!dir.isDirectory()&&!dir.mkdirs())throw new IllegalStateException("无法建立待传目录");
        String prefix=when+"-"+active+"-continuous-";
        if(!wav.renameTo(new File(dir,prefix+UUID.randomUUID()+".wav")))throw new IllegalStateException("无法写入上传队列");
        Transport.kick(this,false);
        if(!Transport.room(this))throw new IllegalStateException("待传队列已满");
    }
}
