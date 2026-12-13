package com.casaconectada.acesso;

import java.nio.charset.Charset;
import java.security.MessageDigest;
import java.security.SecureRandom;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** As mesmas contas do programa do Windows e do app de acessar: a senha nunca vai pela internet. */
final class Cripto {
    private static final SecureRandom ALEATORIO = new SecureRandom();
    private static final Charset UTF8 = Charset.forName("UTF-8");

    private Cripto() { }

    static String hex(byte[] b) {
        StringBuilder s = new StringBuilder(b.length * 2);
        for (byte x : b) s.append(String.format("%02x", x & 0xff));
        return s.toString();
    }

    static byte[] deHex(String h) {
        byte[] b = new byte[h.length() / 2];
        for (int i = 0; i < b.length; i++) b[i] = (byte) Integer.parseInt(h.substring(i * 2, i * 2 + 2), 16);
        return b;
    }

    static String aleatorio(int bytes) {
        byte[] b = new byte[bytes];
        ALEATORIO.nextBytes(b);
        return hex(b);
    }

    static int numero(int limite) { return ALEATORIO.nextInt(limite); }

    /** PBKDF2-SHA256(senha, "casaconectada:" + id, 100000) em hex: é o que fica guardado (a senha não). */
    static String derivarChave(String senha, String id) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(senha.getBytes(UTF8), "HmacSHA256"));
        mac.update(("casaconectada:" + id).getBytes(UTF8));
        mac.update(new byte[] {0, 0, 0, 1});
        byte[] u = mac.doFinal(), t = u.clone();
        for (int i = 1; i < 100000; i++) {
            u = mac.doFinal(u);
            for (int j = 0; j < t.length; j++) t[j] ^= u[j];
        }
        return hex(t);
    }

    /** HMAC-SHA256(chave, nonce): a prova de que quem pede sabe a senha. */
    static String provar(String chaveHex, String nonce) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(deHex(chaveHex), "HmacSHA256"));
        return hex(mac.doFinal(nonce.getBytes(UTF8)));
    }

    static boolean iguais(String a, String b) {
        return a != null && b != null && MessageDigest.isEqual(a.getBytes(UTF8), b.getBytes(UTF8));
    }
}
