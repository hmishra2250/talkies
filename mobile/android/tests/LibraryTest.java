package com.talkies.mobile;

import java.io.File;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;
import java.util.Arrays;
import java.util.Comparator;
import java.util.List;
import java.util.TimeZone;

/** Standalone Java 8 tests. No Android runtime or microphone is needed. */
public final class LibraryTest {
    private static int assertions;
    private static final String UUID = "12345678-1234-1234-1234-123456789abc";
    private interface Checked { void run() throws Exception; }

    public static void main(String[] args) throws Exception {
        Path work = Files.createTempDirectory("talkies-library-tests-");
        try {
            basic(work.resolve("basic"));
            recover(work.resolve("recover"));
            active(work.resolve("active"));
            metadata(work.resolve("metadata"));
            boundaries(work.resolve("boundaries"));
            collision(work.resolve("collision"));
            publicationFailure(work.resolve("publication-failure"));
            retryMetadata(work.resolve("retry-metadata"));
            System.out.println("LibraryTest passed " + assertions + " assertions");
        } finally {
            try (java.util.stream.Stream<Path> paths = Files.walk(work)) {
                for (Path path : (Iterable<Path>) paths.sorted(Comparator.reverseOrder())::iterator) Files.deleteIfExists(path);
            }
        }
    }

    private static void basic(Path root) throws Exception {
        Library library = new Library(root.toFile());
        check(library.list().isEmpty(), "new library is empty");
        File pending = library.begin();
        check(!pending.exists(), "begin reserves without creating audio");
        check(pending.getName().matches("Talkies_[0-9]{8}T[0-9]{6}Z_[0-9a-f-]{36}\\.wav"), "portable UTC filename");
        check(!pending.equals(library.begin()), "same-second starts have unique names");
        byte[] pcm = pcm(32000);
        raw(pending, pcm);
        File saved = library.finish(pending, false);
        check(!pending.exists() && saved.exists(), "finish moves source into saved library");
        byte[] wav = Files.readAllBytes(saved.toPath());
        check(Arrays.equals(pcm, Arrays.copyOfRange(wav, 44, wav.length)), "all PCM bytes preserved");
        header(wav, 32000);
        Library.Clip clip = library.list().get(0);
        check(clip.durationMs == 1000, "duration derived from sample count");
        check(!clip.interrupted, "clean finish marked complete");
        check(clip.title.equals("Voice note") && clip.transcript.isEmpty(), "honest default metadata");
        library.rename(clip, "  Café 你好 🗣  ");
        library.saveTranscript(clip, "First line\nNegation stays: do not deploy.\nहिन्दी");
        Library.Clip reread = new Library(root.toFile()).list().get(0);
        check(reread.title.equals("Café 你好 🗣"), "stale clip transcript write retains latest title");
        check(reread.transcript.equals("First line\nNegation stays: do not deploy.\nहिन्दी"), "Unicode multiline transcript survives restart");
        library.rename(clip, "Release review");
        check(library.list().get(0).transcript.equals(reread.transcript), "stale clip rename retains latest transcript");
        expectFailure(() -> library.rename(clip, " \n "));
        library.delete(clip);
        check(library.list().isEmpty(), "delete removes recording from library");
        check(!new File(saved.getPath() + ".properties").exists(), "delete removes transcript metadata");
        expectFailure(() -> library.saveTranscript(clip, "late response"));
        check(!saved.exists(), "late response cannot resurrect deleted recording");
    }

    private static void recover(Path root) throws Exception {
        Library library = new Library(root.toFile());
        library.list();
        File older = pending(root, "20261230T233000Z");
        File newer = pending(root, "20261231T003000Z");
        byte[] oldPcm = pcm(16001);
        raw(older, oldPcm);
        raw(newer, pcm(64000));
        File empty = pending(root, "20261229T003000Z");
        Files.write(empty.toPath(), new byte[44]);
        TimeZone original = TimeZone.getDefault();
        try {
            TimeZone.setDefault(TimeZone.getTimeZone("Asia/Kolkata"));
            library.recover();
            List<Library.Clip> clips = library.list();
            check(clips.size() == 2, "recovers both interrupted recordings");
            check(clips.get(0).startedAt == Instant.parse("2026-12-31T00:30:00Z").toEpochMilli(), "UTC filename independent of device timezone");
            check(clips.get(0).startedAt > clips.get(1).startedAt, "newest recordings first");
            check(clips.get(0).interrupted && clips.get(1).interrupted, "crash recoveries visibly interrupted");
            check(clips.get(0).durationMs == 2000, "recovered duration accurate");
            byte[] repaired = Files.readAllBytes(clips.get(1).file.toPath());
            header(repaired, 16002);
            check(Arrays.equals(oldPcm, Arrays.copyOfRange(repaired, 44, 44 + oldPcm.length)), "crash recovery preserves every captured byte");
            check(repaired[repaired.length - 1] == 0, "partial PCM sample padded");
            library.recover();
            check(library.list().size() == 2, "recovery is idempotent");
            check(empty.exists() && empty.length() == 44, "header-only source preserved without invented speech");
        } finally {
            TimeZone.setDefault(original);
        }
    }

    private static void active(Path root) throws Exception {
        Library recorder = new Library(root.toFile());
        File pending = recorder.begin();
        raw(pending, pcm(320));
        Library recreatedActivity = new Library(root.toFile());
        recreatedActivity.recover();
        check(pending.exists(), "activity restart cannot move live recorder's file");
        check(recreatedActivity.list().isEmpty(), "unfinished recording stays out of library");
        recorder.finish(pending, true);
        check(recreatedActivity.list().get(0).interrupted, "explicit interrupted finish kept");
    }

    private static void metadata(Path root) throws Exception {
        Library library = new Library(root.toFile());
        File source = library.begin();
        raw(source, pcm(320));
        File saved = library.finish(source, false);
        File metadata = new File(saved.getPath() + ".properties");
        Files.write(metadata.toPath(), "title=\\uZZZZ".getBytes(StandardCharsets.UTF_8));
        Library.Clip clip = library.list().get(0);
        check(clip.interrupted && clip.title.equals("Voice note"), "bad metadata cannot hide audio");
        library.rename(clip, "Recovered title");
        check(library.list().get(0).title.equals("Recovered title"), "damaged metadata can be repaired through normal edit");
        Files.write(metadata.toPath(), ("title=Old name\nbroken=\\uZZZZ\n"
                + "transcript=Do not deploy.\\nहिन्दी\nfuture-field=keep\n").getBytes(StandardCharsets.UTF_8));
        library.rename(clip, "New name");
        check(library.list().get(0).transcript.equals("Do not deploy.\nहिन्दी"), "rename salvages transcript after malformed entry");
        check(new String(Files.readAllBytes(metadata.toPath()), StandardCharsets.UTF_8).contains("future-field=keep"), "edit preserves unknown metadata fields");
        Files.write(metadata.toPath(), ("transcript=Old text\nbroken=\\uZZZZ\n"
                + "title=Still my name\n").getBytes(StandardCharsets.UTF_8));
        library.saveTranscript(clip, "New transcript");
        check(library.list().get(0).title.equals("Still my name"), "transcript update salvages title after malformed entry");
        Files.write(metadata.toPath(), ("# a comment ending in a slash \\\n"
                + "title=Continued\ntranscript=first\\\n    second\ninterrupted=false\n").getBytes(StandardCharsets.UTF_8));
        check(library.list().get(0).transcript.equals("firstsecond"), "logical continuation lines load correctly");
        check(library.list().get(0).title.equals("Continued"), "comment continuation cannot hide next field");
        Files.delete(metadata.toPath());
        check(library.list().get(0).interrupted, "audio saved just before metadata crash stays visible");
    }

    private static void boundaries(Path root) throws Exception {
        Library library = new Library(root.toFile());
        library.list();
        File zero = library.begin();
        Files.write(zero.toPath(), new byte[44]);
        expectFailure(() -> library.finish(zero, false));
        check(zero.exists(), "failed finish preserves source");
        // Once finish fails, a later retry can recover audio in the same process.
        Files.write(zero.toPath(), pcm(320), StandardOpenOption.APPEND);
        library.recover();
        check(!zero.exists() && library.list().size() == 1, "failed finish releases live reservation for retry");
        File outside = root.resolve("Talkies_20261231T003000Z_" + UUID + ".wav").toFile();
        raw(outside, pcm(32));
        expectFailure(() -> library.finish(outside, false));
        check(outside.exists() && outside.length() == 76, "outside file untouched");
        File symlink = pending(root, "20261231T013000Z");
        Files.createSymbolicLink(symlink.toPath(), outside.toPath());
        expectFailure(() -> library.finish(symlink, false));
        library.recover();
        check(library.list().size() == 1, "symlink never imported");
        Path linkedRoot = root.resolveSibling("linked-library");
        Files.createSymbolicLink(linkedRoot, root);
        expectFailure(() -> new Library(linkedRoot.toFile()).list());
        check(outside.length() == 76, "symlink recovery leaves target intact");
    }

    private static void collision(Path root) throws Exception {
        Library library = new Library(root.toFile());
        library.list();
        File pending = pending(root, "20261231T003000Z");
        raw(pending, pcm(320));
        File saved = root.resolve("recordings").resolve(pending.getName()).toFile();
        Files.write(saved.toPath(), new byte[] {1, 2, 3});
        File second = pending(root, "20261231T023000Z");
        raw(second, pcm(640));
        expectFailure(library::recover);
        check(pending.exists(), "collision retains unfinished source");
        check(Arrays.equals(Files.readAllBytes(saved.toPath()), new byte[] {1, 2, 3}), "collision cannot replace saved recording");
        check(!second.exists() && library.list().size() == 2, "one failed recovery does not block other recordings");
    }

    private static void publicationFailure(Path root) throws Exception {
        Library library = new Library(root.toFile());
        File pending = library.begin();
        byte[] pcm = pcm(320);
        raw(pending, pcm);
        File saved = root.resolve("recordings").resolve(pending.getName()).toFile();
        Path sidecar = new File(saved.getPath() + ".properties").toPath();
        Files.createDirectory(sidecar);
        Files.write(sidecar.resolve("block-replacement"), new byte[] {5});
        expectFailure(() -> library.finish(pending, false));
        check(pending.exists() && !saved.exists(), "metadata failure leaves source pending before audio publication");
        check(library.list().isEmpty(), "failed save cannot appear complete in library");
        check(Arrays.equals(pcm, Arrays.copyOfRange(Files.readAllBytes(pending.toPath()), 44, 364)), "failed publication keeps PCM bytes");
        Files.delete(sidecar.resolve("block-replacement"));
        Files.delete(sidecar);
        library.recover();
        check(!pending.exists() && saved.exists(), "metadata failure can be recovered in same process");
        check(library.list().get(0).interrupted, "recovered failed publication is marked interrupted");
    }

    private static void retryMetadata(Path root) throws Exception {
        Library library = new Library(root.toFile());
        library.list();
        File pending = pending(root, "20261231T003000Z");
        raw(pending, pcm(320));
        File saved = root.resolve("recordings").resolve(pending.getName()).toFile();
        Path sidecar = new File(saved.getPath() + ".properties").toPath();
        Files.write(sidecar, ("title=Original capture\ntranscript=Kept through retry\n"
                + "interrupted=false\n").getBytes(StandardCharsets.UTF_8));
        library.recover();
        Library.Clip recovered = library.list().get(0);
        check(recovered.title.equals("Original capture") && recovered.transcript.equals("Kept through retry"), "retry keeps metadata published before crash");
        check(recovered.interrupted, "retry records interruption despite earlier complete metadata");
        byte[] published = Files.readAllBytes(sidecar);
        raw(pending, pcm(160));
        expectFailure(() -> library.finish(pending, false));
        check(Arrays.equals(published, Files.readAllBytes(sidecar)), "collision cannot overwrite saved metadata");
        check(pending.exists(), "collision keeps pending audio retryable");
    }

    private static File pending(Path root, String date) {
        return root.resolve("pending").resolve("Talkies_" + date + "_" + UUID + ".wav").toFile();
    }

    private static void raw(File file, byte[] pcm) throws IOException {
        Files.write(file.toPath(), new byte[44]);
        Files.write(file.toPath(), pcm, StandardOpenOption.APPEND);
    }

    private static byte[] pcm(int bytes) {
        byte[] pcm = new byte[bytes];
        for (int index = 0; index < bytes; index++) pcm[index] = (byte) (index * 37);
        return pcm;
    }

    private static void header(byte[] wav, int bytes) {
        ByteBuffer header = ByteBuffer.wrap(wav).order(ByteOrder.LITTLE_ENDIAN);
        check(new String(wav, 0, 4, StandardCharsets.US_ASCII).equals("RIFF"), "RIFF signature");
        check(header.getInt(4) == bytes + 36, "RIFF size");
        check(new String(wav, 8, 8, StandardCharsets.US_ASCII).equals("WAVEfmt "), "WAVE PCM format chunk");
        check(header.getInt(16) == 16 && header.getShort(20) == 1, "PCM format");
        check(header.getShort(22) == 1 && header.getInt(24) == 16000, "16k mono");
        check(header.getInt(28) == 32000 && header.getShort(32) == 2 && header.getShort(34) == 16, "sample width and bitrate");
        check(new String(wav, 36, 4, StandardCharsets.US_ASCII).equals("data") && header.getInt(40) == bytes, "PCM data chunk size");
        check(wav.length == bytes + 44, "WAV byte count");
    }

    private static void expectFailure(Checked operation) throws Exception {
        try { operation.run(); } catch (IOException expected) { assertions++; return; }
        throw new AssertionError("Expected IOException");
    }

    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
        assertions++;
    }
}
