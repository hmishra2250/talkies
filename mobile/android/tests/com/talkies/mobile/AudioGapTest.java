package com.talkies.mobile;

/** JVM checks that lost microphone audio is noticed and a good recording is never accused. */
public final class AudioGapTest {
    private static int checks;
    private static void require(boolean value, String reason) {
        checks++;
        if (!value) throw new AssertionError(reason);
    }

    /** Reads every 20 ms. A stall delays reading; audio past the buffer is overwritten. */
    private static long firstLoss(long duration, double clock, long stallAt, long stall, long buffer, long[] batch) {
        AudioGap gap = new AudioGap();
        long lost = 0;
        for (long now = 0; now < duration; now += 20) {
            if (now >= stallAt && now < stallAt + stall) {
                now = stallAt + stall;
                lost = Math.max(0, stall - buffer);
            }
            long step = batch[(int) (now / 20 % batch.length)];
            long delivered = (long) ((now - step) * clock) - lost;
            if (gap.emptied(now, now + 1, Math.max(0, delivered * 16))) return now;
        }
        return -1;
    }

    public static void main(String[] args) {
        long never = Long.MAX_VALUE / 4, hour = 3600000;
        long[] steady = {0}, uneven = {0, 20, 40, 60, 80, 100};
        require(firstLoss(hour, 1, never, 0, 4000, steady) == -1, "steady hour accepted");
        require(firstLoss(6 * hour, 0.9999, never, 0, 4000, uneven) == -1, "slow microphone clock accepted");
        require(firstLoss(6 * hour, 1.0001, never, 0, 4000, uneven) == -1, "fast microphone clock accepted");
        require(firstLoss(hour, 1, 600000, 2500, 4000, uneven) == -1, "stall covered by the buffer accepted");
        long found = firstLoss(hour, 1, 600000, 1200, 200, uneven);
        require(found > 600000 && found <= 612000, "one second hole found within two checks");
        found = firstLoss(hour, 0.9999, hour - 60000, 1200, 200, uneven);
        require(found > hour - 60000, "hole found late in a long recording");

        AudioGap busy = new AudioGap();
        for (long now = 0; now < 60000; now += 20)
            require(!busy.emptied(now, now + (now % 400 == 0 ? 700 : 1), (now - (now % 400 == 0 ? 0 : 20)) * 16),
                    "a delayed read is not a loss");
        AudioGap drip = new AudioGap();
        boolean noticed = false;
        for (long now = 0; now < 60000; now += 20) noticed |= drip.emptied(now, now, (now - now / 5000 * 150) * 16);
        require(noticed, "small repeated losses add up");
        System.out.println("AudioGapTest: " + checks + " checks passed");
    }
}
