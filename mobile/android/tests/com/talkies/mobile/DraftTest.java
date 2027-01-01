package com.talkies.mobile;

import java.io.File;
import java.io.RandomAccessFile;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.util.Arrays;

/** JVM checks for format rejection and uninterrupted PCM chunk coverage. */
public final class DraftTest {
    private static int checks;
    private static void require(boolean value, String reason) {
        checks++;
        if (!value) throw new AssertionError(reason);
    }
    private static byte[] header(int samples) {
        ByteBuffer b = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN);
        b.put("RIFF".getBytes()).putInt(36 + samples * 2).put("WAVEfmt ".getBytes());
        b.putInt(16).putShort((short)1).putShort((short)1).putInt(16000).putInt(32000);
        b.putShort((short)2).putShort((short)16).put("data".getBytes()).putInt(samples * 2);
        return b.array();
    }
    public static void main(String[] args) throws Exception {
        File f = Files.createTempFile("talkies-draft", ".wav").toFile();
        try {
            try (RandomAccessFile out = new RandomAccessFile(f,"rw")) {
                out.write(header(16000)); out.setLength(32044);
            }
            require(Draft.validate(f)[0] == 32044, "valid mono16k WAV accepted");
            try (RandomAccessFile out = new RandomAccessFile(f,"rw")) { out.seek(24); out.write(1); }
            try { Draft.validate(f); throw new AssertionError("invalid format accepted"); }
            catch (java.io.IOException expected) { checks++; }
            try (RandomAccessFile out = new RandomAccessFile(f,"rw")) { out.seek(0); out.write(header(16000)); out.setLength(32042); }
            try { Draft.validate(f); throw new AssertionError("truncated data accepted"); }
            catch (java.io.IOException expected) { checks++; }
            try (RandomAccessFile out = new RandomAccessFile(f,"rw")) { out.seek(0); out.write(header(3601*16000)); out.setLength(3601L*32000+44); }
            try { Draft.validate(f); throw new AssertionError("overlong recording accepted"); }
            catch (java.io.IOException expected) { checks++; }
        } finally { f.delete(); }
        int samples = 30 * 16000;
        byte[] pcm = new byte[samples * 2];
        Arrays.fill(pcm, (byte)127);
        // Quiet section at 27s should be preferred to adjacent loud sections.
        Arrays.fill(pcm, 27*16000*2, (27*16000+3200)*2, (byte)0);
        int cut = Draft.quietBoundary(pcm, samples);
        require(cut >= 27*16000 && cut < 27*16000+3200, "quiet boundary chosen");
        require(cut > 0 && cut <= samples, "boundary in input");
        // Signed full-scale samples must not overflow the energy accumulator.
        for (int i=0;i<samples;i++) { pcm[i*2]=0; pcm[i*2+1]=(byte)128; }
        int loudCut=Draft.quietBoundary(pcm,samples);
        require(loudCut >= 25*16000 && loudCut <= samples, "energy arithmetic bounded");
        int total=73*16000+19;
        int consumed=0;
        while(consumed<total) {
            int size=Math.min(samples,total-consumed);
            byte[] block=new byte[size*2];
            int take=consumed+size<total?Draft.quietBoundary(block,size):size;
            require(take>0 && take<=size,"forward progress");
            consumed+=take;
        }
        require(consumed==total,"every input sample accounted for");
        System.out.println("DraftTest: " + checks + " checks passed");
    }
}
