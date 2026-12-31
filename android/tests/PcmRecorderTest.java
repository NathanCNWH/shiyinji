package cn.family.voicediary;

import java.io.File;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;

/** Offline JVM tests. Inputs are synthetic PCM, with no microphone or network. */
public final class PcmRecorderTest {
    private static final long EPOCH = 1700000000123L;
    private static final int MS = PcmRecorder.RATE / 1000;
    private final List<File> files = new ArrayList<>();
    private final List<Long> starts = new ArrayList<>();
    private final File dir;
    private final PcmRecorder recorder;

    PcmRecorderTest(boolean continuous) throws IOException { this(continuous, null); }

    PcmRecorderTest(boolean continuous, PcmRecorder.SpeechDetector detector) throws IOException {
        dir = Files.createTempDirectory("voice-diary-pcm-test-").toFile();
        recorder = new PcmRecorder(dir, continuous, EPOCH, (file, start) -> {
            check(file.isFile() && file.getName().endsWith(".wav"), "unpublished clip");
            files.add(file);
            starts.add(start);
        }, detector);
    }

    private static void check(boolean ok, String reason) {
        if (!ok) throw new AssertionError(reason);
    }

    // A varying, balanced test signal with a known RMS and no external assets.
    private static void signal(short[] data, int fromMs, int toMs, int amplitude) {
        for (int i = fromMs * MS; i < toMs * MS; i++) {
            data[i] = (short) ((i % 80 < 40 ? 1 : -1) * amplitude);
        }
    }

    private void feed(short[] data, boolean cancel) throws IOException {
        // Use irregular read lengths so packet boundaries differ from analysis frames.
        short[] block = new short[1951];
        for (int i = 0; i < data.length; i += block.length) {
            int count = Math.min(block.length, data.length - i);
            System.arraycopy(data, i, block, 0, count);
            recorder.append(block, count);
        }
        recorder.finish(cancel);
        check(dir.list().length == files.size(), "unfinished file left behind");
    }

    private void verify(int clip, short[] data, int startMs, int endSample) throws IOException {
        check(starts.get(clip) == EPOCH + startMs, "timestamp mismatch");
        ByteBuffer wav = ByteBuffer.wrap(Files.readAllBytes(files.get(clip).toPath()))
                .order(ByteOrder.LITTLE_ENDIAN);
        int bytes = (endSample - startMs * MS) * 2;
        check(wav.remaining() == bytes + 44, "unexpected file size");
        check(wav.getInt(0) == 0x46464952 && wav.getInt(4) == bytes + 36
                && wav.getInt(8) == 0x45564157 && wav.getInt(36) == 0x61746164
                && wav.getInt(40) == bytes, "bad WAV header");
        check(wav.getShort(20) == 1 && wav.getShort(22) == 1
                && wav.getInt(24) == 16000 && wav.getShort(34) == 16, "not mono PCM16");
        wav.position(44);
        for (int i = startMs * MS; i < endSample; i++) {
            if (wav.getShort() != data[i]) throw new AssertionError("different sample at " + i);
        }
    }

    private void clean() throws IOException {
        for (File file : files) Files.delete(file.toPath());
        Files.delete(dir.toPath());
    }

    private static void manualAndCancel() throws IOException {
        short[] data = new short[12347];
        signal(data, 100, 700, 300);
        data[data.length - 1] = -32768;
        PcmRecorderTest test = new PcmRecorderTest(false);
        test.feed(data, false);
        check(test.files.size() == 1, "manual take missing");
        test.verify(0, data, 0, data.length);
        test.clean();
        for (boolean continuous : new boolean[] {false, true}) {
            PcmRecorderTest cancel = new PcmRecorderTest(continuous);
            cancel.feed(data, true);
            check(cancel.files.isEmpty(), "cancelled take saved");
            cancel.clean();
        }
    }

    private static void quietRoomAndBump() throws IOException {
        short[] data = new short[30000 * MS];
        signal(data, 0, 10000, 35);
        signal(data, 11001, 11011, 20000);
        PcmRecorderTest test = new PcmRecorderTest(true);
        test.feed(data, false);
        check(test.files.isEmpty(), "quiet recording or isolated bump detected");
        test.clean();
    }

    private static void quietShortTrigger() throws IOException {
        short[] data = new short[21000 * MS];
        signal(data, 7000, 7080, 17);
        PcmRecorderTest test = new PcmRecorderTest(true);
        test.feed(data, false);
        check(test.files.size() == 1, "missed quiet short signal");
        test.verify(0, data, 2000, 15080 * MS);
        test.clean();
    }

    private static void gapsAndStops() throws IOException {
        short[] data = new short[35001 * MS + 5];
        signal(data, 800, 1000, 140);
        signal(data, 6500, 6900, 160);
        signal(data, 31000, 31100, 210);
        PcmRecorderTest test = new PcmRecorderTest(true);
        test.feed(data, false);
        check(test.files.size() == 2, "wrong merged clip count");
        test.verify(0, data, 0, 14900 * MS);
        test.verify(1, data, 26000, data.length);
        test.clean();
    }

    private static void continuousSplit() throws IOException {
        short[] data = new short[194000 * MS];
        for (int i = 6000; i < 186000; i += 200) {
            signal(data, i, i + 200, (i % 400 == 0 ? 250 : 1200) + (i / 200) % 30);
        }
        PcmRecorderTest test = new PcmRecorderTest(true);
        test.feed(data, false);
        check(test.files.size() == 2, "missing length split");
        test.verify(0, data, 1000, 181000 * MS);
        test.verify(1, data, 181000, data.length);
        test.clean();
    }

    private static void quietSpeechInFanNoise() throws IOException {
        short[] data = new short[25000 * MS];
        signal(data,0,25000,500);
        signal(data,9000,9600,735);
        signal(data,9500,9550,550);
        PcmRecorderTest test = new PcmRecorderTest(true);
        test.feed(data,false);
        check(test.files.size()==1,"initial stable fan or missed quiet speech");
        test.verify(0,data,4000,17600 * MS);
        test.clean();
    }

    private static void stopDuringSoundSavesPartialFrame() throws IOException {
        short[] audio = new short[7500 * MS + 9];
        signal(audio, 7000, 7500, 880);
        audio[audio.length - 1] = 119;
        PcmRecorderTest test = new PcmRecorderTest(true);
        test.feed(audio, false);
        check(test.files.size() == 1, "stop did not finalize the active capture");
        test.verify(0, audio, 2000, audio.length);
        test.clean();
    }

    // Boundary/ownership test with a deterministic detector, not a model-quality test.
    private static void detectorIntegration() throws IOException {
        final boolean[] closed = {false};
        PcmRecorder.SpeechDetector detector = new PcmRecorder.SpeechDetector() {
            int hangover;
            public boolean isSpeech(short[] samples, int count) {
                boolean voice = false;
                for (int i = 0; i < count; i++) if (Math.abs(samples[i]) > 100) { voice = true; break; }
                if (voice) hangover = 3;
                else if (hangover > 0) { hangover--; voice = true; }
                return voice;
            }
            public void close() { closed[0] = true; }
        };
        short[] audio = new short[16000 * 17];
        signal(audio, 7000, 7080, 400);
        PcmRecorderTest test = new PcmRecorderTest(true, detector);
        test.feed(audio, false);
        check(closed[0], "detector not closed");
        check(test.files.size() == 1, "short speech with hangover did not trigger");
        test.verify(0, audio, 2000, 15140 * MS);
        test.clean();
    }

    public static void main(String[] args) throws IOException {
        manualAndCancel();
        quietRoomAndBump();
        quietShortTrigger();
        gapsAndStops();
        continuousSplit();
        quietSpeechInFanNoise();
        stopDuringSoundSavesPartialFrame();
        detectorIntegration();
        System.out.println("PcmRecorder: 8 offline scenarios passed");
    }
}
