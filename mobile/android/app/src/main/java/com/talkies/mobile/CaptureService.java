package com.talkies.mobile;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;

/** A user-started microphone session. Pending PCM survives process death for Library.recover(). */
public final class CaptureService extends Service {
    public static final String ACTION_START = "com.talkies.mobile.START_RECORDING";
    public static final String ACTION_STOP = "com.talkies.mobile.STOP_RECORDING";
    public static final String WILL_RECORD = "com.talkies.mobile.WILL_RECORD";

    public static volatile boolean recording;
    public static volatile boolean busy;
    public static volatile long elapsedMs;
    public static volatile float level;
    public static volatile String message;
    public static volatile int revision;

    private static final String CHANNEL = "talkies_recording";
    private static final String ALERT_CHANNEL = "talkies_recording_alerts";
    private static final String NOT_STARTED = "Recording did not start";
    private static final int NOTIFICATION = 101;
    private static final int ALERT = 102;
    private static final int SAMPLE_RATE = 16000;
    // Four seconds. Android overwrites unread audio when a storage flush outlasts the buffer.
    private static final int BUFFER_BYTES = 128000;
    private static final long MIN_START_BYTES = 64L * 1024 * 1024;
    private static final long MIN_FREE_BYTES = 16L * 1024 * 1024;
    private static final long MAX_RECORDING_MS = 6L * 60 * 60 * 1000;
    private static final String NEEDS_RECOVERY =
            "The recording needs recovery. Your audio is kept on this phone; reopen Talkies to try again.";
    static final String NOT_RECOVERED =
            "Couldn’t recover every recording. Original files are kept. Check storage and reopen Talkies.";
    private static final String MISSED =
            "Some audio was missed. Recording continues. Check this recording afterwards.";
    private static final Object GATE = new Object();
    private static volatile CaptureService instance;
    private static volatile boolean stopRequested;
    private static volatile File pendingAudio;
    private static long requestSerial;
    private static final String REQUEST_SERIAL = "recording_request_serial";

    private static final String SESSION = "recording_session_open";
    /** The process died during the last recording, so controls may still offer Stop. */
    static volatile boolean sessionLost;

    /** Call once per process, before any control can be pressed. */
    static void checkLastSession(Context context) {
        android.content.SharedPreferences controls = context.getSharedPreferences(
                RecordingFeedback.PREFERENCES, MODE_PRIVATE);
        if (!controls.getBoolean(SESSION, false)) return;
        controls.edit().remove(SESSION).apply();
        sessionLost = true;
        message = "Android closed Talkies during the last recording. Check the audio that was saved.";
        refreshControls(context);
    }

    private void sessionOpen(boolean open) {
        getSharedPreferences(RecordingFeedback.PREFERENCES, MODE_PRIVATE).edit().putBoolean(SESSION, open).apply();
    }

    /** Read-only preview source. Captions never acquire or change the microphone. */
    static File captionSource() { return recording ? pendingAudio : null; }

    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile AudioRecord recorder;
    private volatile Thread writer;
    private volatile boolean interrupted;
    private volatile String stopReason;
    private volatile long lastFramesAt;
    private volatile boolean storing;
    private volatile long stoppedAt;
    private volatile long startedAt;
    private AudioManager audioManager;
    private PowerManager.WakeLock wakeLock;
    private int routedDevice = -1;
    private boolean monitoring;
    private volatile boolean destroyed;
    private boolean finished;

    /** Call from a visible activity after microphone permission is granted. */
    public static void start(Context context) {
        synchronized (GATE) {
            if (busy || recording) return;
            if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                    != PackageManager.PERMISSION_GRANTED) {
                message = "Allow microphone access to record.";
                revision++;
                refreshControls(context);
                return;
            }
            busy = true;
            recording = false;
            elapsedMs = 0;
            level = 0;
            message = null;
            pendingAudio = null;
            stopRequested = false;
            long serial = ++requestSerial;
            try {
                if (context.startForegroundService(new Intent(context, CaptureService.class)
                        .setAction(ACTION_START).putExtra(REQUEST_SERIAL, serial)) == null) {
                    throw new IllegalStateException("Recording service was not found");
                }
            } catch (RuntimeException exception) {
                busy = false;
                message = "Open Talkies and try Record again. Android did not allow the microphone service to start.";
                revision++;
            }
            refreshControls(context);
        }
    }

    public static void stop(Context context) {
        synchronized (GATE) {
            if (!busy && !recording) return;
            CaptureService service = instance;
            if (service != null) service.stopAt();
            stopRequested = true;
            if (service != null) service.main.post(() -> service.requestStop(null));
        }
    }

    /** Every unfinished recording is now in the library, so stop asking for another try. */
    static void recovered() {
        String shown = message;
        if (NEEDS_RECOVERY.equals(shown) || NOT_RECOVERED.equals(shown)) message = null;
    }

    @Override public void onCreate() {
        super.onCreate();
        instance = this;
        audioManager = (AudioManager) getSystemService(AUDIO_SERVICE);
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Recording",
                NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Shows when the microphone is recording and lets you stop.");
        channel.setSound(null, null);
        channel.enableVibration(false);
        NotificationManager notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(channel);
        NotificationChannel alerts = new NotificationChannel(ALERT_CHANNEL, "Recording problems",
                NotificationManager.IMPORTANCE_HIGH);
        alerts.setDescription("Warns you when a recording ends before you stop it.");
        // RecordingFeedback vibrates itself, which also reaches people who declined notifications.
        alerts.enableVibration(false);
        notifications.createNotificationChannel(alerts);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            synchronized (GATE) {
                // One that arrives after the end reaches a new service and must keep the saved reason.
                if (intent.getLongExtra(REQUEST_SERIAL, -1) == requestSerial && (busy || recording)) requestStop(null);
                else if (!busy && writer == null) stopSelf(startId);
            }
            return START_NOT_STICKY;
        }
        if (intent == null || !ACTION_START.equals(intent.getAction())) {
            if (writer == null) stopSelf();
            return START_NOT_STICKY;
        }
        if (writer != null) return START_NOT_STICKY;
        synchronized (GATE) {
            // A queued start from a completed request cannot reopen the microphone.
            if (!busy || intent.getLongExtra(REQUEST_SERIAL, -1) != requestSerial) {
                if (!busy) stopSelf(startId);
                return START_NOT_STICKY;
            }
        }
        finished = false;
        busy = true;
        interrupted = false;
        stopReason = null;
        stoppedAt = 0;
        startedAt = 0;
        routedDevice = -1;
        getSystemService(NotificationManager.class).cancel(ALERT);
        try {
            Notification notification = notification("Preparing microphone");
            if (Build.VERSION.SDK_INT >= 30) {
                startForeground(NOTIFICATION, notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            } else {
                startForeground(NOTIFICATION, notification);
            }
            if (stopRequested) {
                finishState(null, false);
                return START_NOT_STICKY;
            }
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                    != PackageManager.PERMISSION_GRANTED) {
                throw new SecurityException("Microphone permission is missing");
            }
            if (getNoBackupFilesDir().getUsableSpace() < MIN_START_BYTES) {
                finishState("Free at least 64 MB on this phone before recording.", false, NOT_STARTED);
                return START_NOT_STICKY;
            }
            if (microphoneUnavailable()) {
                finishState("The microphone is muted or in use by a call. Check access, then try again.", false, NOT_STARTED);
                return START_NOT_STICKY;
            }
            sendBroadcast(new Intent(WILL_RECORD).setPackage(getPackageName()));
            AutoDrafts.recordingStarted(this);
            PowerManager power = (PowerManager) getSystemService(POWER_SERVICE);
            wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Talkies:Recording");
            wakeLock.setReferenceCounted(false);
            wakeLock.acquire(MAX_RECORDING_MS + 60000);
            lastFramesAt = SystemClock.elapsedRealtime();
            storing = false;
            writer = new Thread(this::writeAudio, "Talkies microphone");
            writer.start();
            monitoring = true;
            main.postDelayed(monitor, 500);
        } catch (RuntimeException exception) {
            finishState("Recording could not start. Check microphone access and open Talkies to try again.", false, NOT_STARTED);
        }
        return START_NOT_STICKY;
    }

    private void writeAudio() {
        File pending = null;
        FileOutputStream output = null;
        AudioRecord localRecorder = null;
        String failure = null;
        boolean saved = false;
        long totalSamples = 0;
        boolean becameReady = false;
        boolean missed = false;
        File completedFile = null;
        try {
            int minimum = AudioRecord.getMinBufferSize(SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (minimum <= 0) throw new IllegalStateException("Unsupported microphone format");
            int buffer = Math.max(minimum * 2, BUFFER_BYTES);
            localRecorder = new AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, buffer);
            recorder = localRecorder;
            if (localRecorder.getState() != AudioRecord.STATE_INITIALIZED) {
                throw new IllegalStateException("Microphone was not initialized");
            }
            if (stopRequested) return;
            Library library = new Library(getNoBackupFilesDir());
            pending = library.begin();
            output = new FileOutputStream(pending);
            output.write(new byte[44]);
            pendingAudio = pending;
            if (stopRequested) return;
            RecordingFeedback.preparing(this);
            if (stopRequested) return;
            localRecorder.startRecording();
            if (localRecorder.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                throw new IllegalStateException("Microphone did not start");
            }
            short[] samples = new short[800];
            byte[] bytes = new byte[samples.length * 2];
            AudioGap gap = new AudioGap();
            long quietSince = 0;
            boolean quiet = false;
            long lastSync = SystemClock.elapsedRealtime();
            while (!stopRequested) {
                if (!becameReady && microphoneSilenced(localRecorder)) {
                    failure = "Android silenced the microphone. Check microphone access or other recording apps.";
                    break;
                }
                long asked = SystemClock.elapsedRealtime();
                int count = localRecorder.read(samples, 0, samples.length,
                        AudioRecord.READ_NON_BLOCKING);
                if (count < 0) {
                    if (!stopRequested) failure = "The microphone stopped responding.";
                    break;
                }
                if (!missed && count < samples.length
                        && gap.emptied(asked, SystemClock.elapsedRealtime(), totalSamples + count)) {
                    missed = true;
                    if (!quiet) {
                        message = MISSED;
                        main.post(() -> updateNotification("Some audio was missed"));
                    }
                }
                if (count == 0) {
                    Thread.sleep(20);
                    continue;
                }
                long now = SystemClock.elapsedRealtime();
                double sum = 0;
                for (int index = 0; index < count; index++) {
                    int sample = samples[index];
                    bytes[index * 2] = (byte) sample;
                    bytes[index * 2 + 1] = (byte) (sample >> 8);
                    sum += (double) sample * sample;
                }
                storing = true;
                output.write(bytes, 0, count * 2);
                totalSamples += count;
                elapsedMs = totalSamples * 1000 / SAMPLE_RATE;
                lastFramesAt = now;
                float rms = (float) Math.sqrt(sum / count);
                level = Math.min(1f, rms / 4096f);
                if (!becameReady) {
                    becameReady = true;
                    startedAt = System.currentTimeMillis() - elapsedMs;
                    main.post(this::microphoneReady);
                }
                if (rms < 8) {
                    if (quietSince == 0) quietSince = now;
                    if (now - quietSince >= 10000 && !quiet) {
                        quiet = true;
                        message = "The microphone is very quiet. Check that it can hear you.";
                        main.post(() -> updateNotification("Microphone is very quiet"));
                    }
                } else {
                    quietSince = 0;
                    if (quiet) {
                        quiet = false;
                        message = missed ? MISSED : null;
                        final String shown = missed ? "Some audio was missed" : "Recording on this phone";
                        main.post(() -> updateNotification(shown));
                    }
                }
                if (now - lastSync >= 5000) {
                    output.getFD().sync();
                    lastSync = now;
                    if (getNoBackupFilesDir().getUsableSpace() < MIN_FREE_BYTES) {
                        failure = "Recording stopped because storage is nearly full.";
                        break;
                    }
                }
                lastFramesAt = SystemClock.elapsedRealtime();
                storing = false;
                if (elapsedMs >= MAX_RECORDING_MS) {
                    failure = "Recording reached the six-hour limit.";
                    break;
                }
            }
            if (becameReady && failure == null && stopReason == null) {
                // Stop can arrive during a slow storage flush. What was said before it still waits.
                short[] rest = new short[buffer / 2 + samples.length];
                int waiting = 0;
                long asked = SystemClock.elapsedRealtime();
                while (waiting < rest.length) {
                    asked = SystemClock.elapsedRealtime();
                    int wanted = Math.min(samples.length, rest.length - waiting);
                    int count = localRecorder.read(rest, waiting, wanted, AudioRecord.READ_NON_BLOCKING);
                    if (count < 0) break;
                    waiting += count;
                    if (count < wanted) {
                        if (gap.ended(asked, totalSamples + waiting)) missed = true;
                        break;
                    }
                }
                // The microphone stayed open for this. Leave out anything said after Stop.
                long after = stoppedAt == 0 ? 0 : (asked - stoppedAt) * SAMPLE_RATE / 1000;
                int kept = (int) Math.max(0, waiting - Math.max(0, after));
                bytes = new byte[kept * 2];
                for (int index = 0; index < kept; index++) {
                    bytes[index * 2] = (byte) rest[index];
                    bytes[index * 2 + 1] = (byte) (rest[index] >> 8);
                }
                output.write(bytes);
                totalSamples += kept;
                elapsedMs = totalSamples * 1000 / SAMPLE_RATE;
            }
        } catch (IOException exception) {
            failure = "The recording could not be written. Check free storage.";
        } catch (SecurityException exception) {
            failure = "Microphone access was removed.";
        } catch (RuntimeException exception) {
            failure = "The microphone connection was interrupted.";
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            failure = "Recording was interrupted.";
        } finally {
            final boolean endedByItself = failure != null || stopReason != null;
            pendingAudio = null;
            if (localRecorder != null) {
                try { localRecorder.stop(); } catch (RuntimeException ignored) { }
                try { localRecorder.release(); } catch (RuntimeException ignored) { }
            }
            recorder = null;
            if (output != null) {
                try {
                    output.getFD().sync();
                    output.close();
                } catch (IOException exception) {
                    if (failure == null) failure = "The recording could not be fully saved.";
                    try { output.close(); } catch (IOException ignored) { }
                }
            }
            if (pending != null && pending.exists()) {
                try {
                    File completed = new Library(getNoBackupFilesDir()).finish(pending,
                            interrupted || failure != null || destroyed || missed);
                    saved = completed.length() > 44;
                    if (saved) completedFile = completed;
                } catch (IOException exception) {
                    if (pending.length() > 44) {
                        failure = NEEDS_RECOVERY;
                    } else if (failure == null && !stopRequested) {
                        failure = "No audio was captured. Check the microphone and try again.";
                    }
                }
            }
            String reason = failure != null ? failure : stopReason;
            if (reason != null && saved) reason += " The audio captured so far is saved.";
            if (reason == null && saved && missed) {
                reason = "Some audio was missed while recording. Listen to this recording before relying on it.";
            }
            if (reason == null && !saved && !stopRequested) {
                reason = "No audio was captured. Check the microphone and try again.";
            }
            if (reason == null && !saved && stopRequested) {
                reason = "Recording cancelled before any audio was captured.";
            }
            final String result = reason;
            // Silence here would look exactly like a normal save to somebody with the phone in a pocket.
            final String alert = failure == null && stopReason == null ? null
                    : !becameReady ? NOT_STARTED
                    : endedByItself ? "Recording stopped early" : "Recording needs attention";
            final boolean signalSaved = becameReady && saved;
            final File autoDraft = saved && stopRequested && !interrupted && !destroyed && !missed && failure == null
                    && stopReason == null ? completedFile : null;
            if (autoDraft != null) RecordingFeedback.saved(this);
            main.post(() -> {
                finishState(result, signalSaved, alert);
                if (autoDraft != null && !destroyed && !interrupted) AutoDrafts.enqueue(this, autoDraft);
            });
        }
    }

    private void microphoneReady() {
        if (stopRequested || destroyed || writer == null) return;
        recording = true;
        busy = false;
        sessionOpen(true);
        RecordingFeedback.haptic(this, false);
        updateNotification("Recording on this phone");
        refreshControls(this);
    }

    private final Runnable monitor = new Runnable() {
        @Override public void run() {
            if (!monitoring || destroyed || writer == null || stopRequested) return;
            try {
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                        != PackageManager.PERMISSION_GRANTED) {
                    requestStop("Microphone access was removed.");
                } else if (microphoneUnavailable()) {
                    requestStop("Recording stopped because the microphone was muted or a call began.");
                } else if (stalled()) {
                    requestStop("The microphone stopped delivering audio.");
                } else {
                    AudioRecord active = recorder;
                    if (active != null) {
                        if (microphoneSilenced(active)) {
                            requestStop("Android silenced the microphone. Check microphone access or other recording apps.");
                            return;
                        }
                        AudioDeviceInfo route = active.getRoutedDevice();
                        if (route != null) {
                            if (routedDevice != -1 && route.getId() != routedDevice) {
                                requestStop("The microphone changed. Start a new recording to use the new microphone.");
                                return;
                            }
                            routedDevice = route.getId();
                        }
                    }
                }
            } catch (RuntimeException exception) {
                requestStop("The microphone connection was interrupted.");
            }
            if (!stopRequested) main.postDelayed(this, 500);
        }
    };

    private void stopAt() { if (stoppedAt == 0) stoppedAt = SystemClock.elapsedRealtime(); }

    /** A slow storage flush is not a silent microphone. Its audio waits in the buffer. */
    private boolean stalled() {
        long allowed = storing ? 15000 : 3000; // Read before lastFramesAt, which is written first.
        return SystemClock.elapsedRealtime() - lastFramesAt > allowed;
    }

    private boolean microphoneSilenced(AudioRecord active) {
        if (audioManager != null && audioManager.isMicrophoneMute()) return true;
        if (Build.VERSION.SDK_INT >= 29) {
            AudioRecordingConfiguration config = active.getActiveRecordingConfiguration();
            return config != null && config.isClientSilenced();
        }
        return false;
    }

    private boolean microphoneUnavailable() {
        if (audioManager == null) return true;
        int mode = audioManager.getMode();
        return audioManager.isMicrophoneMute() || mode == AudioManager.MODE_IN_CALL
                || mode == AudioManager.MODE_IN_COMMUNICATION;
    }

    private void requestStop(String reason) {
        if (finished) return;
        if (reason != null) {
            interrupted = true;
            if (stopReason == null) stopReason = reason;
        }
        stopAt();
        stopRequested = true;
        recording = false;
        level = 0;
        monitoring = false;
        main.removeCallbacks(monitor);
        if (writer == null) {
            finishState(reason, false);
            return;
        }
        busy = true;
        updateNotification("Saving recording");
        refreshControls(this);
        // After a pressed Stop the writer first reads what is still waiting, then stops it.
        AudioRecord active = recorder;
        if (active != null && reason != null) {
            try { active.stop(); } catch (RuntimeException ignored) { }
        }
    }

    private void finishState(String result, boolean wasReady) { finishState(result, wasReady, null); }

    private void finishState(String result, boolean wasReady, String alert) {
        if (finished) return;
        finished = true;
        pendingAudio = null;
        monitoring = false;
        main.removeCallbacks(monitor);
        if (wakeLock != null) {
            if (wakeLock.isHeld()) wakeLock.release();
            wakeLock = null;
        }
        writer = null;
        recording = false;
        level = 0;
        message = result;
        sessionOpen(false);
        if (alert != null) warn(alert, result);
        else if (wasReady) RecordingFeedback.haptic(this, true);
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
        synchronized (GATE) {
            revision++;
            busy = false;
        }
        refreshControls(this);
    }

    /** The ongoing notification disappears with the session, so a lost ending needs its own. */
    private void warn(String title, String reason) {
        RecordingFeedback.stoppedEarly(this);
        try {
            Intent open = new Intent(this, MainActivity.class)
                    .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            getSystemService(NotificationManager.class).notify(ALERT, new Notification.Builder(this, ALERT_CHANNEL)
                    .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                    .setContentTitle(title)
                    .setContentText(reason)
                    .setStyle(new Notification.BigTextStyle().bigText(reason))
                    .setContentIntent(PendingIntent.getActivity(this, 0, open,
                            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE))
                    .setCategory(Notification.CATEGORY_ERROR)
                    .setVisibility(Notification.VISIBILITY_PUBLIC)
                    .setAutoCancel(true).build());
        } catch (RuntimeException ignored) {
            // A warning that cannot be shown must not affect the saved audio.
        }
    }

    private Notification notification(String text) {
        Intent open = new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent show = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getService(this, 1,
                new Intent(this, CaptureService.class).setAction(ACTION_STOP)
                        .putExtra(REQUEST_SERIAL, requestSerial),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder builder = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("Talkies")
                .setContentText(text)
                .setContentIntent(show)
                .setCategory(Notification.CATEGORY_SERVICE)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .addAction(new Notification.Action.Builder(
                        android.graphics.drawable.Icon.createWithResource(this,
                                android.R.drawable.ic_media_pause), "Stop", stop).build());
        if (startedAt != 0 && recording) builder.setWhen(startedAt).setUsesChronometer(true);
        else builder.setShowWhen(false);
        return builder.build();
    }

    private void updateNotification(String text) {
        if (destroyed) return;
        getSystemService(NotificationManager.class).notify(NOTIFICATION, notification(text));
    }

    private static void refreshControls(Context context) {
        try { RecordWidget.refresh(context); }
        catch (RuntimeException ignored) {
            // Launcher or Quick Settings failures must not affect saved audio.
        }
    }

    @Override public void onDestroy() {
        destroyed = true;
        if (instance == this) instance = null;
        if (writer != null) requestStop("Android stopped the recording service.");
        else if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
