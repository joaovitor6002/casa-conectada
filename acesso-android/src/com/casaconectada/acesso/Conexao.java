package com.casaconectada.acesso;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.MediaStore;
import android.util.DisplayMetrics;
import android.view.Surface;
import android.view.WindowManager;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.util.HashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Fica ligado ao servidor da casa esperando pedidos de acesso. Nunca mostra a tela sem o dono aceitar. */
public class Conexao extends Service {
    static volatile Conexao eu;
    static final String VERSAO = "1.0";
    static final int NOTIF = 1, NOTIF_PEDIDO = 2;
    static volatile String estado = "Desligado";
    static volatile String nomeNoSite = "";

    SharedPreferences prefs;
    volatile WS ws;
    volatile boolean rodando = false;
    final Handler principal = new Handler(Looper.getMainLooper());
    volatile JSONObject pedido;
    volatile long pedidoQuando = 0;
    MediaProjection projecao;
    VirtualDisplay tela;
    String quemUltimo = "";
    long fimGraca = 0;
    volatile Sessao sessao;
    PowerManager.WakeLock acordado;
    final HashMap<String, Object[]> arquivos = new HashMap<>();
    private final Runnable soltarProjecao = new Runnable() {
        public void run() { if (sessao == null) pararProjecao(); }
    };

    public static void iniciar(Context c) {
        Intent i = new Intent(c, Conexao.class);
        if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i); else c.startService(i);
    }

    static SharedPreferences config(Context c) { return c.getSharedPreferences("casa", MODE_PRIVATE); }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        eu = this;
        prefs = config(this);
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel("pronto", "Pronto pra acesso", NotificationManager.IMPORTANCE_MIN));
            NotificationChannel p = new NotificationChannel("pedido", "Pedidos de acesso", NotificationManager.IMPORTANCE_HIGH);
            nm.createNotificationChannel(p);
            nm.createNotificationChannel(new NotificationChannel("sessao", "Tela sendo vista", NotificationManager.IMPORTANCE_DEFAULT));
        }
        startForeground(NOTIF, notifPronto());
    }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        String acao = intent != null ? intent.getAction() : null;
        if ("ENCERRAR".equals(acao)) {
            encerrarSessao("O dono do celular encerrou.", true);
        } else if ("RECONECTAR".equals(acao)) {
            WS w = ws;
            if (w != null) w.fechar();
        } else if ("RECUSAR".equals(acao)) {
            recusar("O dono do celular recusou.");
        }
        if (!rodando) {
            rodando = true;
            new Thread(new Runnable() { public void run() { laco(); } }, "casa-conexao").start();
        }
        return START_STICKY;
    }

    @Override public void onDestroy() {
        rodando = false;
        encerrarSessao("O app foi fechado.", true);
        pararProjecao();
        WS w = ws;
        if (w != null) w.fechar();
        eu = null;
        super.onDestroy();
    }

    // ---------------------------------------------------------------- notificações
    private Notification.Builder base(String canal) {
        Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, canal) : new Notification.Builder(this);
        b.setSmallIcon(android.R.drawable.ic_menu_view);
        return b;
    }

    private PendingIntent abrirApp() {
        return PendingIntent.getActivity(this, 0, new Intent(this, Principal.class), PendingIntent.FLAG_UPDATE_CURRENT);
    }

    Notification notifPronto() {
        return base("pronto").setContentTitle("Casa Conectada: pronto pra acesso remoto")
                .setContentText(estado).setOngoing(true).setContentIntent(abrirApp()).build();
    }

    void atualizarNotif() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        Sessao s = sessao;
        if (s != null) {
            Intent enc = new Intent(this, Conexao.class).setAction("ENCERRAR");
            PendingIntent pe = PendingIntent.getService(this, 1, enc, PendingIntent.FLAG_UPDATE_CURRENT);
            Notification n = base("sessao").setContentTitle(s.quem + " está vendo esta tela")
                    .setContentText("Toque em Encerrar pra parar na hora.").setOngoing(true)
                    .setContentIntent(abrirApp()).addAction(android.R.drawable.ic_menu_close_clear_cancel, "Encerrar", pe).build();
            nm.notify(NOTIF, n);
        } else {
            nm.notify(NOTIF, notifPronto());
        }
    }

    void mostrarPedido(String quem) {
        Intent i = new Intent(this, Permissao.class).putExtra("quem", quem).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(this, 2, i, PendingIntent.FLAG_UPDATE_CURRENT);
        Intent rec = new Intent(this, Conexao.class).setAction("RECUSAR");
        PendingIntent pr = PendingIntent.getService(this, 3, rec, PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Builder b = base("pedido").setContentTitle(quem + " quer ver a tela deste celular")
                .setContentText("Toque pra decidir. Sem resposta em 45 segundos, não entra.")
                .setContentIntent(pi).setFullScreenIntent(pi, true).setAutoCancel(true)
                .setPriority(Notification.PRIORITY_MAX).setCategory(Notification.CATEGORY_CALL)
                .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Recusar", pr);
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(NOTIF_PEDIDO, b.build());
        try { startActivity(i); } catch (Exception e) { /* em segundo plano o Android não deixa: fica a notificação */ }
    }

    void tirarPedido() {
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).cancel(NOTIF_PEDIDO);
    }

    // ---------------------------------------------------------------- conexão
    private void laco() {
        long espera = 3000;
        while (rodando) {
            String srv = prefs.getString("servidor", "");
            if (srv.isEmpty()) {
                estado = "Falta o endereço do servidor (abra o app).";
                dormir(3000);
                continue;
            }
            try {
                conectar(srv);
                espera = 3000;
            } catch (Exception e) {
                String m = e.getMessage();
                if (!estado.startsWith("Recusado")) estado = "Sem conexão com o servidor" + (m != null ? ": " + m : "");
            }
            encerrarSessao("A conexão caiu.", false);
            principal.post(new Runnable() { public void run() { atualizarNotif(); } });
            dormir(espera);
            espera = Math.min(60000, espera * 2);
        }
    }

    private void dormir(long ms) { try { Thread.sleep(ms); } catch (InterruptedException e) { /* */ } }

    private void conectar(String srv) throws Exception {
        estado = "Conectando em " + srv + "...";
        final WS w = new WS(srv);
        ws = w;
        final boolean[] vivo = {true};
        try {
            w.escutar(new WS.Ouvinte() {
                public void texto(String s) {
                    try { mensagem(w, new JSONObject(s)); } catch (Exception e) { /* mensagem estranha */ }
                }
                public void binario(byte[] b) { arquivoPedaco(b); }
            });
        } finally {
            vivo[0] = false;
            w.fechar();
            if (ws == w) ws = null;
        }
    }

    private void mandar(JSONObject o) {
        WS w = ws;
        if (w == null) return;
        try { w.texto(o.toString()); } catch (Exception e) { /* caiu */ }
    }

    private void mensagem(final WS w, JSONObject m) throws Exception {
        String t = m.optString("t");
        if (t.equals("desafio")) {
            JSONObject ola = new JSONObject();
            ola.put("t", "ola").put("versao", VERSAO).put("so", "android")
               .put("modelo", (Build.MANUFACTURER + " " + Build.MODEL).trim())
               .put("versao_so", "Android " + Build.VERSION.RELEASE).put("host", Build.MODEL)
               .put("recursos", new JSONArray().put("tela").put("toque").put("teclas").put("texto").put("arquivos").put("area"));
            String token = prefs.getString("token", "");
            if (!token.isEmpty()) ola.put("token", token).put("id", prefs.getString("id", ""));
            else ola.put("codigo", prefs.getString("codigo", ""));
            w.texto(ola.toString());
        } else if (t.equals("bem_vindo")) {
            SharedPreferences.Editor e = prefs.edit();
            if (m.has("token")) e.putString("token", m.getString("token")).putString("id", m.optString("id")).remove("codigo");
            e.apply();
            nomeNoSite = m.optString("nome");
            estado = "Conectado ao servidor como \"" + nomeNoSite + "\"";
            w.tempoLimite(75000);
            principal.post(new Runnable() { public void run() { atualizarNotif(); } });
            enviarStatus();
            new Thread(new Runnable() {
                public void run() {
                    int n = 0;
                    while (ws == w) {
                        dormir(20000);
                        try { w.ping(); } catch (Exception e) { break; }
                        if (++n % 3 == 0) enviarStatus();
                    }
                }
            }).start();
        } else if (t.equals("recusado") && !m.has("sessao")) {
            estado = "Recusado pelo servidor: " + m.optString("erro");
            if (m.optBoolean("esquecer")) prefs.edit().remove("token").remove("id").apply();
            dormir(25000);
        } else if (t.equals("iniciar")) {
            novoPedido(m);
        } else if (t.equals("parar")) {
            Sessao s = sessao;
            if (s != null && s.sid.equals(m.optString("sessao"))) encerrarSessao("", false);
        } else if (t.equals("eventos")) {
            Sessao s = sessao;
            Toques to = Toques.eu;
            if (s != null && to != null && s.sid.equals(m.optString("sessao"))) to.executar(m.optJSONArray("eventos"), s.telaW, s.telaH);
        } else if (t.equals("idr")) {
            Sessao s = sessao;
            if (s != null) s.pedirChave = true;
        } else if (t.equals("copiar")) {
            JSONObject r = new JSONObject().put("t", "area").put("pedido", m.opt("pedido")).put("texto", lerArea());
            mandar(r);
        } else if (t.equals("colar")) {
            boolean ok = escreverArea(m.optString("texto"));
            if (ok && m.optBoolean("e_colar") && Toques.eu != null && sessao != null) Toques.eu.colar();
            mandar(new JSONObject().put("t", "colado").put("pedido", m.opt("pedido")).put("ok", ok));
        } else if (t.equals("arquivo")) {
            arquivoInicio(m.optString("id"), m.optString("nome", "arquivo"));
        } else if (t.equals("arquivo_fim")) {
            Object[] a;
            synchronized (arquivos) { a = arquivos.remove(m.optString("id")); }
            boolean ok = false;
            if (a != null) { try { ((OutputStream) a[0]).close(); ok = true; } catch (Exception e) { /* */ } }
            mandar(new JSONObject().put("t", "arquivo_ok").put("pedido", m.opt("pedido")).put("id", m.optString("id"))
                    .put("ok", ok).put("caminho", a != null ? (String) a[1] : ""));
        } else if (t.equals("monitores")) {
            DisplayMetrics dm = medidas();
            JSONObject mon = new JSONObject().put("n", 0).put("x", 0).put("y", 0).put("w", dm.widthPixels).put("h", dm.heightPixels).put("principal", true);
            mandar(new JSONObject().put("t", "monitores").put("pedido", m.opt("pedido")).put("lista", new JSONArray().put(mon)));
        }
    }

    static void avisarStatus(Context c) {
        Conexao e = eu;
        if (e != null) e.enviarStatus();
    }

    void enviarStatus() {
        try {
            Intent b = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            JSONObject st = new JSONObject().put("t", "status").put("controle", Toques.ativo());
            if (b != null) {
                int nivel = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), escala = b.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                if (nivel >= 0) st.put("bateria", Math.round(nivel * 100f / Math.max(1, escala)));
                st.put("carregando", b.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0);
            }
            mandar(st);
        } catch (Exception e) { /* */ }
    }

    // ---------------------------------------------------------------- pedido de acesso e permissão
    private void novoPedido(final JSONObject m) {
        final String quem = m.optString("quem", "Alguém");
        if (projecao != null && System.currentTimeMillis() < fimGraca && quem.equals(quemUltimo)) {
            principal.post(new Runnable() { public void run() { comecarSessao(m); } });  // voltou logo: já tinha deixado
            return;
        }
        pedido = m;
        pedidoQuando = System.currentTimeMillis();
        principal.post(new Runnable() { public void run() { mostrarPedido(quem); } });
    }

    String quemPede() { JSONObject p = pedido; return p != null ? p.optString("quem", "Alguém") : ""; }

    void recusar(String motivo) {
        JSONObject p = pedido;
        pedido = null;
        tirarPedido();
        if (p == null) return;
        try { mandar(new JSONObject().put("t", "recusado").put("sessao", p.optString("sessao")).put("motivo", motivo)); }
        catch (Exception e) { /* */ }
    }

    /** O dono aceitou no Android (tela "Começar agora"). */
    void consentido(int codigo, Intent dados) {
        JSONObject p = pedido;
        pedido = null;
        tirarPedido();
        if (p == null || System.currentTimeMillis() - pedidoQuando > 60000) return;
        try {
            pararProjecao();
            MediaProjectionManager mpm = (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
            projecao = mpm.getMediaProjection(codigo, dados);
            projecao.registerCallback(new MediaProjection.Callback() {
                @Override public void onStop() {
                    projecao = null;
                    tela = null;
                    encerrarSessao("A transmissão da tela foi parada no celular.", true);
                }
            }, principal);
            comecarSessao(p);
        } catch (Exception e) {
            try { mandar(new JSONObject().put("t", "recusado").put("sessao", p.optString("sessao")).put("motivo", "O celular não deixou capturar a tela: " + e.getMessage())); }
            catch (Exception x) { /* */ }
        }
    }

    void comecarSessao(JSONObject p) {
        encerrarSessao("", false);
        principal.removeCallbacks(soltarProjecao);
        try {
            Sessao s = new Sessao(p);
            sessao = s;
            quemUltimo = s.quem;
            mandar(new JSONObject().put("t", "aceito").put("sessao", s.sid));
            if (acordado == null) {
                PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
                acordado = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP, "casa:acesso");
            }
            if (!acordado.isHeld()) acordado.acquire(4 * 60 * 60 * 1000L);
            s.start();
            atualizarNotif();
        } catch (Exception e) { /* */ }
    }

    void encerrarSessao(String motivo, boolean avisar) {
        Sessao s = sessao;
        if (s == null) return;
        sessao = null;
        s.parar = true;
        if (avisar && !motivo.isEmpty()) {
            try { mandar(new JSONObject().put("t", "fim").put("sessao", s.sid).put("motivo", motivo)); } catch (Exception e) { /* */ }
        }
        if (acordado != null && acordado.isHeld()) acordado.release();
        fimGraca = System.currentTimeMillis() + 60000;  // se reconectar logo (mesma pessoa), não pergunta de novo
        principal.removeCallbacks(soltarProjecao);
        principal.postDelayed(soltarProjecao, 60000);
        principal.post(new Runnable() { public void run() { atualizarNotif(); } });
    }

    void pararProjecao() {
        try { if (tela != null) tela.release(); } catch (Exception e) { /* */ }
        tela = null;
        try { if (projecao != null) projecao.stop(); } catch (Exception e) { /* */ }
        projecao = null;
    }

    DisplayMetrics medidas() {
        DisplayMetrics dm = new DisplayMetrics();
        ((WindowManager) getSystemService(WINDOW_SERVICE)).getDefaultDisplay().getRealMetrics(dm);
        return dm;
    }

    // ---------------------------------------------------------------- vídeo da tela
    class Sessao extends Thread {
        final String sid, quem;
        final byte[] sidB = new byte[8];
        final int maximo, taxa, qps;
        volatile boolean parar = false, pedirChave = false;
        volatile int telaW, telaH;

        Sessao(JSONObject p) {
            sid = p.optString("sessao");
            quem = p.optString("quem", "Alguém");
            for (int i = 0; i < 8 && i * 2 + 1 < sid.length(); i++) sidB[i] = (byte) Integer.parseInt(sid.substring(i * 2, i * 2 + 2), 16);
            maximo = Math.max(320, Math.min(2560, p.optInt("tamanho", 1280)));
            taxa = Math.max(300000, Math.min(20000000, p.optInt("taxa", 4000000)));
            qps = Math.max(5, Math.min(60, p.optInt("fps", 30)));
            DisplayMetrics dm = medidas();
            telaW = dm.widthPixels;
            telaH = dm.heightPixels;
        }

        private void enviarPacote(byte[] cab, byte[] dados, int n) throws Exception {
            WS w = ws;
            if (w == null) throw new Exception("sem conexão");
            byte[] tudo = new byte[9 + cab.length + n];
            tudo[0] = 1;
            System.arraycopy(sidB, 0, tudo, 1, 8);
            System.arraycopy(cab, 0, tudo, 9, cab.length);
            if (n > 0) System.arraycopy(dados, 0, tudo, 9 + cab.length, n);
            w.binario(tudo);
        }

        private MediaCodec codificador(int w, int h) throws Exception {
            MediaFormat f = MediaFormat.createVideoFormat("video/avc", w, h);
            f.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
            f.setInteger(MediaFormat.KEY_BIT_RATE, taxa);
            f.setInteger(MediaFormat.KEY_FRAME_RATE, qps);
            f.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2);
            f.setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 100000);
            if (Build.VERSION.SDK_INT >= 23) f.setInteger(MediaFormat.KEY_PRIORITY, 0);
            MediaCodec c = MediaCodec.createEncoderByType("video/avc");
            c.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            return c;
        }

        @Override public void run() {
            String erro = "";
            try {
                while (!parar) {
                    DisplayMetrics dm = medidas();
                    telaW = dm.widthPixels;
                    telaH = dm.heightPixels;
                    float esc = Math.min(1f, maximo / (float) Math.max(telaW, telaH));
                    int w = Math.max(16, ((int) (telaW * esc)) / 16 * 16), h = Math.max(16, ((int) (telaH * esc)) / 16 * 16);
                    MediaCodec c;
                    try { c = codificador(w, h); }
                    catch (Exception e) { w = Math.max(16, ((int) (telaW * esc)) / 8 * 8); h = Math.max(16, ((int) (telaH * esc)) / 8 * 8); c = codificador(w, h); }
                    Surface entrada = c.createInputSurface();
                    c.start();
                    if (projecao == null) throw new Exception("sem permissão de captura");
                    if (tela == null) {
                        tela = projecao.createVirtualDisplay("casa-conectada", w, h, dm.densityDpi,
                                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, entrada, null, null);
                    } else {
                        tela.resize(w, h, dm.densityDpi);
                        tela.setSurface(entrada);
                    }
                    byte[] sessaoCab = new byte[] {(byte) 0x80, 0, 0, 0, (byte) (w >> 24), (byte) (w >> 16), (byte) (w >> 8), (byte) w,
                            (byte) (h >> 24), (byte) (h >> 16), (byte) (h >> 8), (byte) h};
                    enviarPacote(sessaoCab, null, 0);
                    MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
                    byte[] buf = new byte[256 * 1024];
                    long olhou = System.currentTimeMillis();
                    boolean girou = false;
                    try {
                        while (!parar && !girou) {
                            if (pedirChave) {
                                pedirChave = false;
                                Bundle b = new Bundle();
                                b.putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0);
                                c.setParameters(b);
                            }
                            int i = c.dequeueOutputBuffer(info, 50000);
                            if (i >= 0) {
                                ByteBuffer bb = c.getOutputBuffer(i);
                                int n = info.size;
                                if (n > 0 && bb != null) {
                                    if (buf.length < n) buf = new byte[n * 2];
                                    bb.position(info.offset);
                                    bb.get(buf, 0, n);
                                    long marca = info.presentationTimeUs & 0x1FFFFFFFFFFFFFFFL;
                                    if ((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0) marca |= 1L << 62;
                                    if ((info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0) marca |= 1L << 61;
                                    byte[] cab = new byte[12];
                                    for (int k = 0; k < 8; k++) cab[k] = (byte) (marca >> (56 - 8 * k));
                                    cab[8] = (byte) (n >> 24); cab[9] = (byte) (n >> 16); cab[10] = (byte) (n >> 8); cab[11] = (byte) n;
                                    enviarPacote(cab, buf, n);
                                }
                                c.releaseOutputBuffer(i, false);
                            }
                            long agora = System.currentTimeMillis();
                            if (agora - olhou > 500) {  // girou o celular? recomeça no tamanho novo
                                olhou = agora;
                                DisplayMetrics d2 = medidas();
                                if ((d2.widthPixels > d2.heightPixels) != (telaW > telaH)) girou = true;
                            }
                        }
                    } finally {
                        try { if (tela != null) tela.setSurface(null); } catch (Exception e) { /* */ }
                        try { c.stop(); } catch (Exception e) { /* */ }
                        c.release();
                        entrada.release();
                    }
                }
            } catch (Exception e) {
                erro = e.getMessage() != null ? e.getMessage() : e.toString();
            }
            if (sessao == this) encerrarSessao(erro.isEmpty() ? "acabou" : "Erro no vídeo: " + erro, true);
        }
    }

    // ---------------------------------------------------------------- copiar/colar e arquivos
    private String lerArea() {
        final String[] r = {""};
        final CountDownLatch pronto = new CountDownLatch(1);
        principal.post(new Runnable() {
            public void run() {
                try {
                    ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                    ClipData d = cm.getPrimaryClip();
                    if (d != null && d.getItemCount() > 0) r[0] = String.valueOf(d.getItemAt(0).coerceToText(Conexao.this));
                } catch (Exception e) { /* o Android 10+ não deixa ler em segundo plano */ }
                pronto.countDown();
            }
        });
        try { pronto.await(3, TimeUnit.SECONDS); } catch (InterruptedException e) { /* */ }
        return r[0];
    }

    private boolean escreverArea(final String texto) {
        final boolean[] ok = {false};
        final CountDownLatch pronto = new CountDownLatch(1);
        principal.post(new Runnable() {
            public void run() {
                try {
                    ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                    cm.setPrimaryClip(ClipData.newPlainText("Casa Conectada", texto));
                    ok[0] = true;
                } catch (Exception e) { /* */ }
                pronto.countDown();
            }
        });
        try { pronto.await(3, TimeUnit.SECONDS); } catch (InterruptedException e) { /* */ }
        return ok[0];
    }

    private void arquivoInicio(String id, String nome) {
        nome = nome.replaceAll("[\\\\/:*?\"<>|\\x00-\\x1f]", "_");
        if (nome.isEmpty()) nome = "arquivo";
        try {
            OutputStream os;
            String caminho;
            if (Build.VERSION.SDK_INT >= 29) {
                ContentValues v = new ContentValues();
                v.put(MediaStore.MediaColumns.DISPLAY_NAME, nome);
                v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Casa Conectada");
                Uri u = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
                os = getContentResolver().openOutputStream(u);
                caminho = "Download/Casa Conectada/" + nome;
            } else {
                File pasta = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "Casa Conectada");
                if (!pasta.isDirectory() && !pasta.mkdirs()) pasta = getExternalFilesDir("Recebidos");
                File f = new File(pasta, nome);
                os = new FileOutputStream(f);
                caminho = f.getAbsolutePath();
            }
            synchronized (arquivos) { arquivos.put(id, new Object[] {os, caminho}); }
        } catch (Exception e) { /* sem lugar pra salvar: o site avisa que não chegou */ }
    }

    private void arquivoPedaco(byte[] b) {
        if (b.length < 9 || b[0] != 2) return;
        StringBuilder id = new StringBuilder();
        for (int i = 1; i < 9; i++) id.append(String.format("%02x", b[i] & 0xFF));
        Object[] a;
        synchronized (arquivos) { a = arquivos.get(id.toString()); }
        if (a == null) return;
        try { ((OutputStream) a[0]).write(b, 9, b.length - 9); } catch (Exception e) { /* */ }
    }
}
