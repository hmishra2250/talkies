import com.android.apksig.ApkSigner;
import com.android.apksig.ApkVerifier;
import java.io.File;
import java.io.FileInputStream;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.cert.X509Certificate;
import java.util.Collections;

/** Signs a local development APK and verifies all emitted signature schemes. */
public final class SignApk {
    public static void main(String[] args) throws Exception {
        if (args.length != 3) {
            throw new IllegalArgumentException("Expected keystore, input APK, output APK");
        }
        char[] password = "android".toCharArray();
        KeyStore keys = KeyStore.getInstance("PKCS12");
        try (FileInputStream input = new FileInputStream(args[0])) {
            keys.load(input, password);
        }
        PrivateKey key = (PrivateKey) keys.getKey("talkies-debug", password);
        X509Certificate certificate = (X509Certificate) keys.getCertificate("talkies-debug");
        ApkSigner.SignerConfig signer = new ApkSigner.SignerConfig.Builder(
            "talkies-debug", key, Collections.singletonList(certificate)).build();
        new ApkSigner.Builder(Collections.singletonList(signer))
            .setInputApk(new File(args[1]))
            .setOutputApk(new File(args[2]))
            .setMinSdkVersion(26)
            .setLibraryPageAlignmentBytes(16384)
            .setV1SigningEnabled(true)
            .setV2SigningEnabled(true)
            .setV3SigningEnabled(true)
            .build().sign();
        ApkVerifier.Result result = new ApkVerifier.Builder(new File(args[2])).build().verify();
        if (!result.isVerified() || !result.isVerifiedUsingV2Scheme()) {
            throw new IllegalStateException("APK signature verification failed: " + result.getErrors());
        }
        System.out.println("APK signature verified, v2=" + result.isVerifiedUsingV2Scheme()
            + ", v3=" + result.isVerifiedUsingV3Scheme());
    }
}
