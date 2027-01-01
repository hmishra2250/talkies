package com.talkies.mobile;

import android.app.Application;
import java.io.IOException;

/** Recover interrupted recordings once per process, before a widget can start another. */
public final class TalkiesApp extends Application {
    @Override public void onCreate() {
        super.onCreate();
        CaptureService.checkLastSession(this);
        try {
            new Library(getNoBackupFilesDir()).recover();
        } catch (IOException failure) {
            CaptureService.message = "Couldn’t recover every recording. Original files are kept. Check storage and restart Talkies.";
        }
    }
}
