package com.casaconectada.acesso;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.Context;
import android.graphics.Path;
import android.media.AudioManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.KeyEvent;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.ArrayList;

/** Serviço de acessibilidade: transforma os toques do site em toques de verdade neste celular.
 *  Só age durante um acesso que o dono aceitou (a Conexao só chama quando tem sessão aberta). */
public class Toques extends AccessibilityService {
    static volatile Toques eu;
    private final Handler principal = new Handler(Looper.getMainLooper());
    private final ArrayList<float[]> caminho = new ArrayList<>();
    private long inicioToque = 0;

    public static boolean ativo() { return eu != null; }

    @Override protected void onServiceConnected() { eu = this; Conexao.avisarStatus(this); }
    @Override public boolean onUnbind(android.content.Intent i) { eu = null; Conexao.avisarStatus(this); return super.onUnbind(i); }
    @Override public void onDestroy() { eu = null; super.onDestroy(); }
    @Override public void onAccessibilityEvent(AccessibilityEvent e) { }
    @Override public void onInterrupt() { }

    /** Executa os eventos que vieram do site. (largura/altura da tela real em pixels) */
    void executar(JSONArray eventos, int telaW, int telaH) {
        for (int i = 0; i < eventos.length(); i++) {
            JSONObject e = eventos.optJSONObject(i);
            if (e == null) continue;
            String t = e.optString("t");
            try {
                if (t.equals("down") || t.equals("move") || t.equals("up") || t.equals("mouse")) {
                    String acao = t.equals("mouse") ? e.optString("a", "move") : t;
                    double w = Math.max(1, e.optDouble("w", 1)), h = Math.max(1, e.optDouble("h", 1));
                    float x = (float) (e.optDouble("x") * telaW / w), y = (float) (e.optDouble("y") * telaH / h);
                    dedo(acao, x, y);
                } else if (t.equals("tecla")) {
                    tecla(e.optString("k"));
                } else if (t.equals("keycode")) {
                    int k = e.optInt("k");
                    if (k == 67) apagar(); else if (k == 66) enter();
                } else if (t.equals("pctecla") && e.optBoolean("down")) {
                    String c = e.optString("code");
                    if (c.equals("Backspace")) apagar();
                    else if (c.equals("Enter")) enter();
                    else if (c.equals("Escape")) performGlobalAction(GLOBAL_ACTION_BACK);
                    else { String k = e.optString("key"); if (k.length() == 1) digitar(k); }
                } else if (t.equals("texto")) {
                    digitar(e.optString("v"));
                } else if (t.equals("roda")) {
                    double dy = e.optDouble("dy", 0);
                    float cx = telaW / 2f, cy = telaH / 2f, d = (float) Math.max(-telaH / 3.0, Math.min(telaH / 3.0, dy));
                    arrastar(cx, cy, cx, cy - d, 250);
                }
            } catch (Exception erro) { /* evento estranho: ignora */ }
        }
    }

    private void dedo(String acao, float x, float y) {
        if (acao.equals("down")) {
            caminho.clear();
            caminho.add(new float[] {x, y});
            inicioToque = SystemClock.uptimeMillis();
        } else if (acao.equals("move")) {
            if (!caminho.isEmpty()) caminho.add(new float[] {x, y});
        } else if (acao.equals("up")) {
            if (caminho.isEmpty()) return;
            caminho.add(new float[] {x, y});
            long dur = Math.max(30, Math.min(10000, SystemClock.uptimeMillis() - inicioToque));
            gesto(new ArrayList<>(caminho), dur);
            caminho.clear();
        }
    }

    private void arrastar(float x1, float y1, float x2, float y2, long dur) {
        ArrayList<float[]> c = new ArrayList<>();
        c.add(new float[] {x1, y1});
        c.add(new float[] {x2, y2});
        gesto(c, dur);
    }

    private void gesto(ArrayList<float[]> pontos, long dur) {
        if (Build.VERSION.SDK_INT < 24) return;
        Path p = new Path();
        p.moveTo(Math.max(0, pontos.get(0)[0]), Math.max(0, pontos.get(0)[1]));
        boolean mexeu = false;
        for (int i = 1; i < pontos.size(); i++) {
            float[] q = pontos.get(i);
            if (Math.abs(q[0] - pontos.get(0)[0]) > 8 || Math.abs(q[1] - pontos.get(0)[1]) > 8) mexeu = true;
            if (mexeu) p.lineTo(Math.max(0, q[0]), Math.max(0, q[1]));
        }
        final GestureDescription g = new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(p, 0, dur)).build();
        principal.post(new Runnable() { public void run() { dispatchGesture(g, null, null); } });
    }

    private void tecla(String nome) {
        AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        switch (nome) {
            case "BACK": performGlobalAction(GLOBAL_ACTION_BACK); break;
            case "HOME": performGlobalAction(GLOBAL_ACTION_HOME); break;
            case "APP_SWITCH": performGlobalAction(GLOBAL_ACTION_RECENTS); break;
            case "NOTIFICATION": performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS); break;
            case "POWER": performGlobalAction(GLOBAL_ACTION_POWER_DIALOG); break;
            case "VOLUME_UP": am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI); break;
            case "VOLUME_DOWN": am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI); break;
            case "VOLUME_MUTE": am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_TOGGLE_MUTE, AudioManager.FLAG_SHOW_UI); break;
            case "MEDIA_PLAY_PAUSE":
                am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE));
                am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE));
                break;
            case "ENTER": case "DPAD_CENTER": enter(); break;
            case "DEL": apagar(); break;
            default: break;
        }
    }

    private AccessibilityNodeInfo campo() {
        AccessibilityNodeInfo raiz = getRootInActiveWindow();
        if (raiz == null) return null;
        AccessibilityNodeInfo f = raiz.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        return (f != null && f.isEditable()) ? f : null;
    }

    private String textoAtual(AccessibilityNodeInfo f) {
        CharSequence t = f.getText();
        if (t == null) return "";
        if (Build.VERSION.SDK_INT >= 26 && f.isShowingHintText()) return "";
        return t.toString();
    }

    private void porTexto(AccessibilityNodeInfo f, String novo) {
        Bundle b = new Bundle();
        b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, novo);
        f.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
    }

    void digitar(String s) {
        AccessibilityNodeInfo f = campo();
        if (f == null || s.isEmpty()) return;
        porTexto(f, textoAtual(f) + s);
    }

    private void apagar() {
        AccessibilityNodeInfo f = campo();
        if (f == null) return;
        String t = textoAtual(f);
        if (!t.isEmpty()) porTexto(f, t.substring(0, t.offsetByCodePoints(t.length(), -1)));
    }

    private void enter() {
        AccessibilityNodeInfo f = campo();
        if (f != null && Build.VERSION.SDK_INT >= 30) {
            f.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
        }
    }

    boolean colar() {
        AccessibilityNodeInfo f = campo();
        return f != null && f.performAction(AccessibilityNodeInfo.ACTION_PASTE);
    }
}
