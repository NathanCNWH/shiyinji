package cn.family.voicediary;

import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.BitSet;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/** Local civil time, including the start minute and excluding the end minute. */
final class PauseSchedule {
    static final String KEY = "recorder-pause-v1";
    static final String DEFAULT = "1;1380-420"; // Daily 23:00 to 07:00.
    private static final int DAY = 24 * 60;
    final boolean enabled;
    final List<Window> windows;
    private final BitSet minutes = new BitSet(DAY);

    static String clock(int minute) {
        return String.format(Locale.ROOT, "%02d:%02d", minute / 60, minute % 60);
    }

    static final class Window {
        final int start, end;
        Window(int start, int end) {
            if (start < 0 || start >= DAY || end < 0 || end >= DAY || start == end)
                throw new IllegalArgumentException("请选择不同的开始和结束时间");
            this.start = start;
            this.end = end;
        }
        String label() {
            return clock(start) + " – " + (start > end ? "次日 " : "") + clock(end);
        }
    }

    PauseSchedule(boolean enabled, List<Window> list) {
        windows = Collections.unmodifiableList(new ArrayList<>(list));
        this.enabled = enabled && !windows.isEmpty();
        if (!this.enabled) return;
        for (Window w : windows) {
            if (w.start < w.end) minutes.set(w.start, w.end);
            else {
                minutes.set(w.start, DAY);
                minutes.set(0, w.end);
            }
        }
    }

    static PauseSchedule decode(String value) {
        String[] parts = value.split(";", -1);
        if (!"0".equals(parts[0]) && !"1".equals(parts[0])) throw new IllegalArgumentException();
        ArrayList<Window> list = new ArrayList<>();
        for (int i = 1; i < parts.length; i++) {
            int dash = parts[i].indexOf('-');
            if (dash <= 0) throw new IllegalArgumentException();
            list.add(new Window(Integer.parseInt(parts[i].substring(0,dash)),
                    Integer.parseInt(parts[i].substring(dash+1))));
        }
        if (list.isEmpty() && "1".equals(parts[0])) throw new IllegalArgumentException();
        return new PauseSchedule("1".equals(parts[0]),list);
    }
    String encode() {
        StringBuilder s = new StringBuilder(enabled ? "1" : "0");
        for (Window w : windows) s.append(';').append(w.start).append('-').append(w.end);
        return s.toString();
    }

    boolean fullDay() { return minutes.nextClearBit(0) >= DAY; }
    private static int minute(ZonedDateTime time) { return time.getHour() * 60 + time.getMinute(); }

    static final class Phase {
        final boolean paused;
        final long next;
        final String transition;
        Phase(boolean paused, long next, String transition) {
            this.paused = paused;
            this.next = next;
            this.transition = transition;
        }
        long cutoff(long wall, long elapsed) {
            if (paused) return elapsed;
            return next == Long.MAX_VALUE ? Long.MAX_VALUE : elapsed + Math.max(0, next-wall);
        }
    }

    Phase at(long wall, ZoneId zone) {
        if (!enabled) return new Phase(false,Long.MAX_VALUE,"");
        if (fullDay()) return new Phase(true,Long.MAX_VALUE,"时段合并后全天暂停");
        ZonedDateTime now = Instant.ofEpochMilli(wall).atZone(zone);
        boolean paused = minutes.get(minute(now));
        // Advance in real minutes: a local hour can be skipped or repeated at an offset change.
        ZonedDateTime boundary = now.withSecond(0).withNano(0);
        for (int n=0; n<3*DAY; n++) {
            boundary=boundary.plusMinutes(1);
            if (minutes.get(minute(boundary)) != paused) {
                String when = (boundary.toLocalDate().equals(now.toLocalDate()) ? "" : "次日 ")
                        + clock(minute(boundary));
                return new Phase(paused,boundary.toInstant().toEpochMilli(),
                        when + (paused ? " 恢复收音" : " 暂停收音"));
            }
        }
        throw new IllegalStateException("无法计算下次切换时间");
    }

    /** Separate monotonic deadline for each live microphone, never shared with its successor. */
    static final class Cutoff {
        private volatile long pauseAt, manualAt = Long.MAX_VALUE;
        Cutoff(long deadline) { pauseAt = deadline; }
        synchronized void update(long now, long value) {
            // Once crossed, a deadline must not reopen the previous capture or its pre-roll.
            if (now < pauseAt) pauseAt = value;
        }
        synchronized void stop(long now) { manualAt = Math.min(manualAt,now); }
        long deadline() { return Math.min(manualAt,pauseAt); }
        boolean paused(long now) { return now >= pauseAt; }
        static boolean clockShifted(long origin, long wall, long tick) {
            return Math.abs(wall-tick-origin) >= 1000;
        }
        static int allowed(long deadline, long first, long read, int received) {
            if (deadline == Long.MAX_VALUE) return received;
            long left = (deadline-first) * (PcmRecorder.RATE/1000) - read;
            return (int)Math.max(0,Math.min(received,left));
        }
    }
}
