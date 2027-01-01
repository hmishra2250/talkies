package com.talkies.mobile;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.io.RandomAccessFile;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.StandardCopyOption;
import java.text.ParseException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Properties;
import java.util.Set;
import java.util.TimeZone;
import java.util.UUID;
import java.util.regex.Pattern;
import java.util.function.BooleanSupplier;

/** Private PCM recordings and their editable metadata. Contains no Android dependencies. */
public final class Library {
    private static final Object LOCK = new Object();
    private static final Set<String> ACTIVE = new HashSet<String>();
    private static final Pattern NAME = Pattern.compile(
            "Talkies_[0-9]{8}T[0-9]{6}Z_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\\.wav");
    private static final int HEADER_BYTES = 44;
    private static final int SAMPLE_RATE = 16000;
    private static final int BYTES_PER_SECOND = SAMPLE_RATE * 2;
    private final File root;
    private final File pending;
    private final File recordings;

    public static final class Clip {
        public final String id;
        public final String title;
        public final String transcript;
        public final File file;
        public final long startedAt;
        public final long durationMs;
        public final boolean interrupted;
        private final long sourceLength;
        private final long sourceModified;

        private Clip(File file, Properties metadata, boolean damagedMetadata) {
            this.file = file;
            sourceLength = file.length();
            sourceModified = file.lastModified();
            id = file.getName().substring(0, file.getName().length() - 4);
            title = metadata.getProperty("title", "Voice note");
            transcript = metadata.getProperty("transcript", "");
            startedAt = recordingStart(file);
            durationMs = Math.max(0L, file.length() - HEADER_BYTES) * 1000L / BYTES_PER_SECOND;
            interrupted = damagedMetadata || Boolean.parseBoolean(metadata.getProperty("interrupted", "true"));
        }
    }

    /** Transcript text that was on screen but not accepted yet. */
    public static final class Unsaved {
        /** True for the user's own corrections, false for a new draft waiting for review. */
        public final boolean edit;
        public final String text;
        private Unsaved(boolean edit, String text) { this.edit = edit; this.text = text; }
    }

    public Library(File root) {
        if (root == null) throw new IllegalArgumentException("A private recording folder is required.");
        this.root = root;
        pending = new File(root, "pending");
        recordings = new File(root, "recordings");
    }

    /** Reserves a filename. The recorder creates it with a 44-byte header followed by PCM. */
    public File begin() throws IOException {
        synchronized (LOCK) {
            prepare();
            File file = new File(pending, "Talkies_" + clock().format(new Date()) + "_" + UUID.randomUUID() + ".wav");
            ACTIVE.add(file.getCanonicalPath());
            return file;
        }
    }

    /** Makes even interrupted PCM playable before publishing it in the library. */
    public File finish(File file, boolean interrupted) throws IOException {
        synchronized (LOCK) {
            prepare();
            requireChild(file, pending);
            String activePath = file.getCanonicalPath();
            try {
                return finishPending(file, interrupted);
            } finally {
                ACTIVE.remove(activePath);
            }
        }
    }

    /** Call when opening the app. Recordings in the current process are left alone. */
    public void recover() throws IOException {
        synchronized (LOCK) {
            prepare();
            File[] files = pending.listFiles();
            if (files == null) throw new IOException("Talkies could not inspect unfinished recordings.");
            IOException failure = null;
            for (File file : files) {
                if (!isRecording(file) || ACTIVE.contains(file.getCanonicalPath())) continue;
                // No complete sample exists yet. Preserve the bytes without inventing audio.
                if (file.length() <= HEADER_BYTES) continue;
                try {
                    finishPending(file, true);
                } catch (IOException error) {
                    if (failure == null) failure = new IOException("Some unfinished recordings could not be recovered.");
                    failure.addSuppressed(error);
                }
            }
            if (failure != null) throw failure;
        }
    }

    public List<Clip> list() throws IOException {
        synchronized (LOCK) {
            prepare();
            File[] files = recordings.listFiles();
            if (files == null) throw new IOException("Talkies could not read saved recordings.");
            List<Clip> clips = new ArrayList<Clip>();
            for (File file : files) {
                if (isRecording(file)) clips.add(read(file));
            }
            Collections.sort(clips, (first, second) -> {
                int byDate = Long.compare(second.startedAt, first.startedAt);
                return byDate != 0 ? byDate : first.id.compareTo(second.id);
            });
            return clips;
        }
    }

    public void rename(Clip clip, String title) throws IOException {
        synchronized (LOCK) {
            requireSaved(clip);
            if (title == null || title.trim().isEmpty()) throw new IOException("Enter a name for this recording.");
            Properties metadata = editableMetadata(clip.file);
            metadata.setProperty("title", title.trim());
            writeMetadata(clip.file, metadata);
        }
    }

    public void saveTranscript(Clip clip, String text) throws IOException {
        synchronized (LOCK) {
            requireSaved(clip);
            if (text == null) throw new IOException("The transcript is missing.");
            Properties metadata = editableMetadata(clip.file);
            metadata.setProperty("transcript", text);
            writeMetadata(clip.file, metadata);
        }
    }

    /** Automatic drafts only fill an untouched, complete recording. */
    public Clip automaticDraftCandidate(String id) throws IOException {
        synchronized (LOCK) {
            prepare();
            if (id == null) return null;
            File file = new File(recordings, id + ".wav");
            requireChild(file, recordings);
            if (!file.isFile()) return null;
            Metadata metadata = readMetadata(file);
            if (metadata.damaged || metadata.values.containsKey("transcript")) return null;
            Clip clip = new Clip(file, metadata.values, false);
            return clip.interrupted ? null : clip;
        }
    }

    /** Recheck cancellation, source and edits together with the metadata write. */
    public boolean saveAutomaticTranscript(Clip clip, String text, BooleanSupplier allowed) throws IOException {
        synchronized (LOCK) {
            if (!allowed.getAsBoolean() || text == null || text.trim().isEmpty()) return false;
            prepare();
            requireSaved(clip);
            if (clip.file.length() != clip.sourceLength || clip.file.lastModified() != clip.sourceModified)
                return false;
            Metadata metadata = readMetadata(clip.file);
            if (metadata.damaged || metadata.values.containsKey("transcript")
                    || Boolean.parseBoolean(metadata.values.getProperty("interrupted", "true"))) return false;
            if (!allowed.getAsBoolean()) return false;
            metadata.values.setProperty("transcript", text.trim());
            writeMetadata(clip.file, metadata.values);
            return true;
        }
    }

    /** Keeps unaccepted text beside the recording, where a closed screen cannot lose it. */
    public void keepUnsaved(Clip clip, boolean edit, String text) throws IOException {
        synchronized (LOCK) {
            requireSaved(clip);
            Properties values = new Properties();
            values.setProperty("kind", edit ? "edit" : "draft");
            values.setProperty("text", text);
            writeProperties(unsavedFile(clip.file), values);
        }
    }

    /** Returns null when nothing is waiting. */
    public Unsaved unsaved(Clip clip) throws IOException {
        synchronized (LOCK) {
            requireSaved(clip);
            File source = unsavedFile(clip.file);
            if (!source.isFile() || Files.isSymbolicLink(source.toPath())) return null;
            Properties values = new Properties();
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(
                    new FileInputStream(source), StandardCharsets.UTF_8))) {
                values.load(reader);
            } catch (IllegalArgumentException damaged) {
                return null;
            }
            String text = values.getProperty("text");
            return text == null ? null : new Unsaved("edit".equals(values.getProperty("kind")), text);
        }
    }

    public void discardUnsaved(Clip clip) throws IOException {
        synchronized (LOCK) {
            requireChild(clip.file, recordings);
            Files.deleteIfExists(unsavedFile(clip.file).toPath());
        }
    }

    /** Deletes only this recording and its metadata after the UI confirms the action. */
    public void delete(Clip clip) throws IOException {
        synchronized (LOCK) {
            requireSaved(clip);
            Files.deleteIfExists(unsavedFile(clip.file).toPath());
            Files.delete(clip.file.toPath());
            Files.deleteIfExists(metadataFile(clip.file).toPath());
        }
    }

    private void prepare() throws IOException {
        for (File directory : new File[] {root, pending, recordings}) {
            if (Files.isSymbolicLink(directory.toPath())) throw new IOException("The recording folder cannot be a link.");
            if (!directory.isDirectory() && !directory.mkdirs()) throw new IOException("Talkies could not create its recording folder.");
        }
    }

    private void requireSaved(Clip clip) throws IOException {
        if (clip == null) throw new IOException("Choose a saved recording.");
        requireChild(clip.file, recordings);
        if (!clip.file.isFile()) throw new IOException("This recording is no longer available.");
    }

    private static void requireChild(File file, File directory) throws IOException {
        if (file == null || !NAME.matcher(file.getName()).matches()
                || Files.isSymbolicLink(file.toPath())
                || !directory.getCanonicalFile().equals(file.getCanonicalFile().getParentFile())) {
            throw new IOException("This file is outside the Talkies recording library.");
        }
    }

    private static boolean isRecording(File file) {
        return NAME.matcher(file.getName()).matches() && file.isFile() && !Files.isSymbolicLink(file.toPath());
    }

    private File finishPending(File file, boolean interrupted) throws IOException {
        requireChild(file, pending);
        if (!file.isFile() || file.length() <= HEADER_BYTES) throw new IOException("No recorded audio was saved yet.");
        repairHeader(file);
        File result = new File(recordings, file.getName());
        if (Files.exists(result.toPath(), LinkOption.NOFOLLOW_LINKS)) {
            throw new IOException("A saved recording already uses this filename. The unfinished copy was kept.");
        }
        // A failed earlier move can leave its published metadata ready for retry.
        // Publish it first so a reported failure always leaves audio in pending.
        File sidecar = metadataFile(result);
        boolean hasMetadata = Files.exists(sidecar.toPath(), LinkOption.NOFOLLOW_LINKS);
        Metadata previous = readMetadata(result);
        Properties metadata = previous.values;
        if (!metadata.containsKey("title")) metadata.setProperty("title", "Voice note");
        boolean previouslyInterrupted = Boolean.parseBoolean(metadata.getProperty("interrupted", "false"));
        metadata.setProperty("interrupted", Boolean.toString(interrupted || previouslyInterrupted
                || (hasMetadata && previous.damaged)));
        writeMetadata(result, metadata);
        Files.move(file.toPath(), result.toPath());
        return result;
    }

    private static void repairHeader(File file) throws IOException {
        try (RandomAccessFile audio = new RandomAccessFile(file, "rw")) {
            long dataBytes = audio.length() - HEADER_BYTES;
            if ((dataBytes & 1L) != 0) {
                audio.seek(audio.length());
                audio.write(0);
                dataBytes++;
            }
            if (dataBytes > 0xffffffffL - 36L) throw new IOException("This recording is too large for WAV. Its source was kept.");
            audio.seek(0);
            audio.writeBytes("RIFF");
            write32(audio, dataBytes + 36L);
            audio.writeBytes("WAVEfmt ");
            write32(audio, 16L);
            write16(audio, 1);
            write16(audio, 1);
            write32(audio, SAMPLE_RATE);
            write32(audio, BYTES_PER_SECOND);
            write16(audio, 2);
            write16(audio, 16);
            audio.writeBytes("data");
            write32(audio, dataBytes);
            audio.getFD().sync();
        }
    }

    private static void write16(RandomAccessFile output, int value) throws IOException {
        output.write(value & 0xff);
        output.write((value >>> 8) & 0xff);
    }

    private static void write32(RandomAccessFile output, long value) throws IOException {
        for (int shift = 0; shift < 32; shift += 8) output.write((int) (value >>> shift) & 0xff);
    }

    private Clip read(File file) throws IOException {
        requireChild(file, recordings);
        Metadata metadata = readMetadata(file);
        return new Clip(file, metadata.values, metadata.damaged);
    }

    private static final class Metadata {
        final Properties values = new Properties();
        boolean damaged;
    }

    private static Properties editableMetadata(File audio) throws IOException {
        Metadata metadata = readMetadata(audio);
        if (metadata.damaged) metadata.values.setProperty("interrupted", "true");
        return metadata.values;
    }

    private static Metadata readMetadata(File audio) throws IOException {
        Metadata result = new Metadata();
        File source = metadataFile(audio);
        if (!source.isFile() || Files.isSymbolicLink(source.toPath())) {
            result.damaged = true;
            return result;
        }
        // Load independent logical entries so one damaged escape cannot erase a
        // transcript or title elsewhere in the sidecar during a later edit.
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(
                new FileInputStream(source), StandardCharsets.UTF_8))) {
            StringBuilder entry = new StringBuilder();
            String line;
            while ((line = reader.readLine()) != null) {
                String trimmed = line.trim();
                if (entry.length() == 0 && (trimmed.startsWith("#") || trimmed.startsWith("!"))) continue;
                entry.append(line).append('\n');
                int slashes = 0;
                for (int index = line.length() - 1; index >= 0 && line.charAt(index) == '\\'; index--) slashes++;
                if ((slashes & 1) != 0) continue;
                loadEntry(result, entry.toString());
                entry.setLength(0);
            }
            if (entry.length() != 0) loadEntry(result, entry.toString());
        }
        return result;
    }

    private static void loadEntry(Metadata metadata, String entry) throws IOException {
        try {
            Properties parsed = new Properties();
            parsed.load(new StringReader(entry));
            metadata.values.putAll(parsed);
        } catch (IllegalArgumentException error) {
            metadata.damaged = true;
        }
    }

    private static File metadataFile(File file) {
        return new File(file.getParentFile(), file.getName() + ".properties");
    }

    private static File unsavedFile(File file) {
        return new File(file.getParentFile(), file.getName() + ".unsaved");
    }

    private static void writeMetadata(File audio, Properties metadata) throws IOException {
        writeProperties(metadataFile(audio), metadata);
    }

    private static void writeProperties(File target, Properties metadata) throws IOException {
        if (Files.isSymbolicLink(target.toPath())) throw new IOException("The recording metadata cannot be a link.");
        File temporary = File.createTempFile("metadata-", ".part", target.getParentFile());
        try {
            try (FileOutputStream stream = new FileOutputStream(temporary);
                 OutputStreamWriter writer = new OutputStreamWriter(stream, StandardCharsets.UTF_8)) {
                metadata.store(writer, "Talkies recording");
                writer.flush();
                stream.getFD().sync();
            }
            try {
                Files.move(temporary.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (AtomicMoveNotSupportedException error) {
                Files.move(temporary.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING);
            }
        } finally {
            Files.deleteIfExists(temporary.toPath());
        }
    }

    private static SimpleDateFormat clock() {
        SimpleDateFormat result = new SimpleDateFormat("yyyyMMdd'T'HHmmss'Z'", Locale.ROOT);
        result.setTimeZone(TimeZone.getTimeZone("UTC"));
        result.setLenient(false);
        return result;
    }

    private static long recordingStart(File file) {
        try {
            Date parsed = clock().parse(file.getName().substring(8, 24));
            if (parsed != null) return parsed.getTime();
        } catch (ParseException | IndexOutOfBoundsException error) {
            // A damaged name should not hide otherwise recoverable audio.
        }
        return file.lastModified();
    }
}
