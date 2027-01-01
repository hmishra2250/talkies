package com.talkies.mobile;

/**
 * Notices audio Android dropped because the recorder read it too late. Compares real time with
 * the samples received, and allows for a microphone clock that runs slightly fast or slow.
 * Contains no Android dependencies.
 */
public final class AudioGap {
    private static final int SAMPLES_PER_MS = 16;
    private static final long SETTLE_SAMPLES = 16000;
    private static final long WINDOW_MS = 5000;
    private static final long LOSS_MS = 300;
    private long started = -1;
    private long windowStart;
    private long lowest = Long.MAX_VALUE;
    private long first = Long.MIN_VALUE;
    private long previous;

    /**
     * Call after a read that emptied the microphone buffer, with the time just before and just
     * after it. Only then does a shortfall mean lost audio instead of audio still waiting.
     * Returns true when audio has gone missing.
     */
    public boolean emptied(long before, long after, long samples) {
        // The first second can include a slow start. A read interrupted by other work proves nothing.
        if (samples < SETTLE_SAMPLES || after - before > 20) return false;
        if (started < 0) started = windowStart = before;
        lowest = Math.min(lowest, before - started - samples / SAMPLES_PER_MS);
        if (before - windowStart < WINDOW_MS) return false;
        long behind = lowest;
        lowest = Long.MAX_VALUE;
        windowStart = before;
        if (first == Long.MIN_VALUE) {
            first = previous = behind;
            return false;
        }
        boolean lost = behind - previous > LOSS_MS
                || behind - first > LOSS_MS + (before - started) / 2000;
        previous = behind;
        return lost;
    }
}
