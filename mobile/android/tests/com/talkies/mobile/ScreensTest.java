package com.talkies.mobile;

import android.app.Activity;
import android.app.Application;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.widget.TextView;
import java.io.File;
import java.io.RandomAccessFile;
import java.nio.file.Files;
import java.util.concurrent.locks.LockSupport;
import java.util.function.BooleanSupplier;
import org.junit.Before;
import org.junit.Test;
import static org.junit.Assert.*;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import static org.robolectric.Shadows.shadowOf;

/** The real recorder and recording screens over invented recordings. */
@RunWith(RobolectricTestRunner.class)
@Config(manifest=Config.NONE,sdk={26,35},application=TalkiesApp.class)
@LooperMode(LooperMode.Mode.PAUSED)
public final class ScreensTest {
    private final Application app = RuntimeEnvironment.getApplication();
    private final Library library = new Library(app.getNoBackupFilesDir());

    @Before public void setUp() {
        CaptureService.recording = false;
        CaptureService.busy = false;
        CaptureService.message = null;
    }
    private static void await(String reason, BooleanSupplier condition) {
        long end = System.nanoTime() + 10_000_000_000L;
        while (!condition.getAsBoolean() && System.nanoTime() < end) {
            shadowOf(Looper.getMainLooper()).idle();
            LockSupport.parkNanos(2_000_000L);
        }
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue(reason, condition.getAsBoolean());
    }
    private static boolean shows(Activity activity, String text) {
        return find(activity.getWindow().getDecorView(), text) != null;
    }
    private static TextView find(View view, String text) {
        if (view.getVisibility() != View.VISIBLE) return null;
        if (view instanceof TextView && ((TextView) view).getText().toString().contains(text)) return (TextView) view;
        if (view instanceof ViewGroup) for (int at = 0; at < ((ViewGroup) view).getChildCount(); at++) {
            TextView found = find(((ViewGroup) view).getChildAt(at), text);
            if (found != null) return found;
        }
        return null;
    }
    private File unfinished() throws Exception {
        File pending = library.begin();
        try (RandomAccessFile out = new RandomAccessFile(pending, "rw")) { out.write(new byte[44 + 32000]); }
        return pending;
    }

    @Test public void reopeningRecoversARecordingThatCouldNotBeSaved() throws Exception {
        library.rename(saved(unfinished()), "Atlas planning");
        File recordings = new File(app.getNoBackupFilesDir(), "recordings");
        File stuck = unfinished();
        File blocker = new File(recordings, stuck.getName());
        assertTrue(blocker.mkdir());
        try { library.finish(stuck, false); fail("Saving should have failed"); }
        catch (java.io.IOException expected) { assertTrue(stuck.exists()); }
        CaptureService.message = CaptureService.NOT_RECOVERED;

        try (ActivityController<MainActivity> screen = Robolectric.buildActivity(MainActivity.class).setup()) {
            await("Warned", () -> shows(screen.get(), "Some audio still needs recovery"));
            assertTrue("Saved recordings stay listed", shows(screen.get(), "Atlas planning"));
            screen.pause();
            Files.delete(blocker.toPath());
            screen.resume();
            await("Recovered", () -> shows(screen.get(), "Recording interrupted"));
            await("No stale warning", () -> !shows(screen.get(), "needs recovery") && CaptureService.message == null);
            assertEquals(2, library.list().size());
            assertFalse(stuck.exists());
        }
    }
    private Library.Clip saved(File pending) throws Exception {
        File file = library.finish(pending, false);
        for (Library.Clip clip : library.list()) if (clip.file.equals(file)) return clip;
        throw new AssertionError("Recording was not saved");
    }
}
