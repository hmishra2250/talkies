package com.talkies.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.*;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.*;
import android.net.Uri;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.text.SimpleDateFormat;
import java.util.*;
import java.util.concurrent.*;

/** A saved clip is retained until its owner explicitly deletes it. */
public final class DetailActivity extends Activity {
    private static final int EXPORT = 20;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService disk = Executors.newSingleThreadExecutor();
    private Library library;
    private Library.Clip clip;
    private Draft draft;
    private AlertDialog draftReview, editor;
    private EditText editorText;
    private Library.Clip editorClip;
    private String proposal;
    private Library.Unsaved waiting;
    private boolean looked;
    private MediaPlayer player;
    private AudioManager audioManager;
    private AudioFocusRequest focus;
    private TextView heading, metadata, status, transcript, time;
    private SeekBar seek;
    private Button play, export, rename, delete, transcribe, copy, edit;
    private String id, notice;
    private File pendingExport;
    private boolean alive = true, visible, working, drafting, preparing, seeking;
    private int generation, focusGeneration, position, ink, muted, surface, background, border;
    private final BroadcastReceiver recordingStarted = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            stopPlayback(); cancelDraft();
            notice = "Recording started. Playback and draft generation have stopped.";
            controls();
        }
    };
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            if (!alive || !visible) return;
            if (capturing() && (player != null || drafting)) {
                stopPlayback(); cancelDraft(); notice = "Finish recording to play this clip or make a draft.";
            }
            if (player != null && !preparing) {
                try {
                    if (!seeking) seek.setProgress(player.getCurrentPosition());
                    time.setText(clock(player.getCurrentPosition()) + " / " + clock(player.getDuration()));
                    play.setText(player.isPlaying() ? "Pause playback" : "Continue playback");
                } catch (IllegalStateException exception) { stopPlayback(); }
            }
            offerUnsaved(); controls(); main.postDelayed(this, 250);
        }
    };
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        library = new Library(getNoBackupFilesDir());
        audioManager = (AudioManager) getSystemService(AUDIO_SERVICE);
        id = getIntent().getStringExtra("id");
        if (state != null) {
            position = state.getInt("position", 0);
            String path = state.getString("export");
            if (path != null) pendingExport = new File(path);
        }
        buildView(); reload();
    }
    private void buildView() {
        boolean dark = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        background = Color.parseColor(dark ? "#102123" : "#F7FAF8");
        surface = Color.parseColor(dark ? "#1A3032" : "#FFFFFF");
        ink = Color.parseColor(dark ? "#F0F5F2" : "#182324");
        muted = Color.parseColor(dark ? "#B6CBC8" : "#46524F");
        border = Color.parseColor(dark ? "#365052" : "#D9E4DF");
        getWindow().setStatusBarColor(background); getWindow().setNavigationBarColor(background);
        int flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION;
        if (!dark) flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        getWindow().getDecorView().setSystemUiVisibility(flags);
        if (Build.VERSION.SDK_INT >= 30) getWindow().setDecorFitsSystemWindows(false);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true); scroll.setBackgroundColor(background); scroll.setClipToPadding(false);
        FrameLayout frame = new FrameLayout(this);
        LinearLayout content = new LinearLayout(this);
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            int left, right;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                left = bars.left; right = bars.right;
            } else {
                left = insets.getSystemWindowInsetLeft(); right = insets.getSystemWindowInsetRight();
                view.setPadding(left, insets.getSystemWindowInsetTop(), right, insets.getSystemWindowInsetBottom());
            }
            FrameLayout.LayoutParams centered = (FrameLayout.LayoutParams) content.getLayoutParams();
            centered.width = Math.min(getResources().getDisplayMetrics().widthPixels - left - right, dp(680));
            content.setLayoutParams(centered);
            return insets;
        });
        content.setOrientation(LinearLayout.VERTICAL); content.setPadding(dp(24), dp(16), dp(24), dp(32));
        int width = Math.min(getResources().getDisplayMetrics().widthPixels, dp(680));
        frame.addView(content, new FrameLayout.LayoutParams(width, -2, Gravity.TOP | Gravity.CENTER_HORIZONTAL));
        scroll.addView(frame); setContentView(scroll);
        Button back = button("Back to recordings", false); back.setOnClickListener(view -> finish()); add(content, back, 0);
        heading = text("Recording", 30, ink); heading.setTypeface(null, Typeface.BOLD); add(content, heading, 24);
        metadata = text("Opening saved recording…", 14, muted); add(content, metadata, 8);
        status = text("", 15, muted); status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE); add(content, status, 12);
        LinearLayout audio = card();
        play = button("Play recording", true); play.setOnClickListener(view -> togglePlayback()); add(audio, play, 0);
        seek = new SeekBar(this); seek.setContentDescription("Playback position");
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar bar, int progress, boolean fromUser) {
                if (fromUser) time.setText(clock(progress) + " / " + clock(clip == null ? 0 : clip.durationMs));
            }
            @Override public void onStartTrackingTouch(SeekBar bar) { seeking = true; }
            @Override public void onStopTrackingTouch(SeekBar bar) {
                seeking = false; position = bar.getProgress();
                if (player != null && !preparing) {
                    try { player.seekTo(position); } catch (IllegalStateException exception) { stopPlayback(); }
                }
            }
        });
        add(audio, seek, 16); time = text("0:00 / 0:00", 14, muted); add(audio, time, 4); add(content, audio, 20);
        LinearLayout notes = card();
        TextView label = text("Transcript draft", 20, ink); label.setTypeface(null, Typeface.BOLD); add(notes, label, 0);
        add(notes, text("TinyASR runs on this phone for English, Russian and Ukrainian. Review names, amounts and decisions against the recording.", 14, muted), 8);
        transcript = text("Make a local draft or export your recording to Talkies Desktop for transcription and meeting notes.", 17, ink);
        transcript.setSaveEnabled(false);
        transcript.setTextIsSelectable(true); transcript.setLineSpacing(dp(3), 1f); add(notes, transcript, 20);
        transcribe = button("Make local draft", false);
        transcribe.setOnClickListener(view -> {
            if (drafting) { cancelDraft(); notice = "Draft generation stopped. Your recording stays saved."; controls(); }
            else chooseLanguage();
        });
        add(notes, transcribe, 16);
        edit = button("Edit draft", false);
        edit.setOnClickListener(v -> { if (clip != null) editDraft(clip.transcript); });
        add(notes, edit, 8);
        copy = button("Copy draft", false); copy.setOnClickListener(view -> copyDraft()); add(notes, copy, 8); add(content, notes, 20);
        LinearLayout transfer = card();
        TextView transferLabel = text("Continue on your desktop", 20, ink); transferLabel.setTypeface(null, Typeface.BOLD); add(transfer, transferLabel, 0);
        add(transfer, text("Save the WAV to the folder you use with Talkies Desktop. The destination and its file service can access that copy. Your original stays on this phone.", 14, muted), 8);
        export = button("Export recording", true); export.setOnClickListener(view -> chooseExport()); add(transfer, export, 16); add(content, transfer, 20);
        rename = button("Rename recording", false); rename.setOnClickListener(view -> renameClip()); add(content, rename, 24);
        delete = button("Delete recording", false); delete.setTextColor(Color.parseColor(dark ? "#FFB4AB" : "#A32620")); delete.setOnClickListener(view -> deleteClip()); add(content, delete, 8);
        add(content, text("Saved privately on this phone. Exporting creates a separate copy. Deleting here does not remove copies you have already exported.", 13, muted), 20);
        controls();
    }
    private void reload() {
        disk.execute(() -> {
            Library.Clip found = null; String failure = null; Library.Unsaved kept = null;
            try {
                for (Library.Clip candidate : library.list()) if (candidate.id.equals(id)) { found = candidate; break; }
                if (found == null) failure = "This recording is no longer available on this phone.";
            } catch (IOException exception) { failure = "Could not open the recording. Return to your library and try again."; }
            try { if (found != null) kept = library.unsaved(found); }
            catch (IOException ignored) { /* The saved transcript and audio still open. */ }
            final Library.Clip loaded = found; final String error = failure; final Library.Unsaved unsaved = kept;
            main.post(() -> {
                if (!alive) return;
                clip = loaded; if (error != null) notice = error;
                // Only what an earlier screen left behind. This one still holds its own text.
                if (clip != null && !looked) { looked = true; waiting = unsaved; }
                if (clip != null) {
                    heading.setText(clip.title);
                    metadata.setText(new SimpleDateFormat("EEE, d MMM yyyy · h:mm a z", Locale.getDefault()).format(new Date(clip.startedAt))
                        + "\n" + clock(clip.durationMs) + (clip.interrupted ? " · Interrupted recording" : " · Saved recording"));
                    if (!clip.transcript.isEmpty()) transcript.setText(clip.transcript);
                    seek.setMax((int) Math.min(Integer.MAX_VALUE, clip.durationMs)); seek.setProgress(position);
                    if (player == null) time.setText(clock(position) + " / " + clock(clip.durationMs));
                }
                offerUnsaved();
                controls();
            });
        });
    }
    private boolean capturing() { return CaptureService.recording || CaptureService.busy; }
    private void controls() {
        if (status == null || play == null || copy == null) return;
        MainActivity.keepScreenOn(getWindow(), drafting && visible);
        String message = working ? "Saving… Keep Talkies open until this finishes."
                : capturing() && waiting != null ? "Recording is active. Your new draft will open for review when it ends."
                : capturing() ? "Recording is active. Use its notification to stop before playback or draft generation."
                : notice == null ? "" : notice;
        if (!status.getText().toString().equals(message)) status.setText(message);
        status.setVisibility(status.getText().length() == 0 ? View.GONE : View.VISIBLE);
        boolean ready = clip != null && !working;
        play.setEnabled(ready && !capturing() && !drafting && !preparing);
        seek.setEnabled(ready && !capturing() && !drafting && !preparing);
        export.setEnabled(ready && !drafting); rename.setEnabled(ready && !drafting); delete.setEnabled(ready && !drafting);
        transcribe.setEnabled(ready && (!capturing() || drafting));
        transcribe.setText(drafting ? "Stop draft generation" : clip != null && !clip.transcript.isEmpty() ? "Make new local draft" : "Make local draft");
        copy.setEnabled(ready && !clip.transcript.isEmpty());
        // Only one unsaved text is kept, so an edit here would replace the draft still waiting for review.
        edit.setEnabled(ready && !drafting && waiting == null && !clip.transcript.isEmpty());
        edit.setVisibility(clip != null && !clip.transcript.isEmpty() ? View.VISIBLE : View.GONE);
        copy.setVisibility(edit.getVisibility());
        for (Button action : new Button[]{play, export, rename, delete, transcribe, copy, edit})
            action.setAlpha(action.isEnabled() ? 1f : 0.45f);
        if (preparing) play.setText("Opening audio…"); else if (player == null) play.setText(position > 0 ? "Continue playback" : "Play recording");
    }
    private void togglePlayback() {
        if (clip == null || working || drafting || capturing()) return;
        if (player != null && !preparing) {
            try {
                if (player.isPlaying()) { player.pause(); abandonFocus(); }
                else if (requestFocus()) player.start();
            } catch (IllegalStateException exception) {
                stopPlayback(); notice = "Could not play this recording. Try exporting the saved audio.";
            }
            controls(); return;
        }
        if (preparing) return;
        MediaPlayer next = new MediaPlayer(); player = next; preparing = true;
        next.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
        next.setOnPreparedListener(media -> {
            if (!alive || !visible || media != player || capturing()) { stopPlayback(); return; }
            preparing = false; seek.setMax(media.getDuration()); media.seekTo(Math.min(position, media.getDuration()));
            if (requestFocus()) media.start(); controls();
        });
        next.setOnCompletionListener(media -> {
            stopPlayback(); position = 0; seek.setProgress(0);
            time.setText("0:00 / " + clock(clip.durationMs)); controls();
        });
        next.setOnErrorListener((media, what, extra) -> {
            stopPlayback(); notice = "Could not play this recording. The saved audio remains available to export.";
            controls(); return true;
        });
        try { next.setDataSource(clip.file.getAbsolutePath()); next.prepareAsync(); }
        catch (IOException | IllegalStateException exception) {
            stopPlayback(); notice = "Could not open the saved audio. Try exporting the recording.";
        }
        controls();
    }
    private boolean requestFocus() {
        if (audioManager == null) return true;
        abandonFocus();
        final int focusToken = focusGeneration;
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .setOnAudioFocusChangeListener(change -> {
                    if (focusToken == focusGeneration && change != AudioManager.AUDIOFOCUS_GAIN) {
                        stopPlayback(); notice = "Playback paused for another audio source."; controls();
                    }
                }, main).build();
        boolean granted = audioManager.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
        if (!granted) notice = "Another app is using audio. Try playback again when it finishes.";
        return granted;
    }
    private void abandonFocus() {
        focusGeneration++;
        if (audioManager != null && focus != null) audioManager.abandonAudioFocusRequest(focus);
        focus = null;
    }
    private void stopPlayback() {
        MediaPlayer old = player; player = null; boolean wasPreparing = preparing; preparing = false;
        if (old != null) {
            if (!wasPreparing) {
                try { position = old.getCurrentPosition(); } catch (IllegalStateException ignored) { }
            }
            old.setOnPreparedListener(null); old.setOnCompletionListener(null); old.setOnErrorListener(null); old.release();
        }
        abandonFocus(); controls();
    }
    private void chooseLanguage() {
        if (clip == null || working || drafting || capturing()) return;
        new AlertDialog.Builder(this).setTitle("Draft language")
                .setItems(new String[]{"English", "Russian", "Ukrainian"}, (dialog, choice) ->
                        startDraft(new String[]{"en", "ru", "uk"}[choice]))
                .setNegativeButton("Cancel", null).show();
    }
    private void startDraft(String language) {
        if (clip == null || working || drafting || capturing()) return;
        stopPlayback();
        final int token = ++generation; final Library.Clip original = clip;
        drafting = true; notice = "Making a draft on this phone… Your recording stays saved."; controls();
        try {
            draft = new Draft(this);
            draft.start(original.file, language, (text, error) -> {
                if (!alive || token != generation) return;
                drafting = false; draft = null;
                if (error != null || text == null || text.trim().isEmpty()) {
                    notice = error != null ? error : "No words were returned. Try again or export the recording to Talkies Desktop.";
                    controls(); return;
                }
                if (!original.transcript.isEmpty()) reviewDraft(original, text.trim());
                else saveDraft(original, text.trim());
            });
        } catch (RuntimeException exception) {
            cancelDraft(); notice = "Local draft generation is unavailable. Export the recording to Talkies Desktop or try again."; controls();
        }
    }
    /** A finished draft under review took a whole computation, so only its own buttons end it. */
    private void cancelDraft() {
        if (draft == null && !drafting) return;
        generation++; Draft old = draft; draft = null; drafting = false;
        if (old != null) old.cancel();
    }
    /** Reopens text an earlier screen was closed on, such as by rotating the phone. */
    private void offerUnsaved() {
        if (waiting == null || !visible || clip == null || working || drafting || editor != null || draftReview != null
                || (!waiting.edit && capturing())) return;
        Library.Unsaved kept = waiting; waiting = null;
        if (kept.text.trim().equals(clip.transcript.trim())) { discardUnsaved(clip); return; }
        if (kept.edit) editDraft(kept.text); else reviewDraft(clip, kept.text);
    }
    private void keepUnsaved() {
        String text = editor != null ? editorText.getText().toString() : proposal;
        Library.Clip owner = editor != null ? editorClip : clip;
        if (text == null || owner == null || text.equals(owner.transcript)) return;
        // Written before this returns, because the next screen reads it straight away.
        try { library.keepUnsaved(owner, editor != null, text); }
        catch (IOException exception) { notice = "Unsaved text could not be kept. Save or copy it before closing Talkies."; }
    }
    private void discardUnsaved(Library.Clip owner) {
        disk.execute(() -> {
            try { library.discardUnsaved(owner); }
            catch (IOException ignored) { /* Offered once more, and the saved transcript is unchanged. */ }
        });
    }
    private void saveDraft(Library.Clip original, String text) {
        working = true; controls();
        disk.execute(() -> {
            String failure = null;
            try { library.saveTranscript(original, text); }
            catch (IOException exception) { failure = "The draft could not be saved. Your previous draft and recording are still available. Try again."; }
            final String result = failure;
            main.post(() -> {
                if (!alive) return;
                working = false;
                if (result == null) discardUnsaved(original);
                notice = result == null ? "Draft saved on this phone. Review it against the recording before using it." : result;
                reload();
            });
        });
    }
    private void reviewDraft(Library.Clip original, String proposed) {
        if (!alive || !visible || capturing()) return;
        if (proposed.equals(original.transcript)) {
            notice = "The new draft matches your saved draft."; controls(); return;
        }
        final int token = generation;
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(24), dp(8), dp(24), dp(16));
        add(content, text("Your saved draft stays unchanged until you choose Use new draft. Check names, numbers and decisions against the recording.", 15, muted), 0);
        TextView label = text("New draft", 17, ink);
        label.setTypeface(null, Typeface.BOLD); add(content, label, 20);
        add(content, draftPreview(proposed), 8);
        Button copyNew = button("Copy new draft", false);
        copyNew.setOnClickListener(v -> copyText(proposed, "New draft copied. Your previous draft is still saved."));
        add(content, copyNew, 12);
        TextView previous = draftPreview(original.transcript);
        previous.setVisibility(View.GONE);
        Button compare = button("Show previous draft", false);
        compare.setOnClickListener(v -> {
            boolean showing = previous.getVisibility() == View.VISIBLE;
            previous.setVisibility(showing ? View.GONE : View.VISIBLE);
            compare.setText(showing ? "Show previous draft" : "Hide previous draft");
        });
        add(content, compare, 16); add(content, previous, 8);
        ScrollView scroll = new ScrollView(this);
        scroll.setSaveEnabled(false); scroll.addView(content);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("Review new draft")
                .setView(scroll).setNegativeButton("Keep previous", null)
                .setPositiveButton("Use new draft", null).create();
        draftReview = dialog; proposal = proposed;
        dialog.setCanceledOnTouchOutside(false);
        dialog.setOnDismissListener(ignored -> {
            if (!alive || draftReview != dialog) return;
            draftReview = null; proposal = null;
            if (!working) discardUnsaved(original);
            if (!working) notice = "Previous draft kept. Your recording is saved.";
            controls();
        });
        dialog.setOnShowListener(ignored -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            if (!alive || !visible || token != generation || capturing() || working) return;
            saveDraft(original, proposed);
            dialog.dismiss();
        }));
        dialog.show();
        controls();
    }
    private TextView draftPreview(String text) {
        final int maximum = 12000;
        TextView preview = text(text.length() <= maximum ? text
                : text.substring(0, maximum) + "\n\nPreview shortened. Check the full transcript before replacing your saved draft.", 16, ink);
        preview.setTextIsSelectable(true);
        preview.setSaveEnabled(false);
        preview.setLineSpacing(dp(3), 1f);
        return preview;
    }
    private void editDraft(String text) {
        if (clip == null || working || drafting || editor != null) return;
        final Library.Clip original = clip;
        EditText input = new EditText(this);
        input.setText(text);
        input.setMinLines(4);
        input.setMaxLines(12);
        input.setPadding(dp(24), dp(12), dp(24), dp(12));
        input.setContentDescription("Transcript draft");
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        input.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("Edit draft")
                .setView(input).setNegativeButton("Cancel", null).setPositiveButton("Save changes", null).create();
        editor = dialog; editorText = input; editorClip = original;
        dialog.setCanceledOnTouchOutside(false);
        dialog.setOnDismissListener(ignored -> {
            if (!alive || editor != dialog) return;
            editor = null; editorText = null; editorClip = null;
        });
        dialog.setOnKeyListener((ignored, key, event) -> {
            if (key != KeyEvent.KEYCODE_BACK) return false;
            if (event.getAction() == KeyEvent.ACTION_UP && !event.isCanceled()) leaveEditor(dialog, input, original);
            return true;
        });
        dialog.setOnShowListener(ignored -> {
            dialog.getButton(AlertDialog.BUTTON_NEGATIVE).setOnClickListener(view -> leaveEditor(dialog, input, original));
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(view -> {
                String revised = input.getText().toString().trim();
                if (revised.isEmpty()) { input.setError("Enter your corrected transcript."); return; }
                if (working) return;
                working = true;
                dialog.getButton(AlertDialog.BUTTON_NEGATIVE).setEnabled(false);
                dialog.getButton(AlertDialog.BUTTON_POSITIVE).setEnabled(false);
                controls();
                disk.execute(() -> {
                    boolean saved;
                    try { library.saveTranscript(original, revised); saved = true; }
                    catch (IOException exception) { saved = false; }
                    final boolean complete = saved;
                    main.post(() -> {
                        if (!alive) return;
                        working = false;
                        if (complete) {
                            dialog.dismiss(); discardUnsaved(original);
                            notice = "Changes saved on this phone.";
                            reload();
                        } else {
                            dialog.getButton(AlertDialog.BUTTON_NEGATIVE).setEnabled(true);
                            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setEnabled(true);
                            input.setError("Could not save these changes. Copy them before closing.");
                        }
                        controls();
                    });
                });
            });
        });
        dialog.show();
    }
    private void leaveEditor(AlertDialog dialog, EditText input, Library.Clip original) {
        if (working) return;
        if (input.getText().toString().equals(original.transcript)) {
            dialog.dismiss(); discardUnsaved(original); return;
        }
        new AlertDialog.Builder(this).setTitle("Discard your changes?")
                .setMessage("Your saved draft and recording stay as they were.")
                .setNegativeButton("Keep editing", null)
                .setPositiveButton("Discard", (ignored, which) -> { dialog.dismiss(); discardUnsaved(original); }).show();
    }
    private void copyDraft() {
        if (clip == null || clip.transcript.isEmpty()) return;
        copyText(clip.transcript, "Draft copied to the clipboard.");
    }
    private void copyText(String text, String message) {
        ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
        if (clipboard == null) return;
        ClipData data = ClipData.newPlainText("Talkies transcript", text);
        if (Build.VERSION.SDK_INT >= 33) {
            PersistableBundle flags = new PersistableBundle(); flags.putBoolean("android.content.extra.IS_SENSITIVE", true);
            data.getDescription().setExtras(flags);
        }
        try {
            clipboard.setPrimaryClip(data); notice = message;
        } catch (RuntimeException exception) {
            notice = "This draft could not be copied. Your recording and saved draft are unchanged.";
            Toast.makeText(this, "Could not copy this draft.", Toast.LENGTH_SHORT).show();
        }
        controls();
    }
    private void chooseExport() {
        if (clip == null || working || drafting) return;
        pendingExport = clip.file;
        Intent create = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("audio/wav").putExtra(Intent.EXTRA_TITLE, clip.file.getName());
        try { startActivityForResult(create, EXPORT); }
        catch (RuntimeException exception) {
            pendingExport = null; notice = "No file destination is available. Enable your Files app and try again."; controls();
        }
    }
    @Override protected void onActivityResult(int request, int resultCode, Intent data) {
        super.onActivityResult(request, resultCode, data);
        if (request != EXPORT) return;
        final File source = pendingExport; pendingExport = null;
        if (resultCode != RESULT_OK || data == null || data.getData() == null || source == null) return;
        final Uri destination = data.getData(); working = true; notice = null; controls();
        disk.execute(() -> {
            String failure = null;
            try (FileInputStream input = new FileInputStream(source);
                 OutputStream output = getContentResolver().openOutputStream(destination, "wt")) {
                if (output == null) throw new IOException("No output stream");
                byte[] bytes = new byte[65536]; int count;
                while ((count = input.read(bytes)) != -1) output.write(bytes, 0, count);
                output.flush();
            } catch (IOException | RuntimeException exception) {
                failure = "Export did not finish. Your original is safe on this phone. Remove the incomplete destination copy and try again.";
            }
            final String result = failure;
            main.post(() -> {
                if (!alive) return;
                working = false;
                notice = result == null ? "Recording exported. This phone still has the original. On your desktop, import the file through Talkies’ recording inbox." : result;
                controls();
            });
        });
    }
    private void renameClip() {
        if (clip == null || working || drafting) return;
        EditText input = new EditText(this);
        input.setSingleLine(true); input.setText(clip.title); input.setSelectAllOnFocus(true);
        input.setPadding(dp(24), dp(12), dp(24), dp(12));
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("Rename recording")
                .setView(input).setNegativeButton("Cancel", null).setPositiveButton("Save name", null).create();
        dialog.setOnShowListener(ignored -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(view -> {
            String name = input.getText().toString().trim();
            if (name.isEmpty()) { input.setError("Enter a name for this recording"); return; }
            if (name.length() > 200) { input.setError("Use 200 characters or fewer"); return; }
            final Library.Clip original = clip; working = true; dialog.dismiss(); controls();
            disk.execute(() -> {
                String failure = null;
                try { library.rename(original, name); }
                catch (IOException exception) { failure = "Could not save the new name. Try again."; }
                final String result = failure;
                main.post(() -> {
                    if (!alive) return;
                    working = false; notice = result == null ? "Recording renamed." : result; reload();
                });
            });
        }));
        dialog.show(); input.requestFocus();
        if (dialog.getWindow() != null) dialog.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE);
    }
    private void deleteClip() {
        if (clip == null || working || drafting) return;
        new AlertDialog.Builder(this).setTitle("Delete this recording?")
                .setMessage("The audio and its draft will be removed from this phone. Copies you exported will remain. This cannot be undone.")
                .setNegativeButton("Keep recording", null).setPositiveButton("Delete", (dialog, which) -> {
                    stopPlayback(); cancelDraft(); working = true; controls();
                    final Library.Clip original = clip;
                    disk.execute(() -> {
                        String failure = null;
                        try { library.delete(original); }
                        catch (IOException exception) { failure = "Could not fully delete this recording. Return to the library and try again."; }
                        final String result = failure;
                        main.post(() -> {
                            if (!alive) return;
                            working = false;
                            if (result == null) { Toast.makeText(this, "Recording deleted", Toast.LENGTH_SHORT).show(); finish(); }
                            else { notice = result; reload(); }
                        });
                    });
                }).show();
    }
    @Override protected void onStart() {
        super.onStart(); visible = true;
        IntentFilter filter = new IntentFilter("com.talkies.mobile.WILL_RECORD");
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(recordingStarted, filter, Context.RECEIVER_NOT_EXPORTED);
        else registerReceiver(recordingStarted, filter);
        main.post(tick);
    }
    @Override protected void onStop() {
        visible = false; main.removeCallbacks(tick); stopPlayback();
        if (drafting) notice = "Draft generation stopped when you left this screen. Your recording stays saved.";
        cancelDraft(); keepUnsaved();
        try { unregisterReceiver(recordingStarted); } catch (IllegalArgumentException ignored) { }
        super.onStop();
    }
    @Override protected void onSaveInstanceState(Bundle state) {
        if (player != null && !preparing) {
            try { position = player.getCurrentPosition(); } catch (IllegalStateException ignored) { }
        }
        state.putInt("position", position);
        if (pendingExport != null) state.putString("export", pendingExport.getAbsolutePath());
        super.onSaveInstanceState(state);
    }
    @Override protected void onDestroy() {
        alive = false; main.removeCallbacksAndMessages(null); cancelDraft(); stopPlayback(); disk.shutdown();
        if (draftReview != null) draftReview.dismiss();
        if (editor != null) editor.dismiss();
        super.onDestroy();
    }
    private LinearLayout card() {
        LinearLayout result = new LinearLayout(this); result.setOrientation(LinearLayout.VERTICAL);
        result.setPadding(dp(20), dp(20), dp(20), dp(20));
        GradientDrawable shape = new GradientDrawable(); shape.setColor(surface); shape.setCornerRadius(dp(20)); shape.setStroke(dp(1), border);
        result.setBackground(shape); return result;
    }
    private TextView text(String value, int size, int color) {
        TextView result = new TextView(this); result.setText(value); result.setTextSize(size); result.setTextColor(color); return result;
    }
    private Button button(String label, boolean prominent) {
        Button result = new Button(this); result.setText(label); result.setTextSize(16); result.setAllCaps(false);
        result.setTextColor(prominent ? Color.parseColor("#10393C") : ink);
        result.setMinHeight(dp(52)); result.setMinimumHeight(dp(52)); result.setPadding(dp(16), dp(12), dp(16), dp(12));
        GradientDrawable shape = new GradientDrawable(); shape.setColor(prominent ? Color.parseColor("#85CED1") : surface);
        shape.setCornerRadius(dp(14)); if (!prominent) shape.setStroke(dp(1), border); result.setBackground(shape); return result;
    }
    private void add(LinearLayout parent, View child, int top) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2); params.topMargin = dp(top); parent.addView(child, params);
    }
    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private static String clock(long millis) {
        long seconds = Math.max(0, millis) / 1000;
        return seconds >= 3600 ? String.format(Locale.getDefault(), "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
                : String.format(Locale.getDefault(), "%d:%02d", seconds / 60, seconds % 60);
    }
}
