package cn.family.voicediary;
import android.app.job.*;

public class TransferJob extends JobService {
    private volatile boolean stopped;
    @Override public boolean onStartJob(JobParameters args) {
        stopped=false;
        Transport.NET.execute(()->{
            Transport.flush(getApplicationContext());
            if(!stopped)jobFinished(args,Transport.activeFiles(getApplicationContext()).length>0);
        });
        return true;
    }
    @Override public boolean onStopJob(JobParameters args) {stopped=true;return true;}
}
