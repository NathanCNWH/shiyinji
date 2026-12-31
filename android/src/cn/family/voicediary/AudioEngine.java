package cn.family.voicediary;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.SystemClock;

import java.io.File;
import java.io.IOException;
import java.util.Arrays;
import com.konovalov.vad.webrtc.VadWebRTC;

/** One explicitly started microphone session. All callbacks run on its worker thread. */
public final class AudioEngine {
    public interface Listener {
        void onClip(File wav, long startedMs, String actualMode);
        void onLevel(int percent, boolean writing);
        void onMode(String actualMode);
    }

    private static final int RATE = PcmRecorder.RATE;
    private static final int MONO = AudioFormat.CHANNEL_IN_MONO;
    private static final int PCM16 = AudioFormat.ENCODING_PCM_16BIT;
    private static final int MIC = MediaRecorder.AudioSource.MIC;
    private final File dir;
    private final Listener callback;
    private volatile boolean cancelled;
    private final PauseSchedule.Cutoff cutoff;
    private final long clockOrigin = System.currentTimeMillis() - SystemClock.elapsedRealtime();

    AudioEngine(File dir, Listener callback, long deadline) {
        this.dir = dir;
        this.callback = callback;
        cutoff = new PauseSchedule.Cutoff(deadline);
    }

    void schedule(long now, long deadline) { cutoff.update(now,deadline); }

    private boolean mustDiscard(long tick) {
        return cutoff.paused(tick) || PauseSchedule.Cutoff.clockShifted(
                clockOrigin, System.currentTimeMillis(), tick);
    }

    /** Never block the UI on a device read or mutate the recorder from another thread. */
    public synchronized void stop(boolean cancel) {
        if (cancel) cancelled = true;
        cutoff.stop(SystemClock.elapsedRealtime());
    }

    private AudioRecord open() throws IOException {
        int min = AudioRecord.getMinBufferSize(RATE, MONO, PCM16);
        if (min <= 0) throw new IOException("设备不支持 16 kHz 单声道录音");
        AudioRecord record = null;
        boolean ok = false;
        try {
            record = new AudioRecord(MIC, RATE, MONO, PCM16, Math.max(min * 2, RATE * 2));
            if (record.getState() != AudioRecord.STATE_INITIALIZED) {
                throw new IOException("麦克风初始化失败");
            }
            long tick = SystemClock.elapsedRealtime();
            if (tick >= cutoff.deadline() || mustDiscard(tick)) return null;
            record.startRecording();
            if (record.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                throw new IOException("麦克风未启动，请检查权限或其他录音应用");
            }
            ok = true;
            return record;
        } catch (IllegalArgumentException | IllegalStateException e) {
            throw new IOException("当前设备无法启动所选录音模式", e);
        } finally {
            if (!ok && record != null) record.release();
        }
    }

    public void run() throws Exception {
        if (SystemClock.elapsedRealtime() >= cutoff.deadline()) return;
        AudioRecord record = open();
        if (record == null) return;
        PcmRecorder clips = null;
        boolean failedWrite = false;
        try {
            final long epoch = System.currentTimeMillis();
            final long startTick = SystemClock.elapsedRealtime();
            if (startTick >= cutoff.deadline() || mustDiscard(startTick)) return;
            final String mode = "MIC";
            final VadWebRTC vad;
            try {
                vad = new VadWebRTC();
            } catch (LinkageError unavailable) {
                throw new IOException("无法加载离线人声检测组件，请重新安装完整更新包", unavailable);
            }
            PcmRecorder.SpeechDetector detector = new PcmRecorder.SpeechDetector() {
                private final short[] last = new short[320];
                public boolean isSpeech(short[] frame, int count) {
                    if (count == 320) return vad.isSpeech(frame);
                    Arrays.fill(last, (short) 0);
                    System.arraycopy(frame, 0, last, 0, count);
                    return vad.isSpeech(last);
                }
                public void close() { vad.close(); }
            };
            try {
                clips = new PcmRecorder(dir, true, epoch,
                        (file, time) -> callback.onClip(file, time, mode), detector);
            } catch (Exception e) { detector.close(); throw e; }
            callback.onMode(mode);
            short[] block = new short[RATE / 4];
            long lastData = startTick, nextLevel = startTick, nextCheck = startTick + 1000;
            long samplesRead = 0;
            while (!cancelled) {
                // A delayed driver read can straddle a pause even when the sample counter lags.
                // Drop the entire block. Manual stop still drains valid pre-stop samples below.
                if (mustDiscard(SystemClock.elapsedRealtime())) break;
                int count = record.read(block, 0, block.length, AudioRecord.READ_NON_BLOCKING);
                long tick = SystemClock.elapsedRealtime();
                if (mustDiscard(tick)) break;
                long deadline = cutoff.deadline();
                boolean stopped = tick >= deadline;
                if (cancelled) break;
                if (count < 0 || record.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                    if (stopped) break;
                    throw new IOException("麦克风连接中断，请检查设备后重试");
                }
                // Bound a manual stop or an unexpectedly fast driver by the source sample clock.
                count = PauseSchedule.Cutoff.allowed(deadline,startTick,samplesRead,count);
                if (count > 0) {
                    lastData = tick;
                    samplesRead += count;
                    failedWrite = true;
                    clips.append(block, count);
                    failedWrite = false;
                }
                if (stopped && count < block.length) break;
                if (tick - lastData >= 5000) {
                    throw new IOException("麦克风连续 5 秒没有返回数据，请重新启动录音");
                }
                if (tick >= nextCheck && Build.VERSION.SDK_INT >= 29) {
                    AudioRecordingConfiguration cfg = record.getActiveRecordingConfiguration();
                    if (cfg != null && cfg.isClientSilenced()) {
                        throw new IOException("系统已静音麦克风，请检查隐私开关和其他录音应用");
                    }
                    nextCheck = tick + 2000;
                }
                if (tick >= nextLevel) {
                    callback.onLevel(clips.level(), clips.writing());
                    nextLevel = tick + 500;
                }
                // The platform buffer holds at least a second. Drain backlogs without sleeping.
                if (count < block.length) Thread.sleep(Math.max(1,Math.min(125,deadline-tick)));
            }
        } finally {
            try {
                record.release();
            } finally {
                // Preserve the current conversation on stop or interruption.
                if (clips != null) {
                    clips.finish(cancelled || failedWrite);
                }
            }
        }
    }
}
