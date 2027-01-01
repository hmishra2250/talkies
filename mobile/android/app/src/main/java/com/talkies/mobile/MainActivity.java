package com.talkies.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.StatusBarManager;
import android.content.SharedPreferences;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Switch;
import java.io.IOException;
import java.text.DateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** A visible recording control. Opening the app never opens the microphone. */
public final class MainActivity extends Activity {
    private static final int MICROPHONE_REQUEST = 41;
    private static final int NOTIFICATION_REQUEST = 42;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService files = Executors.newSingleThreadExecutor();
    private final List<Library.Clip> clips = new ArrayList<>();
    private Library library;
    private LinearLayout access, intro, rows, libraryProblem, captionPanel;
    private ScrollView scroll;
    private TextView state, timer, feedback, count, libraryError, privacy;
    private Button record, captionControl;
    private TextView captionText, captionStatus;
    private LiveCaptions liveCaptions;
    private final RecordingRemote remote = new RecordingRemote();
    private SharedPreferences controls;
    private TextView draftStatus;
    private AlertDialog setupDialog;
    private java.io.File captionSource;
    private EditText search;
    private Meter meter;
    private int ink, secondary, page, surface, line, accent, accentInk, warning;
    private int revision = Integer.MIN_VALUE;
    private int requestGeneration;
    private boolean visible;
    private boolean libraryLoading;
    private boolean reloadLibrary;
    private boolean pendingMicrophoneStart;
    private boolean inSession;
    private Boolean previousRecording;
    private final Runnable poll = new Runnable() {
        @Override public void run() {
            if (!visible) return;
            updateCapture();
            if (revision != CaptureService.revision) {
                revision = CaptureService.revision;
                loadLibrary();
            }
            handler.postDelayed(this, 200);
        }
    };

    @Override public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        controls = getSharedPreferences("recording_controls", MODE_PRIVATE);
        library = new Library(getNoBackupFilesDir());
        liveCaptions = new LiveCaptions(this);
        boolean dark = (getResources().getConfiguration().uiMode
                & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        ink = Color.parseColor(dark ? "#EDF4F1" : "#182324");
        secondary = Color.parseColor(dark ? "#AFC4BE" : "#46524F");
        page = Color.parseColor(dark ? "#101C1C" : "#F5F8F5");
        surface = Color.parseColor(dark ? "#1B2C2B" : "#FFFFFF");
        line = Color.parseColor(dark ? "#344A47" : "#DDE6E1");
        accent = Color.parseColor("#85CED1");
        accentInk = Color.parseColor("#07383D");
        warning = Color.parseColor(dark ? "#FFD9AE" : "#704214");
        getWindow().setStatusBarColor(page);
        getWindow().setNavigationBarColor(surface);
        if (!dark) getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            if (getWindow().getInsetsController() != null) {
                getWindow().getInsetsController().setSystemBarsAppearance(dark ? 0 : 24, 24);
            }
        }
        LinearLayout root = column();
        root.setBackgroundColor(page);
        root.setFocusableInTouchMode(true);
        root.requestFocus();
        root.setPadding(dp(20), 0, dp(20), 0);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            int left, top, right, bottom;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets edges = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                left = edges.left; top = edges.top; right = edges.right; bottom = edges.bottom;
            } else {
                left = insets.getSystemWindowInsetLeft(); top = insets.getSystemWindowInsetTop();
                right = insets.getSystemWindowInsetRight(); bottom = insets.getSystemWindowInsetBottom();
            }
            int available = getResources().getDisplayMetrics().widthPixels - left - right;
            int gutter = Math.max(dp(20), (available - dp(640)) / 2);
            view.setPadding(gutter + left, top, gutter + right, bottom);
            return insets;
        });
        setContentView(root);
        root.requestApplyInsets();

        LinearLayout header = new LinearLayout(this);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(0, dp(18), 0, dp(16));
        TextView brand = text("Talkies", 28, ink, true);
        header.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));
        Button help = quietButton("Setup");
        help.setContentDescription("Recording controls, help and permissions");
        help.setOnClickListener(v -> showHelp());
        header.addView(help);
        root.addView(header);

        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setClipToPadding(false);
        LinearLayout body = column();
        body.setPadding(0, 0, 0, dp(20));
        scroll.addView(body);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        access = card();
        body.addView(access, spaced(-1, -2, 0, 0, 0, 14));
        intro = column();
        intro.addView(text("Record on this phone", 29, ink, true));
        intro.addView(text("Ask everyone before recording a conversation.", 16, secondary, false),
                spaced(-1, -2, 0, 8, 0, 22));
        body.addView(intro);

        LinearLayout captureCard = card();
        state = text("Ready when you are", 17, ink, true);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        captureCard.addView(state);
        timer = text("00:00", 38, ink, true);
        timer.setTypeface(Typeface.create("sans-serif-light", Typeface.NORMAL));
        timer.setMaxLines(1);
        timer.setAutoSizeTextTypeUniformWithConfiguration(16, 38, 1, android.util.TypedValue.COMPLEX_UNIT_SP);
        timer.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        captureCard.addView(timer, spaced(-1, -2, 0, 8, 0, 6));
        meter = new Meter();
        meter.setContentDescription("Microphone input level");
        meter.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        captureCard.addView(meter, new LinearLayout.LayoutParams(-1, dp(46)));
        privacy = text("Audio stays on this phone until you share it.", 14, secondary, false);
        captureCard.addView(privacy, spaced(-1, -2, 0, 10, 0, 0));
        body.addView(captureCard, spaced(-1, -2, 0, 0, 0, 24));
        draftStatus = text("", 14, secondary, false);
        draftStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        draftStatus.setVisibility(View.GONE);
        body.addView(draftStatus, spaced(-1, -2, 2, 0, 2, 18));

        captionPanel = card();
        captionControl = quietButton("Try live captions");
        captionControl.setOnClickListener(v -> {
            if (liveCaptions.running()) {
                stopCaptions();
            } else {
                new AlertDialog.Builder(this).setTitle("Live caption language")
                        .setItems(new String[] {"English", "Русский", "Українська"}, (dialog, which) -> {
                            java.io.File source = CaptureService.captionSource();
                            if (!visible || !CaptureService.recording || source == null) return;
                            captionSource = source;
                            liveCaptions.start(source, new String[] {"en", "ru", "uk"}[which], (value, status) -> {
                                if (!visible || !CaptureService.recording || !source.equals(CaptureService.captionSource())) return;
                                captionText.setText(value);
                                captionText.setVisibility(value.isEmpty() ? View.GONE : View.VISIBLE);
                                captionText.post(() -> {
                                    if (visible && liveCaptions.running() && captionText.getLayout() != null) {
                                        int content = captionText.getHeight() - captionText.getCompoundPaddingTop()
                                                - captionText.getCompoundPaddingBottom();
                                        captionText.scrollTo(0, Math.max(0, captionText.getLayout().getHeight() - content));
                                    }
                                });
                                captionStatus.setText(status);
                                captionControl.setText(liveCaptions.running() ? "Stop captions" : "Try live captions");
                            });
                            scroll.post(() -> {
                                if (visible && liveCaptions.running()) scroll.smoothScrollTo(0, captionPanel.getTop());
                            });
                        }).setNegativeButton("Cancel", null).show();
            }
        });
        captionPanel.addView(captionControl);
        captionStatus = text("Experimental · visible only here · not saved", 13, secondary, false);
        captionPanel.addView(captionStatus, spaced(-1, -2, 0, 8, 0, 0));
        captionText = text("", 17, ink, false);
        captionText.setSaveEnabled(false);
        captionText.setMaxLines(6);
        captionText.setVisibility(View.GONE);
        captionPanel.addView(captionText, spaced(-1, -2, 0, 12, 0, 0));
        captionPanel.setVisibility(View.GONE);
        body.addView(captionPanel, spaced(-1, -2, 0, 0, 0, 24));

        LinearLayout libraryHeader = new LinearLayout(this);
        libraryHeader.setGravity(Gravity.CENTER_VERTICAL);
        libraryHeader.addView(text("Your recordings", 21, ink, true), new LinearLayout.LayoutParams(0, -2, 1));
        count = text("", 14, secondary, false);
        libraryHeader.addView(count);
        body.addView(libraryHeader);
        search = new EditText(this);
        search.setVisibility(View.GONE);
        search.setTextSize(16);
        search.setTextColor(ink);
        search.setHintTextColor(secondary);
        search.setHint("Search recordings and drafts");
        search.setContentDescription("Search recordings and drafts");
        search.setSingleLine(true);
        search.setImeOptions(EditorInfo.IME_ACTION_SEARCH);
        search.setPadding(dp(14), dp(10), dp(14), dp(10));
        search.setBackground(shape(surface, line, 13));
        body.addView(search, spaced(-1, -2, 0, 12, 0, 14));
        search.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int n, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int n) { renderClips(); }
            @Override public void afterTextChanged(Editable e) {}
        });
        libraryProblem = card();
        libraryError = text("", 15, warning, false);
        libraryProblem.addView(libraryError);
        Button retry = quietButton("Try again");
        retry.setOnClickListener(v -> loadLibrary());
        libraryProblem.addView(retry);
        libraryProblem.setVisibility(View.GONE);
        body.addView(libraryProblem, spaced(-1, -2, 0, 0, 0, 12));
        rows = column();
        body.addView(rows);

        LinearLayout footer = column();
        footer.setPadding(0, dp(12), 0, dp(12));
        footer.setBackgroundColor(page);
        feedback = text("", 14, warning, false);
        feedback.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        feedback.setVisibility(View.GONE);
        footer.addView(feedback, spaced(-1, -2, 0, 0, 0, 10));
        record = new Button(this);
        record.setAllCaps(false);
        record.setTextSize(18);
        record.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        record.setMinHeight(dp(60));
        record.setPadding(dp(20), dp(12), dp(20), dp(12));
        record.setTextColor(accentInk);
        record.setBackground(new RippleDrawable(ColorStateList.valueOf(Color.argb(45, 7, 56, 61)), shape(accent, accent, 20), null));
        record.setOnClickListener(v -> {
            if (CaptureService.recording || (CaptureService.busy && CaptureService.elapsedMs == 0)) CaptureService.stop(this);
            else if (!CaptureService.busy) askToRecord();
            updateCapture();
        });
        footer.addView(record, new LinearLayout.LayoutParams(-1, -2));
        root.addView(footer);
        updateAccess();
        updateCapture();
    }

    @Override public boolean dispatchKeyEvent(KeyEvent event) {
        if (visible && hasWindowFocus() && (setupDialog == null || !setupDialog.isShowing())
                && remote.handle(event, controls.getBoolean("recordingRemoteEnabled", false),
                        controls.getString("recordingRemoteShortcut", "chord"),
                        getCurrentFocus() != null && getCurrentFocus().onCheckIsTextEditor(), () -> {
                            if (record.isEnabled()) record.performClick();
                        })) return true;
        return super.dispatchKeyEvent(event);
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (!focused) remote.reset();
    }

    private void showDraftStatus() {
        keepScreenOn(getWindow(), visible && AutoDrafts.active(this));
        String status = AutoDrafts.status(this);
        draftStatus.setText(status);
        draftStatus.setVisibility(status == null || status.isEmpty() ? View.GONE : View.VISIBLE);
    }

    /** A sleeping display ends a draft. Without this, only people who keep tapping get long ones. */
    static void keepScreenOn(android.view.Window window, boolean on) {
        int flag = android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        if (on) window.addFlags(flag); else window.clearFlags(flag);
    }

    @Override protected void onResume() {
        super.onResume();
        visible = true;
        CaptureService.sessionLost = false;
        RecordWidget.refresh(this);
        AutoDrafts.resume(this, () -> {
            if (visible) { showDraftStatus(); loadLibrary(); }
        });
        showDraftStatus();
        updateAccess();
        if (pendingMicrophoneStart && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            pendingMicrophoneStart = false;
            if (!CaptureService.recording && !CaptureService.busy) CaptureService.start(this);
        }
        loadLibrary();
        handler.removeCallbacks(poll);
        handler.post(poll);
    }

    @Override protected void onPause() {
        visible = false;
        remote.reset();
        AutoDrafts.pause(this);
        keepScreenOn(getWindow(), false);
        stopCaptions();
        handler.removeCallbacks(poll);
        super.onPause();
    }

    @Override protected void onDestroy() {
        stopCaptions();
        if (setupDialog != null) setupDialog.dismiss();
        requestGeneration++;
        files.shutdown();
        handler.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    private void askToRecord() {
        if (!getPreferences(MODE_PRIVATE).getBoolean("recording_intro_seen", false)) {
            new AlertDialog.Builder(this).setTitle("Before you record")
                    .setMessage("Let everyone know before recording a conversation. Talkies saves audio on this phone. You choose when to share it or send it to your desktop.")
                    .setNegativeButton("Not now", null)
                    .setPositiveButton("Continue", (dialog, which) -> {
                        getPreferences(MODE_PRIVATE).edit().putBoolean("recording_intro_seen", true).apply();
                        requestRecording();
                    }).show();
        } else requestRecording();
    }

    private void requestRecording() {
        requestMicrophone(true);
    }

    private void requestMicrophone(boolean startAfterGrant) {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            if (startAfterGrant) CaptureService.start(this);
            return;
        }
        boolean asked = getPreferences(MODE_PRIVATE).getBoolean("microphone_asked", false);
        if (asked && !shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)) {
            new AlertDialog.Builder(this).setTitle("Allow microphone access")
                    .setMessage("Open Talkies permissions and allow the microphone. Come back and tap Record when you are ready.")
                    .setNegativeButton("Cancel", null)
                    .setPositiveButton("Open settings", (d, w) -> openSettings()).show();
        } else {
            getPreferences(MODE_PRIVATE).edit().putBoolean("microphone_asked", true).apply();
            pendingMicrophoneStart = startAfterGrant;
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, MICROPHONE_REQUEST);
        }
    }

    @Override public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == MICROPHONE_REQUEST && results.length > 0
                && results[0] == PackageManager.PERMISSION_GRANTED) {
            // Return to a visible screen before starting a microphone foreground service.
            if (pendingMicrophoneStart && visible && !CaptureService.recording && !CaptureService.busy) {
                pendingMicrophoneStart = false;
                CaptureService.start(this);
            }
        } else if (requestCode == MICROPHONE_REQUEST) {
            pendingMicrophoneStart = false;
        }
        updateAccess();
        updateCapture();
    }

    private void updateAccess() {
        access.removeAllViews();
        if (CaptureService.recording || CaptureService.busy) {
            access.setVisibility(View.GONE);
            return;
        }
        boolean granted = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        if (granted) {
            boolean offer = !clips.isEmpty() && Build.VERSION.SDK_INT >= 33
                    && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                    && !getPreferences(MODE_PRIVATE).getBoolean("notification_hint_seen", false);
            access.setVisibility(offer ? View.VISIBLE : View.GONE);
            if (offer) {
                access.addView(text("Stop from the lock screen", 16, ink, true));
                access.addView(text("Allow notifications for a recording timer, a Stop control and a warning if a recording ends early. Recording also works without them.", 14, secondary, false),
                        spaced(-1, -2, 0, 6, 0, 8));
                Button enable = quietButton("Allow notifications");
                enable.setOnClickListener(v -> {
                    getPreferences(MODE_PRIVATE).edit().putBoolean("notification_hint_seen", true).apply();
                    requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATION_REQUEST);
                });
                access.addView(enable);
                Button dismiss = quietButton("Not now");
                dismiss.setOnClickListener(v -> {
                    getPreferences(MODE_PRIVATE).edit().putBoolean("notification_hint_seen", true).apply();
                    updateAccess();
                });
                access.addView(dismiss);
            }
            return;
        }
        access.setVisibility(View.VISIBLE);
        access.addView(text("Microphone access needed", 16, ink, true));
        TextView explanation = text("Allow the microphone when you are ready to record.", 14, secondary, false);
        access.addView(explanation, spaced(-1, -2, 0, 5, 0, 6));
        Button fix = quietButton("Set up microphone");
        fix.setOnClickListener(v -> requestMicrophone(false));
        access.addView(fix);
    }

    private void updateCapture() {
        boolean active = CaptureService.recording;
        boolean busy = CaptureService.busy;
        if (captionSource != null && (!active || !captionSource.equals(CaptureService.captionSource()))) stopCaptions();
        captionPanel.setVisibility(active && LiveCaptions.available() ? View.VISIBLE : View.GONE);
        if (inSession != (active || busy)) {
            inSession = active || busy;
            AutoDrafts.recordingChanged(this);
            showDraftStatus();
            intro.setVisibility(inSession ? View.GONE : View.VISIBLE);
            privacy.setVisibility(inSession ? View.GONE : View.VISIBLE);
            updateAccess();
            if (inSession) {
                if (search.hasFocus()) {
                    getSystemService(android.view.inputmethod.InputMethodManager.class)
                            .hideSoftInputFromWindow(search.getWindowToken(), 0);
                    search.clearFocus();
                }
                scroll.post(() -> scroll.scrollTo(0, 0));
            }
        }
        boolean preparing = busy && !active && CaptureService.elapsedMs == 0;
        String label = active ? "Recording" : preparing ? "Preparing the microphone…" : busy ? "Saving your recording…" : "Ready when you are";
        if (!label.contentEquals(state.getText())) state.setText(label);
        String elapsed = duration(active || busy ? CaptureService.elapsedMs : 0);
        if (!elapsed.contentEquals(timer.getText())) timer.setText(elapsed);
        record.setText(active ? "Stop recording" : preparing ? "Cancel" : busy ? "Saving…" : "Record");
        record.setEnabled(active || preparing || !busy);
        record.setAlpha(record.isEnabled() ? 1f : 0.6f);
        record.setContentDescription(active ? "Stop recording, " + duration(CaptureService.elapsedMs) + " recorded"
                : preparing ? "Cancel preparing the microphone" : busy ? "Saving your recording" : "Record audio");
        if (previousRecording == null || previousRecording != active) {
            if (active && setupDialog != null && setupDialog.isShowing()) setupDialog.dismiss();
            previousRecording = active;
            meter.clear();
        }
        if (active) meter.add(CaptureService.level);
        String message = CaptureService.message;
        if (message == null || message.trim().isEmpty()) {
            feedback.setVisibility(View.GONE);
        } else {
            if (!message.contentEquals(feedback.getText())) feedback.setText(message);
            feedback.setVisibility(View.VISIBLE);
        }
    }

    private void stopCaptions() {
        if (liveCaptions != null) liveCaptions.stop();
        captionSource = null;
        if (captionControl != null) captionControl.setText("Try live captions");
        if (captionText != null) { captionText.setText(""); captionText.setVisibility(View.GONE); }
        if (captionStatus != null) captionStatus.setText("Experimental · visible only here · not saved");
    }

    private void loadLibrary() {
        if (isDestroyed()) return;
        if (libraryLoading) { reloadLibrary = true; return; }
        libraryLoading = true;
        final int generation = ++requestGeneration;
        files.execute(() -> {
            List<Library.Clip> loaded = null;
            String problem = null;
            // Android keeps this process for hours, so reopening Talkies has to try again here.
            try { library.recover(); }
            catch (IOException | RuntimeException error) {
                problem = "Some audio still needs recovery. It is kept on this phone. Free some storage, then try again.";
            }
            try { loaded = library.list(); }
            catch (IOException | RuntimeException error) {
                problem = "Your recordings could not be read. Try again. Your audio has not been removed.";
            }
            final List<Library.Clip> result = loaded;
            final String error = problem;
            handler.post(() -> {
                if (isDestroyed() || generation != requestGeneration) return;
                libraryLoading = false;
                if (result != null) {
                    boolean wasEmpty = clips.isEmpty();
                    clips.clear(); clips.addAll(result);
                    if (wasEmpty != clips.isEmpty()) updateAccess();
                }
                if (error == null) CaptureService.recovered();
                else libraryError.setText(error);
                libraryProblem.setVisibility(error == null ? View.GONE : View.VISIBLE);
                renderClips();
                if (reloadLibrary) { reloadLibrary = false; loadLibrary(); }
            });
        });
    }

    private void renderClips() {
        if (rows == null) return;
        rows.removeAllViews();
        search.setVisibility(clips.isEmpty() ? View.GONE : View.VISIBLE);
        String query = search.getText().toString().trim().toLowerCase(Locale.ROOT);
        int matches = 0;
        for (Library.Clip clip : clips) {
            if (!query.isEmpty() && !clip.title.toLowerCase(Locale.ROOT).contains(query)
                    && !clip.transcript.toLowerCase(Locale.ROOT).contains(query)) continue;
            matches++;
            LinearLayout row = card();
            TextView title = text(clip.title, 17, ink, true);
            row.addView(title);
            String date = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(new Date(clip.startedAt));
            TextView meta = text(date + "  ·  " + duration(clip.durationMs), 13, secondary, false);
            row.addView(meta, spaced(-1, -2, 0, 6, 0, 0));
            if (clip.interrupted) {
                TextView partial = text("Recording interrupted · review saved audio", 13, warning, false);
                row.addView(partial, spaced(-1, -2, 0, 8, 0, 0));
            }
            if (!clip.transcript.isEmpty()) {
                TextView draft = text(clip.transcript, 14, secondary, false);
                draft.setMaxLines(2);
                draft.setEllipsize(android.text.TextUtils.TruncateAt.END);
                row.addView(draft, spaced(-1, -2, 0, 9, 0, 0));
            }
            row.setClickable(true);
            row.setFocusable(true);
            row.setBackground(new RippleDrawable(ColorStateList.valueOf(Color.argb(50, 133, 206, 209)), shape(surface, line, 18), null));
            row.setContentDescription(clip.title + ", " + date + ", " + duration(clip.durationMs)
                    + (clip.interrupted ? ", interrupted" : "") + ". Open recording");
            row.setOnClickListener(v -> {
                Intent detail = new Intent(this, DetailActivity.class);
                detail.putExtra("id", clip.id);
                startActivity(detail);
            });
            rows.addView(row, spaced(-1, -2, 0, 0, 0, 10));
        }
        count.setText(clips.isEmpty() ? "" : Integer.toString(matches));
        if (matches == 0) {
            LinearLayout empty = card();
            if (clips.isEmpty()) {
                empty.addView(text("Saved recordings and drafts will appear here.", 15, secondary, false));
            } else {
                empty.addView(text("No matching recordings", 17, ink, true));
                empty.addView(text("Try another title or a word from a saved draft.", 15, secondary, false),
                        spaced(-1, -2, 0, 8, 0, 0));
            }
            rows.addView(empty);
        }
    }

    private Switch setting(LinearLayout parent, String label, boolean value) {
        Switch toggle = new Switch(this);
        toggle.setText(label);
        toggle.setTextColor(ink);
        toggle.setTextSize(16);
        toggle.setSwitchPadding(dp(12));
        toggle.setMinHeight(dp(52));
        toggle.setChecked(value);
        parent.addView(toggle, new LinearLayout.LayoutParams(-1, -2));
        return toggle;
    }

    private void hint(LinearLayout parent, String message) {
        parent.addView(text(message, 14, secondary, false), spaced(-1, -2, 0, 2, 0, 18));
    }

    private void quickControls(LinearLayout help) {
        help.addView(text("Recording controls", 21, ink, true));
        hint(help, "After microphone setup, add Talkies to Quick Settings or add the Record with Talkies widget to your home screen. Tap once to start and again to save.");
        if (Build.VERSION.SDK_INT >= 33) {
            Button tile = quietButton("Add recording tile");
            TextView result = text("", 14, secondary, false);
            result.setVisibility(View.GONE);
            result.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            tile.setOnClickListener(v -> {
                tile.setEnabled(false);
                RecordingTile.requestAdd(this, code -> {
                    if (isDestroyed()) return;
                    boolean added = code == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ADDED
                            || code == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ALREADY_ADDED;
                    tile.setEnabled(!added);
                    result.setText(added ? "Talkies is in Quick Settings."
                            : "To add it later, swipe down, edit Quick Settings and choose Talkies.");
                    result.setVisibility(View.VISIBLE);
                });
            });
            help.addView(tile, spaced(-1, -2, 0, 0, 0, 10));
            help.addView(result, spaced(-1, -2, 0, 0, 0, 12));
        } else {
            hint(help, "Swipe down to edit Quick Settings, then drag Talkies into your tiles.");
        }

        setting(help, "Vibrate on start and stop", controls.getBoolean("feedback_haptics", true))
                .setOnCheckedChangeListener((v, value) -> controls.edit().putBoolean("feedback_haptics", value).apply());
        setting(help, "Recording sounds", controls.getBoolean("feedback_sounds", false))
                .setOnCheckedChangeListener((v, value) -> controls.edit().putBoolean("feedback_sounds", value).apply());
        hint(help, "Wait for the timer before speaking. Sound and vibration depend on device settings.");

        if (NativeDraft.available()) {
            help.addView(text("After recording", 17, ink, true));
            Switch automatic = setting(help, "Make a draft automatically", AutoDrafts.enabled(this));
            String[] names = {"English", "Russian", "Ukrainian"};
            String[] codes = {"en", "ru", "uk"};
            Button language = quietButton("Draft language · " + names[indexOf(codes, AutoDrafts.language(this))]);
            language.setVisibility(automatic.isChecked() ? View.VISIBLE : View.GONE);
            language.setOnClickListener(v -> new AlertDialog.Builder(this).setTitle("Draft language")
                    .setItems(names, (dialog, which) -> {
                        AutoDrafts.configure(this, true, codes[which]);
                        language.setText("Draft language · " + names[which]);
                    }).show());
            automatic.setOnCheckedChangeListener((v, value) -> {
                AutoDrafts.configure(this, value, AutoDrafts.language(this));
                language.setVisibility(value ? View.VISIBLE : View.GONE);
                showDraftStatus();
            });
            help.addView(language, spaced(-1, -2, 0, 0, 0, 10));
            hint(help, "TinyASR drafts new recordings up to one hour on this phone while the recorder is open. Turning this off cancels pending drafts. Your audio and edits stay saved.");
        }

        help.addView(text("Keyboard or Bluetooth remote", 17, ink, true));
        Switch enabled = setting(help, "Use a recording key", controls.getBoolean("recordingRemoteEnabled", false));
        String[] keys = {"chord", "f8", "camera"};
        String[] labels = {"Ctrl + Shift + R", "F8", "Camera key"};
        Button shortcut = quietButton(labels[indexOf(keys, controls.getString("recordingRemoteShortcut", "chord"))]);
        shortcut.setVisibility(enabled.isChecked() ? View.VISIBLE : View.GONE);
        enabled.setOnCheckedChangeListener((v, value) -> {
            controls.edit().putBoolean("recordingRemoteEnabled", value).apply();
            shortcut.setVisibility(value ? View.VISIBLE : View.GONE);
        });
        shortcut.setOnClickListener(v -> new AlertDialog.Builder(this).setTitle("Recording key")
                .setItems(labels, (dialog, which) -> {
                    controls.edit().putString("recordingRemoteShortcut", keys[which]).apply();
                    shortcut.setText(labels[which]);
                }).show());
        help.addView(shortcut, spaced(-1, -2, 0, 0, 0, 10));
        hint(help, "Works on the recorder screen with a keyboard or remote that sends the selected key. Some phones reserve the camera key. Close Setup before trying it.");
    }

    private static int indexOf(String[] options, String value) {
        for (int i = 0; i < options.length; i++) if (options[i].equals(value)) return i;
        return 0;
    }

    private void showHelp() {
        LinearLayout help = column();
        help.setPadding(dp(24), dp(20), dp(24), dp(12));
        quickControls(help);
        help.addView(text("Bring it to Talkies Desktop", 17, ink, true));
        help.addView(text("Choose Export recording on a saved item. Keep the filename and copy the WAV to your computer by USB or a file service. In Talkies Desktop, add the file or search Help for inbox. The original stays here until you delete it or uninstall Talkies. A file service can access the copy.", 15, secondary, false), spaced(-1, -2, 0, 8, 0, 18));
        help.addView(text("Optional transcripts", 17, ink, true));
        help.addView(text("Open a saved recording to try an offline draft with TinyASR in English, Russian or Ukrainian. The model is included in the offline build. No audio is uploaded. Review names and important details against the audio. Talkies Desktop can refine the transcript and write meeting notes.", 15, secondary, false), spaced(-1, -2, 0, 8, 0, 18));
        help.addView(text("Recording access", 17, ink, true));
        Button permissions = quietButton("Open Talkies settings");
        permissions.setOnClickListener(v -> openSettings());
        help.addView(permissions, spaced(-1, -2, 0, 8, 0, 8));
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            Button notifications = quietButton("Allow recording notifications");
            notifications.setOnClickListener(v -> requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATION_REQUEST));
            help.addView(notifications);
        }
        help.addView(text("This app records your microphone. Use Talkies Desktop for computer meetings and full meeting analysis.", 14, secondary, false), spaced(-1, -2, 0, 16, 0, 0));
        ScrollView scroll = new ScrollView(this);
        scroll.addView(help);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setView(scroll).setPositiveButton("Done", null).create();
        dialog.setOnShowListener(d -> {
            dialog.getWindow().setBackgroundDrawable(shape(surface, line, 20));
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setTextColor(ink);
        });
        setupDialog = dialog;
        dialog.setOnDismissListener(d -> setupDialog = null);
        dialog.show();
    }

    private void openSettings() {
        startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName())));
    }

    private LinearLayout column() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }

    private LinearLayout card() {
        LinearLayout layout = column();
        layout.setPadding(dp(17), dp(17), dp(17), dp(17));
        layout.setBackground(shape(surface, line, 18));
        return layout;
    }

    private TextView text(String value, float size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setFontFeatureSettings("kern");
        view.setLineSpacing(dp(2), 1f);
        if (bold) view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return view;
    }

    private Button quietButton(String title) {
        Button button = new Button(this);
        button.setText(title);
        button.setAllCaps(false);
        button.setTextSize(14);
        button.setTextColor(ink);
        button.setMinHeight(dp(48));
        button.setPadding(dp(12), dp(6), dp(12), dp(6));
        button.setBackground(new RippleDrawable(ColorStateList.valueOf(Color.argb(50, 133, 206, 209)), shape(surface, line, 12), null));
        return button;
    }

    private GradientDrawable shape(int fill, int border, int radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(fill);
        drawable.setCornerRadius(dp(radius));
        drawable.setStroke(dp(1), border);
        return drawable;
    }

    private LinearLayout.LayoutParams spaced(int width, int height, int left, int top, int right, int bottom) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(width, height);
        params.setMargins(dp(left), dp(top), dp(right), dp(bottom));
        return params;
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private static String duration(long milliseconds) {
        long seconds = Math.max(0, milliseconds / 1000);
        if (seconds >= 3600) return String.format(Locale.getDefault(), "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60);
        return String.format(Locale.getDefault(), "%02d:%02d", seconds / 60, seconds % 60);
    }

    private final class Meter extends View {
        private final float[] samples = new float[36];
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        Meter() { super(MainActivity.this); }
        void clear() { java.util.Arrays.fill(samples, 0f); invalidate(); }
        void add(float sample) {
            System.arraycopy(samples, 1, samples, 0, samples.length - 1);
            samples[samples.length - 1] = Float.isNaN(sample) ? 0f : Math.max(0f, Math.min(1f, sample));
            invalidate();
        }
        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            float stride = (float) getWidth() / samples.length;
            float width = Math.max(dp(2), stride * 0.55f);
            float center = getHeight() / 2f;
            for (int i = 0; i < samples.length; i++) {
                float height = dp(3) + samples[i] * (getHeight() - dp(6));
                paint.setColor(samples[i] > 0.01f ? accent : line);
                float left = stride * i + (stride - width) / 2f;
                canvas.drawRoundRect(left, center - height / 2f, left + width, center + height / 2f, width / 2f, width / 2f, paint);
            }
        }
    }
}
