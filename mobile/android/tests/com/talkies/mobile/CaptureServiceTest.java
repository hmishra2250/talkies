package com.talkies.mobile;

import android.Manifest;
import android.app.Application;
import android.app.Notification;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.media.AudioManager;
import android.media.AudioRecordingConfiguration;
import android.os.Looper;
import android.os.SystemClock;
import android.os.Vibrator;
import java.util.List;
import java.util.concurrent.locks.LockSupport;
import java.util.function.BooleanSupplier;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import static org.junit.Assert.*;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ServiceController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadows.ShadowAudioRecord;
import static org.robolectric.Shadows.shadowOf;

/** The real recording service with an invented microphone. */
@RunWith(RobolectricTestRunner.class)
@Config(manifest=Config.NONE,sdk={26,35},application=TalkiesApp.class,
        shadows=CaptureServiceTest.QuietSystem.class)
@LooperMode(LooperMode.Mode.PAUSED)
public final class CaptureServiceTest {
    private static final int ALERT = 102;
    private final Application app = RuntimeEnvironment.getApplication();
    private final NotificationManager notifications = app.getSystemService(NotificationManager.class);
    private ServiceController<CaptureService> service;
    private Microphone microphone;

    /** No other app is silencing the microphone. Robolectric has no answer of its own. */
    @Implements(className="android.media.AudioRecordingMonitorImpl", isInAndroidSdk=false, minSdk=29)
    public static class QuietSystem {
        @Implementation protected AudioRecordingConfiguration getActiveRecordingConfiguration() {
            return null;
        }
    }

    /** Delivers audio at the speed of a real microphone. */
    private static final class Microphone implements ShadowAudioRecord.AudioRecordSource {
        static volatile boolean silent, held;
        private final long started = System.nanoTime();
        private long delivered;
        long heardMs() { return (System.nanoTime() - started) / 1000000; }
        @Override public int readInShortArray(short[] audio, int offset, int size, boolean blocking) {
            // Audio keeps waiting in the buffer while slow storage holds up the reader.
            while (held) LockSupport.parkNanos(1_000_000L);
            int count = (int) Math.min(size, (System.nanoTime() - started) / 62500 - delivered);
            for (int at = 0; at < count; at++) audio[offset + at] = (short) (silent ? 0 : at % 50 * 100);
            delivered += count;
            return count;
        }
    }

    @Before public void setUp() throws Exception {
        CaptureService.recording = false;
        CaptureService.busy = false;
        CaptureService.message = null;
        Microphone.silent = Microphone.held = false;
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO);
        shadowOf((Vibrator) app.getSystemService(Context.VIBRATOR_SERVICE)).setHasVibrator(true);
        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_NORMAL);
    }
    @After public void tearDown() {
        Microphone.held = false;
        CaptureService.stop(app);
        await("Recorder idle", () -> !CaptureService.recording && !CaptureService.busy);
        ShadowAudioRecord.clearSource();
    }
    private static void await(String reason, BooleanSupplier condition) {
        long end = System.nanoTime() + 10_000_000_000L;
        while (!condition.getAsBoolean() && System.nanoTime() < end) {
            shadowOf(Looper.getMainLooper()).idle();
            LockSupport.parkNanos(2_000_000L);
        }
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue(reason + ": " + CaptureService.message, condition.getAsBoolean());
    }
    private void record() {
        microphone = new Microphone();
        ShadowAudioRecord.setSource(microphone);
        CaptureService.start(app);
        Intent start = shadowOf(app).getNextStartedService();
        service = Robolectric.buildService(CaptureService.class, start).create().startCommand(0, 1);
        await("Recording", () -> CaptureService.recording);
        await("Some audio", () -> CaptureService.elapsedMs > 200);
    }
    private void finished() {
        await("Saved", () -> !CaptureService.recording && !CaptureService.busy);
    }
    private Intent stopIntent() {
        return new Intent(shadowOf(shadowOf(notifications).getNotification(101).actions[0].actionIntent).getSavedIntent());
    }
    /** The clock moves faster than the audio arrives, as when Android overwrites unread audio. */
    private static void lose(int seconds) {
        for (int step = 0; step < seconds; step++) {
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));
            LockSupport.parkNanos(60_000_000L);
        }
    }
    private Notification alert() { return shadowOf(notifications).getNotification(ALERT); }
    private long[] vibration() {
        return shadowOf((Vibrator) app.getSystemService(Context.VIBRATOR_SERVICE)).getPattern();
    }
    private List<Library.Clip> clips() throws Exception { return new Library(app.getNoBackupFilesDir()).list(); }

    @Test public void stopLeavesNoWarning() throws Exception {
        record();
        CaptureService.stop(app);
        finished();
        assertNull(alert());
        assertNull(CaptureService.message);
        assertEquals(1, clips().size());
        assertFalse(clips().get(0).interrupted);
        assertArrayEquals(new long[] {0, 25, 65, 25}, vibration());
    }
    @Test public void callEndsRecordingWithAWarningOutsideTheApp() throws Exception {
        notifications.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_PRIORITY);
        app.getSystemService(AudioManager.class).setRingerMode(AudioManager.RINGER_MODE_SILENT);
        record();
        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_IN_CALL);
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(500));
        finished();
        Notification alert = alert();
        assertNotNull("A lost ending must show outside the app", alert);
        assertEquals("Recording stopped early", alert.extras.getString(Notification.EXTRA_TITLE));
        assertTrue(alert.extras.getString(Notification.EXTRA_TEXT).contains("a call began"));
        assertEquals(0, alert.flags & Notification.FLAG_ONGOING_EVENT);
        assertEquals(NotificationManager.IMPORTANCE_HIGH,
                notifications.getNotificationChannel(alert.getChannelId()).getImportance());
        assertArrayEquals("Felt even on a silenced phone", new long[] {0, 600, 250, 600, 250, 600}, vibration());
        assertTrue(clips().get(0).interrupted);

        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_NORMAL);
        record();
        assertNull("The next recording clears the old warning", alert());
    }
    @Test public void missingAudioIsMarkedAndKeepsRecording() throws Exception {
        record();
        await("A second of audio", () -> CaptureService.elapsedMs > 1200);
        lose(14);
        await("Loss reported", () -> CaptureService.message != null);
        assertTrue(CaptureService.message, CaptureService.message.startsWith("Some audio was missed"));
        assertTrue(CaptureService.recording);

        Microphone.silent = true;
        LockSupport.parkNanos(100_000_000L);
        lose(12);
        await("A quiet microphone is still reported", () -> CaptureService.message.contains("very quiet"));
        Microphone.silent = false;
        await("The missed audio is shown again", () -> CaptureService.message.startsWith("Some audio was missed"));
        CaptureService.stop(app);
        finished();
        assertTrue(clips().get(0).interrupted);
        assertTrue(CaptureService.message.startsWith("Some audio was missed"));
        assertNull(alert());
    }
    @Test public void audioMissedJustBeforeStopIsReported() throws Exception {
        record();
        await("A second of audio", () -> CaptureService.elapsedMs > 1200);
        lose(3);
        assertNull("Too early to notice while recording", CaptureService.message);
        CaptureService.stop(app);
        finished();
        assertTrue(clips().get(0).interrupted);
        assertTrue(CaptureService.message, CaptureService.message.startsWith("Some audio was missed"));
    }
    @Test public void stopDuringSlowStorageKeepsWhatWasSaidBeforeIt() throws Exception {
        record();
        Microphone.held = true;
        LockSupport.parkNanos(1_500_000_000L);
        long spoken = microphone.heardMs();
        CaptureService.stop(app);
        shadowOf(Looper.getMainLooper()).idle();
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));
        LockSupport.parkNanos(1_000_000_000L);
        Microphone.held = false;
        finished();
        long saved = clips().get(0).durationMs;
        assertTrue(spoken + " ms spoken, " + saved + " ms saved", Math.abs(saved - spoken) < 400);
        assertFalse(clips().get(0).interrupted);
        assertNull(CaptureService.message);
    }
    @Test public void failedStartWarnsOutsideTheApp() throws Exception {
        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_IN_CALL);
        CaptureService.start(app);
        service = Robolectric.buildService(CaptureService.class, shadowOf(app).getNextStartedService())
                .create().startCommand(0, 1);
        finished();
        assertEquals("Recording did not start", alert().extras.getString(Notification.EXTRA_TITLE));
        assertTrue(alert().extras.getString(Notification.EXTRA_TEXT).contains("in use by a call"));
        assertArrayEquals(new long[] {0, 600, 250, 600, 250, 600}, vibration());
        assertTrue(clips().isEmpty());
    }
    /** Android closes the process during a recording. Only what was stored survives. */
    private void dieWhileRecording() throws Exception {
        record();
        android.content.SharedPreferences stored = app.getSharedPreferences("recording_controls", 0);
        java.util.Map<String, ?> atDeath = new java.util.HashMap<>(stored.getAll());
        CaptureService.stop(app);
        finished();
        CaptureService.checkLastSession(app);
        assertFalse("A normal stop is not a lost session", CaptureService.sessionLost);
        for (java.util.Map.Entry<String, ?> entry : atDeath.entrySet())
            if (entry.getValue() instanceof Boolean) stored.edit().putBoolean(entry.getKey(), (Boolean) entry.getValue()).commit();
        CaptureService.checkLastSession(app);
        assertTrue(CaptureService.message.contains("during the last recording"));
    }
    private RecordingTile tile() throws Exception {
        android.content.res.AssetManager.class.getMethod("addAssetPath", String.class)
                .invoke(app.getAssets(), System.getProperty("talkies.test.assets"));
        while (shadowOf(app).getNextStartedActivity() != null) { }
        return Robolectric.buildService(RecordingTile.class).create().get();
    }
    // Robolectric does not open the PendingIntent a tile uses on newer versions.
    @Config(sdk=26)
    @Test public void tileLeftOnStopByADeadProcessOpensTheRecorder() throws Exception {
        dieWhileRecording();
        RecordingTile tile = tile();
        tile.getQsTile().setContentDescription("Stop and save recording");
        // Android redraws the tile and delivers the press straight after.
        tile.onStartListening();
        tile.onClick();
        assertEquals(MainActivity.class.getName(), opened().getComponent().getClassName());
        tile.onStartListening();
        tile.onClick();
        assertEquals(ShortcutActivity.ACTION_START, opened().getAction());
    }
    @Config(sdk=26)
    @Test public void tileRedrawnAfterADeadProcessRecordsOnTheFirstPress() throws Exception {
        dieWhileRecording();
        RecordingTile tile = tile();
        tile.getQsTile().setContentDescription("Stop and save recording");
        tile.onStartListening();
        assertEquals("Record with Talkies", tile.getQsTile().getContentDescription());
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(5));
        tile.onStartListening();
        tile.onClick();
        assertEquals(ShortcutActivity.ACTION_START, opened().getAction());
    }
    private Intent opened() {
        Intent next = shadowOf(app).getNextStartedActivity();
        assertNotNull("The tile opens a screen", next);
        return next;
    }
    @Test public void oldStopCannotEndANewRecordingOrHideWhyOneEnded() throws Exception {
        record();
        Intent old = stopIntent();
        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_IN_CALL);
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(500));
        finished();
        String reason = CaptureService.message;
        assertTrue(reason.contains("a call began"));
        // The service ended itself, so Android delivers a late Stop to a new one.
        assertTrue(shadowOf(service.get()).isStoppedBySelf());
        service.destroy();
        service = Robolectric.buildService(CaptureService.class, old).create().startCommand(0, 1);
        assertEquals("A second Stop keeps the reason", reason, CaptureService.message);
        assertTrue("The new service does not linger", shadowOf(service.get()).isStoppedBySelf());
        service.destroy();

        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_NORMAL);
        record();
        service.withIntent(old).startCommand(0, 3);
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue("A delayed Stop leaves the next recording running", CaptureService.recording);
        service.withIntent(stopIntent()).startCommand(0, 4);
        finished();
        assertNull(CaptureService.message);
    }
    @Test public void cancellingPreparationLeavesNoWarning() throws Exception {
        CaptureService.start(app);
        Intent start = shadowOf(app).getNextStartedService();
        service = Robolectric.buildService(CaptureService.class, start).create();
        CaptureService.stop(app);
        service.startCommand(0, 1);
        finished();
        assertNull(alert());
    }
}
