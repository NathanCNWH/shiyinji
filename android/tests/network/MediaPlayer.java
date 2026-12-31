package android.media;
import java.io.*;
public class MediaPlayer {
 public interface OnPreparedListener {void onPrepared(MediaPlayer mp);}
 public interface OnCompletionListener {void onCompletion(MediaPlayer mp);}
 public interface OnErrorListener {boolean onError(MediaPlayer mp,int x,int y);}
 public static byte[] bytes;
 public static MediaPlayer last;
 public static boolean fail,holdPreparation;
 public static int players;
 public boolean released,playing;
 private OnPreparedListener prepared;
 private OnCompletionListener done;
 private OnErrorListener err;
 public MediaPlayer(){last=this;players++;}
 public void setAudioAttributes(AudioAttributes attr){}
 public void setOnCompletionListener(OnCompletionListener c){done=c;}
 public void setOnPreparedListener(OnPreparedListener c){prepared=c;}
 public void setOnErrorListener(OnErrorListener c){err=c;}
 public void setDataSource(FileDescriptor fd) throws Exception {
  if(fail)throw new IOException();
  try(FileInputStream stream=new FileInputStream(fd)){bytes=stream.readAllBytes();}
 }
 public void prepareAsync(){if(!holdPreparation)prepared.onPrepared(this);}
 public void preparedNow(){prepared.onPrepared(this);}
 public void finish(){done.onCompletion(this);}
 public void error(){err.onError(this,1,2);}
 public static class Params {public float speed=1f;public Params setSpeed(float v){speed=v;return this;}}
 private Params params=new Params();
 public Params getPlaybackParams(){return params;}
 public void setPlaybackParams(Params p){params=p;}
 private int position=32;
 public void seekTo(int millis){position=millis;}
 public int getCurrentPosition(){return position;}
 public void start(){playing=true;}
 public void pause(){playing=false;}
 public boolean isPlaying(){return playing;}
 public void release(){released=true;playing=false;}
}
