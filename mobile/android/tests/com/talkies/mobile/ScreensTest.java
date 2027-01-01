package com.talkies.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.content.Intent;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.TextView;
import java.io.File;
import java.io.RandomAccessFile;
import java.lang.reflect.Method;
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
import org.robolectric.shadows.ShadowAlertDialog;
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
    private static boolean staysOn(Activity activity) {
        return (activity.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) != 0;
    }
    @Test public void screenStaysOnOnlyWhileDrafting() throws Exception {
        assertTrue("Native speech runtime is available", NativeDraft.available());
        Library.Clip clip = saved(unfinished());
        AutoDrafts.configure(app, true, "en");
        AutoDrafts.enqueue(app, clip.file);
        try (ActivityController<MainActivity> screen = Robolectric.buildActivity(MainActivity.class).setup()) {
            assertTrue("An automatic draft keeps the display awake", staysOn(screen.get()));
            screen.pause();
            assertFalse(staysOn(screen.get()));
            screen.resume();
            assertTrue(staysOn(screen.get()));
            await("Draft ended", () -> !AutoDrafts.active(screen.get()));
            assertFalse("An idle recorder may sleep", staysOn(screen.get()));
        } finally { AutoDrafts.configure(app, false, "en"); }

        Intent open = new Intent(app, DetailActivity.class).putExtra("id", clip.id);
        try (ActivityController<DetailActivity> screen = Robolectric.buildActivity(DetailActivity.class, open).setup()) {
            await("Opened", () -> find(screen.get().getWindow().getDecorView(), "Make local draft").isEnabled());
            assertFalse(staysOn(screen.get()));
            Method start = DetailActivity.class.getDeclaredMethod("startDraft", String.class);
            start.setAccessible(true);
            start.invoke(screen.get(), "en");
            assertTrue("A manual draft keeps the display awake", staysOn(screen.get()));
            find(screen.get().getWindow().getDecorView(), "Stop draft generation").performClick();
            assertFalse(staysOn(screen.get()));
        }
    }
    private ActivityController<DetailActivity> open(Library.Clip clip, String transcript) throws Exception {
        ActivityController<DetailActivity> screen = Robolectric.buildActivity(DetailActivity.class,
                new Intent(app, DetailActivity.class).putExtra("id", clip.id)).setup();
        await("Saved transcript shown", () -> shows(screen.get(), transcript));
        return screen;
    }
    private static AlertDialog dialog(String title) {
        await(title, () -> {
            AlertDialog latest = ShadowAlertDialog.getLatestAlertDialog();
            return latest != null && latest.isShowing() && title.contentEquals(shadowOf(latest).getTitle());
        });
        return ShadowAlertDialog.getLatestAlertDialog();
    }
    private static EditText input(View view) {
        if (view instanceof EditText) return (EditText) view;
        if (view instanceof ViewGroup) for (int at = 0; at < ((ViewGroup) view).getChildCount(); at++) {
            EditText found = input(((ViewGroup) view).getChildAt(at));
            if (found != null) return found;
        }
        return null;
    }
    private static void back(AlertDialog dialog) {
        dialog.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_BACK));
        dialog.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_BACK));
        shadowOf(Looper.getMainLooper()).idle();
    }
    private String transcript(Library.Clip clip) {
        try { for (Library.Clip item : library.list()) if (item.id.equals(clip.id)) return item.transcript; }
        catch (java.io.IOException error) { throw new AssertionError(error); }
        return null;
    }
    private Library.Unsaved kept(Library.Clip clip) {
        try { return library.unsaved(clip); }
        catch (java.io.IOException error) { throw new AssertionError(error); }
    }

    @Test public void rotationAndBackKeepTypedCorrections() throws Exception {
        Library.Clip clip = saved(unfinished());
        library.saveTranscript(clip, "Atlas ships on Tuesday.");
        try (ActivityController<DetailActivity> screen = open(clip, "Atlas ships")) {
            find(screen.get().getWindow().getDecorView(), "Edit draft").performClick();
            input(dialog("Edit draft").getWindow().getDecorView()).setText("Atlas ships on Thursday.");
            screen.recreate();
            AlertDialog editor = dialog("Edit draft");
            assertEquals("Atlas ships on Thursday.", input(editor.getWindow().getDecorView()).getText().toString());
            assertEquals("Atlas ships on Tuesday.", transcript(clip));

            back(editor);
            dialog("Discard your changes?").getButton(AlertDialog.BUTTON_NEGATIVE).performClick();
            shadowOf(Looper.getMainLooper()).idle();
            assertTrue("Back does not close changed text", editor.isShowing());
            editor.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
            await("Saved", () -> "Atlas ships on Thursday.".equals(transcript(clip)));
            await("Nothing left over", () -> kept(clip) == null && !editor.isShowing());
        }
    }
    @Test public void discardedCorrectionsStayDiscarded() throws Exception {
        Library.Clip clip = saved(unfinished());
        library.saveTranscript(clip, "Atlas ships on Tuesday.");
        try (ActivityController<DetailActivity> screen = open(clip, "Atlas ships")) {
            find(screen.get().getWindow().getDecorView(), "Edit draft").performClick();
            AlertDialog editor = dialog("Edit draft");
            input(editor.getWindow().getDecorView()).setText("Wrong");
            screen.pause().stop();
            assertEquals("Wrong", kept(clip).text);
            screen.start().resume();
            editor.getButton(AlertDialog.BUTTON_NEGATIVE).performClick();
            dialog("Discard your changes?").getButton(AlertDialog.BUTTON_POSITIVE).performClick();
            await("Discarded", () -> kept(clip) == null && !editor.isShowing());
            assertEquals("Atlas ships on Tuesday.", transcript(clip));
        }
    }
    @Test public void keptCorrectionsReopenDuringAnotherRecording() throws Exception {
        Library.Clip clip = saved(unfinished());
        library.saveTranscript(clip, "Atlas ships on Tuesday.");
        library.keepUnsaved(clip, true, "Atlas ships on Thursday.");
        CaptureService.recording = true;
        try (ActivityController<DetailActivity> screen = open(clip, "Atlas ships")) {
            AlertDialog editor = dialog("Edit draft");
            EditText input = input(editor.getWindow().getDecorView());
            assertEquals("Atlas ships on Thursday.", input.getText().toString());
            input.setText("Atlas ships on Friday.");
            editor.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
            await("Saved", () -> "Atlas ships on Friday.".equals(transcript(clip)) && !editor.isShowing());
            CaptureService.recording = false;
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));
            assertSame("Older text does not come back", editor, ShadowAlertDialog.getLatestAlertDialog());
        } finally { CaptureService.recording = false; }
    }
    @Test public void draftWaitingForReviewIsNotReplacedDuringAnotherRecording() throws Exception {
        Library.Clip clip = saved(unfinished());
        library.saveTranscript(clip, "My corrected names.");
        library.keepUnsaved(clip, false, "A better draft.");
        CaptureService.recording = true;
        try (ActivityController<DetailActivity> screen = open(clip, "My corrected names.")) {
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));
            assertTrue(shows(screen.get(), "Your new draft will open for review"));
            assertFalse(find(screen.get().getWindow().getDecorView(), "Edit draft").isEnabled());
            screen.pause().stop();
            assertEquals("A better draft.", kept(clip).text);
            screen.start().resume();
            CaptureService.recording = false;
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));
            dialog("Review new draft").getButton(AlertDialog.BUTTON_NEGATIVE).performClick();
            await("Kept previous", () -> kept(clip) == null);
            shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));
            assertTrue(find(screen.get().getWindow().getDecorView(), "Edit draft").isEnabled());
        } finally { CaptureService.recording = false; }
    }
    @Test public void finishedDraftWaitsForReviewAfterLeaving() throws Exception {
        Library.Clip clip = saved(unfinished());
        library.saveTranscript(clip, "My corrected names.");
        Method review = DetailActivity.class.getDeclaredMethod("reviewDraft", Library.Clip.class, String.class);
        review.setAccessible(true);
        try (ActivityController<DetailActivity> screen = open(clip, "My corrected names.")) {
            review.invoke(screen.get(), library.list().get(0), "A better draft.");
            AlertDialog shown = dialog("Review new draft");
            screen.pause().stop();
            assertTrue("Checking a name in another app keeps the review", shown.isShowing());
            screen.start().resume();
            assertTrue(shown.isShowing());
        }
        try (ActivityController<DetailActivity> screen = open(clip, "My corrected names.")) {
            AlertDialog again = dialog("Review new draft");
            assertEquals("My corrected names.", transcript(clip));
            again.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
            await("Accepted", () -> "A better draft.".equals(transcript(clip)));
            await("Nothing left over", () -> kept(clip) == null);
        }
        library.keepUnsaved(clip, true, "Private words");
        library.delete(clip);
        File[] left = clip.file.getParentFile().listFiles();
        assertEquals("Deleting a recording removes its unsaved text", 0, left.length);
    }
    private Library.Clip saved(File pending) throws Exception {
        File file = library.finish(pending, false);
        for (Library.Clip clip : library.list()) if (clip.file.equals(file)) return clip;
        throw new AssertionError("Recording was not saved");
    }
}
