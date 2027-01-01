package com.talkies.mobile;
import android.view.InputDevice;
import android.view.KeyEvent;
import org.junit.*;
import static org.junit.Assert.*;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.annotation.*;
@RunWith(RobolectricTestRunner.class)
@Config(manifest=Config.NONE,sdk={26,35})
public class RecordingRemoteTest {
 private RecordingRemote remote; private int toggles;
 @Before public void reset(){remote=new RecordingRemote();toggles=0;}
 private KeyEvent event(long t,int action,int key,int repeat,int modifiers,int device,int flags){return new KeyEvent(t,t,action,key,repeat,modifiers,device,0,flags,InputDevice.SOURCE_KEYBOARD);}
 private boolean handle(KeyEvent e,boolean enabled,String shortcut,boolean editor){return remote.handle(e,enabled,shortcut,editor,()->toggles++);}
 private KeyEvent chord(long t,int action,int repeat){return event(t,action,KeyEvent.KEYCODE_R,repeat,KeyEvent.META_CTRL_ON|KeyEvent.META_SHIFT_ON,3,0);}
 @Test public void disabledShortcutLeavesKeyUntouched(){assertFalse(handle(chord(1000,0,0),false,"chord",false));assertEquals(0,toggles);}
 @Test public void typingDoesNotRecord(){assertFalse(handle(chord(1000,0,0),true,"chord",true));assertEquals(0,toggles);}
 @Test public void oneTogglePerHeldPhysicalChord(){assertTrue(handle(chord(1000,0,0),true,"chord",false));assertTrue(handle(chord(1800,0,1),true,"chord",false));assertEquals(1,toggles);assertTrue(handle(chord(1900,1,0),true,"chord",false));assertTrue(handle(chord(2100,0,0),true,"chord",false));assertEquals(2,toggles);}
 @Test public void rapidSecondPressDoesNotToggle(){handle(chord(1000,0,0),true,"chord",false);handle(chord(1001,1,0),true,"chord",false);assertTrue(handle(chord(1200,0,0),true,"chord",false));assertEquals(1,toggles);}
 @Test public void virtualKeyboardDoesNotRecord(){assertFalse(handle(event(1000,0,KeyEvent.KEYCODE_F8,0,0,-1,0),true,"f8",false));assertFalse(handle(event(2000,0,KeyEvent.KEYCODE_F8,0,0,3,KeyEvent.FLAG_SOFT_KEYBOARD),true,"f8",false));assertEquals(0,toggles);}
 @Test public void wrongModifiersLeaveKeyUntouched(){assertFalse(handle(event(1000,0,KeyEvent.KEYCODE_R,0,KeyEvent.META_CTRL_ON|KeyEvent.META_SHIFT_ON|KeyEvent.META_ALT_ON,3,0),true,"chord",false));assertFalse(handle(event(2000,0,KeyEvent.KEYCODE_F8,0,KeyEvent.META_SHIFT_ON,3,0),true,"f8",false));assertEquals(0,toggles);}
 @Test public void f8RequiresChosenMode(){KeyEvent e=event(1000,0,KeyEvent.KEYCODE_F8,0,0,3,0);assertFalse(handle(e,true,"chord",false));assertTrue(handle(e,true,"f8",false));assertEquals(1,toggles);}
 @Test public void cancelledOrRepeatedDownCannotStart(){assertTrue(handle(event(1000,0,KeyEvent.KEYCODE_F8,1,0,3,0),true,"f8",false));assertEquals(0,toggles);remote.reset();assertTrue(handle(event(2000,0,KeyEvent.KEYCODE_F8,0,0,3,KeyEvent.FLAG_CANCELED),true,"f8",false));assertEquals(0,toggles);}
 @Test public void pauseResetAllowsNextFreshPress(){handle(chord(1000,0,0),true,"chord",false);remote.reset();handle(chord(2000,0,0),true,"chord",false);assertEquals(2,toggles);}
 @Test public void cameraRemoteDoesNotRequireKeyboardSource(){KeyEvent e=new KeyEvent(1000,1000,0,KeyEvent.KEYCODE_CAMERA,0,0,3,0,0,InputDevice.SOURCE_UNKNOWN);assertTrue(handle(e,true,"camera",false));assertEquals(1,toggles);}
}
