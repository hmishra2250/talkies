package com.talkies.mobile;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

/** Optional native runtime. Unsupported device ABIs keep the bundled WebView path. */
final class NativeDraft {
    static final String MODEL_SHA = "78ab8bfdf294829dcc804ec9403283bb9ce4e69483ea59812c49ea5934b7ee69";
    static final String VAD_SHA = "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31";
    private static final boolean AVAILABLE;
    static {
        boolean loaded;
        try { System.loadLibrary("talkies_tinyasr"); loaded = true; }
        catch (LinkageError | SecurityException unavailable) { loaded = false; }
        AVAILABLE = loaded;
    }

    private NativeDraft() {}
    static boolean available() { return AVAILABLE; }
    static native long open(String modelPath, String vadPath, String language) throws IOException;
    static native String push(long session, byte[] pcm, int size) throws IOException;
    static native String finish(long session) throws IOException;
    static native void close(long session);

    interface Source { InputStream open() throws IOException; }
    interface Cancellation { void check() throws IOException; }

    /** Verify every reuse, including same-size corruption. Publish matching complete assets atomically. */
    static File install(File directory, String name, String expected, Source source, Cancellation cancellation)
            throws IOException {
        cancellation.check();
        if (!directory.isDirectory() && !directory.mkdirs() && !directory.isDirectory())
            throw new IOException("The local speech model could not be prepared. Free some storage and try again.");
        File destination = new File(directory, name);
        if (destination.isFile() && expected.equals(digest(destination, cancellation))) return destination;
        File temporary = File.createTempFile(name + "-", ".part", directory);
        try {
            MessageDigest checksum = sha256();
            long count = 0;
            try (InputStream input = source.open(); FileOutputStream output = new FileOutputStream(temporary)) {
                byte[] bytes = new byte[65536];
                int read;
                while ((read = input.read(bytes)) != -1) {
                    cancellation.check();
                    count += read;
                    if (count > 64L * 1024 * 1024) throw new IOException("The bundled speech model is too large.");
                    output.write(bytes, 0, read);
                    checksum.update(bytes, 0, read);
                }
                output.getFD().sync();
            }
            cancellation.check();
            if (!expected.equals(hex(checksum.digest())))
                throw new IOException("The bundled speech model failed its integrity check. Reinstall Talkies. Your recordings are kept.");
            Files.move(temporary.toPath(), destination.toPath(), StandardCopyOption.ATOMIC_MOVE,
                    StandardCopyOption.REPLACE_EXISTING);
            return destination;
        } finally {
            Files.deleteIfExists(temporary.toPath());
        }
    }

    private static String digest(File file, Cancellation cancellation) throws IOException {
        MessageDigest checksum = sha256();
        try (InputStream input = new FileInputStream(file)) {
            byte[] bytes = new byte[65536];
            int read;
            while ((read = input.read(bytes)) != -1) {
                cancellation.check();
                checksum.update(bytes, 0, read);
            }
        }
        return hex(checksum.digest());
    }

    private static MessageDigest sha256() {
        try { return MessageDigest.getInstance("SHA-256"); }
        catch (NoSuchAlgorithmException impossible) { throw new AssertionError(impossible); }
    }

    private static String hex(byte[] bytes) {
        StringBuilder value = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            value.append(Character.forDigit((b >>> 4) & 15, 16));
            value.append(Character.forDigit(b & 15, 16));
        }
        return value.toString();
    }
}
