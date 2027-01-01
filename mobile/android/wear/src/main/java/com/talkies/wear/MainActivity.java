package com.talkies.wear;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.KeyguardManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import com.talkies.mobile.Library;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.text.DateFormat;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Standalone watch recorder. Opening the app never starts the microphone. */
public final class MainActivity extends Activity {
    private static final int MICROPHONE = 10, NOTIFICATIONS = 11, EXPORT = 12;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService disk = Executors.newSingleThreadExecutor();
    private LinearLayout content;
    private TextView timer, state, notice;
    private Button toggle, libraryButton;
    private boolean visible, alive = true, home = true, exporting;
    private MediaPlayer player;
    private AudioFocusRequest playbackFocus;
    private File exportSource;
    private String result;
    private int pageId;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (saved != null) {
            String name = saved.getString("export_file");
            if (name != null && name.matches("Talkies_[a-zA-Z0-9_-]+\\.wav"))
                exportSource = new File(getNoBackupFilesDir(), "recordings/" + name);
        }
        showHome();
    }
    @Override protected void onResume() { super.onResume(); visible = true; if (home) update(); main.post(tick); }
    @Override protected void onPause() { visible = false; main.removeCallbacks(tick); stopPlayback(); super.onPause(); }
    @Override protected void onDestroy() {
        alive = false; main.removeCallbacksAndMessages(null); stopPlayback(); disk.shutdown(); super.onDestroy();
    }
    @Override protected void onSaveInstanceState(Bundle out) {
        if (exportSource != null) out.putString("export_file", exportSource.getName());
        super.onSaveInstanceState(out);
    }
    private void page(String title) {
        pageId++;
        ScrollView scroll = new ScrollView(this); scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.rgb(10, 22, 24));
        content = new LinearLayout(this); content.setOrientation(LinearLayout.VERTICAL);
        content.setGravity(Gravity.CENTER_HORIZONTAL);
        int side = Math.max(22, Math.round(getResources().getDisplayMetrics().widthPixels
                / getResources().getDisplayMetrics().density * 0.13f));
        content.setPadding(dp(side), dp(24), dp(side), dp(32));
        scroll.addView(content, new ScrollView.LayoutParams(-1, -2)); setContentView(scroll);
        add(text(title, 18, true), 4);
    }
    private void showHome() {
        stopPlayback(); home = true; page("Talkies");
        timer = text("00:00", 30, false); timer.setTypeface(Typeface.MONOSPACE); add(timer, 2);
        state = text("Ready", 14, false); add(state, 4);
        toggle = button("Record"); toggle.setOnClickListener(view -> toggleRecording()); add(toggle, 8);
        notice = text("", 13, false); add(notice, 4);
        libraryButton = button("Recordings"); libraryButton.setOnClickListener(view -> showLibrary()); add(libraryButton, 8);
        Button help = button("Help");
        help.setOnClickListener(view -> new AlertDialog.Builder(this).setTitle("Record on your watch")
                .setMessage("Ask people before recording. Tap Record, check the timer, then tap Stop and save. "
                        + "One vibration confirms audio capture. Two confirm it stopped. Three long ones mean it ended early. "
                        + "Audio stays on this watch. Check the audio after any interruption. "
                        + "The limit is two hours. Uninstalling Talkies deletes its library.")
                .setPositiveButton("Got it", null).show()); add(help, 6);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            Button allow = button("Enable stop notification");
            allow.setOnClickListener(view -> requestPermissions(
                    new String[] {Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATIONS)); add(allow, 6);
        }
        update();
    }
    private void toggleRecording() {
        if (!visible) return;
        if (CaptureService.recording || CaptureService.busy) { CaptureService.stop(this); update(); return; }
        if (getSystemService(KeyguardManager.class).isDeviceLocked()) {
            result = "Unlock your watch, then tap Record.";
            getSystemService(KeyguardManager.class).requestDismissKeyguard(this,
                    new KeyguardManager.KeyguardDismissCallback() {
                        @Override public void onDismissSucceeded() {
                            if (alive) { result = "Unlocked. Tap Record."; update(); }
                        }
                    });
            update(); return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, MICROPHONE); return;
        }
        if (!canExport() && !getPreferences(MODE_PRIVATE).getBoolean("no_export_seen", false)) {
            // Learning this after twenty minutes of talking is too late.
            new AlertDialog.Builder(this).setTitle("Recordings stay on this watch")
                    .setMessage("No app on this watch can export them, and Talkies can't send them to your phone. "
                            + "You can play them here.")
                    .setNegativeButton("Not now", null).setPositiveButton("Record anyway", (dialog, which) -> {
                        getPreferences(MODE_PRIVATE).edit().putBoolean("no_export_seen", true).apply();
                        toggleRecording();
                    }).show();
            return;
        }
        stopPlayback(); result = null; CaptureService.start(this); update();
    }
    private Intent exportIntent() {
        return new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("audio/wav");
    }
    private boolean canExport() { return exportIntent().resolveActivity(getPackageManager()) != null; }
    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        if (request == MICROPHONE) result = grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED
                ? "Microphone ready. Tap Record." : "Allow the microphone in watch Settings to record.";
        if (home) showHome();
    }
    private void update() {
        if (!home || timer == null) return;
        boolean active = CaptureService.recording, busy = CaptureService.busy;
        content.getChildAt(0).setVisibility(active || busy ? View.GONE : View.VISIBLE);
        timer.setText(duration(CaptureService.elapsedMs));
        state.setText(active ? "Recording" : busy ? "Preparing or saving…" : "Ready");
        toggle.setText(active ? "Stop and save" : busy ? "Cancel / stop" : "Record");
        toggle.setContentDescription(active ? "Stop and save recording" : busy ? "Stop recording preparation" : "Start recording");
        int controlIndex = active || busy ? 1 : 3;
        if (content.indexOfChild(toggle) != controlIndex) {
            content.removeView(toggle);
            content.addView(toggle, controlIndex);
        }
        notice.setText(CaptureService.message != null ? CaptureService.message : result != null ? result
                : active ? "Saved locally on this watch" : "Ask before recording");
        libraryButton.setEnabled(!active && !busy);
    }
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            if (!visible || !alive) return;
            if (home) update(); main.postDelayed(this, 500);
        }
    };
    private void showLibrary() {
        stopPlayback();
        if (CaptureService.recording || CaptureService.busy) { showHome(); return; }
        home = false; page("Recordings");
        int currentPage = pageId;
        Button back = button("Recorder"); back.setOnClickListener(view -> showHome()); add(back, 8);
        TextView loading = text("Loading…", 14, false); add(loading, 8);
        disk.execute(() -> {
            Library library = new Library(getNoBackupFilesDir());
            boolean complete = true;
            // One unfinished file must not hide the saved ones, or the way to free space.
            try { library.recover(); } catch (IOException error) { complete = false; }
            final boolean recovered = complete;
            try {
                List<Library.Clip> clips = library.list();
                main.post(() -> {
                    if (!alive || pageId != currentPage) return;
                    content.removeView(loading);
                    if (recovered) CaptureService.recovered();
                    else add(text("Some audio still needs recovery. Free space and reopen Recordings.", 14, false), 8);
                    if (clips.isEmpty()) add(text("Saved audio appears here.", 14, false), 10);
                    for (Library.Clip clip : clips) {
                        String date = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT)
                                .format(new java.util.Date(clip.startedAt));
                        Button item = button(date + "\n" + duration(clip.durationMs)
                                + (clip.interrupted ? " · interrupted" : ""));
                        item.setOnClickListener(view -> showClip(clip)); add(item, 8);
                    }
                });
            } catch (IOException failure) { main.post(() -> loading.setText("Could not read all recordings. Audio is kept.")); }
        });
    }
    private void showClip(Library.Clip clip) {
        stopPlayback(); home = false; page("Saved recording");
        add(text(DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT)
                .format(new java.util.Date(clip.startedAt)), 14, false), 4);
        add(text(duration(clip.durationMs), 20, false), 6);
        TextView status = text(clip.interrupted ? "Interrupted audio. Check the ending." : "Audio is saved on this watch.", 13, false);
        add(status, 6);
        Button play = button("Play"); play.setOnClickListener(view -> play(clip, play, status)); add(play, 8);
        Button export = button("Export WAV");
        export.setOnClickListener(view -> {
            stopPlayback(); exportSource = clip.file;
            try {
                startActivityForResult(exportIntent()
                        .putExtra(Intent.EXTRA_TITLE, clip.file.getName()), EXPORT);
            } catch (ActivityNotFoundException failure) {
                status.setText("No file export app on this watch. The WAV is kept. Developer builds support ADB export.");
                exportSource = null;
            }
        }); add(export, 6);
        Button remove = button("Delete");
        remove.setOnClickListener(view -> new AlertDialog.Builder(this).setTitle("Delete recording?")
                .setMessage("This removes the audio from this watch. Export important recordings first.")
                .setNegativeButton("Keep", null).setPositiveButton("Delete", (dialog, which) -> {
                    if (exporting) { status.setText("Wait for export to finish."); return; }
                    stopPlayback();
                    disk.execute(() -> {
                        try { new Library(getNoBackupFilesDir()).delete(clip); main.post(() -> { if (alive) showLibrary(); }); }
                        catch (IOException failure) { main.post(() -> status.setText("Could not delete this recording. Try again.")); }
                    });
                }).show()); add(remove, 6);
        Button back = button("Recordings"); back.setOnClickListener(view -> showLibrary()); add(back, 6);
    }
    private void play(Library.Clip clip, Button play, TextView status) {
        if (player != null) { stopPlayback(); play.setText("Play"); return; }
        if (CaptureService.recording || CaptureService.busy) { showHome(); return; }
        try {
            AudioManager audio = getSystemService(AudioManager.class);
            playbackFocus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                    .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                    .setOnAudioFocusChangeListener(change -> {
                        if (change < 0) { stopPlayback(); play.setText("Play"); }
                    }, main).build();
            if (audio.requestAudioFocus(playbackFocus) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED)
                throw new IOException("Watch audio is in use");
            player = new MediaPlayer();
            player.setAudioAttributes(playbackFocus.getAudioAttributes());
            player.setDataSource(clip.file.getPath());
            player.setOnCompletionListener(completed -> { stopPlayback(); play.setText("Play"); });
            player.setOnErrorListener((failed, what, extra) -> {
                stopPlayback(); play.setText("Play"); status.setText("Playback unavailable. Audio is kept."); return true;
            });
            player.prepare(); player.start(); play.setText("Stop playback");
        } catch (IOException | RuntimeException failure) {
            stopPlayback(); status.setText("Playback unavailable. Check the watch speaker or headphones.");
        }
    }
    @Override protected void onActivityResult(int request, int code, Intent data) {
        super.onActivityResult(request, code, data);
        if (request != EXPORT) return;
        File source = exportSource; exportSource = null;
        if (code != RESULT_OK || data == null || data.getData() == null || source == null) return;
        Uri target = data.getData(); exporting = true;
        disk.execute(() -> {
            String message;
            try (FileInputStream input = new FileInputStream(source);
                 OutputStream output = getContentResolver().openOutputStream(target, "w")) {
                if (output == null) throw new IOException("No export destination");
                byte[] buffer = new byte[65536]; int count;
                while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                output.flush(); message = "WAV exported. Original kept on this watch.";
            } catch (IOException | RuntimeException failure) { message = "Export did not finish. Original kept on this watch."; }
            final String completion = message;
            main.post(() -> { exporting = false; if (alive) { result = completion; showHome(); } });
        });
    }
    private void stopPlayback() {
        if (player != null) { try { player.release(); } catch (RuntimeException ignored) { } player = null; }
        if (playbackFocus != null) {
            getSystemService(AudioManager.class).abandonAudioFocusRequest(playbackFocus);
            playbackFocus = null;
        }
    }
    @Override public void onBackPressed() {
        if (!home) { showHome(); return; }
        super.onBackPressed();
    }
    private TextView text(String value, int size, boolean bold) {
        TextView view = new TextView(this); view.setText(value); view.setTextSize(size);
        view.setTextColor(Color.rgb(233, 244, 242)); view.setGravity(Gravity.CENTER);
        if (bold) view.setTypeface(null, Typeface.BOLD);
        return view;
    }
    private Button button(String value) {
        Button view = new Button(this); view.setText(value); view.setTextSize(14); view.setAllCaps(false);
        view.setMinHeight(dp(48)); view.setMinimumHeight(dp(48));
        view.setPadding(dp(10), dp(8), dp(10), dp(8)); view.setTextColor(Color.rgb(4, 31, 32));
        GradientDrawable shape = new GradientDrawable(); shape.setColor(Color.rgb(130, 207, 207));
        shape.setCornerRadius(dp(28)); view.setBackground(shape); return view;
    }
    private void add(View child, int gap) {
        LinearLayout.LayoutParams layout = new LinearLayout.LayoutParams(-1, -2);
        layout.topMargin = dp(gap); content.addView(child, layout);
    }
    private int dp(float value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    static String duration(long millis) {
        long seconds = Math.max(0, millis) / 1000;
        return seconds >= 3600 ? String.format(Locale.ROOT, "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
                : String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60);
    }
}
