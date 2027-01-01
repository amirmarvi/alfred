package app.alfredo;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.os.CancellationSignal;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyPermanentlyInvalidatedException;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import org.json.JSONObject;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.PublicKey;
import java.security.SecureRandom;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPublicKeySpec;
import java.util.Arrays;

import javax.crypto.Cipher;
import javax.crypto.KeyAgreement;
import javax.crypto.KeyGenerator;
import javax.crypto.Mac;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * Hardware-backed Fingerprint / Face unlock for Alfred's Vault on Android (API 30+, zero extra deps).
 *
 * Generates a random 256-bit per-device Vault key, encrypts it with an AndroidKeyStore AES-256-GCM
 * key that requires fresh BIOMETRIC_STRONG authentication on every decryption, and seals it with
 * ephemeral ECDH P-256 + HKDF-SHA256 + AES-256-GCM before sending to Alfred's core (safe over LAN HTTP).
 */
final class VaultBio {
    private static final String PREFS = "alfredo_vault_bio";
    private static final String KEYSTORE = "AndroidKeyStore";
    private static final byte[] HKDF_INFO = "alfred-vault-bio-v1".getBytes(StandardCharsets.UTF_8);

    interface Callback {
        void done(boolean ok, String payloadJson, String error);
    }

    private static String safeId(String pcId) {
        String s = pcId == null ? "default" : pcId.replaceAll("[^A-Za-z0-9_-]", "_");
        return s.isEmpty() ? "default" : s;
    }

    private static String aliasFor(String pcId) {
        return "alfred_vault_bio_" + safeId(pcId);
    }

    private static String b64(byte[] b) {
        return Base64.encodeToString(b, Base64.NO_WRAP);
    }

    private static byte[] unb64(String s) {
        return Base64.decode(s, Base64.DEFAULT);
    }

    static boolean isSupported(Context ctx) {
        BiometricManager bm = ctx.getSystemService(BiometricManager.class);
        if (bm == null) return false;
        return bm.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG) == BiometricManager.BIOMETRIC_SUCCESS;
    }

    static boolean isEnrolledLocally(Context ctx, String pcId) {
        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String k = safeId(pcId);
        if (sp.getString("ct_" + k, "").isEmpty() || sp.getString("iv_" + k, "").isEmpty()) return false;
        try {
            KeyStore ks = KeyStore.getInstance(KEYSTORE);
            ks.load(null);
            return ks.containsAlias(aliasFor(pcId));
        } catch (Exception e) {
            return false;
        }
    }

    static String statusJson(Context ctx, String pcId) {
        try {
            return new JSONObject()
                    .put("supported", isSupported(ctx))
                    .put("enrolled", isEnrolledLocally(ctx, pcId))
                    .put("label", "Fingerprint / Face")
                    .toString();
        } catch (Exception e) {
            return "{\"supported\":false,\"enrolled\":false}";
        }
    }

    static void clear(Context ctx, String pcId) {
        String k = safeId(pcId);
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .remove("ct_" + k).remove("iv_" + k).apply();
        try {
            KeyStore ks = KeyStore.getInstance(KEYSTORE);
            ks.load(null);
            if (ks.containsAlias(aliasFor(pcId))) ks.deleteEntry(aliasFor(pcId));
        } catch (Exception ignored) { }
    }

    private static SecretKey createKey(String alias) throws Exception {
        KeyStore ks = KeyStore.getInstance(KEYSTORE);
        ks.load(null);
        if (ks.containsAlias(alias)) ks.deleteEntry(alias);
        KeyGenerator kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE);
        KeyGenParameterSpec spec = new KeyGenParameterSpec.Builder(
                alias,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setUserAuthenticationRequired(true)
                .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
                .setInvalidatedByBiometricEnrollment(true)
                .build();
        kg.init(spec);
        return kg.generateKey();
    }

    private static SecretKey loadKey(String alias) throws Exception {
        KeyStore ks = KeyStore.getInstance(KEYSTORE);
        ks.load(null);
        return (SecretKey) ks.getKey(alias, null);
    }

    static void enroll(Activity act, String pcId, String serverPubB64, String challengeB64, String password, Callback cb) {
        if (!isSupported(act)) {
            cb.done(false, "", "Set up Fingerprint or Face unlock in Android Settings first.");
            return;
        }
        try {
            SecretKey key = createKey(aliasFor(pcId));
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, key);
            BiometricPrompt prompt = new BiometricPrompt.Builder(act)
                    .setTitle("Enable Fingerprint / Face unlock")
                    .setSubtitle("Unlock Alfred Vault from this phone")
                    .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                    .setNegativeButton("Cancel", act.getMainExecutor(), (d, w) -> cb.done(false, "", "Cancelled."))
                    .build();
            prompt.authenticate(new BiometricPrompt.CryptoObject(cipher), new CancellationSignal(), act.getMainExecutor(),
                    new BiometricPrompt.AuthenticationCallback() {
                        @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            byte[] bioKey = new byte[32];
                            try {
                                new SecureRandom().nextBytes(bioKey);
                                Cipher c = result.getCryptoObject().getCipher();
                                byte[] ct = c.doFinal(bioKey);
                                byte[] iv = c.getIV();
                                String k = safeId(pcId);
                                act.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                                        .putString("ct_" + k, b64(ct))
                                        .putString("iv_" + k, b64(iv))
                                        .apply();
                                JSONObject plain = new JSONObject().put("bio_key", b64(bioKey));
                                if (password != null && !password.isEmpty()) plain.put("password", password);
                                String sealed = sealEnvelope(serverPubB64, challengeB64, plain.toString());
                                cb.done(true, sealed, "");
                            } catch (Exception e) {
                                clear(act, pcId);
                                cb.done(false, "", "Couldn't seal biometric key: " + e.getMessage());
                            } finally {
                                Arrays.fill(bioKey, (byte) 0);
                            }
                        }

                        @Override public void onAuthenticationError(int code, CharSequence err) {
                            cb.done(false, "", err == null ? "Cancelled." : err.toString());
                        }
                    });
        } catch (Exception e) {
            cb.done(false, "", "Couldn't start biometric prompt: " + e.getMessage());
        }
    }

    static void unlock(Activity act, String pcId, String serverPubB64, String challengeB64, String reason, Callback cb) {
        if (!isSupported(act) || !isEnrolledLocally(act, pcId)) {
            cb.done(false, "", "Fingerprint / Face unlock isn't set up on this phone yet.");
            return;
        }
        try {
            SharedPreferences sp = act.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String k = safeId(pcId);
            byte[] iv = unb64(sp.getString("iv_" + k, ""));
            byte[] ct = unb64(sp.getString("ct_" + k, ""));
            SecretKey key = loadKey(aliasFor(pcId));
            if (key == null) {
                clear(act, pcId);
                cb.done(false, "", "Biometric key was cleared. Re-enable Fingerprint unlock in Vault.");
                return;
            }
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, iv));
            BiometricPrompt prompt = new BiometricPrompt.Builder(act)
                    .setTitle("Unlock Alfred Vault")
                    .setSubtitle(reason != null && !reason.isEmpty() ? reason : "Confirm with your fingerprint or face")
                    .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                    .setNegativeButton("Cancel", act.getMainExecutor(), (d, w) -> cb.done(false, "", "Cancelled."))
                    .build();
            prompt.authenticate(new BiometricPrompt.CryptoObject(cipher), new CancellationSignal(), act.getMainExecutor(),
                    new BiometricPrompt.AuthenticationCallback() {
                        @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            byte[] bioKey = null;
                            try {
                                bioKey = result.getCryptoObject().getCipher().doFinal(ct);
                                String plain = new JSONObject().put("bio_key", b64(bioKey)).toString();
                                String sealed = sealEnvelope(serverPubB64, challengeB64, plain);
                                cb.done(true, sealed, "");
                            } catch (Exception e) {
                                cb.done(false, "", "Couldn't unlock biometric key: " + e.getMessage());
                            } finally {
                                if (bioKey != null) Arrays.fill(bioKey, (byte) 0);
                            }
                        }

                        @Override public void onAuthenticationError(int code, CharSequence err) {
                            cb.done(false, "", err == null ? "Cancelled." : err.toString());
                        }
                    });
        } catch (KeyPermanentlyInvalidatedException e) {
            clear(act, pcId);
            cb.done(false, "", "Device biometrics changed. Re-enable Fingerprint unlock with your master password.");
        } catch (Exception e) {
            cb.done(false, "", "Biometric unlock failed: " + e.getMessage());
        }
    }

    // ---- Ephemeral ECDH P-256 + HKDF-SHA256 + AES-256-GCM transport seal ----

    private static byte[] pad32(BigInteger v) {
        byte[] raw = v.toByteArray();
        if (raw.length == 32) return raw;
        byte[] out = new byte[32];
        if (raw.length > 32) {
            System.arraycopy(raw, raw.length - 32, out, 0, 32);
        } else {
            System.arraycopy(raw, 0, out, 32 - raw.length, raw.length);
        }
        return out;
    }

    private static byte[] hmacSha256(byte[] key, byte[] data) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key, "HmacSHA256"));
        return mac.doFinal(data);
    }

    static String sealEnvelope(String serverPubB64, String challengeB64, String plainJson) throws Exception {
        byte[] srvRaw = unb64(serverPubB64);
        if (srvRaw.length != 65 || srvRaw[0] != 0x04) throw new IllegalArgumentException("Invalid P-256 server key");
        byte[] challenge = unb64(challengeB64);

        KeyPairGenerator kpg = KeyPairGenerator.getInstance("EC");
        kpg.initialize(new ECGenParameterSpec("secp256r1"));
        KeyPair kp = kpg.generateKeyPair();
        ECPublicKey clientPub = (ECPublicKey) kp.getPublic();
        ECParameterSpec params = clientPub.getParams();

        BigInteger sx = new BigInteger(1, Arrays.copyOfRange(srvRaw, 1, 33));
        BigInteger sy = new BigInteger(1, Arrays.copyOfRange(srvRaw, 33, 65));
        PublicKey srvKey = KeyFactory.getInstance("EC").generatePublic(new ECPublicKeySpec(new ECPoint(sx, sy), params));

        KeyAgreement ka = KeyAgreement.getInstance("ECDH");
        ka.init(kp.getPrivate());
        ka.doPhase(srvKey, true);
        byte[] shared = ka.generateSecret();

        // RFC 5869 HKDF-SHA256 (32-byte single block): PRK = HMAC(salt=challenge, IKM=shared); OKM = HMAC(PRK, info || 0x01)
        byte[] prk = hmacSha256(challenge, shared);
        byte[] infoBlock = new byte[HKDF_INFO.length + 1];
        System.arraycopy(HKDF_INFO, 0, infoBlock, 0, HKDF_INFO.length);
        infoBlock[HKDF_INFO.length] = 0x01;
        byte[] aesKey = hmacSha256(prk, infoBlock);

        byte[] iv = new byte[12];
        new SecureRandom().nextBytes(iv);
        Cipher gcm = Cipher.getInstance("AES/GCM/NoPadding");
        gcm.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(aesKey, "AES"), new GCMParameterSpec(128, iv));
        gcm.updateAAD(challenge);
        byte[] ct = gcm.doFinal(plainJson.getBytes(StandardCharsets.UTF_8));

        byte[] cliRaw = new byte[65];
        cliRaw[0] = 0x04;
        System.arraycopy(pad32(clientPub.getW().getAffineX()), 0, cliRaw, 1, 32);
        System.arraycopy(pad32(clientPub.getW().getAffineY()), 0, cliRaw, 33, 32);

        Arrays.fill(shared, (byte) 0);
        Arrays.fill(prk, (byte) 0);
        Arrays.fill(aesKey, (byte) 0);

        return new JSONObject()
                .put("challenge", challengeB64)
                .put("pub", b64(cliRaw))
                .put("iv", b64(iv))
                .put("ct", b64(ct))
                .toString();
    }
}
