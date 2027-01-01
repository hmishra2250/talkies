package com.talkies.mobile;

import android.view.InputDevice;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;

/** Explicit foreground shortcut for a paired HID keyboard or programmable remote. */
final class RecordingRemote {
    private static final long DEBOUNCE_MS = 700;
    private int heldCode = KeyEvent.KEYCODE_UNKNOWN;
    private int heldDevice;
    private long lastToggle = Long.MIN_VALUE;
    private String selection;

    /** Call from the visible recorder's dispatchKeyEvent with an editor-focus check. */
    boolean handle(KeyEvent event, boolean enabled, String shortcut,
                   boolean editableFocused, Runnable toggle) {
        if (event == null || !enabled || editableFocused) {
            reset();
            return false;
        }
        if (shortcut == null || !shortcut.equals(selection)) {
            reset();
            selection = shortcut;
        }
        boolean camera = "camera".equals(shortcut) && event.getKeyCode() == KeyEvent.KEYCODE_CAMERA;
        if ((!event.isFromSource(InputDevice.SOURCE_KEYBOARD) && !camera)
                || event.getDeviceId() == KeyCharacterMap.VIRTUAL_KEYBOARD
                || (event.getFlags() & (KeyEvent.FLAG_SOFT_KEYBOARD | KeyEvent.FLAG_VIRTUAL_HARD_KEY)) != 0)
            return false;

        boolean sameHeldKey = heldCode != KeyEvent.KEYCODE_UNKNOWN
                && heldCode == event.getKeyCode() && heldDevice == event.getDeviceId();
        if (event.getAction() == KeyEvent.ACTION_UP) {
            if (sameHeldKey) { reset(); return true; }
            return false;
        }
        if (event.getAction() != KeyEvent.ACTION_DOWN) return false;
        if (sameHeldKey) return true;
        if (!matches(event, shortcut)) return false;

        heldCode = event.getKeyCode();
        heldDevice = event.getDeviceId();
        // A repeated down can arrive after focus restoration. Wait for a fresh press.
        if (event.getRepeatCount() != 0 || event.isCanceled()) return true;
        long now = event.getEventTime();
        if (lastToggle != Long.MIN_VALUE && (now < lastToggle || now - lastToggle < DEBOUNCE_MS))
            return true;
        lastToggle = now;
        toggle.run();
        return true;
    }

    /** Release a held key when the recorder loses focus or leaves the foreground. */
    void reset() { heldCode = KeyEvent.KEYCODE_UNKNOWN; heldDevice = 0; }

    private static boolean matches(KeyEvent event, String shortcut) {
        int modifiers = KeyEvent.normalizeMetaState(event.getMetaState())
                & (KeyEvent.META_CTRL_ON | KeyEvent.META_SHIFT_ON
                   | KeyEvent.META_ALT_ON | KeyEvent.META_META_ON | KeyEvent.META_SYM_ON);
        if ("f8".equals(shortcut))
            return event.getKeyCode() == KeyEvent.KEYCODE_F8 && modifiers == 0;
        if ("camera".equals(shortcut))
            return event.getKeyCode() == KeyEvent.KEYCODE_CAMERA && modifiers == 0;
        return "chord".equals(shortcut) && event.getKeyCode() == KeyEvent.KEYCODE_R
                && modifiers == (KeyEvent.META_CTRL_ON | KeyEvent.META_SHIFT_ON);
    }
}
