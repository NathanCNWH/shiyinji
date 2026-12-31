package cn.family.voicediary;
import android.content.*;
import java.io.*;
import java.util.*;
final class MainActivity extends Context {
 private final File dir;
 MainActivity(File root){dir=root;}
 boolean isDestroyed(){return false;}
 boolean isFinishing(){return false;}
 public File getFilesDir(){return dir;}
 File getCacheDir(){return new File(dir,"cache");}
}
final class Transport {
 static final Set<String> allowed=new HashSet<>();
 static String PREFIX="fake-[0-9]+[.]wav";
 static String validate(String url)throws IOException{
  if(!allowed.contains(url)||!url.startsWith("http://127.0.0.1:"))throw new IOException("Only test servers allowed");
  return url;
 }
 static Boolean enhance;
 static SharedPreferences pref(Context c){
  return new SharedPreferences(){
   public String getString(String key,String fallback){return fallback;}
   public boolean getBoolean(String key,boolean fallback){
    return MobileApi.ENHANCE.equals(key)&&enhance!=null ? enhance : fallback;
   }
  };
 }
}
