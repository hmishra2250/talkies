package com.talkies.mobile;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import java.io.File;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Opt-in native drafts. Only a resumed recorder may own a running engine. */
final class AutoDrafts {
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final ExecutorService DISK = Executors.newSingleThreadExecutor(runnable -> {
        Thread thread = new Thread(runnable, "Talkies automatic drafts");
        thread.setDaemon(true);
        return thread;
    });
    private static AutoDrafts instance;
    private static final int MAX_TRIES = 2;
    private final Context app;
    private final SharedPreferences preferences;
    private final Library library;
    private final Set<String> attempted = new HashSet<>();
    private volatile Activity owner;
    private Runnable changed;
    private volatile long generation;
    private Draft draft;
    private String activeId;
    private boolean tried;
    private String message;

    private AutoDrafts(Context context) {
        app = context.getApplicationContext();
        preferences = app.getSharedPreferences("auto_drafts", Context.MODE_PRIVATE);
        library = new Library(app.getNoBackupFilesDir());
    }

    private static AutoDrafts get(Context context) {
        if (instance == null || !instance.app.getNoBackupFilesDir().equals(context.getNoBackupFilesDir())) {
            if (instance != null) instance.suspend();
            instance = new AutoDrafts(context);
        }
        return instance;
    }

    static boolean enabled(Context context) {
        return context.getSharedPreferences("auto_drafts", Context.MODE_PRIVATE).getBoolean("enabled", false);
    }
    static String language(Context context) {
        String language = context.getSharedPreferences("auto_drafts", Context.MODE_PRIVATE).getString("language", "en");
        return validLanguage(language) ? language : "en";
    }
    static boolean available() { return NativeDraft.available(); }

    static void configure(Context context, boolean enabled, String language) {
        if (!validLanguage(language)) throw new IllegalArgumentException("Choose English, Russian or Ukrainian.");
        onMain(() -> {
            AutoDrafts queue = get(context);
            queue.suspend();
            queue.preferences.edit().putBoolean("enabled", enabled).putString("language", language).apply();
            queue.attempted.clear();
            queue.message = null;
            if (!enabled) for (String id : queue.pending()) queue.remove(id);
            queue.notifyChanged();
            queue.pump();
        });
    }

    /** A successful explicit stop queues the file. It never opens an engine in a service. */
    static void enqueue(Context context, File completed) {
        if (completed == null) return;
        onMain(() -> {
            AutoDrafts queue = get(context);
            if (!enabled(queue.app)) return;
            String name = completed.getName();
            if (!name.endsWith(".wav")) return;
            String id = name.substring(0, name.length() - 4);
            Set<String> pending = queue.pending();
            pending.add(id);
            queue.preferences.edit().putStringSet("pending", pending).apply();
            queue.attempted.remove(id);
            queue.message = null;
            queue.notifyChanged();
            queue.pump();
        });
    }

    static void resume(Activity activity, Runnable changed) {
        onMain(() -> {
            AutoDrafts queue = get(activity);
            if (queue.owner != activity) queue.suspend();
            queue.owner = activity;
            queue.changed = changed;
            queue.attempted.clear();
            queue.notifyChanged();
            queue.pump();
        });
    }

    static void pause(Activity activity) {
        onMain(() -> {
            AutoDrafts queue = get(activity);
            if (queue.owner != activity) return;
            queue.suspend();
            queue.owner = null;
            queue.changed = null;
        });
    }

    static void recordingStarted(Context context) {
        onMain(() -> {
            AutoDrafts queue = get(context);
            queue.suspend();
            queue.notifyChanged();
        });
    }

    /** A foreground UI can call this when capture changes state. */
    static void recordingChanged(Context context) {
        onMain(() -> {
            AutoDrafts queue = get(context);
            if (CaptureService.recording || CaptureService.busy) {
                if (queue.activeId != null) queue.suspend();
            } else queue.pump();
        });
    }

    /** A draft is running for this screen. It ends when the display sleeps. */
    static boolean active(Activity activity) {
        AutoDrafts queue = get(activity);
        return queue.owner == activity && queue.activeId != null;
    }

    static String status(Context context) {
        AutoDrafts queue = get(context);
        if (!enabled(context)) return null;
        if (!available()) return "Automatic drafts need the native speech build. Recordings are still saved.";
        if (queue.activeId != null) return "Making an automatic draft on this phone…";
        int count = queue.pending().size();
        if (count > 0 && (CaptureService.recording || CaptureService.busy))
            return "Automatic drafts will continue after recording stops.";
        if (queue.message != null) return queue.message;
        if (count > 0) return count + (count == 1 ? " draft waiting for Talkies to be open." : " drafts waiting for Talkies to be open.");
        return "Automatic drafts on · " + languageLabel(language(context));
    }

    private void pump() {
        if (activeId != null || !ready()) return;
        ArrayList<String> ids = new ArrayList<>(pending());
        Collections.sort(ids);
        ids.removeAll(attempted);
        if (ids.isEmpty()) return;
        final String id = ids.get(0);
        final long token = ++generation;
        activeId = id;
        attempted.add(id);
        notifyChanged();
        DISK.execute(() -> {
            Library.Clip candidate = null;
            String failure = null;
            try { candidate = library.automaticDraftCandidate(id); }
            catch (IOException | RuntimeException unavailable) {
                failure = "Automatic draft is waiting. Check storage or open the recording to try again.";
            }
            final Library.Clip selected = candidate;
            final String problem = failure;
            MAIN.post(() -> {
                if (!current(token)) return;
                if (problem != null) {
                    complete(token, problem);
                    return;
                }
                if (selected == null) {
                    remove(id);
                    complete(token, null);
                    return;
                }
                // Stored before the engine starts, so a recording that crashes Talkies also counts.
                if (!countTry(id)) {
                    remove(id);
                    complete(token, "Automatic draft could not finish. Open the recording to try again.");
                    return;
                }
                try {
                    final Draft started = draft = new Draft(owner);
                    // Availability is fixed when NativeDraft loads. The WebView path is never used.
                    draft.start(selected.file, language(app), (text, error) -> {
                        if (!current(token)) return;
                        draft = null;
                        if (error != null || text == null || text.trim().isEmpty()) {
                            Draft.Retry retry = started.retry();
                            if (retry == Draft.Retry.POINTLESS) {
                                remove(id);
                                complete(token, error);
                                return;
                            }
                            if (retry == Draft.Retry.LATER) undoTry();
                            else if (tries(id) >= MAX_TRIES) remove(id);
                            complete(token, "Automatic draft could not finish. Open the recording to try again.");
                            return;
                        }
                        DISK.execute(() -> {
                            boolean saved = false;
                            String saveFailure = null;
                            try { saved = library.saveAutomaticTranscript(selected, text, () -> current(token)); }
                            catch (IOException | RuntimeException unavailable) {
                                saveFailure = "Automatic draft could not be saved. Check storage or open the recording to try again.";
                            }
                            final boolean wrote = saved;
                            final String saveProblem = saveFailure;
                            MAIN.post(() -> {
                                if (!current(token)) return;
                                if (saveProblem != null) {
                                    undoTry();
                                    complete(token, saveProblem);
                                    return;
                                }
                                remove(id);
                                complete(token, wrote ? "Automatic draft saved. Check it against the audio." : "Recording kept. An existing edit or changed recording was left as it was.");
                            });
                        });
                    });
                } catch (RuntimeException | LinkageError unavailable) {
                    Draft previous = draft;
                    draft = null;
                    if (previous != null) previous.cancel();
                    complete(token, "Automatic draft could not start. Open the recording to try again.");
                }
            });
        });
    }

    private boolean ready() {
        Activity visible = owner;
        return visible != null && !visible.isFinishing() && !visible.isDestroyed()
                && enabled(app) && available() && !CaptureService.recording && !CaptureService.busy;
    }
    private boolean current(long token) { return token == generation && ready(); }
    private Set<String> pending() { return new HashSet<>(preferences.getStringSet("pending", Collections.emptySet())); }
    private void remove(String id) {
        Set<String> pending = pending();
        pending.remove(id);
        preferences.edit().putStringSet("pending", pending).remove(triesKey(id)).apply();
    }
    private static String triesKey(String id) { return "tries_" + id; }
    private int tries(String id) { return preferences.getInt(triesKey(id), 0); }
    private boolean countTry(String id) {
        int tries = tries(id);
        if (tries >= MAX_TRIES) return false;
        // Full storage makes commit fail after the count has already gone up in memory.
        preferences.edit().putInt(triesKey(id), tries + 1).commit();
        tried = true;
        return true;
    }
    /** Leaving the screen, a new recording or full storage says nothing about this recording. */
    private void undoTry() {
        if (tried && activeId != null)
            preferences.edit().putInt(triesKey(activeId), Math.max(0, tries(activeId) - 1)).apply();
        tried = false;
    }
    private void complete(long token, String result) {
        if (token != generation) return;
        activeId = null;
        tried = false;
        message = result;
        notifyChanged();
        pump();
    }
    private void suspend() {
        generation++;
        if (activeId != null) attempted.remove(activeId);
        undoTry();
        Draft previous = draft;
        draft = null;
        activeId = null;
        if (previous != null) previous.cancel();
    }
    private void notifyChanged() { if (owner != null && changed != null) changed.run(); }
    private static boolean validLanguage(String language) {
        return "en".equals(language) || "ru".equals(language) || "uk".equals(language);
    }
    private static String languageLabel(String language) {
        return "ru".equals(language) ? "Russian" : "uk".equals(language) ? "Ukrainian" : "English";
    }
    private static void onMain(Runnable action) {
        if (Looper.myLooper() == Looper.getMainLooper()) action.run(); else MAIN.post(action);
    }
}
