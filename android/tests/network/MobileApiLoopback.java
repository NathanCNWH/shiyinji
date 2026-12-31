package cn.family.voicediary;

import android.os.Handler;
import android.media.MediaPlayer;
import com.sun.net.httpserver.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import java.util.zip.*;
import java.io.*;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.net.*;
import org.json.JSONObject;

public class MobileApiLoopback {
 static final String PREFIX="/api/device/diary/";
 static int tests;
 static void check(boolean b,String label){if(!b)throw new AssertionError(label);}
 static void ok(String label){System.out.println("PASS "+(++tests)+" "+label);}
 static byte[] bytes(String s){return s.getBytes(StandardCharsets.UTF_8);}
 static byte[] zip(byte[] input)throws Exception{
  ByteArrayOutputStream out=new ByteArrayOutputStream();
  try(GZIPOutputStream gz=new GZIPOutputStream(out)){gz.write(input);}
  return out.toByteArray();
 }
 static byte[] audio(){
  ByteBuffer w=ByteBuffer.allocate(44+3200).order(ByteOrder.LITTLE_ENDIAN);
  w.put(bytes("RIFF")).putInt(3236).put(bytes("WAVEfmt ")).putInt(16);
  w.putShort((short)1).putShort((short)1).putInt(16000).putInt(32000).putShort((short)2).putShort((short)16);
  w.put(bytes("data")).putInt(3200);return w.array();
 }
 // Distinct, short marker for the response handed to the MediaPlayer stub.
 static byte[] mpegMarker(){return bytes("ID3 synthetic speech");}
 static class Backend implements AutoCloseable {
  final HttpServer http;
  final String url,credential;
  final AtomicInteger hits=new AtomicInteger(),redirects=new AtomicInteger(),uploads=new AtomicInteger();
  final CountDownLatch blocked=new CountDownLatch(1),unblock=new CountDownLatch(1);
  final CountDownLatch reading=new CountDownLatch(1),releaseAudio=new CountDownLatch(1);
  final AtomicInteger retries=new AtomicInteger();
  final AtomicInteger reruns=new AtomicInteger();
  volatile String audioPath;
  volatile Throwable fault;
  Backend(String c)throws Exception{
   credential=c;
   http=HttpServer.create(new InetSocketAddress("127.0.0.1",0),8);
   url="http://127.0.0.1:"+http.getAddress().getPort();
   Transport.allowed.add(url);
   http.createContext("/",this::serve);http.start();
  }
  public void close(){unblock.countDown();releaseAudio.countDown();http.stop(0);}
  void serve(HttpExchange e){
   hits.incrementAndGet();
   try(e){
    String route=e.getRequestURI().toString();
    check(route.startsWith(PREFIX),"diary path prefix");
    String p=route.substring(PREFIX.length());
    boolean sound=p.startsWith("audio/");
    if(sound)audioPath=p;
    Headers h=e.getRequestHeaders();
    check(("Bearer "+credential).equals(h.getFirst("Authorization")),"wrong synthetic bearer");
    check("1".equals(h.getFirst("X-Diary")),"X-Diary");
    String accept=!sound?"application/json":p.contains("format=mp3")?"audio/mpeg, audio/wav":"audio/wav";
    check(accept.equals(h.getFirst("Accept")),"accept");
    check((sound?"identity":"gzip").equals(h.getFirst("Accept-Encoding")),"compression");
    String post=new String(e.getRequestBody().readAllBytes(),StandardCharsets.UTF_8);
    if(e.getRequestMethod().equals("POST")){
     check(h.getFirst("Content-Type").equals("application/json; charset=utf-8"),"POST content type");
     check(Integer.parseInt(h.getFirst("Content-Length"))==bytes(post).length,"UTF-8 length");
    }else check(post.isEmpty(),"no GET body");
    int status=200;
    String body="{\"ok\":true}";
    boolean gzip=false, chunked=false;
    byte[] payload=null;
    switch(p){
     case "day?day=2026-12-29":
      body="{\"text\":\""+"声音".repeat(600000)+"\",\"start_ms\":1798521000000}";
      gzip=true;chunked=true;break;
      case "records?offset=20&limit=20&q=%E6%97%A9+%26+%2B":
       body="{\"paged\":true,\"total\":43,\"offset\":20}";gzip=true;break;
      case "old-records":status=403;body="{\"detail\":\"该操作需要在服务器上完成。\"}";break;
     case "line/45/text":
      uploads.incrementAndGet();
      JSONObject row=new JSONObject(post);
      check("早上好，家人！".equals(row.getString("text"))&&row.getInt("version")==5,"POST body");break;
     case "day/2026-12-30/rerun":
      check("POST".equals(e.getRequestMethod()),"rerun method");
      boolean retry=reruns.incrementAndGet()==2;
      JSONObject run=new JSONObject(post);
      check(run.length()==(retry?2:1)&&Boolean.TRUE.equals(run.get("confirm")),"confirm selected day");
      check(retry?Boolean.TRUE.equals(run.get("retry")):!run.has("retry"),"explicit retries only");
      body="{\"ok\":true,\"existing\":false,\"rerun\":{\"available\":true,\"state\":\"queued\",\"day\":\"2026-12-30\"}}";break;
     case "invalid-json":body="{";break;
     case "unauthorized":status=401;body="{}";break;
     case "conflict":status=409;gzip=true;body="{\"detail\":\"版本过期\"}";break;
     case "obsolete":status=404;body="{\"detail\":\"Not Found\"}";break;
     case "redirect":status=302;e.getResponseHeaders().add("Location",url+PREFIX+"destination");break;
     case "destination":redirects.incrementAndGet();break;
     case "blocked":blocked.countDown();unblock.await(5,TimeUnit.SECONDS);break;
     case "oversize":payload=zip(new byte[32*1024*1024+1]);e.getResponseHeaders().set("Content-Encoding","gzip");break;
     case "audio/line/1":case "audio/ab4/highlight":case "audio/ab4/clean":payload=audio();break;
     case "audio/line/1?enhance=1&format=mp3":case "audio/ab4/clean?enhance=1&format=mp3":
     case "audio/line/1?format=mp3":case "audio/ab4/clean?format=mp3":
     case "audio/ab4/highlight?format=mp3":payload=mpegMarker();chunked=true;break;
     case "audio/line/2?enhance=1&format=mp3":
      reading.countDown();releaseAudio.await(5,TimeUnit.SECONDS);payload=audio();break;
     case "audio/line/3?enhance=1&format=mp3":
      if(retries.incrementAndGet()==1){status=503;body="{\"detail\":\"稍后重试\"}";}else payload=audio();
      break;
     case "audio/line/4?enhance=1&format=mp3":payload=audio();break;
     case "audio/line/5?enhance=1&format=mp3":Thread.sleep(13000);payload=audio();break;
     case "audio/line/not-wav":sound=false;break;
     case "audio/line/short":payload=new byte[32];break;
     case "audio/line/oversize":payload=new byte[16*1024*1024+1];break;
     case "day":break;
     default:throw new AssertionError("unexpected route");
    }
    e.getResponseHeaders().set("Content-Type",!sound?"application/json":
            Arrays.equals(payload,mpegMarker())?"audio/mpeg":"audio/wav");
    if(payload==null)payload=bytes(body);
    if(gzip){payload=zip(payload);e.getResponseHeaders().set("Content-Encoding","gzip");}
    try{
     e.sendResponseHeaders(status,chunked?0:payload.length);
     e.getResponseBody().write(payload);
    }catch(IOException disconnected){
     if(!p.endsWith("oversize")&&!p.equals("blocked")&&!p.startsWith("audio/line/2?")
             &&!p.startsWith("audio/line/5?"))throw disconnected;
    }
   }catch(Throwable issue){fault=issue;}
  }
 }
 static class Reply {
   volatile int successes,failures,ended;
   volatile String error;
   volatile JSONObject data;
   void accept(JSONObject response){successes++;data=response;}
   void fail(String reason){failures++;error=reason;}
   void started(){successes++;}
   void end(){ended++;}
   void isError(String part){
      check(failures==1&&successes==0&&error.contains(part),"expected "+part+" but "+error);
   }
 }
 static void dispatch()throws Exception{
  Runnable r=Handler.pending.poll(10,TimeUnit.SECONDS);check(r!=null,"callback timeout");r.run();
 }
 static Reply get(MobileApi m,String path)throws Exception{
    Reply r=new Reply();m.get(path,r::accept,r::fail);for(int i=0;i<4&&r.successes+r.failures==0;i++)dispatch();return r;
 }
 static Reply play(MobileApi m,String path)throws Exception{
    Reply r=new Reply();m.play(path,r::started,r::end,r::fail);dispatch();return r;
 }
 static int cache(MainActivity a){return a.getCacheDir().listFiles((dir,n)->n.startsWith("listen-")).length;}
 public static void main(String[] args)throws Exception{
   Path root=Files.createTempDirectory(Paths.get("."),"isolated-").toAbsolutePath();
   Path cache=Files.createDirectories(root.resolve("cache"));
   Path stale=Files.write(cache.resolve("listen-old.tmp"),bytes("old"));
   Files.setLastModifiedTime(stale,java.nio.file.attribute.FileTime.fromMillis(1));
   Path unrelated=Files.write(cache.resolve("other.tmp"),bytes("unrelated"));
   Path queue=Files.write(root.resolve("fake-1.wav"),audio());
   MainActivity a=new MainActivity(root.toFile());
   try(Backend old=new Backend("fake-A");Backend next=new Backend("fake-B")){
    MobileApi m=new MobileApi(a);
    try {
     check(!Files.exists(stale)&&Files.exists(unrelated),"cache scope");
     get(m,"day").isError("连接日记服务器");check(old.hits.get()==0,"no route before pairing");
     ServerBook.current(a).activate(old.url,old.credential,new File[0],false);
     get(m,"../day").isError("无效");
     check(old.hits.get()==0,"no request on invalid path");
     ok("temporary-cache scope and no request without pairing or valid path");

     Reply large=get(m,"day?day=2026-12-29");
     check(large.successes==1&&large.data.getString("text").length()==1200000&&large.data.getLong("start_ms")==1798521000000L,"large JSON");
     ok("3.6 MB gzip chunked CJK JSON and 64-bit timestamp");
      Thread caller=Thread.currentThread();
      int before=old.hits.get();
      AtomicInteger parsed=new AtomicInteger();
      m.page("records?offset=20&limit=20&q=%E6%97%A9+%26+%2B","day",raw->{
        check(Thread.currentThread()!=caller,"projection must run off UI");
        return raw.getInt("total")-raw.getInt("offset");
      },count->{check(Thread.currentThread()==caller,"UI delivery");parsed.set(count);},
        message->{throw new AssertionError(message);});
      dispatch();check(parsed.get()==23&&old.hits.get()==before+1,"single paged request");
      for(String unavailable:new String[]{"obsolete","old-records"}){
        Reply fallback=new Reply();
        m.page(unavailable,"day",raw->raw,fallback::accept,fallback::fail);dispatch();
        check(fallback.successes==1&&fallback.data.getBoolean("ok"),"legacy fallback");
      }
      before=old.hits.get();
      Reply unpaired=new Reply();
      m.page("unauthorized","day",raw->raw,unpaired::accept,unpaired::fail);dispatch();
      unpaired.isError("配对");check(old.hits.get()==before+1,"must not fallback after 401");
      get(m,"records%2Fadmin?q=1").isError("无效");
      ok("UTF-8 query, background projection, legacy fallback only on missing API, path validation");
     Reply posted=new Reply();
     m.post("line/45/text",MobileApi.obj("text","早上好，家人！","version",5),posted::accept,posted::fail);
     dispatch();check(posted.successes==1&&old.uploads.get()==1,"POST once");ok("Bearer, X-Diary, exact URL and UTF-8 POST body");
     for(boolean retry:new boolean[]{false,true}){
      Reply run=new Reply();
      m.post(DiaryRecords.Rerun.path(java.time.LocalDate.of(2026,12,30)),
             DiaryRecords.Rerun.request(retry),run::accept,run::fail);
      dispatch();check(run.successes==1&&DiaryRecords.Rerun.active(run.data.getJSONObject("rerun")),"daily rerun request");
     }
     check(old.reruns.get()==2,"no duplicate rerun");ok("paired selected-day rerun and explicit failure retry");
     get(m,"conflict").isError("版本过期");get(m,"obsolete").isError("升级");get(m,"unauthorized").isError("配对");
     get(m,"invalid-json").isError("无法读取");
     ok("compressed 409, unpaired 401, older 404, malformed JSON");
     get(m,"redirect").isError("地址已变更");check(old.redirects.get()==0,"redirect not followed");ok("redirect rejected");
     get(m,"oversize").isError("超过单次");ok("32 MiB decompressed limit");
     Reply good=play(m,"audio/line/1");
     check("audio/line/1?enhance=1&format=mp3".equals(old.audioPath),"enhance sentences by default");
     check(good.successes==1&&cache(a)==0&&Arrays.equals(MediaPlayer.bytes,mpegMarker()),"MPEG transfer and cleanup");
     check(!m.speed(0)&&m.speed(1.5f)&&MediaPlayer.last.getPlaybackParams().speed==1.5f,"playback speed");
     check(m.positionMs()==32&&m.pause()&&m.seek(1234)&&m.positionMs()==1234&&m.resume(),"player state and seeking");MediaPlayer.last.finish();
     check(!m.seek(2),"released player must not seek");
     check(MediaPlayer.last.released&&m.positionMs()==-1&&good.ended==1,"completion");ok("MPEG handoff, cache cleanup, pause/resume and completion");
      Reply clip=play(m,"audio/ab4/clean");
      check("audio/ab4/clean?enhance=1&format=mp3".equals(old.audioPath),"enhance clean clip by default");
      check(clip.successes==1&&m.pause()&&m.resume()&&cache(a)==0,"clean clip playback");
      m.stop();check(MediaPlayer.last.released&&m.positionMs()==-1,"stop on collapse");
      ok("restored clip audio opens on demand and stops without retaining a file");
     Transport.enhance=false;
     for(String path:new String[]{"audio/line/1","audio/ab4/clean"}){
      check(play(m,path).successes==1&&(path+"?format=mp3").equals(old.audioPath),"disabled still requests MP3");
      MediaPlayer.last.finish();
     }
     Transport.enhance=true;
     check(play(m,"audio/ab4/highlight").successes==1&&"audio/ab4/highlight?format=mp3".equals(old.audioPath),
           "no enhancement on highlights");
     MediaPlayer.last.finish();
     check("audio/ab4/original".equals(MobileApi.playbackPath("audio/ab4/original",true)),"original unchanged");
     before=old.hits.get();
     play(m,"audio/line/1?enhance=1&other=1").isError("无效");
     play(m,"audio/ab4/highlight?enhance=1").isError("无效");
     check(old.hits.get()==before,"extra query never sent");
     ok("ordinary playback uses MP3, no boost on highlights, original unchanged, query restrictions");
     for(String path:new String[]{"audio/line/1","audio/ab4/highlight"}){
      Reply raw=new Reply();m.play(path,true,raw::started,raw::end,raw::fail);dispatch();
      check(path.equals(old.audioPath)&&raw.successes==1&&Arrays.equals(MediaPlayer.bytes,audio()),
            "exact previews use unmodified WAV");
      MediaPlayer.last.finish();
     }
     check(play(m,"audio/line/4").successes==1&&Arrays.equals(MediaPlayer.bytes,audio()),
           "existing server returns WAV when MP3 requested");
     MediaPlayer.last.finish();
     check(cache(a)==0&&Handler.delayed.isEmpty(),"no temporary files or timeout on completion");
     ok("WAV fallback and exact source previews with no boost or compression");
     MediaPlayer.holdPreparation=true;
     Reply stalled=play(m,"audio/line/1");
     MediaPlayer.holdPreparation=false;
     MediaPlayer preparing=MediaPlayer.last;
     check(stalled.successes==0&&Handler.delayed.size()==1,"preparing");
     Handler.delayed.remove().run();stalled.isError("超时");preparing.preparedNow();
     check(preparing.released&&!preparing.playing&&cache(a)==0,"stale prepared callback");
     ok("preparation timeout releases media and ignores late completion");
     Reply timedOut=new Reply();
     m.play("audio/line/5",timedOut::started,timedOut::end,timedOut::fail);
     Runnable timeout=Handler.pending.poll(17,TimeUnit.SECONDS);
     check(timeout!=null,"network timeout");timeout.run();
     timedOut.isError("超时");
     check(play(m,"audio/line/1").successes==1&&cache(a)==0,"fresh request after timeout");
     MediaPlayer.last.finish();
     ok("idle network read times out and a fresh request can play");
     play(m,"audio/line/3").isError("重试");
     check(play(m,"audio/line/3").successes==1&&old.retries.get()==2,"retry must use a fresh GET");
     MediaPlayer.last.finish();
     ok("retry after transient failure does not reuse audio");
     Reply slow=new Reply(),newer=new Reply();
     m.play("audio/line/2",slow::started,slow::end,slow::fail);
     check(old.reading.await(4,TimeUnit.SECONDS),"delay old line");
     m.play("audio/line/1",newer::started,newer::end,newer::fail);
     old.releaseAudio.countDown();
     for(int i=0;i<3&&newer.successes+newer.failures==0;i++)dispatch();
     check(newer.successes==1&&slow.successes+slow.failures+slow.ended==0,"only newest line starts");
     MediaPlayer replaced=MediaPlayer.last;
     Reply switched=play(m,"audio/ab4/clean");
     replaced.error();replaced.finish();
     check(switched.successes==1&&MediaPlayer.last.playing&&newer.ended+newer.failures==0&&cache(a)==0,
           "stale player must not affect clean track");
     MediaPlayer.last.finish();
     ok("rapid switching ignores delayed requests and replaced player events");
     play(m,"audio/line/not-wav").isError("可播放");play(m,"audio/line/short").isError("不完整");play(m,"audio/line/oversize").isError("超过单次");
     MediaPlayer.fail=true;play(m,"audio/ab4/highlight").isError("打开录音");MediaPlayer.fail=false;
     check(cache(a)==0,"failure cleanup");ok("content type, small/truncated and oversized audio, player failure cleanup");

     Reply staleAudio=new Reply();
     m.play("audio/line/1",staleAudio::started,staleAudio::end,staleAudio::fail);
     Runnable late=Handler.pending.poll(4,TimeUnit.SECONDS);check(late!=null&&cache(a)==1,"awaiting UI handoff");
     m.stop();late.run();check(staleAudio.successes+staleAudio.failures==0&&cache(a)==0,"stale track");ok("stale player callback suppressed, file removed");
     Reply staleJson=new Reply();m.get("day",staleJson::accept,staleJson::fail);
     Runnable staleEvent=Handler.pending.poll(4,TimeUnit.SECONDS);check(staleEvent!=null,"awaiting stale callback");
     Reply switchingAudio=new Reply();
     m.play("audio/line/1",switchingAudio::started,switchingAudio::end,switchingAudio::fail);
     Runnable oldTrack=Handler.pending.poll(4,TimeUnit.SECONDS);
     check(oldTrack!=null&&cache(a)==1,"delayed playback on old server");
     Reply delayed=new Reply();m.get("blocked",delayed::accept,delayed::fail);
     check(old.blocked.await(4,TimeUnit.SECONDS),"blocked request");
     ServerBook.current(a).activate(next.url,next.credential,new File[]{queue.toFile()},false);
     m.reset();staleEvent.run();oldTrack.run();
     check(cache(a)==0&&switchingAudio.successes+switchingAudio.failures==0,"old server audio suppressed on switch");
     check(staleJson.successes+staleJson.failures==0,"suppress stale UI result");
     old.unblock.countDown();
     check(get(m,"day").successes==1,"next backend");
     Thread.sleep(250);
     Runnable r;while((r=Handler.pending.poll())!=null)r.run();
     check(delayed.successes+delayed.failures==0,"no stale network result after switch");
     check(old.url.equals(ServerBook.current(a).owner(queue.toFile()))&&Arrays.equals(Files.readAllBytes(queue),audio()),"old queue retained");
     check(next.hits.get()==1,"nothing unexpectedly forwarded");ok("real ServerBook switch, queued/in-flight results ignored, pending WAV and old owner preserved");
     Reply aborted=new Reply();
     m.post("unauthorized",MobileApi.obj("x",1),aborted::accept,aborted::fail);
     dispatch();aborted.isError("配对");
     Reply rejected=new Reply();
     m.post("conflict",MobileApi.obj("text","冲突"),rejected::accept,rejected::fail);
     dispatch();rejected.isError("版本过期");
     ok("POST 401 and compressed 409");
     Reply playing=play(m,"audio/line/1");
     MediaPlayer.last.error();{
       check(playing.successes==1&&playing.failures==1&&MediaPlayer.last.released,"media error");
     }
     check(cache(a)==0,"media error cleanup");
     Reply closing=new Reply();
     m.play("audio/line/1",closing::started,closing::end,closing::fail);
     Runnable afterClose=Handler.pending.poll(4,TimeUnit.SECONDS);check(afterClose!=null&&cache(a)==1,"pending cache close");
     m.close();afterClose.run();
     check(closing.successes+closing.failures==0&&cache(a)==0,"late callback post-close cleanup");
     ok("media decode error and activity shutdown pending playback file cleanup");
     check(old.fault==null&&next.fault==null,"request assertion failure");
    }finally{
     m.close();
     if(old.fault!=null)old.fault.printStackTrace();
     if(next.fault!=null)next.fault.printStackTrace();
    }
   }
 }
}
