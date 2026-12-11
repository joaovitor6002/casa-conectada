package br.casaconectada.avisos;

import android.app.Notification;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.provider.Settings;
import android.speech.tts.TextToSpeech;
import android.media.AudioManager;
import android.media.MediaPlayer;
import java.util.Locale;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.HashMap;
import java.util.Map;

/**
 * Casa Conectada Avisos: recebe POST /aviso (porta 7979) do servidor da casa e mostra um cartão
 * no canto da tela, por cima de qualquer app (YouTube, Netflix...), sem pausar nada.
 */
public class Servico extends Service {
    static final int PORTA = 7979;
    private Handler principal;
    private WindowManager janelas;
    private View atual;
    private Thread servidor;
    private ServerSocket socket;
    private TextToSpeech voz;
    private volatile boolean vozPronta = false;
    private MediaPlayer tocador;

    @Override
    public IBinder onBind(Intent i) { return null; }

    @Override
    public void onCreate() {
        super.onCreate();
        principal = new Handler(Looper.getMainLooper());
        janelas = (WindowManager) getSystemService(Context.WINDOW_SERVICE);
        try {  // em primeiro plano para o Android não matar o serviço
            Notification n = new Notification.Builder(this).setContentTitle("Casa Conectada")
                .setContentText("Recebendo avisos").setSmallIcon(android.R.drawable.ic_dialog_info).build();
            startForeground(1, n);
        } catch (Exception e) { /* sem problema */ }
        try {  // voz do Android (Google TTS) pra falar os avisos
            voz = new TextToSpeech(this, new TextToSpeech.OnInitListener() {
                public void onInit(int st) {
                    if (st == TextToSpeech.SUCCESS) {
                        int r = voz.setLanguage(new Locale("pt", "BR"));
                        vozPronta = r != TextToSpeech.LANG_MISSING_DATA && r != TextToSpeech.LANG_NOT_SUPPORTED;
                        if (!vozPronta) { voz.setLanguage(Locale.getDefault()); vozPronta = true; }
                    }
                }
            });
        } catch (Exception e) { voz = null; }
        servidor = new Thread(new Runnable() { public void run() { escutar(); } });
        servidor.start();
    }

    @Override
    public int onStartCommand(Intent i, int f, int id) { return START_STICKY; }

    @Override
    public void onDestroy() {
        try { if (socket != null) socket.close(); } catch (Exception e) { }
        try { if (voz != null) voz.shutdown(); } catch (Exception e) { }
        super.onDestroy();
    }

    private void escutar() {
        try {
            socket = new ServerSocket(PORTA);
            while (!socket.isClosed()) {
                final Socket c = socket.accept();
                new Thread(new Runnable() { public void run() { atender(c); } }).start();
            }
        } catch (Exception e) { /* porta ocupada: já tem outro rodando */ }
    }

    private void atender(Socket c) {
        int status = 200;
        String resposta = "{\"ok\":true}";
        try {
            c.setSoTimeout(5000);
            InputStream in = c.getInputStream();
            BufferedReader r = new BufferedReader(new InputStreamReader(in, "UTF-8"));
            String linha = r.readLine();
            if (linha == null) { c.close(); return; }
            String[] partes = linha.split(" ");
            Map<String, String> cab = new HashMap<String, String>();
            String l;
            while ((l = r.readLine()) != null && l.length() > 0) {
                int p = l.indexOf(':');
                if (p > 0) cab.put(l.substring(0, p).trim().toLowerCase(), l.substring(p + 1).trim());
            }
            boolean eFalar = partes.length > 1 && partes[1].startsWith("/falar");
            if (partes.length > 1 && partes[0].equals("POST") && (partes[1].startsWith("/aviso") || eFalar)) {
                int tam = Integer.parseInt(cab.containsKey("content-length") ? cab.get("content-length") : "0");
                if (tam > 16384) tam = 16384;
                char[] corpo = new char[tam];
                int lido = 0;
                while (lido < tam) { int n = r.read(corpo, lido, tam - lido); if (n < 0) break; lido += n; }
                JSONObject j = new JSONObject(new String(corpo, 0, lido));
                String esperado = getSharedPreferences("casa", MODE_PRIVATE).getString("token", "");
                if (esperado.length() == 0 || !esperado.equals(j.optString("token"))) {
                    status = 403;
                    resposta = "{\"erro\":\"token\"}";
                } else if (eFalar) {
                    String url = j.optString("url", "");
                    if (url.length() > 0) tocar(url, j.optString("falar", ""));
                    else if (!falar(j.optString("falar", ""))) { status = 503; resposta = "{\"erro\":\"sem voz\"}"; }
                } else if (!podeDesenhar()) {
                    status = 409;
                    resposta = "{\"erro\":\"sem permissao de aparecer por cima\"}";
                } else {
                    mostrar(j.optString("titulo", "Casa Conectada"), j.optString("mensagem", ""),
                            j.optInt("segundos", 10), j.optString("cor", "#FFD23F"));
                    if (j.optBoolean("falar", false)) falar(j.optString("mensagem", ""));
                }
            } else {
                resposta = "{\"app\":\"casa-conectada-avisos\",\"versao\":3,\"pode_desenhar\":" + podeDesenhar()
                           + ",\"voz\":" + vozPronta + "}";
            }
            byte[] b = resposta.getBytes("UTF-8");
            OutputStream out = c.getOutputStream();
            out.write(("HTTP/1.1 " + status + " OK\r\nContent-Type: application/json\r\nContent-Length: " + b.length
                       + "\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
            out.write(b);
            out.flush();
        } catch (Exception e) {
            /* pedido estranho: ignora */
        } finally {
            try { c.close(); } catch (Exception e) { }
        }
    }

    /** Toca o áudio da voz natural (feito pelo servidor); se falhar, usa a voz do Android. */
    private void tocar(final String url, final String texto) {
        principal.post(new Runnable() {
            public void run() {
                try {
                    if (tocador != null) { tocador.release(); tocador = null; }
                    final MediaPlayer m = new MediaPlayer();
                    tocador = m;
                    m.setAudioStreamType(AudioManager.STREAM_MUSIC);
                    m.setDataSource(url);
                    m.setOnPreparedListener(new MediaPlayer.OnPreparedListener() { public void onPrepared(MediaPlayer mp) { mp.start(); } });
                    m.setOnCompletionListener(new MediaPlayer.OnCompletionListener() {
                        public void onCompletion(MediaPlayer mp) { mp.release(); if (tocador == mp) tocador = null; } });
                    m.setOnErrorListener(new MediaPlayer.OnErrorListener() {
                        public boolean onError(MediaPlayer mp, int a, int b) { mp.release(); if (tocador == mp) tocador = null; falar(texto); return true; } });
                    m.prepareAsync();
                } catch (Exception e) { falar(texto); }
            }
        });
    }

    private boolean falar(String texto) {
        if (voz == null || !vozPronta || texto == null || texto.trim().length() == 0) return false;
        try {
            voz.speak(texto, TextToSpeech.QUEUE_FLUSH, null, "casa" + System.currentTimeMillis());
            return true;
        } catch (Exception e) { return false; }
    }

    private boolean podeDesenhar() {
        return Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this);
    }

    private int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private void mostrar(final String titulo, final String mensagem, final int segundos, final String cor) {
        principal.post(new Runnable() {
            public void run() {
                tirar();
                int destaque;
                try { destaque = Color.parseColor(cor); } catch (Exception e) { destaque = Color.parseColor("#FFD23F"); }
                LinearLayout caixa = new LinearLayout(Servico.this);
                caixa.setOrientation(LinearLayout.VERTICAL);
                caixa.setPadding(dp(22), dp(16), dp(22), dp(18));
                GradientDrawable fundo = new GradientDrawable();
                fundo.setColor(Color.parseColor("#F21D2D50"));
                fundo.setCornerRadius(dp(18));
                fundo.setStroke(dp(2), destaque);
                caixa.setBackground(fundo);
                TextView t = new TextView(Servico.this);
                t.setText("🏠  " + titulo);
                t.setTextColor(destaque);
                t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
                t.setTypeface(Typeface.DEFAULT_BOLD);
                caixa.addView(t);
                TextView m = new TextView(Servico.this);
                m.setText(mensagem);
                m.setTextColor(Color.WHITE);
                m.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
                m.setTypeface(Typeface.DEFAULT_BOLD);
                m.setPadding(0, dp(6), 0, 0);
                m.setMaxWidth(dp(420));
                caixa.addView(m);
                int tipo = Build.VERSION.SDK_INT >= 26 ? 2038 : WindowManager.LayoutParams.TYPE_SYSTEM_ALERT;
                WindowManager.LayoutParams p = new WindowManager.LayoutParams(
                    WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.WRAP_CONTENT, tipo,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                        | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT);
                p.gravity = Gravity.TOP | Gravity.END;
                p.x = dp(32);
                p.y = dp(28);
                try {
                    caixa.setAlpha(0f);
                    caixa.setTranslationX(dp(40));
                    janelas.addView(caixa, p);
                    atual = caixa;
                    caixa.animate().alpha(1f).translationX(0).setDuration(350).start();
                } catch (Exception e) { atual = null; return; }
                final View esta = caixa;
                principal.postDelayed(new Runnable() {
                    public void run() {
                        if (atual != esta) return;
                        esta.animate().alpha(0f).translationX(dp(40)).setDuration(350).withEndAction(new Runnable() {
                            public void run() { if (atual == esta) tirar(); }
                        }).start();
                    }
                }, Math.max(3, Math.min(segundos, 60)) * 1000L);
            }
        });
    }

    private void tirar() {
        if (atual != null) {
            try { janelas.removeView(atual); } catch (Exception e) { }
            atual = null;
        }
    }
}
