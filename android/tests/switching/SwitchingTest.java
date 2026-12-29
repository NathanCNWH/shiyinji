package cn.family.voicediary;

import android.content.Context;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.Instant;
import java.util.Arrays;
import java.util.List;

import static cn.family.voicediary.OfflineServers.*;

/** Uses the actual Transport, DiaryHttp, ServerBook and PcmRecorder. No Android runtime. */
public final class SwitchingTest {
    private static final String PAIR = NEW + "#" + PIN;
    private static final long T = 1700000000123L;
    private final File scratch;
    private final OfflineServers servers;

    SwitchingTest(File scratch) {
        this.scratch = scratch;
        servers = new OfflineServers(scratch);
    }

    private Context phone(String caseName) {
        Transport.retryAt = 0;
        Transport.waitMs = 15000;
        Transport.note = "";
        return new Context(new File(scratch, caseName));
    }

    private Context legacy(String caseName) {
        Context c = phone(caseName);
        check(c.getSharedPreferences("diary", Context.MODE_PRIVATE).edit()
                .putString("base", OLD).putString("credential", OLD_TOKEN).commit(), "seed old pairing");
        check(new File(c.getFilesDir(), "pending").mkdir(), "seed old queue");
        return c;
    }

    private static File pending(Context c, long start) {
        return new File(c.getFilesDir(), "pending/" + start + "-MIC-manual-abcd1234.wav");
    }

    private static File record(Context c, long start) throws IOException {
        File target = pending(c, start);
        PcmRecorder pcm = new PcmRecorder(c.getFilesDir(), false, start, (file, epoch) -> {
            check(epoch == start && !target.exists() && file.renameTo(target), "save old-format recording");
        });
        short[] samples = new short[16000];
        samples[0] = (short) start;
        samples[15999] = -123;
        pcm.append(samples, samples.length);
        pcm.finish(false);
        check(target.length() == 32044, "unexpected fixture length");
        return target;
    }

    private static void active(Context c, String server, int active, int held) {
        check(Transport.host(c).equals(server), "unexpected server");
        check(Transport.token(c).equals(OLD.equals(server) ? OLD_TOKEN : NEW_TOKEN), "wrong active key");
        check(Transport.activeFiles(c).length == active, "wrong active count");
        check(Transport.files(c).length == active + held, "wrong total count");
        check(Arrays.asList(Transport.saved(c)).contains(server), "active server missing from saved list");
    }

    private static void same(File data, byte[] original) throws IOException {
        check(Arrays.equals(Files.readAllBytes(data.toPath()), original), "WAV was modified");
    }

    private interface Action { void run() throws IOException; }
    private static void denied(Action operation) {
        try {
            operation.run();
            throw new AssertionError("Unsafe change should have been rejected");
        } catch (IOException expected) {
            String message = expected.getMessage();
            check(message != null && !message.isEmpty(), "failure has no explanation");
            redacted(message);
        }
    }

    private static void redacted(String message) {
        for (String secret : new String[]{OLD_TOKEN, NEW_TOKEN, PIN, "private-error-detail"}) {
            check(!message.contains(secret), "sensitive information in diagnostics");
        }
    }

    private void cancelAndFailures() throws Exception {
        Context c = legacy("cancel");
        File file = record(c, T);
        byte[] wav = Files.readAllBytes(file.toPath());
        active(c, OLD, 1, 0);
        int initial = servers.opens;
        check(Transport.reserve() && !Transport.reserve(), "switch not reserved exclusively");
        Transport.Change preview = Transport.preview(c, PAIR);
        check(OLD.equals(preview.from) && NEW.equals(preview.to), "confirmation addresses");
        check(preview.count == 1 && preview.bytes == wav.length && preview.resumeCount == 0,
                "confirmation counts");
        Transport.flush(c);
        Transport.release(); // cancel
        denied(() -> Transport.preview(c, NEW));
        denied(() -> Transport.preview(c, NEW + "#1234"));
        denied(() -> Transport.preview(c, "http://203.0.113.1:18776#" + PIN));
        RecorderService.running = true;
        check(!Transport.reserve(), "switch during capture");
        denied(() -> Transport.preview(c, PAIR));
        denied(() -> Transport.applyChange(c, preview, true));
        RecorderService.running = false;
        check(servers.opens == initial, "preview, cancellation or input validation accessed network");
        denied(() -> Transport.applyChange(c, Transport.preview(c, NEW + "#99999999"), true));
        servers.unreachable = true;
        denied(() -> Transport.applyChange(c, Transport.preview(c, PAIR), true));
        servers.unreachable = false;
        servers.invalidToken = true;
        denied(() -> Transport.applyChange(c, Transport.preview(c, PAIR), true));
        servers.invalidToken = false;
        check(new File(c.getFilesDir(), "diary-servers.json.part").mkdir(), "simulate disk error");
        denied(() -> Transport.applyChange(c, Transport.preview(c, PAIR), true));
        active(c, OLD, 1, 0);
        check(Transport.saved(c).length == 1 && servers.uploads == 0, "failed change leaked data");
        same(file, wav);
        System.out.println("PASS preview, cancellation, capture guard, pairing failures and failed disk commit");
    }

    private void staleQueue() throws Exception {
        Context c = legacy("race");
        File first = record(c, T + 1);
        Transport.Change before = Transport.preview(c, PAIR);
        check(first.renameTo(pending(c, T + 2)), "replace a pending file with same size");
        int initial = servers.opens;
        denied(() -> Transport.applyChange(c, before, true));
        check(servers.opens == initial, "stale queue contacted server");
        servers.whenPaired = () -> {
            try { record(c, T + 3); }
            catch (IOException ex) { throw new AssertionError(ex); }
        };
        denied(() -> Transport.applyChange(c, Transport.preview(c, PAIR), true));
        servers.whenPaired = null;
        active(c, OLD, 2, 0);
        check(servers.uploads == 0, "stale consent applied");
        System.out.println("PASS queue mutation before and during pairing");
    }

    private void retain() throws Exception {
        Context c = legacy("retain");
        File old = record(c, T + 10);
        byte[] bytes = Files.readAllBytes(old.toPath());
        Transport.Change selection = Transport.preview(c, PAIR);
        Transport.applyChange(c, selection, false);
        denied(() -> Transport.applyChange(c, selection, true));
        active(c, NEW, 0, 1);
        Transport.flush(c);
        check(Transport.held == 1 && Transport.backlog == 0 && servers.uploads == 0, "held clip uploaded");
        same(old, bytes);
        record(c, T + 11);
        active(c, NEW, 1, 1);
        Transport.Change back = Transport.preview(c, OLD);
        check(back.count == 1 && back.resumeCount == 1 && back.bytes == 32044, "mixed queue preview");
        servers.rejectStatus = true;
        denied(() -> Transport.applyChange(c, back, false));
        servers.rejectStatus = false;
        servers.overrideStatus = "{\"ok\":\"true\"}";
        denied(() -> Transport.applyChange(c, back, false));
        servers.overrideStatus = null;
        active(c, NEW, 1, 1);
        System.out.println("PASS switch only, distinct owners, rejected saved credential");
    }

    private void migrate() throws Exception {
        Context c = legacy("move");
        File file = record(c, T + 20);
        byte[] bytes = Files.readAllBytes(file.toPath());
        int before = servers.uploads;
        Transport.applyChange(c, Transport.preview(c, PAIR), true);
        active(c, NEW, 1, 0);
        check(servers.uploads == before, "pairing automatically sent audio");
        servers.dropResponse = true;
        Transport.flush(c);
        servers.dropResponse = false;
        check(servers.uploads == before + 1 && Transport.retryAt > 0, "lost ACK handling");
        active(c, NEW, 1, 0);
        same(file, bytes);
        same(servers.receipt(NEW, T + 20), bytes);
        check(!servers.receipt(OLD, T + 20).exists(), "migrated clip sent to old server");
        System.out.println("PASS explicit migration, accepted remotely but response lost");
    }

    private void resume() throws Exception {
        Context c = phone("retain");
        active(c, NEW, 1, 1);
        List<String> saved = Arrays.asList(Transport.saved(c));
        check(saved.size() == 2 && saved.contains(OLD), "saved server not restored");
        File old = pending(c, T + 10), fresh = pending(c, T + 11);
        byte[] oldBytes = Files.readAllBytes(old.toPath());
        byte[] freshBytes = Files.readAllBytes(fresh.toPath());
        Transport.flush(c);
        active(c, NEW, 0, 1);
        same(servers.receipt(NEW, T + 11), freshBytes);
        same(old, oldBytes);
        check(!fresh.exists() && !servers.receipt(NEW, T + 10).exists(), "wrong server received retained clip");
        Transport.applyChange(c, Transport.preview(c, OLD), false);
        active(c, OLD, 1, 0);
        check(servers.pairs == 0 && servers.checks == 1, "saved server must validate, not re-pair");
        Transport.flush(c);
        same(servers.receipt(OLD, T + 10), oldBytes);
        active(c, OLD, 0, 0);
        check(!servers.receipt(OLD, T + 11).exists(), "new recording leaked to old server");

        Context m = phone("move");
        active(m, NEW, 1, 0);
        Transport.flush(m);
        check(servers.duplicates == 1 && servers.uploads == 3, "missing duplicate acknowledgement");
        active(m, NEW, 0, 0);
        Transport.flush(m);
        check(servers.uploads == 3, "unexpected extra replay");
        System.out.println("PASS fresh JVM restores server, held clips, saved credentials and duplicate ACK");
    }

    private void httpErrors() throws Exception {
        Context c = legacy("errors");
        File file = record(c, T + 30);
        byte[] bytes = Files.readAllBytes(file.toPath());
        for (int status : new int[]{401, 403, 413, 422, 500}) {
            servers.failure = status;
            Transport.retryAt = 0;
            Transport.flush(c);
            same(file, bytes);
            redacted(Transport.note);
            check(Transport.note.contains("" + status), "missing specific HTTP " + status + " explanation");
        }
        for (String ack : new String[]{
                "{\"accepted\":true}",
                "{\"accepted\":true,\"id\":\"not-an-id\"}",
                "{\"accepted\":false,\"id\":\"0123456789abcdef01234567\"}",
                "{\"accepted\":\"true\",\"id\":\"0123456789abcdef01234567\"}",
                "not-json private-error-detail"}) {
            servers.overrideAck = ack;
            Transport.retryAt = 0;
            Transport.flush(c);
            same(file, bytes);
            check(Transport.note.contains("回执"), "missing ACK explanation");
            redacted(Transport.note);
        }
        servers.overrideAck = null;
        // A rejected individual item must not prevent the next recording from uploading.
        File next = record(c, T + 31);
        servers.failure = 422;
        Transport.retryAt = 0;
        Transport.flush(c);
        same(file, bytes);
        check(!next.exists() && servers.receipt(OLD, T + 31).isFile(), "bad first item blocked later uploads");
        Transport.retryAt = 0;
        Transport.flush(c);
        active(c, OLD, 0, 0);
        System.out.println("PASS HTTP failures, invalid ACK, retaining only the individually rejected clip");
    }

    private void failClosed() throws Exception {
        Context c = legacy("damaged");
        File file = record(c, T + 40);
        Files.write(new File(c.getFilesDir(), "diary-servers.json").toPath(),
                "{invalid".getBytes(StandardCharsets.UTF_8));
        int before = servers.opens;
        Transport.flush(c);
        denied(() -> Transport.preview(c, PAIR));
        check(file.exists() && servers.opens == before, "damaged configuration fell back to old host");
        System.out.println("PASS unreadable server book leaves private files untouched");
    }

    private static final String[] MODES = {
            "UNPROCESSED-manual", "VOICE_RECOGNITION-continuous", "MIC-manual", "MIC-continuous"
    };

    private static File legacyFile(Context c, int i) {
        return new File(Transport.queue(c), (T + 50 + i) + "-" + MODES[i] + "-aabbcc-1122.wav");
    }

    // The V4 screen no longer creates manual or low-processing takes, but all
    // previous file types must remain visible and bound to their prior destination.
    private void seedUpgrade() throws Exception {
        Context c = legacy("upgrade");
        for (int i = 0; i < MODES.length; i++) {
            check(record(c, T + 50 + i).renameTo(legacyFile(c, i)), "seed legacy queue");
        }
        active(c, OLD, MODES.length, 0);
        Transport.applyChange(c, Transport.preview(c, PAIR), false);
        active(c, NEW, 0, MODES.length);
        record(c, T + 60);
    }

    private void restoreUpgrade() throws Exception {
        Context c = phone("upgrade");
        active(c, NEW, 1, MODES.length);
        byte[][] originals = new byte[MODES.length][];
        for (int i = 0; i < MODES.length; i++) {
            servers.expectedModes.put(T + 50 + i, MODES[i]);
            originals[i] = Files.readAllBytes(legacyFile(c, i).toPath());
        }
        servers.unreachable = true;
        Transport.flush(c);
        active(c, NEW, 1, MODES.length);
        check(Transport.uploadedAt(c, 0) == 0, "failed upload counted");
        servers.unreachable = false;
        Transport.retryAt = 0;
        Transport.flush(c);
        active(c, NEW, 0, MODES.length);
        check(Transport.uploadedAt(c, 0) > 0, "successful upload not counted");
        Transport.applyChange(c, Transport.preview(c, OLD), false);
        active(c, OLD, MODES.length, 0);
        check(Transport.uploadedAt(c, 0) == 0, "other server's history leaked");
        Transport.flush(c);
        active(c, OLD, 0, 0);
        for (int i = 0; i < MODES.length; i++) {
            same(servers.receipt(OLD, T + 50 + i), originals[i]);
            check(!servers.receipt(NEW, T + 50 + i).exists(), "wrong server accepted a retained take");
        }
        check(!servers.receipt(OLD, T + 60).exists(), "unexpected duplicate at old server");
        System.out.println("PASS legacy MIC, UNPROCESSED and VOICE_RECOGNITION queues after offline switch");
    }

    private void dailyReceipts() {
        Context c = legacy("counts");
        long midnight = Instant.parse("2026-02-28T16:00:00Z").toEpochMilli();
        Transport.recordUpload(c, OLD, midnight - 1000);
        Transport.recordUpload(c, OLD, midnight - 1);
        check(Transport.uploadedToday(c, midnight - 1) == 2, "wrong daily count");
        check(Transport.uploadedToday(c, midnight) == 0, "count not reset at Beijing midnight");
        Transport.recordUpload(c, OLD, midnight);
        check(Transport.uploadedToday(c, midnight) == 1, "wrong new day count");
        check(Transport.uploadedAt(c, 2) == midnight - 1000, "recent times out of order");
        System.out.println("PASS per-server receipt times and Beijing day boundary");
    }

    public static void main(String[] args) throws Exception {
        SwitchingTest t = new SwitchingTest(new File(args[1]));
        if ("seed".equals(args[0])) {
            t.cancelAndFailures();
            t.staleQueue();
            t.retain();
            t.migrate();
            t.httpErrors();
            t.failClosed();
            t.seedUpgrade();
        } else if ("resume".equals(args[0])) {
            t.resume();
            t.restoreUpgrade();
            t.dailyReceipts();
        } else {
            throw new AssertionError("unknown phase");
        }
    }
}
