package cn.family.voicediary;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import org.json.JSONObject;
import java.io.File;
import java.util.*;
import java.util.concurrent.*;

final class MainActivity extends Context {
    final File cache;
    final PackageManager pm=new PackageManager();
    final List<Intent> intents=new ArrayList<>();
    final List<String> notes=new ArrayList<>();
    final BlockingQueue<Runnable> main=new LinkedBlockingQueue<>();
    final MobileApi api=new MobileApi();
    boolean focus=true;
    MainActivity(File cache){this.cache=cache;}
    public File getCacheDir(){return cache;}
    public String getPackageName(){return "cn.family.voicediary";}
    PackageManager getPackageManager(){return pm;}
    boolean isFinishing(){return false;}
    boolean isDestroyed(){return false;}
    boolean hasWindowFocus(){return focus;}
    void startActivity(Intent i){intents.add(i);}
    void runOnUiThread(Runnable r){main.add(r);}
    void notice(String msg){notes.add(msg);}
}
final class MobileApi {
    interface Result {void ok(JSONObject value)throws Exception;}
    interface Error {void fail(String message);}
    JSONObject feed;
    int checks;
    boolean defer;
    Result success;
    void get(String path,Result ok,Error fail){
        if(!"android/latest".equals(path))throw new AssertionError("unexpected feed");
        checks++;success=ok;
        if(!defer)deliver();
    }
    void deliver(){
        try{success.ok(feed);}catch(Exception e){throw new AssertionError(e);}
    }
}
final class RecorderService {static boolean running;}
final class ServerBook {
    static volatile ServerBook book;
    final String active;
    ServerBook(String server){active=server;}
    String credential(){return "mock-paired-only";}
    static ServerBook current(MainActivity c){return book;}
}
final class Transport {
    static volatile boolean switching;
    static Prefs prefs;
    static final class Prefs {
        Map<String,String> saved=new HashMap<>();
        Boolean daily;
        boolean getBoolean(String key,boolean fallback){return "checkDaily".equals(key)&&daily!=null?daily:fallback;}
        String getString(String key,String fallback){return saved.getOrDefault(key,fallback);}
        Prefs edit(){return this;}
        Prefs putString(String k,String v){saved.put(k,v);return this;}
        void apply(){}
    }
    static String token(MainActivity a){return "mock-paired-only";}
    static Prefs pref(MainActivity a){return prefs;}
    static String validate(String s){
        if(!s.equals("http://127.0.0.1:18776")&&!s.equals("http://127.0.0.2:18776"))throw new AssertionError("unrecognized origin");
        return s;
    }
}
