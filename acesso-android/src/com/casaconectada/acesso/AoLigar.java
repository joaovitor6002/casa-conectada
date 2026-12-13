package com.casaconectada.acesso;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

/** Celular ligou (ou o app atualizou): volta a ficar pronto pra acesso, se já estava configurado. */
public class AoLigar extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent i) {
        SharedPreferences p = Conexao.config(c);
        if (!p.getString("servidor", "").isEmpty() && (!p.getString("token", "").isEmpty() || !p.getString("codigo", "").isEmpty())) {
            try { Conexao.iniciar(c); } catch (Exception e) { /* */ }
        }
        if (AcessoId.config(c).getBoolean("ligado", false)) {
            try { AcessoId.ligar(c); } catch (Exception e) { /* */ }
        }
    }
}
