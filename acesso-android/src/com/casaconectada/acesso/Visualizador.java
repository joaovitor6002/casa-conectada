package com.casaconectada.acesso;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/** Ver e controlar outro aparelho dentro do próprio app (sem abrir o navegador). */
public class Visualizador extends Activity {
    private WebView web;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= 21) getWindow().setStatusBarColor(Color.parseColor("#0B1226"));
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0B1226"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);  // a tela do outro aparelho começa sozinha
        s.setUserAgentString(s.getUserAgentString() + " CasaConectadaApp");
        web.setWebChromeClient(new WebChromeClient() {
            @Override public android.graphics.Bitmap getDefaultVideoPoster() {  // sem o "play" cinza gigante enquanto a imagem não chega
                return android.graphics.Bitmap.createBitmap(1, 1, android.graphics.Bitmap.Config.ARGB_8888);
            }
            @Override public void onPermissionRequest(PermissionRequest r) {
                // só a página do Acesso pede, e só pro som/microfone do chat de voz, se um dia tiver
                if (r.getOrigin() != null && r.getOrigin().toString().startsWith("https://joaovitor6002.github.io")) r.grant(r.getResources());
                else r.deny();
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, String url) {
                if (url.startsWith(Principal.SITE)) return false;
                try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); } catch (Exception e) { /* */ }
                return true;
            }
        });
        web.setDownloadListener(new DownloadListener() {
            public void onDownloadStart(String url, String ua, String cd, String tipo, long tam) {
                if (url.startsWith("http")) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); } catch (Exception e) { /* */ }
                }
            }
        });
        web.addJavascriptInterface(new Ponte(), "CasaApp");  // só a página do Acesso é carregada aqui (veja acima)
        setContentView(web);
        String id = getIntent().getStringExtra("id");
        web.loadUrl(Principal.SITE + (id != null && id.matches("\\d{9}") ? "#id=" + id : ""));
    }

    /** A página do Acesso avisa o app: guardar o aparelho na lista da tela inicial, e fechar quando a sessão acaba. */
    class Ponte {
        @JavascriptInterface public void sessao(String id, String nome, String foto) { Aparelhos.sessao(Visualizador.this, id, nome, foto); }
        @JavascriptInterface public void fechar() { runOnUiThread(new Runnable() { public void run() { finish(); } }); }
    }

    @Override public void onWindowFocusChanged(boolean foco) {
        super.onWindowFocusChanged(foco);
        if (foco && Build.VERSION.SDK_INT >= 19) {  // tela cheia de verdade: some a barra de cima e a de baixo
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        }
    }

    @Override public void onBackPressed() {
        if (web.canGoBack()) web.goBack(); else super.onBackPressed();
    }

    @Override protected void onDestroy() {
        web.loadUrl("about:blank");  // encerra a conexão com o outro aparelho
        web.destroy();
        super.onDestroy();
    }
}
