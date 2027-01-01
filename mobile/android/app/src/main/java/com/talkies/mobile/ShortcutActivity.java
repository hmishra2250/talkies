package com.talkies.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Build;
import android.view.WindowManager;
import android.widget.TextView;

/** Private foreground boundary for an explicit widget or Quick Settings action. */
public final class ShortcutActivity extends Activity {
    static final String ACTION_START = "com.talkies.mobile.quick.START";
    static final String ACTION_STOP = "com.talkies.mobile.quick.STOP";
    private boolean fresh;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        fresh = saved == null && (getIntent().getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) == 0;
        if (!fresh) { finish(); return; }
        if (Build.VERSION.SDK_INT >= 27) setShowWhenLocked(true);
        else getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED);
        TextView explanation = new TextView(this);
        explanation.setText(R.string.quick_unlock);
        explanation.setGravity(android.view.Gravity.CENTER);
        explanation.setTextSize(18);
        setContentView(explanation);
    }

    @Override protected void onPostResume() {
        super.onPostResume();
        if (!fresh) return;
        fresh = false;
        String action = getIntent().getAction();
        if (ACTION_STOP.equals(action)) {
            CaptureService.stop(this);
            openRecorder();
            return;
        }
        if (!ACTION_START.equals(action)) { finish(); return; }
        KeyguardManager keyguard = getSystemService(KeyguardManager.class);
        if (keyguard.isDeviceLocked() || keyguard.isKeyguardLocked()) {
            keyguard.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
                @Override public void onDismissSucceeded() { startIfAllowed(); }
                @Override public void onDismissCancelled() { finish(); }
                @Override public void onDismissError() { finish(); }
            });
            return;
        }
        startIfAllowed();
    }

    private void startIfAllowed() {
        if (isFinishing() || isDestroyed()) return;
        KeyguardManager keyguard = getSystemService(KeyguardManager.class);
        if (!keyguard.isDeviceLocked() && !keyguard.isKeyguardLocked()
                && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            CaptureService.start(this);
        } else {
            CaptureService.message = "Tap Record to allow microphone access.";
            CaptureService.revision++;
        }
        openRecorder();
    }

    private void openRecorder() {
        startActivity(new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP));
        finish();
    }
}
