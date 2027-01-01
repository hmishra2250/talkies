package com.talkies.mobile;

import android.app.Activity;
import android.app.PendingIntent;
import android.app.StatusBarManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.graphics.drawable.Icon;
import android.os.Build;
import android.os.SystemClock;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;
import java.util.function.Consumer;

/** System-bound recording control. Starts cross a visible authenticated activity. */
public final class RecordingTile extends TileService {
    private static final String STOP = "Stop and save recording";
    private static final long STALE_PRESS_MS = 1000;
    private long correctedAt = -STALE_PRESS_MS;

    static void refresh(Context context) {
        try { requestListeningState(context, new ComponentName(context, RecordingTile.class)); }
        catch (RuntimeException unavailable) { /* Optional System UI must not affect audio. */ }
    }

    /** Called only after a person presses Add tile in the foreground app. */
    static void requestAdd(Activity activity, Consumer<Integer> result) {
        if (Build.VERSION.SDK_INT < 33) return;
        try {
            activity.getSystemService(StatusBarManager.class).requestAddTileService(
                    new ComponentName(activity, RecordingTile.class), activity.getString(R.string.recording_tile),
                    Icon.createWithResource(activity, R.drawable.recording_tile), activity.getMainExecutor(), result);
        } catch (RuntimeException unavailable) {
            result.accept(StatusBarManager.TILE_ADD_REQUEST_ERROR_NO_STATUS_BAR_SERVICE);
        }
    }

    @Override public void onStartListening() {
        super.onStartListening();
        Tile tile = getQsTile();
        if (tile == null) return;
        if (CaptureService.sessionLost) {
            // Android redraws this tile just before it delivers a press made on the old drawing.
            CaptureService.sessionLost = false;
            if (STOP.contentEquals(String.valueOf(tile.getContentDescription())))
                correctedAt = SystemClock.elapsedRealtime();
        }
        boolean recording = CaptureService.recording;
        boolean busy = CaptureService.busy;
        boolean preparing = busy && !recording && CaptureService.elapsedMs == 0;
        String description = recording ? STOP
                : preparing ? "Cancel recording start" : busy ? "Saving recording" : "Record with Talkies";
        tile.setLabel(getString(R.string.recording_tile));
        tile.setContentDescription(description);
        tile.setState(recording || preparing ? Tile.STATE_ACTIVE : busy ? Tile.STATE_UNAVAILABLE : Tile.STATE_INACTIVE);
        if (Build.VERSION.SDK_INT >= 29) tile.setSubtitle(recording ? "Stop and save"
                : preparing ? "Cancel start" : busy ? "Saving…" : "Record");
        if (Build.VERSION.SDK_INT >= 30) tile.setStateDescription(description);
        tile.updateTile();
    }

    @Override public void onClick() {
        super.onClick();
        if (CaptureService.recording || (CaptureService.busy && CaptureService.elapsedMs == 0)) {
            CaptureService.stop(this);
            refresh(this);
            return;
        }
        if (CaptureService.busy) return;
        // The press was on "Stop and save" for a recording Android closed. Show what was saved.
        // Starting another one is not what that press asked for.
        boolean lost = CaptureService.sessionLost
                || SystemClock.elapsedRealtime() - correctedAt < STALE_PRESS_MS;
        CaptureService.sessionLost = false;
        correctedAt = -STALE_PRESS_MS;
        Runnable start = () -> {
            if (CaptureService.recording || CaptureService.busy) return;
            Intent open = lost ? new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                            | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    : new Intent(this, ShortcutActivity.class)
                            .setAction(ShortcutActivity.ACTION_START).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            try {
                if (Build.VERSION.SDK_INT >= 34) {
                    PendingIntent action = PendingIntent.getActivity(this, 2, open,
                            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
                    startActivityAndCollapse(action);
                } else {
                    startActivityAndCollapse(open);
                }
            } catch (RuntimeException unavailable) {
                CaptureService.message = "Open Talkies to start recording.";
                CaptureService.revision++;
            }
        };
        if (isLocked()) unlockAndRun(start);
        else start.run();
    }
}
