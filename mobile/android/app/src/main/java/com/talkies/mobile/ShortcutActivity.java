package com.talkies.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;

/** Private widget target. Launcher and external intents cannot start recording. */
public final class ShortcutActivity extends Activity {
    private boolean fresh;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        fresh = saved == null && (getIntent().getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) == 0;
    }

    @Override protected void onPostResume() {
        super.onPostResume();
        boolean start = fresh;
        fresh = false;
        if (start && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
                && !getSystemService(KeyguardManager.class).isDeviceLocked()) {
            CaptureService.start(this);
        }
        startActivity(new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP));
        finish();
    }
}
