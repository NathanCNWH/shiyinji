package android.content;

import java.io.File;
import java.util.HashMap;
import java.util.Map;

public final class Context {
    public static final int MODE_PRIVATE = 0;
    private final File root;
    private final Map<String, SharedPreferences> settings = new HashMap<>();

    public Context(File root) {
        this.root = root;
        if (!getFilesDir().mkdirs() && !getFilesDir().isDirectory()) throw new AssertionError("files");
    }

    public Context getApplicationContext() { return this; }
    public File getFilesDir() { return new File(root, "files"); }
    public SharedPreferences getSharedPreferences(String name, int mode) {
        return settings.computeIfAbsent(name, key -> new SharedPreferences(new File(root, key + ".prefs")));
    }

    public <T> T getSystemService(Class<T> type) {
        try {
            return type.getDeclaredConstructor().newInstance();
        } catch (ReflectiveOperationException ex) {
            throw new AssertionError(ex);
        }
    }
}
