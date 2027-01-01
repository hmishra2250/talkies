package com.talkies.mobile;

import android.app.NotificationManager;
import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.ToneGenerator;
import android.os.VibrationEffect;
import android.os.Vibrator;

/** Local, optional feedback. No audio focus, volume or do-not-disturb setting is changed. */
final class RecordingFeedback {
    static final String PREFERENCES = "recording_controls";
    static final String HAPTICS = "feedback_haptics";
    static final String SOUNDS = "feedback_sounds";

    private RecordingFeedback() {}

    /** Runs on the microphone worker before capture begins, keeping the cue out of the WAV. */
    static void preparing(Context context) throws InterruptedException {
        tone(context, ToneGenerator.TONE_PROP_BEEP, 65);
    }

    /** Runs after AudioRecord and the output stream close, while the service is still busy. */
    static void saved(Context context) {
        try { tone(context, ToneGenerator.TONE_PROP_ACK, 90); }
        catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
    }

    static void haptic(Context context, boolean saved) {
        try {
            if (!context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE).getBoolean(HAPTICS, true)
                    || !allowed(context, false)) return;
            Vibrator vibrator = context.getSystemService(Vibrator.class);
            if (vibrator == null || !vibrator.hasVibrator()) return;
            VibrationEffect effect = saved
                    ? VibrationEffect.createWaveform(new long[] {0, 25, 65, 25}, -1)
                    : VibrationEffect.createOneShot(40, VibrationEffect.DEFAULT_AMPLITUDE);
            AudioAttributes attributes = new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build();
            vibrator.vibrate(effect, attributes);
        } catch (RuntimeException ignored) {
            // Feedback failure must not change capture or recovery.
        }
    }

    /**
     * A recording the user still relies on has ended. Use the alarm channel because phones are
     * silenced in meetings, which is exactly when this matters. The vibration switch still applies.
     */
    static void stoppedEarly(Context context) {
        try {
            if (!context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE).getBoolean(HAPTICS, true)) return;
            Vibrator vibrator = context.getSystemService(Vibrator.class);
            if (vibrator == null || !vibrator.hasVibrator()) return;
            vibrator.vibrate(VibrationEffect.createWaveform(new long[] {0, 600, 250, 600, 250, 600}, -1),
                    new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
        } catch (RuntimeException ignored) {
            // Feedback failure must not change capture or recovery.
        }
    }

    static boolean allowed(Context context, boolean sound) {
        AudioManager audio = context.getSystemService(AudioManager.class);
        NotificationManager notifications = context.getSystemService(NotificationManager.class);
        if (audio == null || notifications == null
                || notifications.getCurrentInterruptionFilter() != NotificationManager.INTERRUPTION_FILTER_ALL)
            return false;
        int mode = audio.getRingerMode();
        return sound ? mode == AudioManager.RINGER_MODE_NORMAL
                && audio.getStreamVolume(AudioManager.STREAM_SYSTEM) > 0
                : mode != AudioManager.RINGER_MODE_SILENT;
    }

    private static void tone(Context context, int type, int duration) throws InterruptedException {
        ToneGenerator generator = null;
        try {
            if (!context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE).getBoolean(SOUNDS, false)
                    || !allowed(context, true)) return;
            generator = new ToneGenerator(AudioManager.STREAM_SYSTEM, 25);
            if (generator.startTone(type, duration)) Thread.sleep(duration + 45L);
        } catch (RuntimeException ignored) {
            // Unavailable audio output leaves recording usable.
        } finally {
            if (generator != null) {
                try { generator.release(); } catch (RuntimeException ignored) { }
            }
        }
    }
}
