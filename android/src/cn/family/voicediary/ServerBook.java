package cn.family.voicediary;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * The legacy queue is never copied, renamed or cleared when pairing. A single atomic
 * record binds credentials, active destination and retained file names to each other.
 * New files belong to the active destination until the next explicit switch.
 */
final class ServerBook {
    private static final String FILE = "diary-servers.json";
    private static volatile ServerBook cache;

    private final File path;
    final String active;
    final Map<String, String> tokens;
    final Map<String, String> retained;
    final boolean damaged;

    private ServerBook(File file, String host, Map<String, String> tokens,
                       Map<String, String> retained, boolean damaged) {
        this.path = file;
        this.active = host;
        this.tokens = Collections.unmodifiableMap(tokens);
        this.retained = Collections.unmodifiableMap(retained);
        this.damaged = damaged;
    }

    static ServerBook current(Context c) {
        File path = new File(c.getFilesDir(), FILE);
        ServerBook current = cache;
        if (current != null && path.equals(current.path)) return current;
        return open(c, path);
    }

    private static synchronized ServerBook open(Context c, File path) {
        if (cache != null && path.equals(cache.path)) return cache;
        try {
            Map<String, String> tokens = new LinkedHashMap<>();
            Map<String, String> retained = new LinkedHashMap<>();
            String host;
            if (path.exists()) {
                JSONObject data = new JSONObject(new String(Files.readAllBytes(path.toPath()),
                                                            StandardCharsets.UTF_8));
                host = data.getString("active");
                JSONObject servers = data.getJSONObject("servers");
                for (Iterator<?> it = servers.keys(); it.hasNext();) {
                    String key = (String) it.next();
                    String token = servers.getString(key);
                    if (!Transport.validate(key).equals(key) || token.isEmpty()) throw new IOException();
                    tokens.put(key, token);
                }
                if (!tokens.containsKey(host)) throw new IOException();
                JSONObject pending = data.getJSONObject("retained");
                for (Iterator<?> it = pending.keys(); it.hasNext();) {
                    String name = (String) it.next();
                    String key = pending.getString(name);
                    if (!tokens.containsKey(key) || !name.matches(Transport.PREFIX)) throw new IOException();
                    retained.put(name, key);
                }
            } else {
                SharedPreferences old = Transport.pref(c);
                host = old.getString("base", "");
                String token = old.getString("credential", "");
                if (!host.isEmpty() && !token.isEmpty()) {
                    if (!Transport.validate(host).equals(host)) throw new IOException();
                    tokens.put(host, token);
                } else if (!host.isEmpty() || !token.isEmpty()) {
                    throw new IOException();
                }
            }
            cache = new ServerBook(path, host, tokens, retained, false);
        } catch (Exception e) {
            // Never guess that another server owns recordings when metadata is unreadable.
            cache = new ServerBook(path, "", new LinkedHashMap<>(), new LinkedHashMap<>(), true);
        }
        return cache;
    }

    String credential() {
        String s = tokens.get(active);
        return s == null ? "" : s;
    }

    String owner(File wav) {
        String value = retained.get(wav.getName());
        return value == null ? active : value;
    }

    File[] activeFiles(File[] all) {
        if (active.isEmpty() || damaged) return new File[0];
        if (retained.isEmpty()) return all;
        ArrayList<File> result = new ArrayList<>();
        for (File f : all) if (active.equals(owner(f))) result.add(f);
        return result.toArray(new File[0]);
    }

    void activate(String target, String token, File[] files, boolean migrate) throws IOException {
        if (damaged || (active.isEmpty() && files.length > 0))
            throw new IOException("待传录音归属不明，已停止切换。请保留应用数据。");
        Map<String, String> updated = new LinkedHashMap<>(tokens);
        updated.put(target, token);
        Map<String, String> held = new LinkedHashMap<>();
        for (File file : files) {
            String owner = owner(file);
            if (migrate && owner.equals(active)) owner = target;
            if (!owner.equals(target)) held.put(file.getName(), owner);
        }
        ServerBook next = new ServerBook(path, target, updated, held, false);
        File temp = new File(path.getParentFile(), FILE + ".part");
        try {
            JSONObject data = new JSONObject();
            data.put("active", target);
            data.put("servers", new JSONObject(updated));
            data.put("retained", new JSONObject(held));
            try (FileOutputStream out = new FileOutputStream(temp)) {
                out.write(data.toString().getBytes(StandardCharsets.UTF_8));
                out.getFD().sync();
            }
            Files.move(temp.toPath(), path.toPath(), StandardCopyOption.ATOMIC_MOVE,
                       StandardCopyOption.REPLACE_EXISTING);
            cache = next;
        } catch (Exception e) {
            temp.delete();
            throw new IOException("手机未能保存配对信息，仍使用原配置。请检查存储空间。");
        }
    }
}
