package android.os;
import java.util.concurrent.*;
public class Handler {
 public Handler(Looper l){}
 public static final BlockingQueue<Runnable> pending=new LinkedBlockingQueue<>();
 public boolean post(Runnable r){return pending.offer(r);}
}
