package com.talkies.wear;

import com.talkies.mobile.Library;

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

/** The real watch recording service with an invented microphone. */
@RunWith(RobolectricTestRunner.class)
@Config(manifest=Config.NONE,sdk={26,35},application=WearApp.class,
        shadows=WearCaptureTest.QuietSystem.class)
@LooperMode(LooperMode.Mode.PAUSED)
public final class WearCaptureTest {
    private static final int ALERT = 102;
    private final Application app = RuntimeEnvironment.getApplication();
    private final NotificationManager notifications = app.getSystemService(NotificationManager.class);
    private ServiceController<CaptureService> service;

    /** No other app is silencing the microphone. Robolectric has no answer of its own. */
    @Implements(className="android.media.AudioRecordingMonitorImpl", isInAndroidSdk=false, minSdk=29)
    public static class QuietSystem {
        @Implementation protected AudioRecordingConfiguration getActiveRecordingConfiguration() {
            return null;
        }
    }

    /** Delivers audio at the speed of a real microphone. */
    private static final class Microphone implements ShadowAudioRecord.AudioRecordSource {
        private final long started = System.nanoTime();
        private long delivered;
        @Override public int readInShortArray(short[] audio, int offset, int size, boolean blocking) {
            int count = (int) Math.min(size, (System.nanoTime() - started) / 62500 - delivered);
            for (int at = 0; at < count; at++) audio[offset + at] = (short) (at % 50 * 100);
            delivered += count;
            return count;
        }
    }

    @Before public void setUp() throws Exception {
        CaptureService.recording = false;
        CaptureService.busy = false;
        CaptureService.message = null;
        shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO);
        shadowOf((Vibrator) app.getSystemService(Context.VIBRATOR_SERVICE)).setHasVibrator(true);
        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_NORMAL);
    }
    @After public void tearDown() {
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
        ShadowAudioRecord.setSource(new Microphone());
        CaptureService.start(app);
        Intent start = shadowOf(app).getNextStartedService();
        service = Robolectric.buildService(CaptureService.class, start).create().startCommand(0, 1);
        await("Recording", () -> CaptureService.recording);
        await("Some audio", () -> CaptureService.elapsedMs > 200);
    }
    private void finished() {
        await("Saved", () -> !CaptureService.recording && !CaptureService.busy);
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
        assertArrayEquals(new long[] {0, 30, 60, 30}, vibration());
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
        assertArrayEquals("Felt even on a silenced watch", new long[] {0, 600, 250, 600, 250, 600}, vibration());
        assertTrue(clips().get(0).interrupted);

        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_NORMAL);
        record();
        assertNull("The next recording clears the old warning", alert());
    }
    @Test public void missingAudioIsMarkedAndKeepsRecording() throws Exception {
        record();
        await("A second of audio", () -> CaptureService.elapsedMs > 1200);
        // The clock moves faster than the audio arrives, as when Android overwrites unread audio.
        for (int step = 0; step < 14; step++) {
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));
            LockSupport.parkNanos(60_000_000L);
        }
        await("Loss reported", () -> CaptureService.message != null);
        assertTrue(CaptureService.message, CaptureService.message.startsWith("Some audio was missed"));
        assertTrue(CaptureService.recording);
        CaptureService.stop(app);
        finished();
        assertTrue(clips().get(0).interrupted);
        assertTrue(CaptureService.message.startsWith("Some audio was missed"));
        assertNull(alert());
    }
    @Test public void oldStopCannotEndANewRecordingOrHideWhyOneEnded() throws Exception {
        record();
        android.app.PendingIntent stop = shadowOf(notifications).getNotification(101).actions[0].actionIntent;
        Intent old = new Intent(shadowOf(stop).getSavedIntent());
        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_IN_CALL);
        shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(500));
        finished();
        String reason = CaptureService.message;
        assertTrue(reason.contains("a call began"));
        service.withIntent(old).startCommand(0, 2);
        assertEquals("A second Stop keeps the reason", reason, CaptureService.message);

        app.getSystemService(AudioManager.class).setMode(AudioManager.MODE_NORMAL);
        record();
        service.withIntent(old).startCommand(0, 3);
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue("A delayed Stop leaves the next recording running", CaptureService.recording);
        Intent current = new Intent(shadowOf(shadowOf(notifications).getNotification(101).actions[0].actionIntent).getSavedIntent());
        service.withIntent(current).startCommand(0, 4);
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
