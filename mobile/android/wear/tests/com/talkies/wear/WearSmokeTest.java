package com.talkies.wear;
import android.app.*;
import android.content.*;
import android.content.res.Configuration;
import android.graphics.*;
import android.os.Looper;
import android.view.*;
import android.widget.TextView;
import com.talkies.mobile.Library;
import java.io.*;
import java.lang.reflect.Field;
import org.junit.*;
import static org.junit.Assert.*;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.annotation.*;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.shadows.ShadowAlertDialog;
import static org.robolectric.Shadows.shadowOf;

@RunWith(RobolectricTestRunner.class)
@Config(manifest=Config.NONE,sdk={26,35},application=WearApp.class)
@LooperMode(LooperMode.Mode.PAUSED)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
public class WearSmokeTest {
 @Before public void reset(){CaptureService.recording=false;CaptureService.busy=false;CaptureService.elapsedMs=0;CaptureService.message=null;}
 private static void addFilesApp(){
  ComponentName files=new ComponentName("com.example.files","com.example.files.Save");
  IntentFilter f=new IntentFilter(Intent.ACTION_CREATE_DOCUMENT);f.addCategory(Intent.CATEGORY_OPENABLE);f.addCategory(Intent.CATEGORY_DEFAULT);
  try{f.addDataType("audio/wav");}catch(IntentFilter.MalformedMimeTypeException e){throw new AssertionError(e);}
  shadowOf(RuntimeEnvironment.getApplication().getPackageManager()).addActivityIfNotPresent(files);
  shadowOf(RuntimeEnvironment.getApplication().getPackageManager()).addIntentFilterForActivity(files,f);
 }
 private static TextView find(View v,String s){
  if(v instanceof TextView&&((TextView)v).getText().toString().equals(s))return(TextView)v;
  if(v instanceof ViewGroup)for(int i=0;i<((ViewGroup)v).getChildCount();i++){TextView f=find(((ViewGroup)v).getChildAt(i),s);if(f!=null)return f;}
  return null;
 }
 private static TextView waitFor(Activity a,String s)throws Exception{
  for(int i=0;i<100;i++){shadowOf(Looper.getMainLooper()).idle();TextView f=find(a.getWindow().getDecorView(),s);if(f!=null)return f;Thread.sleep(10);}
  throw new AssertionError("Missing "+s);
 }
 @Test public void openingAndPermissionReplyDoNotRecord()throws Exception{
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Record");assertFalse(CaptureService.busy);assertFalse(CaptureService.recording);
   c.get().onRequestPermissionsResult(10,new String[]{android.Manifest.permission.RECORD_AUDIO},new int[]{0});
   waitFor(c.get(),"Microphone ready. Tap Record.");assertFalse(CaptureService.busy);assertFalse(CaptureService.recording);
  }
 }
 @Test public void deniedPermissionDoesNotStartService()throws Exception{
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Record").performClick();assertFalse(CaptureService.busy);assertFalse(CaptureService.recording);
   assertNull(shadowOf(RuntimeEnvironment.getApplication()).getNextStartedService());
  }
 }
 @Test public void lockedWatchDoesNotRecord()throws Exception{
  shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(android.Manifest.permission.RECORD_AUDIO);
  shadowOf(RuntimeEnvironment.getApplication().getSystemService(KeyguardManager.class)).setIsDeviceLocked(true);
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Record").performClick();waitFor(c.get(),"Unlock your watch, then tap Record.");assertFalse(CaptureService.busy);
  }
 }
 @Test public void watchWithoutExportSaysSoBeforeTheFirstRecording()throws Exception{
  shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(android.Manifest.permission.RECORD_AUDIO);
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Record").performClick();AlertDialog d=ShadowAlertDialog.getLatestAlertDialog();assertNotNull(d);
   assertEquals("Recordings stay on this watch",shadowOf(d).getTitle().toString());assertFalse(CaptureService.busy);
   d.getButton(AlertDialog.BUTTON_NEGATIVE).performClick();shadowOf(Looper.getMainLooper()).idle();assertFalse(CaptureService.busy);
   waitFor(c.get(),"Record").performClick();ShadowAlertDialog.getLatestAlertDialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick();
   shadowOf(Looper.getMainLooper()).idle();assertTrue("The same press goes on to record",CaptureService.busy);
   CaptureService.busy=false;ShadowAlertDialog.reset();shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(1));waitFor(c.get(),"Record").performClick();
   assertNull("Said once",ShadowAlertDialog.getLatestAlertDialog());assertTrue(CaptureService.busy);
  }
 }
 @Test public void intentionalPressStartsOnceAndSecondCancelsPreparation()throws Exception{
  addFilesApp();
  shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(android.Manifest.permission.RECORD_AUDIO);
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Record").performClick();assertTrue(CaptureService.busy);
   Intent started=shadowOf(RuntimeEnvironment.getApplication()).getNextStartedService();assertNotNull(started);assertEquals(CaptureService.ACTION_START,started.getAction());
   waitFor(c.get(),"Cancel / stop").performClick();
   Field f=CaptureService.class.getDeclaredField("stopRequested");f.setAccessible(true);assertTrue(f.getBoolean(null));
   assertNull(shadowOf(RuntimeEnvironment.getApplication()).getNextStartedService());
  }
 }
 @Test public void pauseAndRecreationKeepCaptureAndStopControl()throws Exception{
  CaptureService.recording=true;CaptureService.elapsedMs=65000;
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Stop and save");waitFor(c.get(),"01:05");c.pause();assertTrue(CaptureService.recording);
   c.resume();c.recreate();waitFor(c.get(),"Stop and save");assertTrue(CaptureService.recording);
  }
 }
 @Test public void deleteCancellationKeepsSavedAudio()throws Exception{
  Library l=new Library(RuntimeEnvironment.getApplication().getNoBackupFilesDir());File p=l.begin();
  try(RandomAccessFile out=new RandomAccessFile(p,"rw")){out.write(new byte[44+32000]);}l.finish(p,false);Library.Clip clip=l.list().get(0);
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Recordings").performClick();
   for(int i=0;i<100;i++){shadowOf(Looper.getMainLooper()).idle();Thread.sleep(10);}
   java.lang.reflect.Method show=MainActivity.class.getDeclaredMethod("showClip",Library.Clip.class);show.setAccessible(true);show.invoke(c.get(),clip);
   waitFor(c.get(),"Delete").performClick();AlertDialog d=ShadowAlertDialog.getLatestAlertDialog();d.getButton(AlertDialog.BUTTON_NEGATIVE).performClick();
   assertTrue(clip.file.exists());c.pause().stop();assertTrue(clip.file.exists());
  }
 }
 @Test public void unfinishedFileLeavesSavedRecordingsReachable()throws Exception{
  Library l=new Library(RuntimeEnvironment.getApplication().getNoBackupFilesDir());
  for(int i=0;i<2;i++){File p=l.begin();try(RandomAccessFile out=new RandomAccessFile(p,"rw")){out.write(new byte[44+32000]);}l.finish(p,false);}
  File saved=l.list().get(0).file,stuck=new File(saved.getParentFile().getParentFile(),"pending/"+saved.getName());
  java.nio.file.Files.copy(saved.toPath(),stuck.toPath());
  CaptureService.message=CaptureService.NOT_RECOVERED;
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   waitFor(c.get(),"Recordings").performClick();
   waitFor(c.get(),"Some audio still needs recovery. Free space and reopen Recordings.");assertNotNull(CaptureService.message);
   ViewGroup page=(ViewGroup)((ViewGroup)((ViewGroup)c.get().findViewById(android.R.id.content)).getChildAt(0)).getChildAt(0);
   assertEquals("Title, Recorder, warning and both clips",5,page.getChildCount());
   page.getChildAt(3).performClick();waitFor(c.get(),"Delete");waitFor(c.get(),"Export WAV");
   assertTrue(stuck.delete());waitFor(c.get(),"Recordings").performClick();
   for(int i=0;i<100&&CaptureService.message!=null;i++){shadowOf(Looper.getMainLooper()).idle();Thread.sleep(10);}
   assertNull(CaptureService.message);assertEquals(2,l.list().size());
  }
 }
 @Test public void timerHandlesLongAndNegativeValues(){assertEquals("00:00",MainActivity.duration(-1));assertEquals("01:05",MainActivity.duration(65000));assertEquals("2:00:01",MainActivity.duration(7201000));}
 @Test public void stopFitsSmallWatchAndLargeText()throws Exception{render(192,192,1f);render(192,192,1.5f);render(227,227,2f);}
 private static void render(int width,int height,float scale)throws Exception{
  RuntimeEnvironment.setQualifiers("w"+width+"dp-h"+height+"dp-mdpi");
  Configuration config=new Configuration(RuntimeEnvironment.getApplication().getResources().getConfiguration());config.fontScale=scale;
  RuntimeEnvironment.getApplication().getResources().updateConfiguration(config,RuntimeEnvironment.getApplication().getResources().getDisplayMetrics());
  CaptureService.recording=true;CaptureService.elapsedMs=83000;
  try(ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup()){
   shadowOf(Looper.getMainLooper()).idle();ViewGroup wrap=c.get().findViewById(android.R.id.content);View root=wrap.getChildAt(0);
   root.measure(View.MeasureSpec.makeMeasureSpec(width,View.MeasureSpec.EXACTLY),View.MeasureSpec.makeMeasureSpec(height,View.MeasureSpec.EXACTLY));root.layout(0,0,width,height);
   TextView stop=find(root,"Stop and save");assertNotNull(stop);int[] xy=new int[2];stop.getLocationInWindow(xy);
   assertTrue(stop.getHeight()>=48);assertTrue("Stop stays visible "+xy[1]+" "+stop.getHeight(),xy[1]>=0&&xy[1]+stop.getHeight()<=height);
   File folder=new File(System.getProperty("talkies.wear.screens"));folder.mkdirs();Bitmap b=Bitmap.createBitmap(width,height,Bitmap.Config.ARGB_8888);root.draw(new Canvas(b));
   try(FileOutputStream out=new FileOutputStream(new File(folder,"wear-"+width+"-"+scale+"-api"+android.os.Build.VERSION.SDK_INT+".png"))){b.compress(Bitmap.CompressFormat.PNG,100,out);}b.recycle();
  }
 }
}
