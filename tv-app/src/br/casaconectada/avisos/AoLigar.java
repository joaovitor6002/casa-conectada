package br.casaconectada.avisos;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Liga o serviço de avisos quando a TV liga. */
public class AoLigar extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        c.startService(new Intent(c, Servico.class));
    }
}
