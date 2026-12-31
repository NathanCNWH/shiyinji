package cn.family.voicediary;

import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.UUID;

/**
 * Single-threaded, mono PCM16 recorder. All boundaries use the sample clock,
 * including the pre-roll. No recordings or per-frame allocations while idle.
 */
final class PcmRecorder {
    static final int RATE = 16000;
    private static final int FRAME = RATE / 50;
    private static final int PRE = RATE * 5;
    private static final int TAIL = RATE * 8;
    private static final int SPLIT = RATE * 180;

    interface SpeechDetector extends AutoCloseable {
        boolean isSpeech(short[] frame, int count);
        void close();
    }

    interface Sink {
        void ready(File file, long startMs);
    }

    private final File dir;
    private final long epochMs;
    private final Sink sink;
    private final SpeechDetector detector;
    private final short[] history;
    private final short[] frame = new short[FRAME];
    private final byte[] bytes = new byte[32768];
    private int buffered, historySize, cursor, byteCount;
    private long position, lastSound, clipStart;
    private File tempFile;
    private RandomAccessFile writer;
    private double peak, floor = -1, low = Double.MAX_VALUE, high;
    private int hitBits, bucket;

    PcmRecorder(File dir, boolean continuous, long epochMs, Sink sink) throws IOException {
        this(dir, continuous, epochMs, sink, null);
    }

    PcmRecorder(File dir, boolean continuous, long epochMs, Sink sink, SpeechDetector detector) throws IOException {
        if (!dir.isDirectory() && !dir.mkdirs() && !dir.isDirectory()) {
            throw new IOException("无法创建录音缓存目录");
        }
        this.dir = dir;
        this.epochMs = epochMs;
        this.sink = sink;
        this.detector = detector;
        // Keep the five decision frames as well as the five seconds before them.
        history = continuous ? new short[PRE + (detector == null ? 5 : 10) * FRAME] : null;
    }

    boolean writing() {
        return writer != null;
    }

    int level() {
        // Display RMS in the range -70 .. -5 dBFS. Convert only at UI cadence.
        double db = 20 * Math.log10(Math.max(1, peak) / 32768);
        peak = 0;
        return (int) Math.max(0, Math.min(100, (db + 70) * 100 / 65));
    }

    void append(short[] samples, int length) throws IOException {
        int offset = 0;
        while (offset < length) {
            int n = Math.min(FRAME - buffered, length - offset);
            System.arraycopy(samples, offset, frame, buffered, n);
            offset += n;
            buffered += n;
            if (buffered == FRAME) {
                consume(FRAME);
                buffered = 0;
            }
        }
    }

    // A sound trigger, not a speech classifier. The onset filter (3 of 5 frames) handles isolated peaks.
    // Seed from the measured room and leave a small margin for quiet and distant speech.
    private boolean hot(double rms) {
        if (floor < 0) floor = rms;
        boolean loud = rms > Math.max(10, 1.26 * floor + 2);
        if (!loud) floor += (rms - floor) * (rms < floor ? 0.12 : 0.035);
        low = Math.min(low, rms);
        high = Math.max(high, rms);
        if (++bucket == 50) {
            if (high < low * 1.6 + 2) floor = low;
            bucket = 0;
            low = Double.MAX_VALUE;
            high = 0;
        }
        return loud;
    }

    private void consume(int count) throws IOException {
        long sum = 0, energy = 0;
        for (int i = 0; i < count; i++) {
            int v = frame[i];
            sum += v;
            energy += v * v;
        }
        double mean = (double) sum / count;
        double rms = Math.sqrt(Math.max(0, (double) energy / count - mean * mean));
        peak = Math.max(peak, rms);
        if (history == null) {
            if (!writing()) open(position);
            write(frame, 0, count);
        } else {
            boolean loud = detector == null ? hot(rms) : detector.isSpeech(frame, count);
            int window = detector == null ? 31 : 1023;
            hitBits = ((hitBits << 1) | (loud ? 1 : 0)) & window;
            // WebRTC occasionally labels its first noise frames as speech. Six of ten
            // rejects that startup transient; its hangover still preserves brief speech.
            boolean active = loud && Integer.bitCount(hitBits) >= (detector == null ? 3 : 6);
            if (active) lastSound = position + count;
            if (!writing()) {
                remember(count);
                if (active) {
                    int decision = (32 - Integer.numberOfLeadingZeros(hitBits) - 1) * FRAME + count;
                    int length = Math.min(historySize, PRE + decision);
                    open(position + count - length);
                    int start = (cursor + history.length - length) % history.length;
                    int first = Math.min(length, history.length - start);
                    write(history, start, first);
                    write(history, 0, length - first);
                    historySize = cursor = 0;
                }
            } else {
                // Never cut off an eight-second tail merely to start an empty file.
                if (loud && position - clipStart >= SPLIT) {
                    publish();
                    open(position);
                }
                write(frame, 0, count);
                if (position + count - lastSound >= TAIL) publish();
            }
        }
        position += count;
    }

    private void remember(int count) {
        int first = Math.min(count, history.length - cursor);
        System.arraycopy(frame, 0, history, cursor, first);
        if (first < count) System.arraycopy(frame, first, history, 0, count - first);
        cursor = (cursor + count) % history.length;
        historySize = Math.min(history.length, historySize + count);
    }

    private void open(long sample) throws IOException {
        clipStart = sample;
        byteCount = 0;
        tempFile = File.createTempFile("audio-", ".part", dir);
        writer = new RandomAccessFile(tempFile, "rw");
        writer.seek(44);
    }

    private void write(short[] input, int offset, int count) throws IOException {
        for (int i = offset; i < offset + count; i++) {
            int sample = input[i];
            bytes[byteCount++] = (byte) sample;
            bytes[byteCount++] = (byte) (sample >>> 8);
            if (byteCount == bytes.length) {
                writer.write(bytes);
                byteCount = 0;
            }
        }
    }

    private void publish() throws IOException {
        writer.write(bytes, 0, byteCount);
        long size = writer.getFilePointer() - 44;
        if (size > 0xffff_ffffL - 36) throw new IOException("录音过长，无法保存");
        int n = (int) size;
        ByteBuffer header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN);
        header.putInt(0x46464952).putInt(n + 36).putInt(0x45564157); // RIFF + WAVE
        header.putInt(0x20746d66).putInt(16).putShort((short) 1).putShort((short) 1);
        header.putInt(RATE).putInt(RATE * 2).putShort((short) 2).putShort((short) 16);
        header.putInt(0x61746164).putInt(n); // data
        writer.seek(0);
        writer.write(header.array());
        writer.close();
        writer = null;
        long startedMs = epochMs + clipStart * 1000 / RATE;
        File target = new File(dir, startedMs + "-" + UUID.randomUUID() + ".wav");
        if (!tempFile.renameTo(target)) throw new IOException("无法保存录音片段");
        tempFile = null;
        sink.ready(target, startedMs);
    }

    /** Call once, including on error. Cancellation removes only the pending take. */
    void finish(boolean cancel) throws IOException {
        try {
            if (!cancel) {
                if (buffered > 0) consume(buffered);
                if (writing()) publish();
            }
        } finally {
            if (detector != null) detector.close();
            try {
                if (writer != null) writer.close();
            } finally {
                if (tempFile != null && tempFile.exists() && !tempFile.delete()) {
                    throw new IOException("无法清除未完成的录音");
                }
            }
        }
    }
}
