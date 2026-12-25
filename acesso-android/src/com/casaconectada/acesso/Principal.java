package com.casaconectada.acesso;

import android.Manifest;
import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.View;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Tela do app, com o mesmo visual do programa do Windows (abas Início, Histórico e Ajustes).
 * A tela é uma página (assets/app.html); as ações passam pela ponte "App" abaixo.
 */
public class Principal extends Activity {
    static final String SITE = "https://joaovitor6002.github.io/casa-conectada/acesso/";
    private WebView web;
    private final Handler h = new Handler();

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        Window w = getWindow();
        if (Build.VERSION.SDK_INT >= 21) { w.setStatusBarColor(Color.parseColor("#0B1226")); w.setNavigationBarColor(Color.parseColor("#0B1226")); }
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0B1226"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, String url) {
                if (url.startsWith("file:")) return false;
                abrir(url);  // links de fora abrem no navegador
                return true;
            }
        });
        web.addJavascriptInterface(new Ponte(), "App");
        web.loadUrl("file:///android_asset/app.html");
        setContentView(web);

        final SharedPreferences p = Conexao.config(this), pid = AcessoId.config(this);
        if (Build.VERSION.SDK_INT >= 23 && Build.VERSION.SDK_INT <= 28
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.WRITE_EXTERNAL_STORAGE}, 1);
        }
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {"android.permission.POST_NOTIFICATIONS"}, 2);
        }
        if (!p.getString("servidor", "").isEmpty()) Conexao.iniciar(this);
        if (!pid.contains("ligado")) AcessoId.ligar(this);  // primeira vez: já fica pronto pelo ID
        else if (pid.getBoolean("ligado", false) && AcessoId.eu == null) AcessoId.ligar(this);
    }

    @Override public void onBackPressed() {
        web.evaluateJavascript("voltar()", null);
    }

    void abrir(String url) {
        try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); } catch (Exception e) { /* sem navegador */ }
    }

    void responder(final String funcao, final String json) {
        h.post(new Runnable() { public void run() { web.evaluateJavascript(funcao + "(" + JSONObject.quote(json) + ")", null); } });
    }

    int versaoCode() {
        try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionCode; } catch (Exception e) { return 0; }
    }

    String versaoNome() {
        try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Exception e) { return "?"; }
    }

    /** O que a página pode pedir. Só a própria página do app (arquivo dentro do APK) é carregada aqui. */
    class Ponte {
        @JavascriptInterface public String estado() {
            try {
                SharedPreferences pid = AcessoId.config(Principal.this), p = Conexao.config(Principal.this);
                boolean ligado = pid.getBoolean("ligado", false);
                boolean bateria = true;
                if (Build.VERSION.SDK_INT >= 23) bateria = ((PowerManager) getSystemService(POWER_SERVICE)).isIgnoringBatteryOptimizations(getPackageName());
                String srv = p.getString("servidor", "");
                return new JSONObject()
                    .put("id", AcessoId.meuId(Principal.this))
                    .put("idBonito", AcessoId.idBonito(AcessoId.meuId(Principal.this)))
                    .put("nome", pid.getString("nome", ""))
                    .put("nomePadrao", AcessoId.nome(Principal.this))
                    .put("ligado", ligado)
                    .put("estadoId", ligado ? AcessoId.estado : "Desligado: ninguém acessa pelo ID.")
                    .put("temSenha", !pid.getString("chave", "").isEmpty())
                    .put("servidor", srv)
                    .put("estadoSite", Conexao.eu != null ? Conexao.estado : (srv.isEmpty() ? "Ainda não conectado." : "Desligado."))
                    .put("controle", Toques.ativo())
                    .put("bateria", bateria)
                    .put("versao", versaoNome())
                    .put("versaoCode", versaoCode())
                    .put("historico", new JSONArray(pid.getString("historico", "[]")))
                    .toString();
            } catch (Exception e) { return "{}"; }
        }

        @JavascriptInterface public void ligarId(boolean sim) {
            if (sim) AcessoId.ligar(Principal.this); else AcessoId.desligar(Principal.this);
        }

        @JavascriptInterface public void salvarNome(String nome) {
            AcessoId.config(Principal.this).edit().putString("nome", nome.trim()).apply();
        }

        @JavascriptInterface public void salvarSenha(final String senha) {
            new Thread(new Runnable() {
                public void run() {
                    try {
                        AcessoId.config(Principal.this).edit().putString("chave", Cripto.derivarChave(senha, AcessoId.meuId(Principal.this))).apply();
                        AcessoId.historia(Principal.this, "Senha de acesso criada/trocada");
                        responder("senhaSalva", "ok");
                    } catch (Exception e) { responder("senhaSalva", "erro"); }
                }
            }).start();
        }

        @JavascriptInterface public void apagarSenha() {
            AcessoId.config(Principal.this).edit().remove("chave").apply();
            AcessoId.historia(Principal.this, "Senha de acesso apagada");
        }

        @JavascriptInterface public void conectarSite(String srv, String cod) {
            cod = cod.replaceAll("\\D", "");
            SharedPreferences.Editor e = Conexao.config(Principal.this).edit().putString("servidor", srv.trim());
            if (!cod.isEmpty()) e.putString("codigo", cod).remove("token").remove("id");
            e.apply();
            Conexao.iniciar(Principal.this);
            startService(new Intent(Principal.this, Conexao.class).setAction("RECONECTAR"));
        }

        @JavascriptInterface public void desconectarSite() {
            Conexao.config(Principal.this).edit().clear().apply();
            stopService(new Intent(Principal.this, Conexao.class));
        }

        @JavascriptInterface public void abrirAcessibilidade() {
            startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
        }

        @JavascriptInterface public void liberarBateria() {
            if (Build.VERSION.SDK_INT < 23) return;
            try {
                startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName())));
            } catch (Exception e) { startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)); }
        }

        @JavascriptInterface public void copiar(String texto) {
            ((ClipboardManager) getSystemService(CLIPBOARD_SERVICE)).setPrimaryClip(ClipData.newPlainText("ID", texto));
        }

        @JavascriptInterface public void compartilhar(String texto) {
            Intent i = new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, texto);
            startActivity(Intent.createChooser(i, "Mandar o ID"));
        }

        @JavascriptInterface public void abrirAcesso(String id) {
            startActivity(new Intent(Principal.this, Visualizador.class).putExtra("id", id));
        }

        @JavascriptInterface public void sair() { finish(); }

        @JavascriptInterface public String aparelhos() { return Aparelhos.paraTela(Principal.this); }
        @JavascriptInterface public void favoritar(String id, boolean sim) { Aparelhos.favoritar(Principal.this, id, sim); }
        @JavascriptInterface public void renomearAparelho(String id, String nome) { Aparelhos.renomear(Principal.this, id, nome); }
        @JavascriptInterface public void tirarAparelho(String id) { Aparelhos.tirar(Principal.this, id); }
        @JavascriptInterface public void abrirNavegador() { abrir(SITE); }

        /** Procura versão nova do app (arquivo versao-android.txt na página do Acesso: "código nome"). */
        @JavascriptInterface public void procurarAtualizacao() {
            new Thread(new Runnable() {
                public void run() {
                    try {
                        HttpURLConnection c = (HttpURLConnection) new URL(SITE + "versao-android.txt?t=" + System.currentTimeMillis()).openConnection();
                        c.setConnectTimeout(8000);
                        c.setReadTimeout(8000);
                        InputStream in = c.getInputStream();
                        byte[] buf = new byte[200];
                        int n = in.read(buf);
                        in.close();
                        String[] partes = new String(buf, 0, Math.max(n, 0), "UTF-8").trim().split("\\s+");
                        int codigo = Integer.parseInt(partes[0]);
                        String nome = partes.length > 1 ? partes[1] : String.valueOf(codigo);
                        responder("resultadoAtualizacao", new JSONObject().put("nova", codigo > versaoCode()).put("nome", nome).toString());
                    } catch (Exception e) {
                        responder("resultadoAtualizacao", "{\"erro\":true}");
                    }
                }
            }).start();
        }

        /** Baixa a versão nova dentro do app e já abre o instalador (o Android pede um toque em "Instalar"). */
        @JavascriptInterface public void baixarAtualizacao() {
            try {
                final android.app.DownloadManager dm = (android.app.DownloadManager) getSystemService(DOWNLOAD_SERVICE);
                java.io.File destino = new java.io.File(getExternalFilesDir(null), "CasaConectadaAcesso.apk");
                if (destino.exists()) destino.delete();
                android.app.DownloadManager.Request r = new android.app.DownloadManager.Request(Uri.parse(SITE + "CasaConectadaAcesso.apk?t=" + System.currentTimeMillis()))
                    .setTitle("Casa Conectada Acesso (versão nova)")
                    .setMimeType("application/vnd.android.package-archive")
                    .setDestinationUri(Uri.fromFile(destino))
                    .setNotificationVisibility(android.app.DownloadManager.Request.VISIBILITY_VISIBLE);
                final long id = dm.enqueue(r);
                responder("progressoAtualizacao", "Baixando a versão nova...");
                registerReceiver(new android.content.BroadcastReceiver() {
                    @Override public void onReceive(android.content.Context c, Intent i) {
                        if (i.getLongExtra(android.app.DownloadManager.EXTRA_DOWNLOAD_ID, -1) != id) return;
                        try { unregisterReceiver(this); } catch (Exception e) { /* */ }
                        Uri arq = dm.getUriForDownloadedFile(id);
                        if (arq == null) { responder("progressoAtualizacao", "Não deu pra baixar. Tente de novo."); abrir(SITE + "CasaConectadaAcesso.apk"); return; }
                        responder("progressoAtualizacao", "Baixado! Toque em Instalar.");
                        Intent inst = new Intent(Build.VERSION.SDK_INT >= 24 ? Intent.ACTION_INSTALL_PACKAGE : Intent.ACTION_VIEW)
                            .setDataAndType(arq, "application/vnd.android.package-archive")
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                        try { startActivity(inst); } catch (Exception e) { abrir(SITE + "CasaConectadaAcesso.apk"); }
                    }
                }, new android.content.IntentFilter(android.app.DownloadManager.ACTION_DOWNLOAD_COMPLETE));
            } catch (Exception e) {
                abrir(SITE + "CasaConectadaAcesso.apk");  // sem o gerenciador de downloads: pelo navegador
            }
        }
    }
}
