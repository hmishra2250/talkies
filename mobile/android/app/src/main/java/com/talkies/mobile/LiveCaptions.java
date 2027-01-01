package com.talkies.mobile;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Disposable foreground preview of the WAV already being saved by CaptureService. */
final class LiveCaptions {
    interface Listener { void onUpdate(String text, String message); }
    private static final ExecutorService ENGINE = Executors.newSingleThreadExecutor(runnable -> {
        Thread thread = new Thread(runnable, "Talkies live captions");
        thread.setDaemon(true);
        return thread;
    });
    private static final int FRAME_BYTES = 3200;
    private final Context app;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile Request request;

    LiveCaptions(Context context) { app = context.getApplicationContext(); }

    static boolean available() { return NativeDraft.available(); }
    boolean running() { return request != null; }

    void start(File recording, String language, Listener listener) {
        stop();
        if (!available() || recording == null || !CaptureService.recording
                || !recording.equals(CaptureService.captionSource())) return;
        if (!"en".equals(language) && !"ru".equals(language) && !"uk".equals(language)) return;
        // A late opt-in starts with the current audio, rather than replaying a long backlog.
        Request next = new Request(recording, language, listener,
                44 + Math.max(0, recording.length() - 44) / FRAME_BYTES * FRAME_BYTES);
        request = next;
        listener.onUpdate("", "Preparing captions on this phone…");
        ENGINE.execute(() -> run(next));
    }

    void stop() {
        Request previous = request;
        request = null;
        if (previous != null) previous.stopped = true;
        main.removeCallbacksAndMessages(null);
    }

    private boolean current(Request next) {
        return request == next && !next.stopped && CaptureService.recording
                && next.recording.equals(CaptureService.captionSource());
    }

    private void run(Request next) {
        long session = 0;
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
            NativeDraft.Cancellation cancellation = () -> {
                if (!current(next)) throw new IOException("Captions stopped");
            };
            cancellation.check();
            File directory = new File(app.getNoBackupFilesDir(), "speech-models");
            File model = NativeDraft.install(directory, "model.tzf", NativeDraft.MODEL_SHA,
                    () -> app.getAssets().open("asr/model.tzf"), cancellation);
            File vad = NativeDraft.install(directory, "silero_vad.onnx", NativeDraft.VAD_SHA,
                    () -> app.getAssets().open("asr/silero_vad.onnx"), cancellation);
            cancellation.check();
            session = NativeDraft.open(model.getPath(), vad.getPath(), next.language);
            if (session == 0) throw new IOException("The speech engine did not open");
            try (RandomAccessFile audio = new RandomAccessFile(next.recording, "r")) {
                Preview preview = new Preview();
                byte[] frame = new byte[FRAME_BYTES];
                // Loading the model can take a while on a slow phone. That is not falling behind.
                long position = startPosition(next.offset, audio.length());
                long lastUpdate = 0;
                long lastFrame = SystemClock.elapsedRealtime();
                post(next, "", "Captions from now · experimental · not saved");
                while (current(next)) {
                    long bytes = audio.length() - position;
                    if (bytes > 10L * 32000)
                        throw new IOException("Captions could not keep up. Recording continues. Try a draft after stopping.");
                    if (bytes < 0) throw new IOException("Recording changed during preview");
                    if (bytes < FRAME_BYTES) {
                        if (SystemClock.elapsedRealtime() - lastFrame >= 15_000)
                            throw new IOException("No new audio available for preview");
                        Thread.sleep(50);
                        continue;
                    }
                    position = readFrame(audio, position, frame);
                    lastFrame = SystemClock.elapsedRealtime();
                    String text = preview.apply(NativeDraft.push(session, frame, frame.length));
                    long now = SystemClock.elapsedRealtime();
                    if (now - lastUpdate >= 400) {
                        lastUpdate = now;
                        post(next, text, "Captions from now · experimental · not saved");
                    }
                }
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (IOException | JSONException | RuntimeException | LinkageError error) {
            if (current(next)) main.post(() -> {
                if (!current(next)) return;
                request = null;
                next.stopped = true;
                next.listener.onUpdate("", "Captions stopped. Recording continues. You can make a draft after saving.");
            });
        } finally {
            if (session != 0) NativeDraft.close(session);
        }
    }

    private void post(Request next, String text, String message) {
        main.post(() -> { if (current(next)) next.listener.onUpdate(text, message); });
    }

    /** Starts where the user asked, or a few seconds back from now if loading took longer. */
    static long startPosition(long asked, long length) {
        long newest = 44 + Math.max(0, length - 44) / FRAME_BYTES * FRAME_BYTES;
        return Math.max(asked, newest - 50L * FRAME_BYTES);
    }

    /** Reads one complete frame and ignores a writer's trailing half-sample or short frame. */
    static long readFrame(RandomAccessFile audio, long position, byte[] frame) throws IOException {
        if (position < 44 || (position - 44) % FRAME_BYTES != 0 || frame.length != FRAME_BYTES)
            throw new IOException("Invalid live audio frame");
        if (audio.length() - position < FRAME_BYTES) return position;
        audio.seek(position);
        audio.readFully(frame);
        return position + frame.length;
    }

    private static final class Request {
        final File recording;
        final String language;
        final Listener listener;
        final long offset;
        volatile boolean stopped;
        Request(File recording, String language, Listener listener, long offset) {
            this.recording = recording;
            this.language = language;
            this.listener = listener;
            this.offset = offset;
        }
    }

    /** Keeps only a short preview. Nothing is written to the recording or its saved draft. */
    static final class Preview {
        private static final int MAX_TEXT = 1200;
        private final StringBuilder committed = new StringBuilder();
        private String partial = "";

        String apply(String json) throws JSONException {
            JSONArray events = new JSONArray(json);
            for (int index = 0; index < events.length(); index++) {
                JSONObject event = events.getJSONObject(index);
                String type = event.getString("type");
                if ("commit".equals(type) || "replace".equals(type)) {
                    if ("replace".equals(type)) committed.setLength(0);
                    append(committed, event.optJSONArray("words"));
                    partial = "";
                    if (committed.length() > MAX_TEXT) {
                        int cut = committed.length() - MAX_TEXT;
                        if (Character.isLowSurrogate(committed.charAt(cut))) cut++;
                        committed.delete(0, cut);
                    }
                } else if ("partial".equals(type)) {
                    StringBuilder pending = new StringBuilder();
                    append(pending, event.optJSONArray("open"));
                    append(pending, event.optJSONArray("tail"));
                    partial = pending.toString();
                    if (partial.length() > MAX_TEXT) partial = partial.substring(partial.length() - MAX_TEXT);
                }
            }
            return (committed.toString() + (committed.length() > 0 && !partial.isEmpty() ? " " : "") + partial).trim();
        }

        private static void append(StringBuilder target, JSONArray words) throws JSONException {
            if (words == null) return;
            for (int index = 0; index < words.length(); index++) {
                JSONObject word = words.getJSONObject(index);
                String value = word.getString("text");
                if (target.length() > 0 && !word.optBoolean("join") && !value.startsWith("\n")
                        && target.charAt(target.length() - 1) != '\n') target.append(' ');
                target.append(value);
            }
        }
    }
}
