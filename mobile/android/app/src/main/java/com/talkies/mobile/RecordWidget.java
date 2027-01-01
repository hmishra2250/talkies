package com.talkies.mobile;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;
import android.content.Intent;
import android.content.ComponentName;
import android.widget.RemoteViews;

/** Only an explicit press can launch the recorder. Updates never open the microphone. */
public final class RecordWidget extends AppWidgetProvider {
    @Override public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        update(context, manager, ids);
    }

    static void refresh(Context context) {
        try {
            AppWidgetManager manager = AppWidgetManager.getInstance(context);
            update(context, manager, manager.getAppWidgetIds(new ComponentName(context, RecordWidget.class)));
        } catch (RuntimeException unavailable) { /* A launcher failure must not affect capture. */ }
        RecordingTile.refresh(context);
    }

    private static void update(Context context, AppWidgetManager manager, int[] ids) {
        boolean recording = CaptureService.recording;
        boolean busy = CaptureService.busy;
        boolean preparing = busy && !recording && CaptureService.elapsedMs == 0;
        String desiredAction = recording || preparing ? ShortcutActivity.ACTION_STOP : ShortcutActivity.ACTION_START;
        Intent open = new Intent(context, ShortcutActivity.class)
                .setAction(desiredAction).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent action = PendingIntent.getActivity(context, 1, open,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        RemoteViews view = new RemoteViews(context.getPackageName(), R.layout.record_widget);
        String text = context.getString(recording ? R.string.widget_stop
                : preparing ? R.string.widget_cancel : busy ? R.string.widget_busy : R.string.widget_action);
        view.setTextViewText(R.id.record, text);
        view.setContentDescription(R.id.record, text);
        view.setBoolean(R.id.record, "setEnabled", recording || preparing || !busy);
        view.setOnClickPendingIntent(R.id.record, action);
        manager.updateAppWidget(ids, view);
    }
}
