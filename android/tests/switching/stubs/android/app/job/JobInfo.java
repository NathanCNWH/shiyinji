package android.app.job;
import android.content.ComponentName;
public final class JobInfo {
    public static final int NETWORK_TYPE_ANY = 1;
    public static final int BACKOFF_POLICY_EXPONENTIAL = 1;
    public static final class Builder {
        public Builder(int id, ComponentName name) {}
        public Builder setRequiredNetworkType(int type) { return this; }
        public Builder setMinimumLatency(long ms) { return this; }
        public Builder setBackoffCriteria(long ms, int policy) { return this; }
        public JobInfo build() { return new JobInfo(); }
    }
}
