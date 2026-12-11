package com.casaconectada.acesso;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.media.projection.MediaProjectionManager;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** A pergunta na tela do celular: quem quer ver, e o dono decide. */
public class Permissao extends Activity {
    private boolean respondeu = false;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true); }
        else getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        setFinishOnTouchOutside(false);
        Conexao c = Conexao.eu;
        String quem = c != null ? c.quemPede() : "";
        if (quem.isEmpty()) quem = getIntent().getStringExtra("quem");
        if (c == null || c.pedido == null) { finish(); return; }
        int pad = (int) (22 * getResources().getDisplayMetrics().density);
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(pad, pad, pad, pad);
        TextView titulo = new TextView(this);
        titulo.setText("Acesso remoto");
        titulo.setTextSize(20);
        titulo.setTypeface(null, android.graphics.Typeface.BOLD);
        l.addView(titulo);
        TextView t = new TextView(this);
        t.setText(quem + " quer ver" + (Toques.ativo() ? " e controlar" : "") + " a tela deste celular pelo Casa Conectada.\n\n"
                + "Se você permitir, o Android ainda vai perguntar se pode transmitir a tela: toque em \"Começar agora\". "
                + "Enquanto a pessoa estiver vendo, fica uma notificação com o botão Encerrar.");
        t.setTextSize(16);
        t.setPadding(0, pad / 2, 0, pad);
        l.addView(t);
        LinearLayout botoes = new LinearLayout(this);
        botoes.setGravity(Gravity.END);
        Button nao = new Button(this);
        nao.setText("Recusar");
        nao.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { respondeu = true; Conexao e = Conexao.eu; if (e != null) e.recusar("O dono do celular recusou."); finish(); }
        });
        Button sim = new Button(this);
        sim.setText("Permitir");
        sim.setTextColor(Color.parseColor("#1f6f5c"));
        sim.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                respondeu = true;
                MediaProjectionManager mpm = (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
                startActivityForResult(mpm.createScreenCaptureIntent(), 7);
            }
        });
        botoes.addView(nao);
        botoes.addView(sim);
        l.addView(botoes);
        setContentView(l);
    }

    @Override protected void onActivityResult(int pedido, int resultado, Intent dados) {
        Conexao c = Conexao.eu;
        if (c != null) {
            if (resultado == RESULT_OK && dados != null) c.consentido(resultado, dados);
            else c.recusar("O dono do celular não deixou transmitir a tela.");
        }
        finish();
    }

    @Override public void onBackPressed() {
        respondeu = true;
        Conexao c = Conexao.eu;
        if (c != null) c.recusar("O dono do celular recusou.");
        super.onBackPressed();
    }
}
