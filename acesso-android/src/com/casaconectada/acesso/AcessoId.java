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
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.media.projection.MediaProjection;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.DisplayMetrics;
import android.view.WindowManager;
import org.json.JSONArray;
import org.json.JSONObject;
import org.webrtc.DataChannel;
import org.webrtc.DefaultVideoDecoderFactory;
import org.webrtc.DefaultVideoEncoderFactory;
import org.webrtc.EglBase;
import org.webrtc.IceCandidate;
import org.webrtc.MediaConstraints;
import org.webrtc.MediaStream;
import org.webrtc.PeerConnection;
import org.webrtc.PeerConnectionFactory;
import org.webrtc.RtpReceiver;
import org.webrtc.RtpTransceiver;
import org.webrtc.ScreenCapturerAndroid;
import org.webrtc.SdpObserver;
import org.webrtc.SessionDescription;
import org.webrtc.SurfaceTextureHelper;
import org.webrtc.VideoSource;
import org.webrtc.VideoTrack;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.nio.ByteBuffer;
import java.nio.charset.Charset;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Acesso pelo ID, de qualquer lugar (igual ao programa do Windows): este celular ou TV ganha um ID de 9 números
 *  no ponto de encontro (servidor PeerJS gratuito) e a imagem vai DIRETO pro outro aparelho (WebRTC, criptografado).
 *  Ninguém vê a tela sem o dono aceitar (ou sem a senha que o dono criou) e sem o Android deixar transmitir. */
public class AcessoId extends Service {
    static volatile AcessoId eu;
    static volatile String estado = "Desligado";
    static final String VERSAO = "1.0";
    static final String PREFIXO = "cc-";
    static final String SINAL = "https://0.peerjs.com";
    static final int NOTIF = 11, NOTIF_PEDIDO = 12, NOTIF_CHAT = 13;
    static final Charset UTF8 = Charset.forName("UTF-8");

    SharedPreferences prefs;
    HandlerThread fio;
    Handler h;  // tudo do WebRTC e das sessões roda neste fio
    final Handler principal = new Handler(Looper.getMainLooper());
    volatile WS ws;
    volatile boolean rodando = false;
    EglBase egl;
    PeerConnectionFactory fabrica;
    VideoSource fonte;
    VideoTrack trilha;
    ScreenCapturerAndroid capturador;
    SurfaceTextureHelper texturas;
    int maximo = 1280, capW = 0, capH = 0;
    final HashMap<String, Sessao> sessoes = new HashMap<>();
    final HashMap<String, Object[]> fichas = new HashMap<>();  // ficha -> {permissões, expira (0 = em uso)}
    Sessao pedindo;  // a sessão que está esperando o dono decidir
    final ArrayList<Long> acordou = new ArrayList<>();

    // ---------------------------------------------------------------- liga e desliga
    static SharedPreferences config(Context c) { return c.getSharedPreferences("acesso_id", MODE_PRIVATE); }

    static String meuId(Context c) {
        SharedPreferences p = config(c);
        String id = p.getString("id", "");
        if (!id.matches("\\d{9}")) {
            id = String.valueOf(100000000 + Cripto.numero(900000000));
            p.edit().putString("id", id).apply();
        }
        return id;
    }

    static String nome(Context c) {
        String n = config(c).getString("nome", "");
        return n.isEmpty() ? (Build.MANUFACTURER + " " + Build.MODEL).trim() : n;
    }

    /** Guarda as últimas 50 coisas que aconteceram (aparece na aba Histórico do app). */
    static synchronized void historia(Context c, String texto) {
        try {
            SharedPreferences p = config(c);
            JSONArray velho = new JSONArray(p.getString("historico", "[]")), novo = new JSONArray();
            novo.put(new JSONObject().put("t", System.currentTimeMillis()).put("texto", texto));
            for (int i = 0; i < velho.length() && i < 49; i++) novo.put(velho.get(i));
            p.edit().putString("historico", novo.toString()).apply();
        } catch (Exception e) { /* histórico é só informação */ }
    }

    static String idBonito(String id) { return id.length() == 9 ? id.substring(0, 3) + " " + id.substring(3, 6) + " " + id.substring(6) : id; }

    static void ligar(Context c) {
        config(c).edit().putBoolean("ligado", true).apply();
        Intent i = new Intent(c, AcessoId.class);
        if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i); else c.startService(i);
    }

    static void desligar(Context c) {
        config(c).edit().putBoolean("ligado", false).apply();
        c.stopService(new Intent(c, AcessoId.class));
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        eu = this;
        prefs = config(this);
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel("id_pronto", "Pronto pra acesso pelo ID", NotificationManager.IMPORTANCE_MIN));
            nm.createNotificationChannel(new NotificationChannel("id_pedido", "Pedidos de acesso pelo ID", NotificationManager.IMPORTANCE_HIGH));
            nm.createNotificationChannel(new NotificationChannel("id_sessao", "Tela sendo vista (ID)", NotificationManager.IMPORTANCE_DEFAULT));
            nm.createNotificationChannel(new NotificationChannel("id_chat", "Mensagens do acesso", NotificationManager.IMPORTANCE_HIGH));
        }
        estado = "Conectando...";
        startForeground(NOTIF, notifPronto());
        fio = new HandlerThread("cc-acesso-id");
        fio.start();
        h = new Handler(fio.getLooper()) {  // um erro numa mensagem não derruba o app nem o fio
            @Override public void dispatchMessage(android.os.Message msg) {
                try { super.dispatchMessage(msg); }
                catch (Throwable t) { estado = "Erro: " + t.getClass().getSimpleName() + " " + t.getMessage(); atualizarNotif(); }
            }
        };
        h.post(new Runnable() { public void run() { prepararWebrtc(); } });
        h.postDelayed(vigiarGiro, 1000);
    }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        String acao = intent != null ? intent.getAction() : null;
        if ("ENCERRAR".equals(acao)) {
            h.post(new Runnable() { public void run() { encerrarTodas("o dono encerrou"); } });
        } else if ("RECUSAR".equals(acao)) {
            respostaPedido(false, 0, null);
        }
        if (!rodando) {
            rodando = true;
            new Thread(new Runnable() { public void run() { laco(); } }, "cc-ponto-de-encontro").start();
        }
        return START_STICKY;
    }

    @Override public void onDestroy() {
        rodando = false;
        WS w = ws;
        if (w != null) w.fechar();
        final CountDownLatch fim = new CountDownLatch(1);
        h.post(new Runnable() {
            public void run() {
                encerrarTodas("o app foi fechado");
                pararCaptura();
                try { if (trilha != null) trilha.dispose(); if (fonte != null) fonte.dispose(); if (fabrica != null) fabrica.dispose(); } catch (Exception e) { /* */ }
                fim.countDown();
            }
        });
        try { fim.await(3, TimeUnit.SECONDS); } catch (InterruptedException e) { /* */ }
        fio.quitSafely();
        estado = "Desligado";
        eu = null;
        super.onDestroy();
    }

    void prepararWebrtc() {
        try { prepararWebrtc2(); }
        catch (Throwable t) { fabrica = null; estado = "Este aparelho não conseguiu ligar o WebRTC: " + t.getMessage(); atualizarNotif(); }
    }

    void prepararWebrtc2() {
        PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions.builder(getApplicationContext())
                .createInitializationOptions());
        egl = EglBase.create();
        fabrica = PeerConnectionFactory.builder()
                .setVideoEncoderFactory(new DefaultVideoEncoderFactory(egl.getEglBaseContext(), true, true))
                .setVideoDecoderFactory(new DefaultVideoDecoderFactory(egl.getEglBaseContext()))
                .createPeerConnectionFactory();
        fonte = fabrica.createVideoSource(true);
        trilha = fabrica.createVideoTrack("tela", fonte);
    }

    // ---------------------------------------------------------------- notificações
    private Notification.Builder base(String canal) {
        Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, canal) : new Notification.Builder(this);
        b.setSmallIcon(android.R.drawable.ic_menu_view);
        return b;
    }

    private int flags() { return PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0); }

    private PendingIntent abrirApp() { return PendingIntent.getActivity(this, 10, new Intent(this, Principal.class), flags()); }

    Notification notifPronto() {
        return base("id_pronto").setContentTitle("Acesso pelo ID: " + idBonito(meuId(this)))
                .setContentText(estado).setOngoing(true).setContentIntent(abrirApp()).build();
    }

    void atualizarNotif() {
        principal.post(new Runnable() {
            public void run() {
                NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
                String quem = null;
                synchronized (sessoes) {
                    for (Sessao s : sessoes.values()) if (s.liberado) { quem = quem == null ? s.quem : quem + ", " + s.quem; }
                }
                if (quem != null) {
                    PendingIntent pe = PendingIntent.getService(AcessoId.this, 11, new Intent(AcessoId.this, AcessoId.class).setAction("ENCERRAR"), flags());
                    nm.notify(NOTIF, base("id_sessao").setContentTitle(quem + " está vendo esta tela")
                            .setContentText("Toque em Encerrar pra parar na hora.").setOngoing(true).setContentIntent(abrirApp())
                            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Encerrar", pe).build());
                } else {
                    nm.notify(NOTIF, notifPronto());
                }
            }
        });
    }

    // ---------------------------------------------------------------- ponto de encontro (PeerJS)
    private void laco() {
        long espera = 2000;
        while (rodando) {
            try {
                conectar();
                espera = 2000;
            } catch (Exception e) {
                estado = "Sem conexão com o ponto de encontro (tentando de novo)";
                atualizarNotif();
            }
            ws = null;
            try { Thread.sleep(espera); } catch (InterruptedException e) { /* */ }
            espera = Math.min(30000, espera * 2);
        }
    }

    private void conectar() throws Exception {
        final WS w = new WS(SINAL, "/peerjs?key=peerjs&id=" + PREFIXO + meuId(this) + "&token=" + Cripto.aleatorio(6) + "&version=1.5.4");
        w.tempoLimite(0);  // o PeerJS fica calado quando não tem pedido: silêncio não é queda
        ws = w;
        final boolean[] vivo = {true};
        Thread batida = new Thread(new Runnable() {
            public void run() {
                while (vivo[0]) {
                    try { Thread.sleep(5000); w.texto("{\"type\":\"HEARTBEAT\"}"); } catch (Exception e) { w.fechar(); return; }
                }
            }
        }, "cc-batida");
        batida.start();
        try {
            w.escutar(new WS.Ouvinte() {
                public void texto(final String s) {
                    h.post(new Runnable() { public void run() { try { doSinal(new JSONObject(s)); } catch (Exception e) { /* */ } } });
                }
                public void binario(byte[] b) { }
            });
        } finally {
            vivo[0] = false;
            w.fechar();
        }
    }

    void enviarSinal(String tipo, String destino, JSONObject payload) {
        WS w = ws;
        if (w == null) return;
        try {
            w.texto(new JSONObject().put("type", tipo).put("dst", destino).put("payload", payload).toString());
        } catch (Exception e) { /* caiu: o laço reconecta */ }
    }

    private void doSinal(JSONObject m) throws Exception {
        String t = m.optString("type"), origem = m.optString("src");
        JSONObject p = m.optJSONObject("payload");
        if (p == null) p = new JSONObject();
        JSONObject meta = p.optJSONObject("metadata");
        if (meta == null) meta = new JSONObject();
        JSONObject sdp = p.optJSONObject("sdp");
        if (t.equals("OPEN")) {
            estado = "Pronto: dá pra acessar pelo ID";
            atualizarNotif();
        } else if (t.equals("ID-TAKEN")) {
            WS w = ws;
            if (w != null) w.fechar();
        } else if (t.equals("OFFER") && meta.optString("t").equals("ping")) {
            JSONObject pong = new JSONObject().put("t", "pong").put("nome", nome(this)).put("versao", "android-" + VERSAO)
                    .put("so", "android").put("macs", new JSONArray()).put("acordador", true);
            enviarSinal("ANSWER", origem, new JSONObject().put("sdp", new JSONObject().put("type", "answer").put("sdp", "v=0\r\n"))
                    .put("type", "media").put("connectionId", p.optString("connectionId")).put("browser", "casaconectada").put("metadata", pong));
        } else if (t.equals("OFFER") && meta.optString("t").equals("acordar")) {
            acordarOutros(meta.optJSONArray("macs"));
        } else if (t.equals("OFFER") && meta.optString("t").equals("oferta") && sdp != null && !sdp.optString("sdp").isEmpty()) {
            if (fabrica == null) return;
            Sessao antiga = sessoes.get(origem);
            if (antiga != null) antiga.encerrar("reconectou");
            if (sessoes.size() >= 2) return;
            Sessao s = new Sessao(origem, meta.optString("sessao"), meta.optString("nome", "Alguém"), p.optString("connectionId"));
            synchronized (sessoes) { sessoes.put(origem, s); }
            s.comecar(sdp.optString("sdp"));
        } else if ((t.equals("LEAVE") || t.equals("EXPIRE")) && sessoes.containsKey(origem)) {
            Sessao s = sessoes.get(origem);
            if (s != null && !s.liberado) s.encerrar("saiu");
        }
    }

    /** Liga outro computador da casa pela rede (pacote mágico), se alguém pedir pelo app. */
    private void acordarOutros(final JSONArray macs) {
        long agora = System.currentTimeMillis();
        for (Iterator<Long> it = acordou.iterator(); it.hasNext(); ) if (agora - it.next() > 60000) it.remove();
        if (macs == null || acordou.size() >= 6) return;
        acordou.add(agora);
        new Thread(new Runnable() {
            public void run() {
                try {
                    DatagramSocket s = new DatagramSocket();
                    s.setBroadcast(true);
                    for (int i = 0; i < Math.min(4, macs.length()); i++) {
                        String mac = macs.optString(i).replace("-", ":").toLowerCase();
                        if (!mac.matches("([0-9a-f]{2}:){5}[0-9a-f]{2}")) continue;
                        byte[] m = Cripto.deHex(mac.replace(":", "")), pacote = new byte[102];
                        Arrays.fill(pacote, 0, 6, (byte) 0xff);
                        for (int k = 0; k < 16; k++) System.arraycopy(m, 0, pacote, 6 + k * 6, 6);
                        for (int vez = 0; vez < 3; vez++) {
                            for (int porta : new int[] {9, 7}) s.send(new DatagramPacket(pacote, pacote.length, InetAddress.getByName("255.255.255.255"), porta));
                        }
                    }
                    s.close();
                } catch (Exception e) { /* sem rede */ }
            }
        }).start();
    }

    // ---------------------------------------------------------------- captura da tela (uma só pra todas as sessões)
    DisplayMetrics medidasReais() {
        DisplayMetrics dm = new DisplayMetrics();
        ((WindowManager) getSystemService(WINDOW_SERVICE)).getDefaultDisplay().getRealMetrics(dm);
        return dm;
    }

    int[] tamanhoCaptura() {
        DisplayMetrics dm = medidasReais();
        float esc = Math.min(1f, maximo / (float) Math.max(dm.widthPixels, dm.heightPixels));
        return new int[] {Math.max(16, (int) (dm.widthPixels * esc)) / 2 * 2, Math.max(16, (int) (dm.heightPixels * esc)) / 2 * 2};
    }

    boolean capturando() { return capturador != null; }

    void iniciarCaptura(Intent dados) {
        pararCaptura();
        capturador = new ScreenCapturerAndroid(dados, new MediaProjection.Callback() {
            @Override public void onStop() {
                h.post(new Runnable() {
                    public void run() {
                        if (capturador == null) return;
                        capturador = null;
                        encerrarTodas("o celular parou de transmitir a tela");
                    }
                });
            }
        });
        texturas = SurfaceTextureHelper.create("cc-captura", egl.getEglBaseContext());
        capturador.initialize(texturas, getApplicationContext(), fonte.getCapturerObserver());
        int[] t = tamanhoCaptura();
        capW = t[0];
        capH = t[1];
        capturador.startCapture(capW, capH, 30);
    }

    void pararCaptura() {
        h.removeCallbacks(soltarCaptura);
        ScreenCapturerAndroid c = capturador;
        capturador = null;
        if (c != null) {
            try { c.stopCapture(); } catch (Exception e) { /* */ }
            try { c.dispose(); } catch (Exception e) { /* */ }
        }
        if (texturas != null) { try { texturas.dispose(); } catch (Exception e) { /* */ } texturas = null; }
    }

    /** Ninguém acessando por 3 minutos: para de transmitir (dá tempo de quem caiu voltar sem perguntar de novo). */
    final Runnable soltarCaptura = new Runnable() {
        public void run() {
            for (Sessao s : sessoes.values()) if (s.liberado) return;
            pararCaptura();
        }
    };

    /** Girou o celular (ou mudou a qualidade): a captura acompanha. */
    final Runnable vigiarGiro = new Runnable() {
        public void run() {
            try {
                if (capturador != null) {
                    int[] t = tamanhoCaptura();
                    if (t[0] != capW || t[1] != capH) {
                        capW = t[0];
                        capH = t[1];
                        capturador.changeCaptureFormat(capW, capH, 30);
                    }
                }
            } catch (Exception e) { /* */ }
            h.postDelayed(this, 1000);
        }
    };

    // ---------------------------------------------------------------- a pergunta pro dono
    void pedirAoDono(Sessao s, boolean soTransmitir) {
        pedindo = s;
        Intent i = new Intent(this, PedidoId.class).putExtra("quem", s.quem).putExtra("so_transmitir", soTransmitir)
                .putExtra("precisa_transmitir", !capturando()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(this, 12, i, flags());
        PendingIntent pr = PendingIntent.getService(this, 13, new Intent(this, AcessoId.class).setAction("RECUSAR"), flags());
        Notification.Builder b = base("id_pedido").setContentTitle(s.quem + " quer ver a tela deste aparelho")
                .setContentText(soTransmitir ? "Entrou com a senha. Toque pra deixar transmitir a tela." : "Toque pra decidir. Sem resposta em 45 segundos, não entra.")
                .setContentIntent(pi).setFullScreenIntent(pi, true).setAutoCancel(true)
                .setPriority(Notification.PRIORITY_MAX).setCategory(Notification.CATEGORY_CALL);
        if (!soTransmitir) b.addAction(android.R.drawable.ic_menu_close_clear_cancel, "Recusar", pr);
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(NOTIF_PEDIDO, b.build());
        try { startActivity(i); } catch (Exception e) { /* em segundo plano o Android pode não deixar: fica a notificação */ }
        final Sessao alvo = s;
        h.postDelayed(new Runnable() {
            public void run() { if (pedindo == alvo) respostaPedido(false, 0, null); }
        }, 45000);
    }

    /** Chamado pela tela da pergunta (ou pelo tempo acabando). dados = permissão de transmitir (ou null se já transmite). */
    void respostaPedido(final boolean aceitou, final int codigo, final Intent dados) {
        h.post(new Runnable() {
            public void run() {
                ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).cancel(NOTIF_PEDIDO);
                Sessao s = pedindo;
                pedindo = null;
                if (s == null || s.encerrada) return;
                if (!aceitou) {
                    s.mandar(new JSONObject2().p("t", "recusado").p("motivo", "Não aceitaram no aparelho.").o);
                    s.encerrar("recusado");
                    return;
                }
                try {
                    if (dados != null) iniciarCaptura(dados);
                    if (!capturando()) throw new Exception("sem permissão pra transmitir a tela");
                    s.liberar(s.comoEntrou);
                } catch (Exception e) {
                    s.mandar(new JSONObject2().p("t", "recusado").p("motivo", "O aparelho não deixou transmitir a tela: " + e.getMessage()).o);
                    s.encerrar("erro na captura");
                }
            }
        });
    }

    void encerrarTodas(String motivo) {
        ArrayList<Sessao> todas;
        synchronized (sessoes) { todas = new ArrayList<>(sessoes.values()); }
        for (Sessao s : todas) s.encerrar(motivo);
    }

    String novaFicha(JSONObject perm) {
        String f = Cripto.aleatorio(16);
        fichas.put(f, new Object[] {perm, 0L});
        return f;
    }

    JSONObject usarFicha(String f) {
        long agora = System.currentTimeMillis();
        for (Iterator<Object[]> it = fichas.values().iterator(); it.hasNext(); ) {
            long exp = (Long) it.next()[1];
            if (exp != 0 && exp < agora) it.remove();
        }
        Object[] v = f == null || f.length() != 32 ? null : fichas.remove(f);
        return v == null ? null : (JSONObject) v[0];
    }

    /** JSONObject que não reclama (pra montar mensagens numa linha). */
    static class JSONObject2 {
        final JSONObject o = new JSONObject();
        JSONObject2 p(String k, Object v) { try { o.put(k, v); } catch (Exception e) { /* */ } return this; }
    }

    // ---------------------------------------------------------------- área de transferência e arquivos
    String lerArea() {
        final String[] r = {""};
        final CountDownLatch pronto = new CountDownLatch(1);
        principal.post(new Runnable() {
            public void run() {
                try {
                    ClipData d = ((ClipboardManager) getSystemService(CLIPBOARD_SERVICE)).getPrimaryClip();
                    if (d != null && d.getItemCount() > 0) r[0] = String.valueOf(d.getItemAt(0).coerceToText(AcessoId.this));
                } catch (Exception e) { /* o Android 10+ não deixa ler em segundo plano */ }
                pronto.countDown();
            }
        });
        try { pronto.await(3, TimeUnit.SECONDS); } catch (InterruptedException e) { /* */ }
        return r[0];
    }

    boolean escreverArea(final String texto) {
        final boolean[] ok = {false};
        final CountDownLatch pronto = new CountDownLatch(1);
        principal.post(new Runnable() {
            public void run() {
                try { ((ClipboardManager) getSystemService(CLIPBOARD_SERVICE)).setPrimaryClip(ClipData.newPlainText("Casa Conectada", texto)); ok[0] = true; }
                catch (Exception e) { /* */ }
                pronto.countDown();
            }
        });
        try { pronto.await(3, TimeUnit.SECONDS); } catch (InterruptedException e) { /* */ }
        return ok[0];
    }

    OutputStream abrirArquivo(String nome, String[] caminho) throws Exception {
        nome = nome.replaceAll("[\\\\/:*?\"<>|\\x00-\\x1f]", "_");
        if (nome.isEmpty()) nome = "arquivo";
        if (Build.VERSION.SDK_INT >= 29) {
            ContentValues v = new ContentValues();
            v.put(MediaStore.MediaColumns.DISPLAY_NAME, nome);
            v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Casa Conectada");
            Uri u = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            caminho[0] = "Download/Casa Conectada/" + nome;
            return getContentResolver().openOutputStream(u);
        }
        File pasta = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "Casa Conectada");
        pasta.mkdirs();
        File f = new File(pasta, nome);
        caminho[0] = f.getAbsolutePath();
        return new FileOutputStream(f);
    }

    void mostrarMensagem(String quem, String texto) {
        principal.post(new Runnable() {
            final String q = quem, t = texto;
            public void run() {
                ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(NOTIF_CHAT, base("id_chat")
                        .setContentTitle("Mensagem de " + q).setContentText(t).setStyle(new Notification.BigTextStyle().bigText(t))
                        .setAutoCancel(true).setContentIntent(abrirApp()).build());
            }
        });
    }

    // ---------------------------------------------------------------- uma conexão com quem está acessando
    class Sessao implements PeerConnection.Observer {
        final String origem, sid, quem, conexao;
        PeerConnection pc;
        DataChannel dc;
        volatile boolean liberado = false, encerrada = false;
        boolean respondeu = false;
        String nonce = Cripto.aleatorio(16), ficha = "", comoEntrou = "";
        int errosSenha = 0;
        JSONObject perm;
        long inicio = System.currentTimeMillis();
        final HashMap<String, Object[]> arquivos = new HashMap<>();

        Sessao(String origem, String sid, String quem, String conexao) {
            this.origem = origem;
            this.sid = sid;
            this.quem = quem.isEmpty() ? "Alguém" : (quem.length() > 40 ? quem.substring(0, 40) : quem);
            this.conexao = conexao.isEmpty() ? "mc_" + sid : conexao;
            perm = new JSONObject2().p("controle", true).p("area", true).p("arquivos", true).p("som", false).p("bloquear", false).o;
        }

        void comecar(String sdpOferta) {
            List<PeerConnection.IceServer> ice = new ArrayList<>();
            ice.add(PeerConnection.IceServer.builder(Arrays.asList("stun:stun.l.google.com:19302", "stun:stun.cloudflare.com:3478")).createIceServer());
            PeerConnection.RTCConfiguration cfg = new PeerConnection.RTCConfiguration(ice);
            cfg.sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN;
            pc = fabrica.createPeerConnection(cfg, this);
            if (pc == null) { encerrar("erro no WebRTC"); return; }
            pc.setRemoteDescription(new Sdp() {
                @Override public void onSetSuccess() { h.post(new Runnable() { public void run() { responder(); } }); }
                @Override public void onSetFailure(String e) { encerrar("oferta estranha: " + e); }
            }, new SessionDescription(SessionDescription.Type.OFFER, sdpOferta));
        }

        void responder() {
            if (encerrada) return;
            for (RtpTransceiver t : pc.getTransceivers()) {
                if (t.getMediaType() == org.webrtc.MediaStreamTrack.MediaType.MEDIA_TYPE_VIDEO) {
                    t.getSender().setTrack(trilha, false);
                    t.setDirection(RtpTransceiver.RtpTransceiverDirection.SEND_ONLY);
                } else {
                    t.setDirection(RtpTransceiver.RtpTransceiverDirection.INACTIVE);
                }
            }
            pc.createAnswer(new Sdp() {
                @Override public void onCreateSuccess(final SessionDescription d) {
                    h.post(new Runnable() {
                        public void run() {
                            pc.setLocalDescription(new Sdp() {
                                @Override public void onSetSuccess() {
                                    h.post(new Runnable() { public void run() { if (pc.iceGatheringState() == PeerConnection.IceGatheringState.COMPLETE) mandarResposta(); } });
                                    h.postDelayed(new Runnable() { public void run() { mandarResposta(); } }, 3000);  // não espera pra sempre
                                }
                            }, d);
                        }
                    });
                }
                @Override public void onCreateFailure(String e) { encerrar("não deu pra responder: " + e); }
            }, new MediaConstraints());
            h.postDelayed(new Runnable() { public void run() { if (!liberado && dc == null) encerrar("não conectou"); } }, 60000);
        }

        void mandarResposta() {
            if (respondeu || encerrada || pc == null || pc.getLocalDescription() == null) return;
            respondeu = true;
            try {
                enviarSinal("ANSWER", origem, new JSONObject()
                        .put("sdp", new JSONObject().put("type", "answer").put("sdp", pc.getLocalDescription().description))
                        .put("type", "media").put("connectionId", conexao).put("browser", "casaconectada"));
            } catch (Exception e) { /* */ }
        }

        // --- PeerConnection.Observer (chega em outro fio: passa pro nosso)
        @Override public void onIceGatheringChange(PeerConnection.IceGatheringState s) {
            if (s == PeerConnection.IceGatheringState.COMPLETE) h.post(new Runnable() { public void run() { mandarResposta(); } });
        }
        @Override public void onConnectionChange(final PeerConnection.PeerConnectionState s) {
            if (s == PeerConnection.PeerConnectionState.FAILED || s == PeerConnection.PeerConnectionState.CLOSED) {
                h.post(new Runnable() { public void run() { encerrar("a conexão caiu"); } });
            }
        }
        @Override public void onDataChannel(final DataChannel canal) {
            h.post(new Runnable() {
                public void run() {
                    dc = canal;
                    canal.registerObserver(new DataChannel.Observer() {
                        public void onBufferedAmountChange(long l) { }
                        public void onStateChange() {
                            if (canal.state() == DataChannel.State.OPEN) h.post(new Runnable() { public void run() { mandarOi(); } });
                        }
                        public void onMessage(DataChannel.Buffer b) {
                            final byte[] dados = new byte[b.data.remaining()];
                            b.data.get(dados);
                            final boolean bin = b.binary;
                            h.post(new Runnable() { public void run() { mensagem(dados, bin); } });
                        }
                    });
                    if (canal.state() == DataChannel.State.OPEN) mandarOi();
                }
            });
        }
        @Override public void onSignalingChange(PeerConnection.SignalingState s) { }
        @Override public void onIceConnectionChange(PeerConnection.IceConnectionState s) { }
        @Override public void onIceConnectionReceivingChange(boolean b) { }
        @Override public void onIceCandidate(IceCandidate c) { }
        @Override public void onIceCandidatesRemoved(IceCandidate[] c) { }
        @Override public void onAddStream(MediaStream m) { }
        @Override public void onRemoveStream(MediaStream m) { }
        @Override public void onRenegotiationNeeded() { }
        @Override public void onAddTrack(RtpReceiver r, MediaStream[] m) { }

        boolean disseOi = false;

        void mandarOi() {
            if (disseOi) return;
            disseOi = true;
            DisplayMetrics dm = medidasReais();
            JSONArray mon = new JSONArray();
            mon.put(new JSONObject2().p("n", 0).p("x", 0).p("y", 0).p("w", dm.widthPixels).p("h", dm.heightPixels).p("principal", true).o);
            JSONArray rec = new JSONArray();
            rec.put("chat");
            rec.put("ficha");
            mandar(new JSONObject2().p("t", "oi").p("nonce", nonce).p("nome", nome(AcessoId.this)).p("so", "android")
                    .p("tv", (getResources().getConfiguration().uiMode & Configuration.UI_MODE_TYPE_MASK) == Configuration.UI_MODE_TYPE_TELEVISION)
                    .p("pede_senha", !prefs.getString("chave", "").isEmpty()).p("monitores", mon).p("versao", "android-" + VERSAO)
                    .p("macs", new JSONArray()).p("recursos", rec).p("controle_ligado", Toques.ativo()).o);
        }

        void mandar(JSONObject o) {
            DataChannel c = dc;
            if (c == null || c.state() != DataChannel.State.OPEN) return;
            try { c.send(new DataChannel.Buffer(ByteBuffer.wrap(o.toString().getBytes(UTF8)), false)); } catch (Exception e) { /* */ }
        }

        void mensagem(byte[] dados, boolean bin) {
            if (encerrada) return;
            if (bin) {
                if (liberado && perm.optBoolean("arquivos") && dados.length > 8) {
                    Object[] f = arquivos.get(Cripto.hex(Arrays.copyOfRange(dados, 0, 8)));
                    if (f != null) { try { ((OutputStream) f[0]).write(dados, 8, dados.length - 8); } catch (Exception e) { arquivos.values().remove(f); } }
                }
                return;
            }
            JSONObject m;
            try { m = new JSONObject(new String(dados, UTF8)); } catch (Exception e) { return; }
            String t = m.optString("t");
            if (t.equals("entrar")) { entrar(m); return; }
            if (!liberado) return;
            try {
                if (t.equals("eventos")) {
                    if (!perm.optBoolean("controle")) return;
                    Toques toques = Toques.eu;
                    if (toques == null) { mandar(new JSONObject2().p("t", "aviso").p("texto", "O controle está desligado no aparelho (Acessibilidade): dá pra ver, mas não mexer.").o); return; }
                    DisplayMetrics dm = medidasReais();
                    toques.executar(traduzir(m.optJSONArray("eventos")), dm.widthPixels, dm.heightPixels);
                } else if (t.equals("qualidade")) {
                    String q = m.optString("q");
                    maximo = q.equals("fluida") ? 720 : q.equals("rapida") ? 960 : q.equals("alta") ? 1920 : 1280;
                } else if (t.equals("copiar")) {
                    mandar(new JSONObject2().p("t", "area").p("texto", perm.optBoolean("area") ? lerArea() : "").o);
                } else if (t.equals("colar")) {
                    boolean ok = perm.optBoolean("area") && escreverArea(m.optString("texto"));
                    if (ok && m.optBoolean("e_colar") && Toques.eu != null) Toques.eu.colar();
                    mandar(new JSONObject2().p("t", "colado").p("ok", ok).p("e_colar", m.optBoolean("e_colar")).o);
                } else if (t.equals("arquivo")) {
                    if (!perm.optBoolean("arquivos")) return;
                    String[] caminho = {""};
                    OutputStream os = abrirArquivo(m.optString("nome", "arquivo"), caminho);
                    arquivos.put(m.optString("id"), new Object[] {os, caminho[0]});
                } else if (t.equals("arquivo_fim")) {
                    Object[] f = arquivos.remove(m.optString("id"));
                    if (f != null) ((OutputStream) f[0]).close();
                    mandar(new JSONObject2().p("t", "arquivo_ok").p("id", m.optString("id")).p("ok", f != null).p("caminho", f != null ? f[1] : "").o);
                } else if (t.equals("chat")) {
                    String texto = m.optString("texto");
                    if (!texto.isEmpty()) mostrarMensagem(quem, texto.length() > 2000 ? texto.substring(0, 2000) : texto);
                } else if (t.equals("lista") || t.equals("baixar") || t.equals("energia")) {
                    mandar(new JSONObject2().p("t", "negado").p("texto", "Isso ainda não dá no Android.").o);
                } else if (t.equals("sair")) {
                    encerrar("quem acessava saiu");
                }
            } catch (Exception e) { /* mensagem estranha: ignora */ }
        }

        /** Os comandos do app de acessar viram toques e botões do Android. */
        JSONArray traduzir(JSONArray lista) {
            JSONArray saida = new JSONArray();
            if (lista == null) return saida;
            for (int i = 0; i < Math.min(80, lista.length()); i++) {
                JSONObject e = lista.optJSONObject(i);
                if (e == null) continue;
                String t = e.optString("t");
                if (t.equals("mouse") && e.optInt("b", 0) != 0) {  // botão direito = Voltar
                    if (e.optInt("b") == 2 && e.optString("a").equals("down")) saida.put(new JSONObject2().p("t", "tecla").p("k", "BACK").o);
                    continue;
                }
                if (t.equals("atalho")) {
                    String n = e.optString("nome"), k = n.equals("voltar") || n.equals("esc") ? "BACK" : n.equals("inicio") || n.equals("win") || n.equals("win_d") ? "HOME"
                            : n.equals("recentes") || n.equals("alt_tab") || n.equals("win_tab") ? "APP_SWITCH" : n.equals("notificacoes") ? "NOTIFICATION"
                            : n.equals("ligar_desligar") ? "POWER" : n.equals("volume_mais") ? "VOLUME_UP" : n.equals("volume_menos") ? "VOLUME_DOWN"
                            : n.equals("play_pausa") ? "MEDIA_PLAY_PAUSE" : n.equals("ctrl_v") ? "COLAR" : "";
                    if (k.equals("COLAR")) { if (Toques.eu != null) Toques.eu.colar(); }
                    else if (!k.isEmpty()) saida.put(new JSONObject2().p("t", "tecla").p("k", k).o);
                    continue;
                }
                saida.put(e);
            }
            return saida;
        }

        void entrar(JSONObject m) {
            if (liberado) { mandar(new JSONObject2().p("t", "liberado").p("permissoes", perm).o); return; }
            JSONObject guardada = usarFicha(m.optString("ficha"));
            if (guardada != null && capturando()) { perm = guardada; liberar("voltou depois de cair"); return; }
            String chave = prefs.getString("chave", ""), prova = m.optString("prova");
            if (!chave.isEmpty() && !prova.isEmpty()) {
                boolean certa;
                try { certa = Cripto.iguais(Cripto.provar(chave, nonce), prova); } catch (Exception e) { certa = false; }
                if (certa) {
                    comoEntrou = "com a senha";
                    if (capturando()) liberar(comoEntrou);
                    else { mandar(new JSONObject2().p("t", "esperando").p("texto", "Esperando o aparelho deixar transmitir a tela...").o); pedirAoDono(this, true); }
                    return;
                }
                errosSenha++;
                if (errosSenha >= 3) { mandar(new JSONObject2().p("t", "recusado").p("motivo", "Senha errada 3 vezes.").o); encerrar("senha errada"); return; }
                nonce = Cripto.aleatorio(16);
                final String novo = nonce;
                h.postDelayed(new Runnable() { public void run() { mandar(new JSONObject2().p("t", "senha_errada").p("nonce", novo).o); } }, 1500L * errosSenha);
                return;
            }
            if (pedindo != null && pedindo != this) { mandar(new JSONObject2().p("t", "recusado").p("motivo", "O aparelho já está respondendo outro pedido.").o); encerrar("ocupado"); return; }
            comoEntrou = "aceito no aparelho";
            mandar(new JSONObject2().p("t", "esperando").p("texto", "Esperando aceitarem no aparelho...").o);
            if (pedindo != this) pedirAoDono(this, false);
        }

        void liberar(String como) {
            historia(AcessoId.this, quem + " entrou (" + como + ")");
            liberado = true;
            comoEntrou = como;
            inicio = System.currentTimeMillis();
            h.removeCallbacks(soltarCaptura);
            ficha = novaFicha(perm);
            DisplayMetrics dm = medidasReais();
            JSONArray mon = new JSONArray();
            mon.put(new JSONObject2().p("n", 0).p("x", 0).p("y", 0).p("w", dm.widthPixels).p("h", dm.heightPixels).p("principal", true).o);
            mandar(new JSONObject2().p("t", "liberado").p("monitores", mon).p("permissoes", perm).p("ficha", ficha).o);
            if (!Toques.ativo()) mandar(new JSONObject2().p("t", "aviso").p("texto", "O controle está desligado no aparelho (Acessibilidade): dá pra ver, mas não mexer.").o);
            atualizarNotif();
        }

        void encerrar(String motivo) {
            if (encerrada) return;
            encerrada = true;
            if (liberado) historia(AcessoId.this, quem + " saiu (" + motivo + ")");
            mandar(new JSONObject2().p("t", "fim").p("motivo", motivo).o);
            if (pedindo == this) {
                pedindo = null;
                ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).cancel(NOTIF_PEDIDO);
            }
            for (Object[] f : arquivos.values()) { try { ((OutputStream) f[0]).close(); } catch (Exception e) { /* */ } }
            arquivos.clear();
            final PeerConnection p = pc;
            final DataChannel c = dc;
            pc = null;
            dc = null;
            h.post(new Runnable() {
                public void run() {
                    try { if (c != null) { c.unregisterObserver(); c.close(); c.dispose(); } } catch (Exception e) { /* */ }
                    try { if (p != null) { p.close(); p.dispose(); } } catch (Exception e) { /* */ }
                }
            });
            if (!ficha.isEmpty()) {
                boolean manter = motivo.equals("a conexão caiu") || motivo.equals("reconectou");
                if (manter && fichas.containsKey(ficha)) fichas.get(ficha)[1] = System.currentTimeMillis() + 180000;
                else fichas.remove(ficha);
            }
            synchronized (sessoes) { if (sessoes.get(origem) == this) sessoes.remove(origem); }
            boolean alguem = false;
            for (Sessao s : sessoes.values()) if (s.liberado) alguem = true;
            if (!alguem) {
                h.removeCallbacks(soltarCaptura);
                if (motivo.equals("a conexão caiu") || motivo.equals("reconectou")) h.postDelayed(soltarCaptura, 180000);
                else pararCaptura();
            }
            atualizarNotif();
        }
    }

    /** SdpObserver com tudo vazio (cada uso só escreve o que precisa). */
    static class Sdp implements SdpObserver {
        public void onCreateSuccess(SessionDescription d) { }
        public void onSetSuccess() { }
        public void onCreateFailure(String e) { }
        public void onSetFailure(String e) { }
    }
}
