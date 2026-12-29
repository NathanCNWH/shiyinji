package android.content;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.Properties;

// This is a JVM test double for simple keys, not the Android storage format.
// Write changes to scratch so the next process must restore them from disk.
public final class SharedPreferences {
    private final File file;
    private final Properties values = new Properties();

    SharedPreferences(File file) {
        this.file = file;
        if (file.exists()) {
            try (FileInputStream in = new FileInputStream(file)) {
                values.load(in);
            } catch (IOException e) {
                throw new AssertionError(e);
            }
        }
    }

    public String getString(String key, String fallback) { return values.getProperty(key, fallback); }
    public long getLong(String key, long fallback) { return Long.parseLong(getString(key, "" + fallback)); }
    public boolean getBoolean(String key, boolean fallback) {
        return Boolean.parseBoolean(getString(key, "" + fallback));
    }
    public boolean contains(String key) { return values.containsKey(key); }
    public Editor edit() { return new Editor(); }

    public final class Editor {
        private final Properties next = new Properties();
        Editor() { next.putAll(values); }
        public Editor remove(String key) { next.remove(key); return this; }
        public Editor putString(String key, String value) {
            if (value == null) return remove(key);
            next.setProperty(key, value);
            return this;
        }
        public Editor putLong(String key, long value) { return putString(key, "" + value); }
        public Editor putBoolean(String key, boolean value) { return putString(key, "" + value); }

        public boolean commit() {
            values.clear();
            values.putAll(next);
            try (FileOutputStream out = new FileOutputStream(file)) {
                values.store(out, "offline test values");
                return true;
            } catch (IOException ex) {
                return false;
            }
        }
        public void apply() { if (!commit()) throw new AssertionError("Cannot persist test state"); }
    }
}
