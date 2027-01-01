package com.talkies.mobile;

import android.app.Application;
import java.io.IOException;

/** Recover interrupted recordings before a widget can start another. The library tries again later. */
public final class TalkiesApp extends Application {
    @Override public void onCreate() {
        super.onCreate();
        CaptureService.checkLastSession(this);
        try {
            new Library(getNoBackupFilesDir()).recover();
        } catch (IOException failure) {
            CaptureService.message = CaptureService.NOT_RECOVERED;
        }
    }
}
