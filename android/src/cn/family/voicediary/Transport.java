package cn.family.voicediary;

import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.BatteryManager;
import android.os.Build;

import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.net.URI;
import java.util.Arrays;
import java.util.Comparator;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;

final class Transport {
    static final ScheduledExecutorService NET = Executors.newSingleThreadScheduledExecutor();
    static final int JOB = 60117;
    static volatile int backlog, held;
    static volatile boolean busy, switching;
    static volatile String note = "", statusError = "";
    static volatile long retryAt;
    static long waitMs = 15000;
    static final String PREFIX = "^[0-9]+-(MIC|UNPROCESSED|VOICE_RECOGNITION)-(manual|continuous)-[a-z0-9-]+\\.wav$";
    static final long MAX = 512L * 1024 * 1024;

    static SharedPreferences pref(Context c) { return c.getSharedPreferences("diary", Context.MODE_PRIVATE); }
    static String host(Context c) { return ServerBook.current(c).active; }
    static String token(Context c) { return ServerBook.current(c).credential(); }
    static String[] saved(Context c) { return ServerBook.current(c).tokens.keySet().toArray(new String[0]); }
    static File queue(Context c) { return new File(c.getFilesDir(), "pending"); }

    // Per-destination acknowledgements from this phone. The previous global
    // "sent" time has no server information, so we cannot safely attribute it.
    private static long day(long when) { return (when + 8 * 3600000L) / 86400000L; }

    static long uploadedToday(Context c, long now) {
        return dailyCount(pref(c), host(c), now);
    }

    private static long dailyCount(SharedPreferences p, String host, long now) {
        return day(p.getLong(host + "/ack0", 0)) == day(now)
                ? p.getLong(host + "/count", 0) : 0;
    }

    static long uploadedAt(Context c, int index) {
        return pref(c).getLong(host(c) + "/ack" + index, 0);
    }

    static void recordUpload(Context c, String host, long now) {
        SharedPreferences p = pref(c);
        p.edit().putLong(host + "/count", dailyCount(p, host, now) + 1)
                .putLong(host + "/ack2", p.getLong(host + "/ack1", 0))
                .putLong(host + "/ack1", p.getLong(host + "/ack0", 0))
                .putLong(host + "/ack0", now)
                .apply();
    }

    private static File[] scan(Context c) {
        return queue(c).listFiles(f -> f.isFile() && f.getName().matches(PREFIX));
    }

    static File[] files(Context c) {
        File[] found = scan(c);
        return found == null ? new File[0] : found;
    }

    static File[] activeFiles(Context c) {
        return ServerBook.current(c).activeFiles(files(c));
    }

    private static File[] recount(Context c) {
        File[] all = files(c);
        File[] active = ServerBook.current(c).activeFiles(all);
        backlog = active.length;
        held = all.length - active.length;
        if (ServerBook.current(c).damaged) note = "无法读取服务器配置，已暂停上传。请保留应用数据。";
        return active;
    }

    static boolean room(Context c) {
        long n = 0;
        for (File f : files(c)) n += f.length();
        return n < MAX - 40L * 1024 * 1024 && c.getFilesDir().getUsableSpace() > 64L * 1024 * 1024;
    }

    static String validate(String input) throws IOException {
        final String help = "请使用日记网页生成的配对信息，地址应为 http://内网IP:18776。";
        URI uri;
        try { uri = URI.create(input.trim()); }
        catch (IllegalArgumentException ex) { throw new IOException(help); }
        String h = uri.getHost();
        if (h == null || uri.getRawUserInfo() != null || uri.getRawQuery() != null || uri.getRawFragment() != null ||
            !("".equals(uri.getPath()) || "/".equals(uri.getPath())) || !"http".equals(uri.getScheme()) ||
            !h.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}") || uri.getPort() != 18776)
            throw new IOException(help);
        String[] octets = h.split("\\.");
        for (String s : octets) {
            if (Integer.parseInt(s) > 255 || (s.length() > 1 && s.startsWith("0"))) throw new IOException(help);
        }
        int a = Integer.parseInt(octets[0]), d = Integer.parseInt(octets[1]);
        if (!(a == 10 || (a == 192 && d == 168) || (a == 172 && d >= 16 && d < 32)
                || (a == 100 && d >= 64 && d < 128)))
            throw new IOException("仅支持家庭内网和 Tailscale 内网地址。");
        return "http://" + h + ":18776";
    }

    static synchronized boolean reserve() {
        if (switching || RecorderService.running) return false;
        switching = true;
        return true;
    }

    static synchronized void release() { switching = false; }

    static final class Change {
        final ServerBook original;
        final String from, to;
        private final String code;
        private final Map<String,String> snapshot;
        final int count, resumeCount;
        final long bytes;

        Change(ServerBook previous, String target, String pin, File[] all) {
            original = previous;
            from = previous.active;
            to = target;
            code = pin;
            snapshot = inventory(all);
            long total = 0;
            int current = 0, resume = 0;
            for (File f : all) {
                String owner = previous.owner(f);
                if (owner.equals(from)) { current++; total += f.length(); }
                else if (owner.equals(to)) resume++;
            }
            count = current;
            bytes = total;
            resumeCount = resume;
        }

        private static Map<String,String> inventory(File[] entries) {
            Map<String,String> snapshot = new TreeMap<>();
            for (File f : entries) snapshot.put(f.getName(), f.length() + "/" + f.lastModified());
            return snapshot;
        }

        File[] verify(Context c) throws IOException {
            File[] actual = safeQueue(c);
            if (original != ServerBook.current(c) || !snapshot.equals(inventory(actual)))
                throw new IOException("配对或队列已有变化，请重新核对待传录音。");
            return actual;
        }
    }

    private static File[] safeQueue(Context c) throws IOException {
        if (RecorderService.running) throw new IOException("请先停止并保存当前录音，再切换服务器。");
        File[] all = scan(c);
        if (all == null && queue(c).exists())
            throw new IOException("无法读取录音队列，已取消切换。");
        return all == null ? new File[0] : all;
    }

    // Preview never performs network I/O. The UI keeps this exact immutable selection.
    static Change preview(Context c, String input) throws IOException {
        File[] all = safeQueue(c);
        ServerBook previous = ServerBook.current(c);
        if (previous.damaged || (previous.active.isEmpty() && all.length > 0))
            throw new IOException("无法确认待传录音所属服务器，已保留文件并停止切换。");
        String[] parts = input.trim().split("#", -1);
        if (parts.length > 2 || (parts.length == 2 && !parts[1].matches("[0-9]{8}")))
            throw new IOException("请从日记网页复制完整地址和 8 位配对码。");
        String base = validate(parts[0]);
        if (parts.length == 1 && !previous.tokens.containsKey(base))
            throw new IOException("首次连接这个地址，需要粘贴含 8 位配对码的完整信息。");
        return new Change(previous, base, parts.length == 1 ? null : parts[1], all);
    }

    // All pairing, upload and status calls run on NET in order. A changed queue
    // invalidates consent, including if a change occurs during the pair request.
    static void applyChange(Context c, Change change, boolean migrate) throws IOException {
        change.verify(c);
        String secret;
        try {
            if (change.code == null) {
                secret = change.original.tokens.get(change.to);
                if (secret == null) throw new IOException("该地址还未配对。");
                JSONObject state = statusBody(c, "stopped", change.resumeCount);
                request(change.to, "status", secret, state, null);
            } else {
                JSONObject body = new JSONObject().put("code", change.code)
                        .put("name", Build.MANUFACTURER + " " + Build.MODEL);
                Object token = request(change.to, "pair", "", body, null).opt("token");
                if (!(token instanceof String) || !((String) token).matches("[A-Za-z0-9_-]{30,128}"))
                    throw new IOException("服务器配对回执无效，请重新生成配对码。");
                secret = (String) token;
            }
        } catch (IOException e) {
            throw e;
        } catch (Exception e) {
            throw new IOException("配对响应异常，原配置和录音已保留。");
        }
        change.original.activate(change.to, secret, change.verify(c), migrate);
        retryAt = 0;
        waitMs = 15000;
        statusError = "";
        recount(c);
        note = backlog == 0 ? "已连接当前服务器" : "已切换，准备补传";
    }

    static JSONObject request(String base,String path,String key,JSONObject body,File file) throws Exception {
        return DiaryHttp.request(base,path,key,body,file);
    }

    static void schedule(Context c) {
        recount(c);
        if (backlog == 0 || token(c).isEmpty()) return;
        try {
            JobScheduler js = c.getSystemService(JobScheduler.class);
            if (js.getPendingJob(JOB) == null)
                js.schedule(new JobInfo.Builder(JOB,new ComponentName(c,TransferJob.class))
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setMinimumLatency(30000)
                    .setBackoffCriteria(30000,JobInfo.BACKOFF_POLICY_EXPONENTIAL).build());
        } catch (RuntimeException ex) {
            statusError = "系统未能安排后台补传，可在应用中重试。";
        }
    }

    static void kick(Context c, boolean force) {
        Context ctx = c.getApplicationContext();
        NET.execute(() -> {
            schedule(ctx);
            if (force) retryAt = 0;
            flush(ctx);
        });
    }

    private static void delay() {
        retryAt = System.currentTimeMillis() + waitMs;
        waitMs = Math.min(600000,waitMs*2);
    }

    static void flush(Context c) {
        File[] set = recount(c);
        if (switching || set.length == 0 || token(c).isEmpty() || System.currentTimeMillis() < retryAt) return;
        Arrays.sort(set,Comparator.comparing(File::getName));
        ServerBook target = ServerBook.current(c);
        busy = true;
        String failure = "";
        try {
            for (File file : set) {
                if (switching || target != ServerBook.current(c)) break;
                try {
                    JSONObject ack = request(target.active, "audio", target.credential(), null, file);
                    if (!Boolean.TRUE.equals(ack.opt("accepted")) || !(ack.opt("id") instanceof String)
                            || ack.optString("id").trim().isEmpty())
                        throw new IOException("服务器未确认接收，录音已保留。");
                    if (!file.delete()) {
                        failure = "服务器已接收，手机未能清理副本。";
                        continue;
                    }
                    recordUpload(c, target.active, System.currentTimeMillis());
                    retryAt = 0;
                    waitMs = 15000;
                    note = "上传完成 · 在日记中查看";
                    statusError = "";
                    backlog--;
                } catch (DiaryHttp.Failure e) {
                    failure = e.getMessage();
                    // An invalid individual recording must not hold up all later ones.
                    if (e.localFile || e.status == 413 || e.status == 422 || e.status == 400) continue;
                    if (e.status == 401) retryAt = System.currentTimeMillis()+300000;
                    break;
                } catch (Exception e) {
                    failure = "未能完成上传，原录音保留在手机。";
                    break;
                }
            }
        } finally {
            recount(c);
            if (!failure.isEmpty()) {
                note = failure;
                if (retryAt <= System.currentTimeMillis()) delay();
            }
            busy = false;
        }
    }

    private static JSONObject statusBody(Context c,String state,int pending) throws Exception {
        int power = c.getSystemService(BatteryManager.class)
                .getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
        return new JSONObject().put("state",state).put("mode",RecorderService.mode)
            .put("pending",pending).put("battery",power>=0 && power<=100 ? power : -1);
    }

    static void pulse(Context c, String state) {
        if (switching || token(c).isEmpty()) return;
        try {
            request(host(c),"status",token(c),statusBody(c,state,activeFiles(c).length),null);
            statusError = "";
        } catch (DiaryHttp.Failure e) {
            statusError = e.getMessage();
        } catch (Exception ex) {
            statusError = "未能发送设备状态，不影响本地录音。";
        }
    }
}
