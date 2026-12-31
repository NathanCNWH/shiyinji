package cn.family.voicediary;

import android.media.AudioAttributes;
import android.media.MediaPlayer;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.zip.GZIPInputStream;

/** Native diary client. Never touches the capture queue, never follows a redirect. */
final class MobileApi {
    static final String ENHANCE = "enhanceQuietPlayback";
    interface Result { void ok(JSONObject value) throws Exception; }
    interface Decode<T> { T read(JSONObject value) throws Exception; }
    interface Loaded<T> { void ok(T value) throws Exception; }
    interface Error { void fail(String reason); }
    private final MainActivity a;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private final ExecutorService pool=Executors.newFixedThreadPool(3);
    private final Set<HttpURLConnection> calls=ConcurrentHashMap.newKeySet();
    private volatile int generation,track;
    private HttpURLConnection audioCall;
    private volatile boolean closed;
    private MediaPlayer player;
    private Runnable prepareTimeout;
    private boolean ready;

    MobileApi(MainActivity activity) {
        a=activity;
        // Only dispose of cache entries from interrupted playbacks, never pending recordings.
        File[] cached=a.getCacheDir().listFiles((dir,name)->name.startsWith("listen-")&&name.endsWith(".tmp"));
        if(cached!=null) for(File f:cached) if(f.lastModified()<System.currentTimeMillis()-3600000L) f.delete();
    }

    static JSONObject obj(Object... args) {
        JSONObject out=new JSONObject();
        try {
            for(int i=0;i<args.length;i+=2) out.put((String)args[i],args[i+1]);
        }catch(Exception e){throw new IllegalArgumentException("无效的请求参数");}
        return out;
    }
    boolean enhanced(){return Transport.pref(a).getBoolean(ENHANCE,true);}

    // Only playback requests can opt in. Keep the logical track ID independent of volume.
    private static boolean canEnhance(String path){
        return path.matches("audio/(?:line/[0-9]+|[a-f0-9-]+/clean)");
    }
    static String playbackPath(String path,boolean enabled){
        if(canEnhance(path))return path+(enabled?"?enhance=1&format=mp3":"?format=mp3");
        if(path.matches("audio/[a-f0-9-]+/highlight"))return path+"?format=mp3";
        return path;
    }
    private boolean valid(int epoch,ServerBook book) {
        return !closed && !a.isDestroyed() && !a.isFinishing() && epoch==generation && ServerBook.current(a)==book;
    }
    private static class Problem extends IOException {
        Problem(String detail){super(detail);}
    }
    private static HttpURLConnection connect(ServerBook book,String path,boolean sound) throws IOException {
        if(book.active.isEmpty()||book.credential()==null||book.credential().isEmpty())
            throw new Problem("请先在设置中连接日记服务器。");
        String[] parts=path.split("\\?",2);
        if(sound&&parts.length==2&&!path.equals(playbackPath(parts[0],true))
                &&!path.equals(playbackPath(parts[0],false)))
            throw new Problem("回听地址无效。");
        if(!parts[0].matches("[a-zA-Z0-9_/.-]+")||parts[0].startsWith("/")||parts[0].contains("..")
                ||(parts.length==2&&!parts[1].matches("[a-zA-Z0-9_=%&+*.-]+")))
            throw new Problem("请求地址无效。");
        String host=Transport.validate(book.active);
        URL url=new URL(host+"/api/device/diary/"+path);
        HttpURLConnection c=(HttpURLConnection)url.openConnection(Proxy.NO_PROXY);
        c.setInstanceFollowRedirects(false);
        c.setConnectTimeout(10000);c.setReadTimeout(sound?12000:45000);c.setUseCaches(false);
        c.setRequestProperty("Authorization","Bearer "+book.credential());
        c.setRequestProperty("X-Diary","1");
        c.setRequestProperty("Accept-Encoding",sound?"identity":"gzip");
        c.setRequestProperty("Accept",!sound?"application/json":
                parts.length==2?"audio/mpeg, audio/wav":"audio/wav");
        return c;
    }

    private static void copy(InputStream in,OutputStream out,int max,
                             java.util.function.BooleanSupplier cancelled) throws IOException {
        byte[] buf=new byte[16384];int count=0,len;
        while(!cancelled.getAsBoolean()&&(len=in.read(buf))!=-1) {
            if(len>max-count)throw new Problem("数据超过单次读取限制，请缩小查询范围。");
            out.write(buf,0,len);count+=len;
        }
    }
    private static String body(HttpURLConnection c,boolean error) throws IOException {
        InputStream stream=error?c.getErrorStream():c.getInputStream();
        if(stream==null)return "";
        try(InputStream input="gzip".equalsIgnoreCase(c.getContentEncoding())?new GZIPInputStream(stream):stream;
            ByteArrayOutputStream out=new ByteArrayOutputStream()){
            copy(input,out,error?8192:32*1024*1024,()->false);
            return out.toString("UTF-8");
        }
    }
    private static void accepted(HttpURLConnection c) throws IOException {
        int status=c.getResponseCode();
        if(status==200)return;
        if(status==401)throw new Problem("本机配对已失效，请在设置里重新连接。待传录音会保留。");
        if(status>=300&&status<400)throw new Problem("服务器地址已变更，请在设置里核对。");
        if(status==404||status==405){
            try{
                String msg=new JSONObject(body(c,true)).optString("detail","");
                if(msg.length()>0&&msg.length()<150&&!msg.equals("Not Found")&&!msg.equals("Method Not Allowed"))
                    throw new Problem(msg);
            }catch(Problem ex){throw ex;}catch(Exception ignored){}
            throw new Problem("此服务器未提供该功能，请检查服务端是否已升级。");
        }
        if(status==400||status==403||status==409||status==410||status==422||status==503){
            String detail="";
            try{detail=new JSONObject(body(c,true)).optString("detail","");}catch(Exception ignored){}
            if(!detail.isEmpty()&&detail.length()<200&&!detail.startsWith("[")&&!detail.contains("://"))
                throw new Problem(detail);
        }
        throw new Problem("服务器未完成请求（"+status+"），请刷新核对。");
    }
    void get(String path,Result ok,Error error){request(path,null,null,v->v,ok::ok,error);}
    void post(String path,JSONObject data,Result ok,Error error){
        request(path,data==null?obj():data,null,v->v,ok::ok,error);
    }
    // Parse, group and sort on the network worker. The UI only receives a prepared page.
    <T> void page(String path,String legacy,Decode<T> decode,Loaded<T> ok,Error error){
        request(path,null,legacy,decode,ok,error);
    }
    private <T> void request(String path,JSONObject data,String legacy,Decode<T> decode,Loaded<T> ok,Error error){
        if(closed)return;
        final int epoch=generation;
        final ServerBook book=ServerBook.current(a);
        final byte[] payload=data==null?null:data.toString().getBytes(StandardCharsets.UTF_8);
        pool.execute(()->{
            HttpURLConnection c=null;
            try{
                if(!valid(epoch,book))return;
                c=connect(book,path,false);calls.add(c);
                if(!valid(epoch,book))return;
                if(payload!=null){
                    c.setRequestMethod("POST");c.setDoOutput(true);
                    c.setRequestProperty("Content-Type","application/json; charset=utf-8");
                    c.setFixedLengthStreamingMode(payload.length);
                    try(OutputStream o=c.getOutputStream()){o.write(payload);}
                }
                if(legacy!=null){
                    int code=c.getResponseCode();
                    // Earlier servers reject unknown device paths in the route allowlist.
                    if(code==404||code==403){
                        calls.remove(c);c.disconnect();
                        if(!valid(epoch,book))return;
                        c=connect(book,legacy,false);calls.add(c);
                        if(!valid(epoch,book))return;
                    }
                }
                accepted(c);
                T response=decode.read(new JSONObject(body(c,false)));
                ui.post(()->{
                    if(!valid(epoch,book))return;
                    try{ok.ok(response);}catch(Exception ex){error.fail("日记数据格式不完整，请刷新后再试。");}
                });
            }catch(Exception e){
                String why=e instanceof Problem?e.getMessage():payload==null?
                    "无法读取日记，请检查服务器地址和网络。":"未确认操作结果，请先刷新核对，避免重复提交。";
                ui.post(()->{if(valid(epoch,book))error.fail(why);});
            }finally{if(c!=null){calls.remove(c);c.disconnect();}}
        });
    }
    void play(String path,Runnable started,Runnable ended,Error error){
        play(path,false,started,ended,error);
    }
    // Verification previews must match the source used for enrollment or paid transcription.
    void play(String path,boolean exactWav,Runnable started,Runnable ended,Error error){
        stop();
        if(closed)return;
        int epoch=generation,request=track;
        String url=exactWav?path:playbackPath(path,enhanced());
        ServerBook book=ServerBook.current(a);
        pool.execute(()->{
            HttpURLConnection c=null;File tmp=null;
            try{
                if(!valid(epoch,book)||track!=request)return;
                if(path.contains("?"))throw new Problem("回听地址无效。");
                c=connect(book,url,true);calls.add(c);
                synchronized(this){
                    if(track!=request||closed)return;
                    audioCall=c;
                }
                if(!valid(epoch,book)||track!=request)return;
                accepted(c);
                if(!valid(epoch,book)||track!=request)return;
                String type=c.getContentType();
                type=type==null?"":type.split(";",2)[0].trim().toLowerCase(java.util.Locale.ROOT);
                boolean mp3=type.equals("audio/mpeg")&&!exactWav;
                if(!mp3&&!type.equals("audio/wav")&&!type.equals("audio/x-wav")&&!type.equals("audio/wave"))
                    throw new Problem("服务器未返回可播放的录音。");
                tmp=File.createTempFile("listen-",".tmp",a.getCacheDir());
                try(InputStream input=c.getInputStream();FileOutputStream out=new FileOutputStream(tmp)){
                    copy(input,out,16*1024*1024,()->track!=request);
                }
                if(!valid(epoch,book)||track!=request)return;
                if(tmp.length()<(mp3?4:44)||(c.getContentLengthLong()>=0&&tmp.length()!=c.getContentLengthLong()))
                    throw new Problem("音频数据不完整，请重试。");
                File audio=tmp;
                ui.post(()->{
                    try{
                        if(!valid(epoch,book)||track!=request)return;
                        MediaPlayer mp=new MediaPlayer();player=mp;
                        mp.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
                        try(FileInputStream file=new FileInputStream(audio)){mp.setDataSource(file.getFD());}
                        mp.setOnCompletionListener(v->{if(player==v&&track==request){stop();ended.run();}});
                        mp.setOnErrorListener((v,x,y)->{
                            if(player==v&&track==request){stop();error.fail("音频播放失败");}
                            return true;
                        });
                        mp.setOnPreparedListener(v->{
                            if(player!=v||track!=request)return;
                            if(!valid(epoch,book)){stop();return;}
                            cancelPrepareTimeout();
                            try{v.start();ready=true;started.run();}
                            catch(RuntimeException e){stop();error.fail("无法开始播放。");}
                        });
                        prepareTimeout=()->{
                            if(player==mp&&track==request&&!ready){
                                stop();error.fail("音频准备超时，请重试。");
                            }
                        };
                        ui.postDelayed(prepareTimeout,12000);
                        mp.prepareAsync();
                    }catch(Exception e){stop();error.fail("无法打开录音，请重试。");}
                    finally{audio.delete();}
                });
                tmp=null;
            }catch(Exception ex){
                String why=ex instanceof SocketTimeoutException?"回听加载超时，请检查家庭网络或 Tailscale 连接后重试。":
                        ex instanceof Problem?ex.getMessage():"音频下载失败，请检查网络后重试。";
                ui.post(()->{if(valid(epoch,book)&&track==request)error.fail(why);});
            }finally{
                if(tmp!=null)tmp.delete();
                if(c!=null){
                    synchronized(this){if(audioCall==c)audioCall=null;}
                    calls.remove(c);c.disconnect();
                }
            }
        });
    }
    boolean speed(float value){
        if(!ready||player==null||!(value>=.75f&&value<=2f))return false;
        try{player.setPlaybackParams(player.getPlaybackParams().setSpeed(value));return true;}
        catch(RuntimeException e){return false;}
    }
    boolean seek(int ms){
        if(!ready||player==null)return false;
        try{player.seekTo(Math.max(0,ms));return true;}catch(IllegalStateException e){return false;}
    }
    int positionMs(){try{return player!=null&&ready?player.getCurrentPosition():-1;}catch(Exception e){return -1;}}
    boolean pause(){try{if(ready&&player!=null&&player.isPlaying()){player.pause();return true;}}catch(Exception ignored){}return false;}
    boolean resume(){try{if(ready&&player!=null&&!player.isPlaying()){player.start();return true;}}catch(Exception ignored){}return false;}
    private void cancelPrepareTimeout(){
        if(prepareTimeout!=null){ui.removeCallbacks(prepareTimeout);prepareTimeout=null;}
    }
    void stop(){
        cancelPrepareTimeout();
        final HttpURLConnection c;
        synchronized(this){track++;c=audioCall;audioCall=null;}
        ready=false;
        if(c!=null&&!closed)pool.execute(c::disconnect);
        if(player!=null){player.release();player=null;}
    }
    void reset(){
        generation++;stop();
        if(!closed)for(HttpURLConnection c:calls)pool.execute(c::disconnect);
    }
    void close(){reset();closed=true;pool.shutdownNow();}
}
