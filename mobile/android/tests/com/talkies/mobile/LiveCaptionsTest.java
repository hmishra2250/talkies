package com.talkies.mobile;

import org.junit.Test;
import static org.junit.Assert.*;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(manifest=Config.NONE,sdk=35)
public final class LiveCaptionsTest {
    private static final long SECOND = 32000;

    @Test public void loadingTimeIsNotCountedAsBacklog() {
        long asked = 44 + 60 * SECOND;
        assertEquals("A quick load keeps every word since the press",
                asked, LiveCaptions.startPosition(asked, asked + 2 * SECOND + 1000));
        long start = LiveCaptions.startPosition(asked, asked + 40 * SECOND + 1000);
        assertEquals("A slow load starts five seconds back", asked + 35 * SECOND, start);
        assertEquals("Whole frames only", 0, (start - 44) % 3200);
        assertEquals(44, LiveCaptions.startPosition(44, 44));
        assertEquals(44, LiveCaptions.startPosition(44, 0));
    }
}
