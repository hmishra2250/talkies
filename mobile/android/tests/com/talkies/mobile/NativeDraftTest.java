package com.talkies.mobile;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.Arrays;

/** Asset installation must recover corruption without publishing a partial or unverified model. */
public final class NativeDraftTest {
    private static int checks;
    private static void require(boolean condition, String reason) {
        checks++;
        if (!condition) throw new AssertionError(reason);
    }
    private static String sha(byte[] input) throws Exception {
        byte[] hash = MessageDigest.getInstance("SHA-256").digest(input);
        StringBuilder result = new StringBuilder();
        for (byte b : hash) result.append(String.format("%02x", b & 255));
        return result.toString();
    }
    private static void rejected(Operation operation) throws Exception {
        try { operation.run(); throw new AssertionError("Invalid asset accepted"); }
        catch (IOException expected) { checks++; }
    }
    private interface Operation { void run() throws Exception; }

    public static void main(String[] args) throws Exception {
        File directory = Files.createTempDirectory("talkies-native-assets").toFile();
        byte[] bytes = "local verified speech weights".getBytes("UTF-8");
        String expected = sha(bytes);
        NativeDraft.Source source = () -> new ByteArrayInputStream(bytes);
        NativeDraft.Cancellation running = () -> {};
        try {
            File model = NativeDraft.install(directory, "model.tzf", expected, source, running);
            require(Arrays.equals(Files.readAllBytes(model.toPath()), bytes), "verified model installed");
            NativeDraft.install(directory, "model.tzf", expected,
                    () -> { throw new AssertionError("Valid asset unnecessarily recopied"); }, running);
            require(directory.list().length == 1, "only final model remains");
            long previousTime = model.lastModified();
            byte[] changed = bytes.clone(); changed[0] ^= 1;
            Files.write(model.toPath(), changed);
            model.setLastModified(previousTime);
            NativeDraft.install(directory, "model.tzf", expected, source, running);
            require(Arrays.equals(Files.readAllBytes(model.toPath()), bytes), "same-size same-time corruption repaired");
            rejected(() -> NativeDraft.install(directory, "model.tzf", sha(changed), source, running));
            require(Arrays.equals(Files.readAllBytes(model.toPath()), bytes), "bad replacement keeps previous model");
            require(directory.list().length == 1, "checksum failure removes partial asset");
            final int[] calls = {0};
            rejected(() -> NativeDraft.install(directory, "vad.onnx", expected, source, () -> {
                if (++calls[0] > 1) throw new IOException("cancelled");
            }));
            require(directory.list().length == 1, "cancellation removes partial asset");
            rejected(() -> NativeDraft.install(directory, "vad.onnx", expected, () -> new InputStream() {
                @Override public int read() throws IOException { throw new IOException("read interrupted"); }
            }, running));
            require(directory.list().length == 1, "read failure removes partial asset");
            rejected(() -> NativeDraft.install(model, "vad.onnx", expected, source, running));
            require(Arrays.equals(Files.readAllBytes(model.toPath()), bytes), "invalid destination preserves verified model");
            require(NativeDraft.MODEL_SHA.length() == 64 && NativeDraft.VAD_SHA.length() == 64,
                    "pinned model checksums present");
            // Trigger linkage detection on a JVM with no Android .so. It must never throw.
            NativeDraft.available(); checks++;
            System.out.println("NativeDraftTest: " + checks + " checks passed");
        } finally {
            for (File f : directory.listFiles()) Files.deleteIfExists(f.toPath());
            Files.deleteIfExists(directory.toPath());
        }
    }
}
