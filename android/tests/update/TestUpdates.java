package cn.family.voicediary;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.*;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Offline regression tests for the production DiaryUpdater and UpdateProvider.
 * All URLs are intercepted before any connection or DNS lookup. Synthetic
 * package bytes are deliberately NOT an APK and neither signer is a real key.
 */
public final class TestUpdates {
    static final String A="http://127.0.0.1:18776", B="http://127.0.0.2:18776";
    static final byte[] packageBytes=new byte[33303];
    static final AtomicReference<Throwable> crash=new AtomicReference<>();
    static String sum;
    static volatile Case current;
    static int passed,failed;
    static void require(boolean ok,String what){if(!ok)throw new AssertionError(what);}
    static void drained()throws Exception {
        Throwable t=crash.getAndSet(null);if(t!=null)throw new AssertionError(t);
    }
    static PackageInfo info(int code,String label,String signer){
        PackageInfo p=new PackageInfo();
        p.packageName="cn.family.voicediary";
        p.versionCode=code;p.versionName=label;
        Signature[] ids=new Signature[]{new Signature(signer)};
        if(Build.VERSION.SDK_INT>=28)p.signingInfo=new SigningInfo(ids);
        else p.signatures=ids;
        return p;
    }
    static class Download extends HttpURLConnection{
        final Case test;
        Download(URL url,Case t){super(url);test=t;}
        public void connect(){throw new AssertionError("no transport");}
        public void disconnect(){}
        public boolean usingProxy(){return false;}
        public int getResponseCode(){
            require(!getInstanceFollowRedirects(),"redirects enabled");
            require(!getUseCaches(),"stale cache allowed");
            require("identity".equals(getRequestProperty("Accept-Encoding")),"content encoding");
            require(getRequestProperty("Authorization")==null,"unexpected credential");
            return test.status;
        }
        public long getContentLengthLong(){return test.length;}
        public InputStream getInputStream(){
            test.reads++;
            return new ByteArrayInputStream(test.payload){
                public synchronized int read(byte[] bytes,int off,int n){
                    if(test.block && pos==0){
                        test.entered.countDown();
                        try{require(test.release.await(5,TimeUnit.SECONDS),"blocked download timed out");}
                        catch(InterruptedException e){throw new AssertionError(e);}
                    }
                    return super.read(bytes,off,n);
                }
            };
        }
    }
    static final class Guard extends URLStreamHandler {
        protected URLConnection openConnection(URL u){throw new AssertionError("missing NO_PROXY");}
        protected URLConnection openConnection(URL u,Proxy p){
            require(p==Proxy.NO_PROXY,"unexpected proxy");
            Case t=current;
            require((t.origin+"/download/android").equals(u.toExternalForm()),"unexpected endpoint "+u);
            t.downloads++;
            return new Download(u,t);
        }
    }
    static final class Case implements AutoCloseable {
        final MainActivity a;
        final DiaryUpdater updater;
        final Path cache,verified;
        final CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
        volatile int downloads,reads;
        volatile String origin=A;
        int status=200;
        long length=packageBytes.length;
        byte[] payload=packageBytes;
        boolean block;
        Case(int sdk)throws Exception{
            current=this;
            cache=Files.createTempDirectory(Paths.get("."),"fixture-");
            verified=cache.resolve("verified-update.apk");
            Build.VERSION.SDK_INT=sdk;
            ServerBook.book=new ServerBook(A);
            Transport.prefs=new Transport.Prefs();Transport.switching=false;
            RecorderService.running=false;AlertDialog.current=null;
            a=new MainActivity(cache.toFile());
            a.pm.installed=info(4,"0.3.0","fixture-cert");
            a.pm.archive=info(5,"0.3.1","fixture-cert");
            a.pm.expected=packageBytes;
            a.api.feed=new JSONObject().put("package",a.getPackageName()).put("version_name","0.3.1")
              .put("version_code",5).put("size",packageBytes.length).put("sha256",sum)
              .put("url","https://ignored.invalid/wrong.apk");
            updater=new DiaryUpdater(a);
        }
        void noInstall(){require(a.intents.isEmpty(),"unexpected activity");}
        void noDownload(){
            require(downloads==0&&!Files.exists(verified)&&AlertDialog.current==null,"unexpected download or dialog");
            noInstall();
        }
        void download(){
            updater.check(true);
            require(downloads==0,"download before confirmation");
            require(AlertDialog.current!=null&&"下载更新".equals(AlertDialog.current.positive),"missing download prompt");
            AlertDialog.current.confirm();
        }
        Runnable event()throws Exception{
            Runnable r=a.main.poll(5,TimeUnit.SECONDS);drained();require(r!=null,"no UI callback");return r;
        }
        void finish()throws Exception{
            event().run();drained();
            require(downloads==1,"wrong count");
            require(cache.toFile().listFiles((d,n)->n.startsWith("apk-")).length==0,"staging leak");
        }
        void accepted(int prior)throws Exception{
            require(a.intents.size()==prior+1,"installer not launched exactly once");
            Intent i=a.intents.get(prior);
            require(i.action.equals(Intent.ACTION_VIEW)&&UpdateProvider.APK.equals(i.data)
                &&i.mime.equals(UpdateProvider.MIME)&&i.clip.value.equals(i.data)
                &&i.flags==Intent.FLAG_GRANT_READ_URI_PERMISSION,"bad installer intent");
            require(Arrays.equals(Files.readAllBytes(verified),packageBytes),"verified file");
        }
        void rejected()throws Exception{
            download();finish();noInstall();
            require(!Files.exists(verified)&&AlertDialog.current==null,"failed package published");
            require(a.notes.get(a.notes.size()-1).contains("失败"),"failure not reported");
        }
        void switchServer(){
            Transport.switching=true;ServerBook.book=new ServerBook(B);updater.reset();Transport.switching=false;
        }
        void closeFiles()throws IOException{
            Files.deleteIfExists(verified);
            Files.delete(cache);
        }
        public void close()throws Exception{
            release.countDown();updater.close();drained();closeFiles();current=null;
        }
    }
    interface Scenario {void run(Case t)throws Exception;}
    static void check(int sdk,String title,Scenario test){
        try(Case t=new Case(sdk)){test.run(t);}
        catch(Throwable e){failed++;System.out.println("FAIL "+title+" "+e);return;}
        passed++;System.out.println("PASS "+title);
    }
    static void check(String title,Scenario test){check(35,title,test);}
    static void provider(Case t)throws Exception{
        UpdateProvider up=new UpdateProvider(); up.context=t.a;
        Uri uri=UpdateProvider.APK;
        require(up.onCreate()&&up.openFile(uri,"r").file.toPath().equals(t.verified),"wrong verified descriptor");
        MatrixCursor data=(MatrixCursor)up.query(uri,null,null,null,null);
        require(data.values.get(1).equals((long)packageBytes.length),"bad provider size");
        for(String mode:new String[]{"w","rw","wa"}){
            try{up.openFile(uri,mode);throw new AssertionError("writable descriptor");}
            catch(FileNotFoundException ok){}
        }
        try{up.openFile(Uri.parse("content://cn.family.voicediary.updates/other.apk"),"r");
            throw new AssertionError("unexpected file");}
        catch(FileNotFoundException ok){}
    }
    public static void main(String[] args)throws Exception{
        Thread.setDefaultUncaughtExceptionHandler((thread,error)->crash.set(error));
        URL.setURLStreamHandlerFactory(protocol->new Guard());
        new Random(371).nextBytes(packageBytes);
        sum=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(packageBytes));
        for(int v:new int[]{4,3}){
            check("no download for code "+v,t->{t.a.api.feed.put("version_code",v);t.updater.check(true);t.noDownload();});
        }
        check("manual cancellation",t->{t.updater.check(true);AlertDialog.current.dismiss();t.noDownload();});
        check("newer package and read-only provider",t->{t.download();t.finish();t.accepted(0);provider(t);});
        check(26,"Android 8 signer fallback",t->{t.download();t.finish();t.accepted(0);});
        check("manifest package mismatch",t->{t.a.api.feed.put("package","fake");t.updater.check(true);t.noDownload();});
        check("metadata outside 64 MiB",t->{t.a.api.feed.put("size",67108865);t.updater.check(true);t.noDownload();});
        check("HTTP size mismatch",t->{t.length++;t.rejected();require(t.reads==0,"should not consume");});
        check("truncated chunked body",t->{t.length=-1;t.payload=Arrays.copyOf(packageBytes,100);t.rejected();});
        check("oversized chunked body",t->{t.length=-1;t.payload=Arrays.copyOf(packageBytes,packageBytes.length+1);t.rejected();});
        check("checksum mismatch",t->{t.a.api.feed.put("sha256","0".repeat(64));t.rejected();require(t.a.pm.inspected==0,"parsed unverified file");});
        check("archive package mismatch",t->{t.a.pm.archive.packageName="fake.other";t.rejected();});
        check("archive version mismatch",t->{t.a.pm.archive.versionCode=3;t.rejected();});
        check("archive name mismatch",t->{t.a.pm.archive.versionName="1.0.0";t.rejected();});
        check("incorrect signer",t->{t.a.pm.archive=info(5,"0.3.1","other-fixture");t.rejected();});
        check(26,"Android 8 incorrect signer",t->{t.a.pm.archive=info(5,"0.3.1","other-fixture");t.rejected();});
        check("missing signer",t->{t.a.pm.archive.signingInfo=null;t.rejected();});
        check("HTTP redirect refused",t->{t.status=302;t.rejected();require(t.reads==0,"followed redirect");});
        check("unknown-source settings and return after grant",t->{
            t.a.pm.allowed=false;t.download();t.finish();t.noInstall();
            require(AlertDialog.current!=null&&"去设置".equals(AlertDialog.current.positive),"missing permission prompt");
            AlertDialog.current.confirm();
            require(t.a.intents.size()==1&&Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES.equals(t.a.intents.get(0).action)
                &&("package:"+t.a.getPackageName()).equals(t.a.intents.get(0).data.toString()),"wrong settings action");
            t.a.pm.allowed=true;t.updater.resume();t.updater.resume();t.accepted(1);
        });
        check("permission denied on return",t->{
            t.a.pm.allowed=false;t.download();t.finish();AlertDialog.current.confirm();t.updater.resume();t.updater.resume();
            require(t.a.intents.size()==1,"denial bypassed");
        });
        check("recording blocks manual download",t->{RecorderService.running=true;t.download();t.noDownload();});
        check("only metadata during recording",t->{Transport.prefs.daily=true;RecorderService.running=true;t.updater.resume();
            require(AlertDialog.current!=null,"new version must offer an update");AlertDialog.current.confirm();t.noDownload();require(t.a.api.checks==1,"metadata not checked while recording");});
        check("recording starts before installer",t->{t.download();Runnable ui=t.event();RecorderService.running=true;ui.run();t.noInstall();});
        check("switch discards late metadata",t->{t.a.api.defer=true;t.updater.check(true);t.switchServer();t.a.api.deliver();t.noDownload();});
        check("switch while in-flight",t->{
            t.block=true;t.download();require(t.entered.await(5,TimeUnit.SECONDS),"missing read");
            t.switchServer();t.release.countDown();t.finish();t.noInstall();require(!Files.exists(t.verified),"stale APK committed");
        });
        check("switch suppresses queued installer",t->{t.download();Runnable ui=t.event();t.switchServer();ui.run();t.noInstall();});
        check("switch invalidates pending permission request",t->{
            t.a.pm.allowed=false;t.download();t.finish();AlertDialog.current.confirm();t.switchServer();
            t.a.pm.allowed=true;t.updater.resume();require(t.a.intents.size()==1,"old permission result launched installer");
        });
        check("returns foreground with permission",t->{t.download();t.a.focus=false;t.finish();t.noInstall();t.a.focus=true;t.updater.resume();t.accepted(0);});
        check("returns foreground without permission still offers settings",t->{
            t.a.pm.allowed=false;t.download();t.a.focus=false;t.finish();t.noInstall();t.a.focus=true;t.updater.resume();
            require(AlertDialog.current!=null&&"去设置".equals(AlertDialog.current.positive),"permission dialog skipped");
            AlertDialog.current.confirm();
            t.a.pm.allowed=true;t.updater.resume();t.accepted(1);
        });
        check("daily checks on by default with manual override",t->{
            t.updater.resume();t.updater.resume();
            require(t.a.api.checks==1,"check daily once");require(AlertDialog.current!=null,"must offer manual download");AlertDialog.current.dismiss();t.noDownload();
            t.updater.check(true);
            require(t.a.api.checks==2,"manual check suppressed");require(AlertDialog.current!=null,"manual check must offer update");AlertDialog.current.dismiss();t.noDownload();
        });
        check("daily checks can be disabled",t->{
            Transport.prefs.daily=false;t.updater.resume();
            require(t.a.api.checks==0,"user disabled automatic check");t.noDownload();
        });
        check("daily checks deduplicated and scoped by server",t->{
            Transport.prefs.daily=true;t.a.api.feed.put("version_code",4);
            t.updater.resume();t.updater.resume();t.updater.reset();t.updater.resume();
            require(t.a.api.checks==1,"repeated daily check");
            t.switchServer();t.updater.resume();require(t.a.api.checks==2,"missing check on second server");
            t.noDownload();
        });
        check("settings grant while recording remains blocked",t->{
            t.a.pm.allowed=false;t.download();t.finish();AlertDialog.current.confirm();
            t.a.pm.allowed=true;RecorderService.running=true;t.updater.resume();
            require(t.a.intents.size()==1,"installer launched while recording");
        });
        check("only one in-flight check",t->{
            t.a.api.defer=true;t.updater.check(true);t.updater.check(true);
            require(t.a.api.checks==1,"overlapping checks");
            t.a.api.deliver();AlertDialog.current.dismiss();t.noDownload();
        });
        check("closed activity ignores queued installer",t->{
            t.download();Runnable ui=t.event();t.updater.close();ui.run();t.noInstall();
        });
        check("stale metadata has no effect during server transition",t->{
            t.a.api.defer=true;t.updater.check(true);Transport.switching=true;
            t.a.api.deliver();t.noDownload();
        });
        check("valid download without Content-Length",t->{
            t.length=-1;t.download();t.finish();t.accepted(0);
        });
        check("invalid digest format rejected before download",t->{
            t.a.api.feed.put("sha256","abc");t.updater.check(true);t.noDownload();
        });
        check("no installed signing certificates",t->{
            t.a.pm.installed.signingInfo=null;t.rejected();
        });
        System.out.println("Tests: "+passed+" passed, "+failed+" failed");
        if(failed>0)System.exit(1);
    }
}
