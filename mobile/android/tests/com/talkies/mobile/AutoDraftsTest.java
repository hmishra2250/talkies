package com.talkies.mobile;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.AssetManager;
import android.os.Looper;
import java.io.File;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.Collections;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.locks.LockSupport;
import java.util.function.BooleanSupplier;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import static org.junit.Assert.*;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.Shadows;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import org.robolectric.RobolectricTestRunner;

/** Robolectric plus the actual host JNI engine. Uses synthetic speech only. */
@RunWith(RobolectricTestRunner.class)
@Config(manifest=Config.NONE,sdk=35)
@LooperMode(LooperMode.Mode.PAUSED)
public final class AutoDraftsTest {
    private ActivityController<Activity> controller;
    private Activity activity;
    private Library library;
    private SharedPreferences preferences;

    @Before public void setUp() throws Exception {
        assertTrue("Native speech runtime is available", NativeDraft.available());
        CaptureService.recording = false;
        CaptureService.busy = false;
        controller = Robolectric.buildActivity(Activity.class).setup();
        activity = controller.get();
        AssetManager assets = activity.getAssets();
        assertTrue((Integer) AssetManager.class.getMethod("addAssetPath",String.class)
                .invoke(assets, System.getProperty("talkies.test.assets")) > 0);
        library = new Library(activity.getNoBackupFilesDir());
        preferences = activity.getSharedPreferences("auto_drafts",Context.MODE_PRIVATE);
        preferences.edit().clear().commit();
        AutoDrafts.pause(activity);
    }
    @After public void tearDown() {
        AutoDrafts.configure(activity,false,"en");
        AutoDrafts.pause(activity);
        CaptureService.recording = false;
        CaptureService.busy = false;
        Shadows.shadowOf(Looper.getMainLooper()).idle();
        controller.close();
    }
    private static void await(String reason, BooleanSupplier condition) {
        long end = System.nanoTime()+60_000_000_000L;
        while (!condition.getAsBoolean() && System.nanoTime()<end) {
            Shadows.shadowOf(Looper.getMainLooper()).idle();
            LockSupport.parkNanos(5_000_000L);
        }
        Shadows.shadowOf(Looper.getMainLooper()).idle();
        assertTrue(reason,condition.getAsBoolean());
    }
    private Library.Clip clip() throws Exception {
        File pending = library.begin();
        Files.copy(new File(System.getProperty("talkies.test.wav")).toPath(),pending.toPath(),StandardCopyOption.REPLACE_EXISTING);
        File finished = library.finish(pending,false);
        return library.automaticDraftCandidate(finished.getName().substring(0,finished.getName().length()-4));
    }
    private Set<String> pending() { return preferences.getStringSet("pending",Collections.emptySet()); }
    private String transcript(Library.Clip selected) {
        try { for(Library.Clip item:library.list()) if(item.id.equals(selected.id)) return item.transcript; }
        catch(Exception error) { throw new AssertionError(error); }
        return null;
    }
    private static byte[] hash(File file) throws Exception {
        return MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(file.toPath()));
    }
    private static boolean nativeRequestStarted() {
        try {
            java.lang.reflect.Field current = AutoDrafts.class.getDeclaredField("instance");
            current.setAccessible(true);
            java.lang.reflect.Field engine = AutoDrafts.class.getDeclaredField("draft");
            engine.setAccessible(true);
            Object draft = engine.get(current.get(null));
            if (draft == null) return false;
            java.lang.reflect.Field job = Draft.class.getDeclaredField("nativeJob");
            job.setAccessible(true);
            return job.get(draft) != null;
        } catch(Exception error) { throw new AssertionError(error); }
    }

    @Test public void defaultsOffAndDisabledStopsDoNotQueue() throws Exception {
        Library.Clip clip = clip();
        assertFalse(AutoDrafts.enabled(activity));
        assertEquals("en",AutoDrafts.language(activity));
        AutoDrafts.resume(activity,()->{});
        AutoDrafts.enqueue(activity,clip.file);
        assertTrue(pending().isEmpty());
        assertNull(AutoDrafts.status(activity));
        assertEquals("",transcript(clip));
    }
    @Test public void backgroundStopQueuesUntilVisibleAndUsesChosenLanguage() throws Exception {
        Library.Clip clip = clip();
        byte[] original = hash(clip.file);
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.enqueue(activity,clip.file);
        assertTrue(pending().contains(clip.id));
        assertEquals("",transcript(clip));
        AtomicInteger callbacks = new AtomicInteger();
        AutoDrafts.resume(activity,()->{
            assertSame(Looper.getMainLooper(),Looper.myLooper());
            callbacks.incrementAndGet();
        });
        await("Full automatic draft saved",()->!transcript(clip).isEmpty());
        String text = transcript(clip).toLowerCase();
        assertTrue(text.contains("atlas")&&text.contains("next check"));
        assertTrue("Activity receives save updates",callbacks.get()>1);
        await("Successful queue item removed",()->pending().isEmpty());
        assertArrayEquals(original,hash(clip.file));
        AutoDrafts.configure(activity,true,"uk");
        assertEquals("uk",AutoDrafts.language(activity));
        AutoDrafts.configure(activity,true,"ru");
        assertEquals("ru",AutoDrafts.language(activity));
        try { AutoDrafts.configure(activity,true,"de"); fail("Unsupported language accepted"); }
        catch(IllegalArgumentException expected) { }
    }
    @Test public void pausingCancelsAndNextForegroundCanResume() throws Exception {
        Library.Clip clip = clip();
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.resume(activity,()->{});
        AutoDrafts.enqueue(activity,clip.file);
        await("Native work started before pausing",AutoDraftsTest::nativeRequestStarted);
        AutoDrafts.pause(activity);
        assertTrue(pending().contains(clip.id));
        assertEquals("",transcript(clip));
        AutoDrafts.resume(activity,()->{});
        await("Paused item retried when visible",()->!transcript(clip).isEmpty());
        await("Paused item removed after saving",()->pending().isEmpty());
    }
    @Test public void recordingBlocksInferenceAndDisableClearsQueue() throws Exception {
        Library.Clip clip = clip();
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.resume(activity,()->{});
        CaptureService.recording=true;
        AutoDrafts.recordingStarted(activity);
        AutoDrafts.enqueue(activity,clip.file);
        assertTrue(pending().contains(clip.id));
        assertTrue(AutoDrafts.status(activity).contains("after recording stops"));
        assertEquals("",transcript(clip));
        AutoDrafts.configure(activity,false,"en");
        assertTrue(pending().isEmpty());
        assertTrue(clip.file.exists());
        assertEquals("",transcript(clip));
    }
    @Test public void newCaptureCancelsNativeWorkAndPendingDraftResumesAfterStop() throws Exception {
        Library.Clip clip = clip();
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.resume(activity,()->{});
        AutoDrafts.enqueue(activity,clip.file);
        await("Native work started before new recording",AutoDraftsTest::nativeRequestStarted);
        CaptureService.busy = true;
        AutoDrafts.recordingStarted(activity);
        assertEquals("",transcript(clip));
        assertTrue(pending().contains(clip.id));
        CaptureService.busy = false;
        AutoDrafts.recordingChanged(activity);
        await("Pending native request resumed after capture",()->!transcript(clip).isEmpty());
        await("Resumed draft removed from queue",()->pending().isEmpty());
    }
    @Test public void userCorrectionDuringInferenceIsPreserved() throws Exception {
        Library.Clip clip = clip();
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.resume(activity,()->{});
        AutoDrafts.enqueue(activity,clip.file);
        await("Recognition owns native request",AutoDraftsTest::nativeRequestStarted);
        library.saveTranscript(clip,"My verified correction");
        await("Generated result finished without replacing correction",()->pending().isEmpty());
        assertEquals("My verified correction",transcript(clip));
    }
    @Test public void deletedQueuedRecordingAndMetadataStayDeleted() throws Exception {
        Library.Clip clip = clip();
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.enqueue(activity,clip.file);
        library.delete(clip);
        AutoDrafts.resume(activity,()->{});
        await("Deleted item removed from queue",()->pending().isEmpty());
        assertFalse(clip.file.exists());
        assertFalse(new File(clip.file+".properties").exists());
    }
    private Library.Clip silent(long samples) throws Exception {
        File pending = library.begin();
        try (java.io.RandomAccessFile out = new java.io.RandomAccessFile(pending,"rw")) { out.setLength(44+samples*2); }
        File finished = library.finish(pending,false);
        return library.automaticDraftCandidate(finished.getName().substring(0,finished.getName().length()-4));
    }
    @Test public void silentAndOverlongRecordingsLeaveTheQueue() throws Exception {
        Library.Clip silent = silent(32000), overlong = silent(3601L*16000);
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.enqueue(activity,silent.file);
        AutoDrafts.enqueue(activity,overlong.file);
        AutoDrafts.resume(activity,()->{});
        await("Hopeless recordings are not kept for every visit",()->pending().isEmpty());
        assertTrue(silent.file.exists()&&overlong.file.exists());
        AutoDrafts.pause(activity);
        AutoDrafts.resume(activity,()->{});
        Shadows.shadowOf(Looper.getMainLooper()).idle();
        assertFalse(nativeRequestStarted());
    }
    @Test public void interruptedTriesAreNotCountedAndTwoFailuresEndTheQueue() throws Exception {
        Library.Clip clip = clip();
        String tries = "tries_"+clip.id;
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.enqueue(activity,clip.file);
        for (int visit=0; visit<3; visit++) {
            AutoDrafts.resume(activity,()->{});
            await("Native work started",AutoDraftsTest::nativeRequestStarted);
            assertEquals("Stored before the engine runs",1,preferences.getInt(tries,0));
            AutoDrafts.pause(activity);
            assertEquals("Leaving the screen gives the try back",0,preferences.getInt(tries,0));
        }
        assertTrue(pending().contains(clip.id));
        // As left behind when the engine ended the process twice.
        preferences.edit().putInt(tries,2).commit();
        AutoDrafts.resume(activity,()->{});
        await("Dropped without a third start",()->pending().isEmpty());
        assertFalse(nativeRequestStarted());
        assertFalse(preferences.contains(tries));
        assertEquals("",transcript(clip));
        assertTrue(AutoDrafts.status(activity).contains("Open the recording"));
    }
    @Test public void fullStorageNeverUsesUpTheTries() throws Exception {
        Library.Clip clip = clip();
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.pause(activity);
        AutoDrafts.enqueue(activity,clip.file);
        assertTrue(preferences.edit().commit());
        File stored = new File(activity.getDataDir(),"shared_prefs"), recordings = clip.file.getParentFile();
        assertTrue(stored.setWritable(false)&&recordings.setWritable(false));
        try {
            assertFalse("Nothing can be stored",preferences.edit().putInt("probe",1).commit());
            for (int visit=0; visit<3; visit++) {
                AutoDrafts.resume(activity,()->{});
                await("Save failure reported",()->!AutoDrafts.active(activity)
                        &&AutoDrafts.status(activity).contains("could not be saved"));
                assertTrue("Still queued",pending().contains(clip.id));
                AutoDrafts.pause(activity);
            }
        } finally { assertTrue(stored.setWritable(true)&&recordings.setWritable(true)); }
        AutoDrafts.resume(activity,()->{});
        await("Saved once there is room",()->!transcript(clip).isEmpty());
        await("Saved draft leaves the queue",()->pending().isEmpty());
    }
    @Test public void storageReadFailureKeepsQueueAndWaitsForExplicitRetry() throws Exception {
        Library.Clip clip = clip();
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.enqueue(activity,clip.file);
        java.nio.file.Path recordings = clip.file.getParentFile().toPath();
        java.nio.file.Path preserved = recordings.resolveSibling("preserved-recordings");
        Files.move(recordings,preserved);
        Files.write(recordings,new byte[]{1});
        try {
            AtomicInteger updates = new AtomicInteger();
            AutoDrafts.resume(activity,updates::incrementAndGet);
            await("Read failure reported",()->AutoDrafts.status(activity).contains("Check storage"));
            assertTrue("Read failure retains queue",pending().contains(clip.id));
            int count = updates.get();
            AutoDrafts.recordingChanged(activity);
            Shadows.shadowOf(Looper.getMainLooper()).idle();
            assertEquals("Read failure does not immediately retry",count,updates.get());
        } finally {
            Files.delete(recordings);
            Files.move(preserved,recordings);
        }
        assertEquals("",transcript(clip));
        AutoDrafts.pause(activity);
        AutoDrafts.resume(activity,()->{});
        await("Recovered storage permits a retry",()->!transcript(clip).isEmpty());
        await("Recovered queue item removed",()->pending().isEmpty());
    }
    @Test public void storageSaveFailureKeepsQueueAndSourceForRetry() throws Exception {
        Library.Clip clip = clip();
        byte[] original = hash(clip.file);
        AutoDrafts.configure(activity,true,"en");
        AutoDrafts.resume(activity,()->{});
        AutoDrafts.enqueue(activity,clip.file);
        await("Native inference started",AutoDraftsTest::nativeRequestStarted);
        java.nio.file.Path recordings = clip.file.getParentFile().toPath();
        java.nio.file.Path preserved = recordings.resolveSibling("preserved-recordings");
        Files.move(recordings,preserved);
        // The engine can finish its unchanged source. Publishing through a redirected
        // library path must fail and leave the request pending for a later retry.
        Files.createSymbolicLink(recordings,preserved);
        try {
            await("Save failure reported",()->AutoDrafts.status(activity).contains("could not be saved"));
            assertTrue("Save failure retains queue",pending().contains(clip.id));
            assertArrayEquals(original,hash(clip.file));
        } finally {
            Files.delete(recordings);
            Files.move(preserved,recordings);
        }
        assertEquals("",transcript(clip));
    }
}
