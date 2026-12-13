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

/** A pergunta do acesso pelo ID: quem quer ver, e o dono decide. Depois o Android pergunta se pode transmitir a tela. */
public class PedidoId extends Activity {
    private boolean respondeu = false;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true); }
        else getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        setFinishOnTouchOutside(false);
        if (AcessoId.eu == null) { finish(); return; }
        String quem = getIntent().getStringExtra("quem");
        boolean soTransmitir = getIntent().getBooleanExtra("so_transmitir", false);
        final boolean precisaTransmitir = getIntent().getBooleanExtra("precisa_transmitir", true);
        if (soTransmitir) {  // entrou com a senha: só falta o Android deixar transmitir
            respondeu = true;
            pedirTransmissao();
            return;
        }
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
        t.setText(quem + " quer ver" + (Toques.ativo() ? " e controlar" : "") + " a tela deste aparelho pelo Casa Conectada Acesso.\n\n"
                + (precisaTransmitir ? "Se você permitir, o Android ainda vai perguntar se pode transmitir a tela: toque em \"Começar agora\". " : "")
                + "Enquanto a pessoa estiver vendo, fica uma notificação com o botão Encerrar.");
        t.setTextSize(16);
        t.setPadding(0, pad / 2, 0, pad);
        l.addView(t);
        LinearLayout botoes = new LinearLayout(this);
        botoes.setGravity(Gravity.END);
        Button nao = new Button(this);
        nao.setText("Recusar");
        nao.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { respondeu = true; responder(false, 0, null); finish(); }
        });
        Button sim = new Button(this);
        sim.setText("Permitir");
        sim.setTextColor(Color.parseColor("#1f6f5c"));
        sim.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                respondeu = true;
                if (precisaTransmitir) pedirTransmissao();
                else { responder(true, 0, null); finish(); }
            }
        });
        botoes.addView(nao);
        botoes.addView(sim);
        l.addView(botoes);
        setContentView(l);
        sim.requestFocus();  // na TV, o controle já começa no Permitir
    }

    private void pedirTransmissao() {
        MediaProjectionManager mpm = (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
        startActivityForResult(mpm.createScreenCaptureIntent(), 8);
    }

    private void responder(boolean ok, int codigo, Intent dados) {
        AcessoId a = AcessoId.eu;
        if (a != null) a.respostaPedido(ok, codigo, dados);
    }

    @Override protected void onActivityResult(int pedido, int resultado, Intent dados) {
        if (resultado == RESULT_OK && dados != null) responder(true, resultado, dados);
        else responder(false, 0, null);
        finish();
    }

    @Override public void onBackPressed() {
        if (!respondeu) responder(false, 0, null);
        respondeu = true;
        super.onBackPressed();
    }
}
