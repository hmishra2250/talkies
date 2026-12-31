package com.talkies.mobile;

import java.io.File;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.Arrays;
import java.util.Comparator;

/** Automatic results can only fill an untouched, still-existing recording. */
public final class AutomaticDraftLibraryTest {
    private static int checks;
    private static void require(boolean value, String message) {
        if (!value) throw new AssertionError(message);
        checks++;
    }
    private static Library.Clip clip(Library library) throws Exception {
        File pending = library.begin();
        Files.write(pending.toPath(), new byte[3244]);
        File saved = library.finish(pending, false);
        return library.automaticDraftCandidate(saved.getName().substring(0,saved.getName().length()-4));
    }
    public static void main(String[] args) throws Exception {
        Path root = Files.createTempDirectory("talkies-auto-draft-library-");
        try {
            Library library = new Library(root.toFile());
            Library.Clip first = clip(library);
            require(first != null, "An untouched complete recording is eligible");
            byte[] source = Files.readAllBytes(first.file.toPath());
            require(library.saveAutomaticTranscript(first,"  Draft speech.  ",()->true), "Initial automatic draft saves");
            require(library.automaticDraftCandidate(first.id)==null,"Completed draft is no longer eligible");
            require(!library.saveAutomaticTranscript(first,"Replacement",()->true),"Automatic result cannot replace another draft");
            require(library.list().get(0).transcript.equals("Draft speech."),"Saved words retained");
            require(Arrays.equals(source,Files.readAllBytes(first.file.toPath())),"Automatic save preserves source audio");
            Library.Clip edited = clip(library);
            library.saveTranscript(edited,"My correction");
            require(!library.saveAutomaticTranscript(edited,"Stale draft",()->true),"Concurrent correction wins");
            library.saveTranscript(edited,"");
            require(library.automaticDraftCandidate(edited.id)==null,"An intentionally cleared draft stays cleared");
            require(!library.saveAutomaticTranscript(edited,"Fill cleared text",()->true),"Empty user edit is protected");
            Library.Clip cancelled = clip(library);
            require(!library.saveAutomaticTranscript(cancelled,"Cancelled result",()->false),"Cancellation blocks save");
            require(library.automaticDraftCandidate(cancelled.id)!=null,"Cancellation leaves recording eligible");
            java.util.concurrent.atomic.AtomicInteger commitChecks = new java.util.concurrent.atomic.AtomicInteger();
            require(!library.saveAutomaticTranscript(cancelled,"Late cancellation",()->commitChecks.incrementAndGet()==1),"Cancellation just before publish blocks save");
            require(library.automaticDraftCandidate(cancelled.id)!=null,"Late cancellation leaves draft absent");
            Library.Clip changed = clip(library);
            Files.write(changed.file.toPath(),new byte[2],StandardOpenOption.APPEND);
            require(!library.saveAutomaticTranscript(changed,"Stale source",()->true),"Changed audio rejects stale inference");
            Library.Clip removed = clip(library);
            library.delete(removed);
            try { library.saveAutomaticTranscript(removed,"Resurrect",()->true); throw new AssertionError("Deleted recording accepted"); }
            catch(java.io.IOException expected){ checks++; }
            require(!removed.file.exists()&&!new File(removed.file+".properties").exists(),"Deleted recording and metadata stay absent");
            require(library.automaticDraftCandidate(removed.id)==null,"Deleted queued item is dropped");
            Library.Clip damaged = clip(library);
            Files.write(new File(damaged.file+".properties").toPath(),"title=bad\\uXXXX\ninterrupted=false\n".getBytes("UTF-8"));
            require(!library.saveAutomaticTranscript(damaged,"Replace damaged metadata",()->true),"Damaged metadata is preserved for review");
            require(library.automaticDraftCandidate(damaged.id)==null,"Damaged recording metadata is not queued");
            Library.Clip renamed = clip(library);
            library.rename(renamed,"My title");
            require(library.saveAutomaticTranscript(renamed,"Review me",()->true),"Rename allows safe draft fill");
            Library.Clip reread = null;
            for(Library.Clip item:library.list()) if(item.id.equals(renamed.id))reread=item;
            require(reread.title.equals("My title")&&reread.transcript.equals("Review me"),"Rename survives automatic draft write");
            File pending = library.begin();
            Files.write(pending.toPath(),new byte[3244]);
            File interrupted = library.finish(pending,true);
            require(library.automaticDraftCandidate(interrupted.getName().substring(0,interrupted.getName().length()-4))==null,"Interrupted captures require review before automatic recognition");
            try{library.automaticDraftCandidate("../outside");throw new AssertionError("Escaped library");}
            catch(java.io.IOException expected){checks++;}
            Library.Clip redirected = clip(library);
            Path recordings = root.resolve("recordings");
            Path moved = root.resolve("preserved");
            Files.move(recordings,moved);
            Files.createSymbolicLink(recordings,moved);
            try{library.automaticDraftCandidate(redirected.id);throw new AssertionError("Symlinked library accepted");}
            catch(java.io.IOException expected){checks++;}
            try{library.saveAutomaticTranscript(redirected,"Redirected write",()->true);throw new AssertionError("Symlinked save accepted");}
            catch(java.io.IOException expected){checks++;}
            Files.delete(recordings);
            Files.move(moved,recordings);
            System.out.println("AutomaticDraftLibraryTest passed "+checks+" checks");
        } finally {
            try(java.util.stream.Stream<Path> paths=Files.walk(root)){
                for(Path path:(Iterable<Path>)paths.sorted(Comparator.reverseOrder())::iterator) Files.deleteIfExists(path);
            }
        }
    }
}
