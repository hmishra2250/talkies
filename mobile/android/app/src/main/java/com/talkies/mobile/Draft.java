package com.talkies.mobile;

import android.app.Activity;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;
import org.json.JSONArray;
import org.json.JSONException;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.RejectedExecutionException;

/** Local, cancellable TinyASR drafts of saved PCM audio. The original always remains intact. */
public final class Draft {
    public interface Listener { void onResult(String text, String error); }
    /** What a finished request without text says about trying the same recording again. */
    enum Retry { LATER, ENGINE_FAILED, POINTLESS }

    /** The recording itself cannot be drafted here, whatever the engine or storage does. */
    private static final class UnsuitableAudio extends IOException {
        UnsuitableAudio(String message) { super(message); }
    }

    private static final String ORIGIN = "https://talkies.invalid";
    private static final String PAGE = ORIGIN + "/asr/index.html";
    private static final int MAX_SECONDS = 3600;
    private static final int MAX_SAMPLES = 30 * 16000;
    // Keep at most one draft model in memory, including across rapid screen changes.
    private static final ThreadPoolExecutor NATIVE_WORKER = new ThreadPoolExecutor(1, 1, 15,
            TimeUnit.SECONDS, new ArrayBlockingQueue<>(1), runnable -> {
                Thread thread = new Thread(runnable, "Talkies native draft");
                thread.setDaemon(true);
                return thread;
            });
    static { NATIVE_WORKER.allowCoreThreadTimeOut(true); }
    private final Activity activity;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile int generation;
    private Listener listener;
    private WebView web;
    private ExecutorService io;
    private Future<?> nativeJob;
    private File file;
    private long length;
    private long modified;
    private long offset;
    private final StringBuilder text = new StringBuilder();
    private Runnable timeout;
    private boolean pageStarted;
    private volatile Retry retry = Retry.LATER;
    private String language = "en";

    public Draft(Activity activity) { this.activity = activity; }

    /** Read from the result callback, before another start. */
    Retry retry() { return retry; }

    /** Called from the visible detail screen, after the user chooses to create a draft. */
    public void start(File wav, Listener completion) { start(wav, "en", completion); }

    public void start(File wav, String selectedLanguage, Listener completion) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            main.post(() -> start(wav, selectedLanguage, completion));
            return;
        }
        cancel();
        if (!"en".equals(selectedLanguage) && !"ru".equals(selectedLanguage)
                && !"uk".equals(selectedLanguage)) {
            completion.onResult(null, "Choose English, Russian or Ukrainian for this bundled model.");
            return;
        }
        language = selectedLanguage;
        listener = completion;
        file = wav;
        offset = 44;
        text.setLength(0);
        pageStarted = false;
        retry = Retry.LATER;
        final int token = generation;
        io = Executors.newSingleThreadExecutor();
        io.execute(() -> {
            String problem = null;
            long[] snapshot = null;
            try {
                snapshot = validate(wav);
            } catch (IOException | RuntimeException error) {
                if (error instanceof UnsuitableAudio && token == generation) retry = Retry.POINTLESS;
                problem = error.getMessage() == null
                        ? "This recording could not be read. Your original is saved." : error.getMessage();
            }
            final String result = problem;
            final long[] metadata = snapshot;
            main.post(() -> {
                if (!current(token)) return;
                if (result != null) finish(token, null, result);
                else {
                    length = metadata[0];
                    modified = metadata[1];
                    if (NativeDraft.available()) startNativeRuntime(token);
                    else createRuntime(token);
                }
            });
        });
    }

    /** Cancellation produces no result callback, and drops results already in flight. */
    public void cancel() {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            main.post(this::cancel);
            return;
        }
        generation++;
        listener = null;
        clearResources();
    }

    private boolean current(int token) { return token == generation && listener != null; }

    static long[] validate(File wav) throws IOException {
        if (wav == null || !wav.isFile()) throw new IOException("This recording is no longer available.");
        long length = wav.length();
        long modified = wav.lastModified();
        if (length <= 44 || (length - 44) % 2 != 0)
            throw new UnsuitableAudio("This recording does not contain complete audio. Keep it for desktop recovery.");
        if (length - 44 > MAX_SECONDS * 32000L)
            throw new UnsuitableAudio("Local drafts support recordings up to 60 minutes. Export this recording to Talkies Desktop for transcription.");
        try (RandomAccessFile input = new RandomAccessFile(wav, "r")) {
            byte[] header = new byte[44];
            input.readFully(header);
            if (!ascii(header, 0, "RIFF") || !ascii(header, 8, "WAVE")
                    || !ascii(header, 12, "fmt ") || little(header, 16, 4) != 16
                    || little(header, 20, 2) != 1 || little(header, 22, 2) != 1
                    || little(header, 24, 4) != 16000 || little(header, 28, 4) != 32000
                    || little(header, 32, 2) != 2 || little(header, 34, 2) != 16
                    || !ascii(header, 36, "data") || little(header, 40, 4) != length - 44
                    || little(header, 4, 4) != length - 8)
                throw new UnsuitableAudio("Local drafts need Talkies' 16 kHz mono WAV format. Export this file to the desktop to transcribe it.");
        }
        return new long[] {length, modified};
    }

    private static boolean ascii(byte[] bytes, int at, String value) {
        for (int i = 0; i < value.length(); i++) if (bytes[at + i] != value.charAt(i)) return false;
        return true;
    }

    private static long little(byte[] bytes, int at, int count) {
        long value = 0;
        for (int i = 0; i < count; i++) value |= (bytes[at + i] & 255L) << (8 * i);
        return value;
    }

    private void startNativeRuntime(final int token) {
        final File source = file;
        final long expectedLength = length;
        final long expectedModified = modified;
        final String selectedLanguage = language;
        final File modelDirectory = new File(activity.getNoBackupFilesDir(), "speech-models");
        final android.content.res.AssetManager assets = activity.getAssets();
        armTimeout(token, 120000, "The local speech engine took too long to load. Your recording is saved. Try again or use Talkies Desktop.");
        try {
            nativeJob = NATIVE_WORKER.submit(() -> {
                long session = 0;
                try {
                    NativeDraft.Cancellation cancelled = () -> {
                        if (token != generation || Thread.currentThread().isInterrupted())
                            throw new IOException("Transcription cancelled.");
                    };
                    File model = NativeDraft.install(modelDirectory, "model.tzf", NativeDraft.MODEL_SHA,
                            () -> assets.open("asr/model.tzf"), cancelled);
                    File vad = NativeDraft.install(modelDirectory, "silero_vad.onnx", NativeDraft.VAD_SHA,
                            () -> assets.open("asr/silero_vad.onnx"), cancelled);
                    cancelled.check();
                    retry = Retry.ENGINE_FAILED;
                    session = NativeDraft.open(model.getAbsolutePath(), vad.getAbsolutePath(), selectedLanguage);
                    if (session == 0) throw new IOException("The local speech model could not start.");
                    StringBuilder recognized = new StringBuilder();
                    try (RandomAccessFile input = new RandomAccessFile(source, "r")) {
                        input.seek(44);
                        byte[] frame = new byte[3200];
                        long remaining = expectedLength - 44;
                        long nextHeartbeat = 0;
                        while (remaining > 0) {
                            cancelled.check();
                            int count = (int) Math.min(frame.length, remaining);
                            input.readFully(frame, 0, count);
                            collectEvents(recognized, NativeDraft.push(session, frame, count));
                            remaining -= count;
                            long now = System.nanoTime();
                            if (now >= nextHeartbeat) {
                                requireUnchanged(source, expectedLength, expectedModified);
                                nextHeartbeat = now + 1000000000L;
                                main.post(() -> {
                                    if (current(token)) armTimeout(token, 90000,
                                            "Local transcription took too long. Your recording is saved. Try again or use Talkies Desktop.");
                                });
                            }
                        }
                        cancelled.check();
                        requireUnchanged(source, expectedLength, expectedModified);
                        collectEvents(recognized, NativeDraft.finish(session));
                        cancelled.check();
                    }
                    String result = recognized.toString().trim();
                    if (result.isEmpty()) retry = Retry.POINTLESS;
                    main.post(() -> finish(token, result.isEmpty() ? null : result,
                            result.isEmpty() ? "No speech was recognized. Choose the recording's language and try again. Your audio and previous draft are saved." : null));
                } catch (IOException | JSONException | RuntimeException | LinkageError error) {
                    main.post(() -> finish(token, null,
                            "The local speech engine could not finish. Your recording and previous draft are saved. Try again or export to Talkies Desktop."));
                } finally {
                    if (session != 0) NativeDraft.close(session);
                }
            });
        } catch (RejectedExecutionException busy) {
            finish(token, null, "The previous draft is still stopping. Wait a moment and try again. Your recording is saved.");
        }
    }

    private static void requireUnchanged(File source, long length, long modified) throws IOException {
        if (!source.isFile() || source.length() != length || source.lastModified() != modified)
            throw new IOException("The recording changed during transcription.");
    }

    /** Partials are provisional. Only committed words and final replacements become a saved draft. */
    static void collectEvents(StringBuilder result, String json) throws JSONException {
        JSONArray events = new JSONArray(json);
        for (int at = 0; at < events.length(); at++) {
            JSONObject event = events.getJSONObject(at);
            String type = event.getString("type");
            if (!"commit".equals(type) && !"replace".equals(type)) continue;
            if ("replace".equals(type)) result.setLength(0);
            JSONArray words = event.getJSONArray("words");
            for (int index = 0; index < words.length(); index++) {
                JSONObject word = words.getJSONObject(index);
                String value = word.getString("text");
                if (value.isEmpty()) continue;
                if (result.length() > 0 && !word.optBoolean("join") && result.charAt(result.length() - 1) != '\n')
                    result.append(' ');
                result.append(value);
                if (result.length() > 1000000) throw new JSONException("The draft is too long.");
            }
        }
    }

    private void createRuntime(final int token) {
        try {
            web = new WebView(activity);
            WebSettings settings = web.getSettings();
            settings.setJavaScriptEnabled(true);
            // Only bundled assets load here. Avoid contacting the URL-checking service.
            settings.setSafeBrowsingEnabled(false);
            settings.setAllowFileAccess(false);
            settings.setAllowContentAccess(false);
            settings.setBlockNetworkLoads(true);
            settings.setBlockNetworkImage(true);
            settings.setDomStorageEnabled(false);
            settings.setGeolocationEnabled(false);
            settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
            settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
            settings.setMediaPlaybackRequiresUserGesture(true);
            web.setSaveEnabled(false);
            CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
            web.setWebChromeClient(new WebChromeClient() {
                @Override public void onPermissionRequest(PermissionRequest request) { request.deny(); }
            });
            web.setWebViewClient(new WebViewClient() {
                @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                    return true;
                }
                @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                    return asset(request.getUrl(), request.getMethod());
                }
                @Override public void onPageStarted(WebView view, String url, Bitmap favicon) {
                    if (!PAGE.equals(url)) finish(token, null, "The local speech engine could not open safely.");
                }
                @Override public void onPageFinished(WebView view, String url) {
                    if (!current(token) || pageStarted || !PAGE.equals(url)) return;
                    pageStarted = true;
                    loadModel(token);
                }
                @Override public void onReceivedError(WebView view, WebResourceRequest request,
                        android.webkit.WebResourceError error) {
                    if (request.isForMainFrame()) finish(token, null, "The local speech engine could not start. Update Android System WebView and try again.");
                }
                @Override public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail detail) {
                    finish(token, null, "Android closed the local speech engine. Your recording is saved. Close other apps and try again.");
                    return true;
                }
            });
            armTimeout(token, 120000, "The local speech engine took too long to load. Update Android System WebView or export to the desktop.");
            web.loadUrl(PAGE);
        } catch (RuntimeException error) {
            finish(token, null, "Local drafts could not start. Check that Android System WebView is installed and up to date.");
        }
    }

    private WebResourceResponse asset(Uri uri, String method) {
        String path = uri.getPath();
        if (!"GET".equals(method) || !"https".equals(uri.getScheme())
                || !"talkies.invalid".equals(uri.getHost()) || uri.getPort() != -1
                || uri.getQuery() != null || uri.getFragment() != null)
            return denied();
        InputStream source;
        String mime;
        try {
            if ("/asr/index.html".equals(path)) {
                mime = "text/html";
                String html = "<!doctype html><meta charset=utf-8><script src='/asr/engine.js'></script>";
                source = new ByteArrayInputStream(html.getBytes(StandardCharsets.UTF_8));
            } else if ("/asr/engine.js".equals(path) || "/asr/tiny.wasm".equals(path)
                    || "/asr/model.tzf".equals(path)) {
                mime = path.endsWith(".js") ? "application/javascript"
                        : path.endsWith(".wasm") ? "application/wasm" : "application/octet-stream";
                source = activity.getAssets().open(path.substring(1));
            } else return denied();
        } catch (IOException error) { return denied(); }
        Map<String, String> headers = new HashMap<>();
        headers.put("Content-Security-Policy", "default-src 'none'; script-src 'self' 'unsafe-eval'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'");
        headers.put("Cache-Control", "no-store");
        headers.put("X-Content-Type-Options", "nosniff");
        return new WebResourceResponse(mime, "UTF-8", 200, "OK", headers, source);
    }

    private static WebResourceResponse denied() {
        return new WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
                new HashMap<>(), new ByteArrayInputStream(new byte[0]));
    }

    private void loadModel(int token) {
        String script = "window.__talkiesState='loading';"
                + "Promise.all([fetch('/asr/tiny.wasm').then(r=>{if(!r.ok)throw Error();return r.arrayBuffer()}),"
                + "fetch('/asr/model.tzf').then(r=>{if(!r.ok)throw Error();return r.arrayBuffer()})])"
                + ".then(b=>loadModel(new Uint8Array(b[0]),new Uint8Array(b[1]),'" + language + "'))"
                + ".then(()=>{window.__talkiesState='ready'})"
                + ".catch(()=>{window.__talkiesState='error'});null";
        web.evaluateJavascript(script, unused -> pollModel(token));
    }

    private void pollModel(int token) {
        if (!current(token) || web == null) return;
        web.evaluateJavascript("window.__talkiesState", value -> {
            if (!current(token)) return;
            if ("\"ready\"".equals(value)) {
                clearTimeout();
                nextChunk(token);
            } else if ("\"error\"".equals(value) || "null".equals(value)) {
                finish(token, null, "The bundled speech model could not load. Update Android System WebView or reinstall Talkies. The recording is safe.");
            } else main.postDelayed(() -> pollModel(token), 100);
        });
    }

    private void nextChunk(final int token) {
        if (!current(token)) return;
        if (offset >= length) {
            String result = text.toString().trim();
            finish(token, result.isEmpty() ? null : result,
                    result.isEmpty() ? "No speech was recognized. The draft model supports English, Russian and Ukrainian. Your original recording is saved." : null);
            return;
        }
        armTimeout(token, 90000, "Local transcription took too long. Your recording is saved. Try again or export it to Talkies Desktop.");
        final long position = offset;
        final File source = file;
        final long expectedLength = length;
        final long expectedModified = modified;
        io.execute(() -> {
            try {
                if (token != generation) return;
                if (source.length() != expectedLength || source.lastModified() != expectedModified)
                    throw new IOException("The recording changed during transcription. Try again after it finishes saving.");
                int count = (int) Math.min(MAX_SAMPLES * 2L, length - position);
                byte[] bytes = new byte[count];
                try (RandomAccessFile input = new RandomAccessFile(source, "r")) {
                    input.seek(position);
                    input.readFully(bytes);
                }
                int samples = count / 2;
                int cut = position + count < length ? quietBoundary(bytes, samples) : samples;
                final int usedBytes = cut * 2;
                final String encoded = Base64.encodeToString(bytes, 0, usedBytes, Base64.NO_WRAP);
                main.post(() -> transcribe(token, position, usedBytes, encoded));
            } catch (IOException | RuntimeException error) {
                main.post(() -> finish(token, null, "This recording could not be read. Keep the original and try exporting it to the desktop."));
            }
        });
    }

    /** Choose a quiet 100 ms window near the end, keeping every sample across chunks. */
    static int quietBoundary(byte[] pcm, int samples) {
        int window = 1600;
        int best = samples;
        long minimum = Long.MAX_VALUE;
        for (int start = Math.max(window, samples - 5 * 16000); start + window <= samples; start += window) {
            long energy = 0;
            for (int at = start; at < start + window; at++) {
                int sample = (short) ((pcm[at * 2] & 255) | (pcm[at * 2 + 1] << 8));
                energy += (long) sample * sample;
            }
            if (energy < minimum) { minimum = energy; best = start + window / 2; }
        }
        return best;
    }

    private void transcribe(final int token, final long position, final int bytes, String encoded) {
        if (!current(token) || web == null) return;
        String script = "(()=>{try{let b=atob('" + encoded
                + "'),p=new Int16Array(b.length/2);for(let i=0;i<p.length;i++)"
                + "p[i]=(b.charCodeAt(i*2)|(b.charCodeAt(i*2+1)<<8));"
                + "return {text:transcribe(p)};}catch(e){return {error:true};}})()";
        web.evaluateJavascript(script, value -> {
            if (!current(token)) return;
            try {
                JSONObject result = new JSONObject(value);
                if (result.optBoolean("error") || !(result.opt("text") instanceof String))
                    throw new IllegalStateException();
                String piece = result.getString("text").trim();
                if (!piece.isEmpty()) {
                    if (text.length() > 0) text.append('\n');
                    text.append(piece);
                }
                if (text.length() > 1000000) throw new IllegalStateException();
                offset = position + bytes;
                clearTimeout();
                nextChunk(token);
            } catch (Exception error) {
                finish(token, null, "The local speech engine could not finish this recording. Your audio is saved. Try updating Android System WebView or use the desktop.");
            }
        });
    }

    private void armTimeout(int token, long delay, String message) {
        clearTimeout();
        timeout = () -> finish(token, null, message);
        main.postDelayed(timeout, delay);
    }

    private void clearTimeout() {
        if (timeout != null) main.removeCallbacks(timeout);
        timeout = null;
    }

    private void finish(int token, String result, String error) {
        if (!current(token)) return;
        Listener completion = listener;
        listener = null;
        generation++;
        clearResources();
        completion.onResult(result, error);
    }

    private void clearResources() {
        clearTimeout();
        if (nativeJob != null) {
            nativeJob.cancel(true);
            if (nativeJob instanceof Runnable) NATIVE_WORKER.remove((Runnable) nativeJob);
            nativeJob = null;
        }
        if (io != null) { io.shutdownNow(); io = null; }
        if (web != null) {
            WebView old = web;
            web = null;
            try { old.stopLoading(); } catch (RuntimeException ignored) { }
            try { old.destroy(); } catch (RuntimeException ignored) { }
        }
    }
}
