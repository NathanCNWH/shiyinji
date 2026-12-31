package com.konovalov.vad.webrtc;

/** Minimal Java binding for the upstream android-vad WebRTC JNI library. */
public final class VadWebRTC implements AutoCloseable {
    static { System.loadLibrary("vad_jni"); }
    private native long nativeInit();
    private native void nativeDestroy(long handle);
    private native boolean nativeSetMode(long handle, int mode);
    private native boolean nativeIsSpeech(long handle, int sampleRate, int frameSize, short[] frame);
    private long handle;
    public VadWebRTC() {
        handle = nativeInit();
        // NativeInit uses -1 on failure. A valid tagged ARM64 pointer may be negative.
        if (handle == -1L || handle == 0L) throw new IllegalStateException("语音检测器初始化失败");
        if (!nativeSetMode(handle, 1)) { close(); throw new IllegalStateException("语音检测器配置失败"); }
    }
    public boolean isSpeech(short[] frame) {
        if (handle == 0L) throw new IllegalStateException("语音检测器已关闭");
        if (frame == null || frame.length != 320) throw new IllegalArgumentException("无效的语音帧");
        return nativeIsSpeech(handle, 16000, 320, frame);
    }
    public void close() { if (handle != 0L) { nativeDestroy(handle); handle = 0; } }
}
