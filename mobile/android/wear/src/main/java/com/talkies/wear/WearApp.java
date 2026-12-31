package com.talkies.wear;

import android.app.Application;
import com.talkies.mobile.Library;
import java.io.IOException;

/** Recover unfinished WAVs before the recorder can start another session. */
public final class WearApp extends Application {
    @Override public void onCreate() {
        super.onCreate();
        try { new Library(getNoBackupFilesDir()).recover(); }
        catch (IOException failure) {
            CaptureService.message = "Some audio needs recovery. It is kept on this watch. Check storage and reopen Talkies.";
        }
    }
}
