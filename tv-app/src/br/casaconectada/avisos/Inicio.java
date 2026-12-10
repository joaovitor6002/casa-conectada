package br.casaconectada.avisos;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/** Abre, guarda a chave que o servidor manda, liga o serviço e fecha (não tem tela). */
public class Inicio extends Activity {
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        String token = getIntent().getStringExtra("token");
        if (token != null && token.length() >= 16) {
            getSharedPreferences("casa", MODE_PRIVATE).edit().putString("token", token).apply();
        }
        startService(new Intent(this, Servico.class));
        finish();
    }
}
