package com.casaconectada.acesso;

import android.Manifest;
import android.app.Activity;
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
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Tela do app: endereço do servidor, código do site e as permissões. */
public class Principal extends Activity {
    private TextView status, controle, idStatus, idTexto;
    private Button idBotao;
    private EditText servidor, codigo;
    private final Handler h = new Handler();
    private final Runnable atualizar = new Runnable() {
        public void run() { mostrar(); h.postDelayed(this, 1000); }
    };

    private TextView texto(LinearLayout l, String s, float tam) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(tam);
        t.setPadding(0, dp(6), 0, dp(6));
        l.addView(t);
        return t;
    }

    private int dp(int v) { return (int) (v * getResources().getDisplayMetrics().density); }

    private Button botao(LinearLayout l, String s, View.OnClickListener ao) {
        Button b = new Button(this);
        b.setText(s);
        b.setOnClickListener(ao);
        l.addView(b);
        return b;
    }

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        final SharedPreferences p = Conexao.config(this);
        ScrollView sv = new ScrollView(this);
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(dp(20), dp(20), dp(20), dp(20));
        sv.addView(l);
        TextView titulo = texto(l, "Casa Conectada Acesso", 24);
        titulo.setTypeface(null, android.graphics.Typeface.BOLD);
        // ---- acesso pelo ID, de qualquer lugar (igual ao programa do Windows)
        final SharedPreferences pid = AcessoId.config(this);
        TextView sub = texto(l, "Acesso pelo ID (de qualquer lugar)", 18);
        sub.setTypeface(null, android.graphics.Typeface.BOLD);
        texto(l, "Passe este ID pra quem vai acessar. A pessoa abre o app de acessar (no iPhone, PC ou outro Android) e digita o número.", 14);
        idTexto = texto(l, "ID: " + AcessoId.idBonito(AcessoId.meuId(this)), 30);
        idTexto.setTypeface(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD);
        idStatus = texto(l, "", 15);
        idStatus.setTextColor(Color.parseColor("#1f6f5c"));
        idBotao = botao(l, "", new View.OnClickListener() {
            public void onClick(View v) {
                if (pid.getBoolean("ligado", false)) AcessoId.desligar(Principal.this); else AcessoId.ligar(Principal.this);
                mostrar();
            }
        });
        texto(l, "Nome deste aparelho (a pessoa vê):", 14);
        final EditText nomeId = new EditText(this);
        nomeId.setText(pid.getString("nome", ""));
        nomeId.setHint(AcessoId.nome(this));
        l.addView(nomeId);
        botao(l, "Salvar nome", new View.OnClickListener() {
            public void onClick(View v) { pid.edit().putString("nome", nomeId.getText().toString().trim()).apply(); status.setText("Nome salvo."); }
        });
        texto(l, "Senha (opcional): com ela, quem souber entra sem você aceitar no app. O Android ainda pede pra tocar em \"Começar agora\" na primeira vez (a transmissão fica ligada até o acesso acabar).", 14);
        final EditText senhaId = new EditText(this);
        senhaId.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        senhaId.setHint(pid.getString("chave", "").isEmpty() ? "Sem senha: sempre pergunta" : "Senha salva (digite outra pra trocar)");
        l.addView(senhaId);
        botao(l, "Salvar senha", new View.OnClickListener() {
            public void onClick(View v) {
                final String s = senhaId.getText().toString();
                if (s.length() < 6) { status.setText("Use pelo menos 6 letras ou números."); return; }
                senhaId.setText("");
                status.setText("Salvando a senha...");
                new Thread(new Runnable() {
                    public void run() {
                        try {
                            pid.edit().putString("chave", Cripto.derivarChave(s, AcessoId.meuId(Principal.this))).apply();
                            h.post(new Runnable() { public void run() { status.setText("Senha salva."); senhaId.setHint("Senha salva (digite outra pra trocar)"); } });
                        } catch (Exception e) { h.post(new Runnable() { public void run() { status.setText("Não deu pra salvar a senha."); } }); }
                    }
                }).start();
            }
        });
        botao(l, "Apagar senha (sempre perguntar)", new View.OnClickListener() {
            public void onClick(View v) { pid.edit().remove("chave").apply(); senhaId.setHint("Sem senha: sempre pergunta"); status.setText("Senha apagada."); }
        });
        TextView sub2 = texto(l, "Pelo site da Casa Conectada (rede de casa)", 18);
        sub2.setTypeface(null, android.graphics.Typeface.BOLD);
        sub2.setPadding(0, dp(24), 0, dp(6));
        texto(l, "Deixa ver e controlar a tela deste celular pelo site da Casa Conectada. Toda vez que alguém pedir, você vê quem é e decide.", 15);
        status = texto(l, "", 15);
        status.setTextColor(Color.parseColor("#1f6f5c"));
        texto(l, "Endereço do servidor (aparece no site, em Remoto > Adicionar aparelho):", 14);
        servidor = new EditText(this);
        servidor.setHint("192.168.0.4:5000");
        servidor.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        servidor.setText(p.getString("servidor", ""));
        l.addView(servidor);
        texto(l, "Código de 6 números (só na primeira vez):", 14);
        codigo = new EditText(this);
        codigo.setHint("123456");
        codigo.setInputType(InputType.TYPE_CLASS_NUMBER);
        l.addView(codigo);
        botao(l, "Conectar", new View.OnClickListener() {
            public void onClick(View v) {
                String srv = servidor.getText().toString().trim();
                String cod = codigo.getText().toString().replaceAll("\\D", "");
                SharedPreferences.Editor e = p.edit().putString("servidor", srv);
                if (!cod.isEmpty()) e.putString("codigo", cod).remove("token").remove("id");
                e.apply();
                codigo.setText("");
                Conexao.iniciar(Principal.this);
                startService(new Intent(Principal.this, Conexao.class).setAction("RECONECTAR"));
            }
        });
        controle = texto(l, "", 15);
        botao(l, "Ativar controle (Acessibilidade)", new View.OnClickListener() {
            public void onClick(View v) { startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)); }
        });
        texto(l, "Sem o controle, quem você autorizar só consegue VER a tela. Pra poder tocar e digitar, ligue \"Casa Conectada (controle remoto)\" em Acessibilidade.", 13);
        if (Build.VERSION.SDK_INT >= 23) {
            botao(l, "Não deixar o celular fechar o app", new View.OnClickListener() {
                public void onClick(View v) {
                    PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
                    if (pm.isIgnoringBatteryOptimizations(getPackageName())) { status.setText("Já está liberado: o celular não fecha o app."); return; }
                    try {
                        startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName())));
                    } catch (Exception e) { startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)); }
                }
            });
        }
        botao(l, "Desconectar deste servidor", new View.OnClickListener() {
            public void onClick(View v) {
                p.edit().clear().apply();
                stopService(new Intent(Principal.this, Conexao.class));
                servidor.setText("");
            }
        });
        texto(l, "Os arquivos mandados pelo site vão pra pasta Download/Casa Conectada.", 13);
        setContentView(sv);
        if (Build.VERSION.SDK_INT >= 23 && Build.VERSION.SDK_INT <= 28
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.WRITE_EXTERNAL_STORAGE}, 1);
        }
        if (!p.getString("servidor", "").isEmpty()) Conexao.iniciar(this);
        if (!pid.contains("ligado")) AcessoId.ligar(this);  // primeira vez: já fica pronto pelo ID
        else if (pid.getBoolean("ligado", false) && AcessoId.eu == null) AcessoId.ligar(this);
    }

    private void mostrar() {
        boolean ligado = AcessoId.config(this).getBoolean("ligado", false);
        idStatus.setText(ligado ? AcessoId.estado : "Desligado: ninguém acessa pelo ID.");
        idBotao.setText(ligado ? "Desligar o acesso pelo ID" : "Ligar o acesso pelo ID");
        String est = Conexao.eu != null ? Conexao.estado : (Conexao.config(this).getString("servidor", "").isEmpty() ? "Ainda não conectado." : "Desligado.");
        status.setText(est);
        controle.setText(Toques.ativo() ? "Controle: ligado (dá pra tocar e digitar pelo site)." : "Controle: desligado (só ver a tela).");
    }

    @Override protected void onResume() { super.onResume(); h.post(atualizar); }
    @Override protected void onPause() { h.removeCallbacks(atualizar); super.onPause(); }
}
