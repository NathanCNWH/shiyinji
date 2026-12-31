package android.os;
import java.util.concurrent.*;
public class Handler {
 public Handler(Looper l){}
 public static final BlockingQueue<Runnable> pending=new LinkedBlockingQueue<>();
 public static final BlockingQueue<Runnable> delayed=new LinkedBlockingQueue<>();
 public boolean post(Runnable r){return pending.offer(r);}
 public boolean postDelayed(Runnable r,long millis){return delayed.offer(r);}
 public void removeCallbacks(Runnable r){delayed.remove(r);pending.remove(r);}
}
