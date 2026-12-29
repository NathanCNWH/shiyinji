package cn.family.voicediary;

import android.app.AlertDialog;
import android.content.ClipData;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.Locale;

/** Check the currently paired server. The feed never supplies an arbitrary download URL. */
final class DiaryUpdater {
    private final MainActivity a;
    private final PackageInfo installed;
    private boolean busy, awaitingGrant;
    private String autoTried = "";
    private volatile boolean closed;
    private Release waiting;
    private AlertDialog prompt;
    private volatile HttpURLConnection connection;
    private static final int MAX_SIZE = 64 * 1024 * 1024;

    static final class Release {
        final int code, size;
        final String name, digest;
        final ServerBook server;
        Release(JSONObject data, ServerBook owner, String pkg) throws Exception {
            server = owner;
            code = data.getInt("version_code");
            name = data.getString("version_name");
            size = data.getInt("size");
            digest = data.getString("sha256");
            if (!pkg.equals(data.getString("package")) || !digest.matches("[0-9a-f]{64}")
                    || !name.matches("[0-9]{1,5}\\.[0-9]{1,5}\\.[0-9]{1,5}") || code < 1 || size < 1 || size > MAX_SIZE)
                throw new IllegalArgumentException("Invalid package metadata");
        }
    }

    DiaryUpdater(MainActivity owner) {
        a = owner;
        try { installed = a.getPackageManager().getPackageInfo(a.getPackageName(), flags()); }
        catch (PackageManager.NameNotFoundException e) { throw new IllegalStateException(e); }
        File cached = target();
        if (cached.isFile()) {
            PackageInfo pending = a.getPackageManager().getPackageArchiveInfo(cached.getAbsolutePath(), 0);
            if (pending == null || version(pending) <= version(installed)) cached.delete();
        }
    }

    private static int flags() {
        return Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
    }
    private static long version(PackageInfo p) {
        return Build.VERSION.SDK_INT >= 28 ? p.getLongVersionCode() : p.versionCode;
    }
    private static Signature[] signers(PackageInfo p) {
        return Build.VERSION.SDK_INT >= 28 ? (p.signingInfo == null ? null : p.signingInfo.getApkContentsSigners()) : p.signatures;
    }
    String label() { return installed.versionName; }
    private File target() { return new File(a.getCacheDir(), "verified-update.apk"); }
    private boolean live(ServerBook server) {
        return !closed && !a.isFinishing() && !a.isDestroyed() && !Transport.switching && ServerBook.current(a) == server;
    }

    void reset() {
        busy = false; autoTried = ""; awaitingGrant=false; waiting = null;
        if (prompt != null) { prompt.dismiss(); prompt = null; }
        HttpURLConnection c = connection;
        if (c != null) new Thread(c::disconnect, "update-stop").start();
    }
    void close() { closed = true; reset(); }

    void resume() {
        if (waiting != null) {
            Release item = waiting;
            waiting = null;
            if (!live(item.server)) return;
            boolean requested=awaitingGrant;
            awaitingGrant=false;
            if (!requested || a.getPackageManager().canRequestPackageInstalls()) launch(item);
            else a.notice("尚未允许安装，稍后可在设置里再检查。");
            return;
        }
        String today=LocalDate.now(ZoneOffset.ofHours(8)).toString();
        if (!busy && !today.equals(autoTried) && Transport.pref(a).getBoolean("checkDaily", true)
                && !Transport.token(a).isEmpty()) {
            autoTried=today;check(false);
        }
    }

    void check(boolean manual) {
        if (busy) { if (manual) a.notice("正在检查或下载更新"); return; }
        ServerBook server = ServerBook.current(a);
        if (!live(server) || server.active.isEmpty() || server.credential().isEmpty()) {
            if (manual) a.notice("请先连接服务器。");
            return;
        }
        String prefKey = "checked-update@" + server.active;
        String today = LocalDate.now(ZoneOffset.ofHours(8)).toString();
        if (!manual && today.equals(Transport.pref(a).getString(prefKey,""))) return;
        busy = true;
        if (manual) a.notice("正在检查更新…");
        a.api.get("android/latest", data -> {
            busy = false;
            if (!live(server)) return;
            Release item;
            try { item = new Release(data, server, a.getPackageName()); }
            catch (Exception e) { if (manual) a.notice("服务器的安装包信息无效。"); return; }
            Transport.pref(a).edit().putString(prefKey,today).apply();
            if (item.code <= version(installed)) {
                if (manual) a.notice("已是最新版本 " + label());
                return;
            }
            if (!a.hasWindowFocus() && !manual) return;
            String size = String.format(Locale.CHINA,"%.1f KB",item.size / 1024.0);
            prompt = new AlertDialog.Builder(a).setTitle("发现拾音记 " + item.name)
                .setMessage("当前版本 " + label() + "，新安装包 " + size
                    + "。将从当前服务器下载，原有配对和待传录音会保留。请先停止并保存正在进行的收音。")
                .setNegativeButton("稍后", null)
                .setPositiveButton("下载更新", (d,w) -> download(item)).show();
        }, why -> { busy = false; if (manual) a.notice(why); });
    }

    private void download(Release item) {
        if (busy || !live(item.server)) return;
        if (RecorderService.running) { a.notice("请先停止并保存当前录音，再检查更新。"); return; }
        busy = true;
        a.notice("正在下载并核对签名…");
        new Thread(() -> {
            File temp = null;
            HttpURLConnection c = null;
            boolean ok = false;
            try {
                temp = File.createTempFile("apk-", ".apk", a.getCacheDir());
                String base = Transport.validate(item.server.active);
                c = (HttpURLConnection)new URL(base+"/download/android").openConnection(Proxy.NO_PROXY);
                connection = c;
                c.setConnectTimeout(10000); c.setReadTimeout(35000); c.setUseCaches(false);
                c.setInstanceFollowRedirects(false);c.setRequestProperty("Accept-Encoding","identity");
                if (c.getResponseCode()!=200 || (c.getContentLengthLong()>=0 && c.getContentLengthLong()!=item.size))
                    throw new IllegalStateException();
                MessageDigest sha = MessageDigest.getInstance("SHA-256");
                try (InputStream in = c.getInputStream(); FileOutputStream out = new FileOutputStream(temp)) {
                    byte[] buf = new byte[16384]; int n, size = 0;
                    while ((n=in.read(buf))!=-1) {
                        if (n>item.size-size || !live(item.server)) throw new IllegalStateException();
                        out.write(buf,0,n); sha.update(buf,0,n); size+=n;
                    }
                    if (size!=item.size) throw new IllegalStateException();
                    out.getFD().sync();
                }
                StringBuilder hash = new StringBuilder();
                for (byte b:sha.digest()) hash.append(String.format(Locale.ROOT,"%02x",b & 255));
                if (!item.digest.equals(hash.toString())) throw new IllegalStateException();
                PackageInfo next = a.getPackageManager().getPackageArchiveInfo(temp.getAbsolutePath(),flags());
                if (next==null || !a.getPackageName().equals(next.packageName) || version(next)!=item.code ||
                        version(next)<=version(installed) || !item.name.equals(next.versionName)) throw new IllegalStateException();
                Signature[] signatures = signers(installed);
                if (signatures==null || signatures.length==0 || !Arrays.equals(signatures,signers(next))) throw new IllegalStateException();
                if (!live(item.server)) return;
                Files.move(temp.toPath(),target().toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
                ok = true;
            } catch (Exception ignored) {
                // Never hand incomplete or unverified content to the operating system.
            } finally {
                if (c!=null) c.disconnect();
                if (connection==c) connection=null;
                if (temp!=null) temp.delete();
                boolean verified=ok;
                a.runOnUiThread(()->{
                    if (!live(item.server)) return;
                    busy=false;
                    if (verified) launch(item);
                    else a.notice("下载或校验失败，请刷新版本后重试。原应用和数据未变。");
                });
            }
        },"diary-update").start();
    }

    private void launch(Release item) {
        if (!live(item.server) || !target().isFile()) return;
        if (RecorderService.running) { a.notice("请先停止收音再更新。"); return; }
        if (!a.hasWindowFocus()) { awaitingGrant=false; waiting=item; return; }
        try {
            if (!a.getPackageManager().canRequestPackageInstalls()) {
                prompt = new AlertDialog.Builder(a).setTitle("允许安装新版拾音记")
                    .setMessage("请在系统设置中允许拾音记安装应用，返回后继续确认安装。")
                    .setNegativeButton("取消",null).setPositiveButton("去设置",(d,w)->{
                        try {
                            awaitingGrant=true; waiting=item;
                            a.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                Uri.parse("package:"+a.getPackageName())));
                        } catch (RuntimeException e) { awaitingGrant=false; waiting=null; a.notice("请在系统设置中允许安装应用。"); }
                    }).show();
                return;
            }
            Intent intent = new Intent(Intent.ACTION_VIEW).setDataAndType(UpdateProvider.APK,UpdateProvider.MIME);
            intent.setClipData(ClipData.newRawUri("拾音记安装包",UpdateProvider.APK));
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            a.startActivity(intent);
        } catch (RuntimeException e) { a.notice("无法启动安装，请从日记网页手动下载。"); }
    }
}
