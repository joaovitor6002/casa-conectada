package com.casaconectada.acesso;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;

/** Os aparelhos que este celular já acessou (lista da tela inicial), com a foto da tela de cada um. */
final class Aparelhos {
    private static final int MAX = 24;

    private Aparelhos() {}

    static SharedPreferences config(Context c) { return c.getSharedPreferences("aparelhos", Context.MODE_PRIVATE); }

    private static File pastaFotos(Context c) {
        File d = new File(c.getFilesDir(), "fotos");
        if (!d.isDirectory()) d.mkdirs();
        return d;
    }

    static synchronized JSONArray lista(Context c) {
        try { return new JSONArray(config(c).getString("lista", "[]")); } catch (Exception e) { return new JSONArray(); }
    }

    private static void gravar(Context c, JSONArray a) { config(c).edit().putString("lista", a.toString()).apply(); }

    private static int achar(JSONArray a, String id) {
        for (int i = 0; i < a.length(); i++) if (id.equals(a.optJSONObject(i).optString("id"))) return i;
        return -1;
    }

    /** O app de controlar avisou que conectou (ou tirou uma foto nova da tela). */
    static synchronized void sessao(Context c, String id, String nome, String foto) {
        if (id == null || !id.matches("\\d{9}")) return;
        try {
            JSONArray a = lista(c), nova = new JSONArray();
            int i = achar(a, id);
            JSONObject o = i >= 0 ? a.getJSONObject(i) : new JSONObject().put("id", id).put("fav", false);
            if (nome != null && !nome.trim().isEmpty() && o.optString("nome").isEmpty()) o.put("nome", limpar(nome));
            o.put("quando", System.currentTimeMillis());
            nova.put(o);
            for (int k = 0; k < a.length() && nova.length() < MAX; k++) if (k != i) nova.put(a.get(k));
            gravar(c, nova);
            if (foto != null && foto.startsWith("data:image/jpeg;base64,") && foto.length() < 300000) {
                byte[] b = Base64.decode(foto.substring(23), Base64.DEFAULT);
                if (b.length > 2 && (b[0] & 0xFF) == 0xFF && (b[1] & 0xFF) == 0xD8) {  // é JPEG mesmo
                    FileOutputStream f = new FileOutputStream(new File(pastaFotos(c), id + ".jpg"));
                    f.write(b);
                    f.close();
                }
            }
            limparFotos(c, nova);
        } catch (Exception e) { /* a lista é só conveniência */ }
    }

    private static String limpar(String s) {
        s = s.replaceAll("[\\p{Cntrl}]", "").trim();
        return s.length() > 40 ? s.substring(0, 40) : s;
    }

    private static void limparFotos(Context c, JSONArray a) {
        File[] fs = pastaFotos(c).listFiles();
        if (fs == null) return;
        for (File f : fs) {
            String id = f.getName().replace(".jpg", "");
            if (achar(a, id) < 0) f.delete();
        }
    }

    /** Pra tela: a lista com a foto de cada um (como data: URL). */
    static synchronized String paraTela(Context c) {
        JSONArray a = lista(c), out = new JSONArray();
        try {
            for (int i = 0; i < a.length(); i++) {
                JSONObject o = new JSONObject(a.getJSONObject(i).toString());
                File f = new File(pastaFotos(c), o.optString("id") + ".jpg");
                if (f.isFile() && f.length() < 300000) {
                    byte[] b = new byte[(int) f.length()];
                    FileInputStream in = new FileInputStream(f);
                    int n = 0;
                    while (n < b.length) { int r = in.read(b, n, b.length - n); if (r < 0) break; n += r; }
                    in.close();
                    o.put("foto", "data:image/jpeg;base64," + Base64.encodeToString(b, Base64.NO_WRAP));
                    o.put("fotoQuando", f.lastModified());
                }
                out.put(o);
            }
        } catch (Exception e) { /* */ }
        return out.toString();
    }

    static synchronized void favoritar(Context c, String id, boolean sim) {
        try { JSONArray a = lista(c); int i = achar(a, id); if (i >= 0) { a.getJSONObject(i).put("fav", sim); gravar(c, a); } } catch (Exception e) { /* */ }
    }

    static synchronized void renomear(Context c, String id, String nome) {
        try { JSONArray a = lista(c); int i = achar(a, id); if (i >= 0) { a.getJSONObject(i).put("nome", limpar(nome)); gravar(c, a); } } catch (Exception e) { /* */ }
    }

    static synchronized void tirar(Context c, String id) {
        JSONArray a = lista(c), nova = new JSONArray();
        for (int i = 0; i < a.length(); i++) if (!id.equals(a.optJSONObject(i).optString("id"))) nova.put(a.opt(i));
        gravar(c, nova);
        new File(pastaFotos(c), id + ".jpg").delete();
    }
}
