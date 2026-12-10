# Casa Conectada Avisos (app da TV)

App pequeno para Android TV / Google TV que mostra os avisos da Casa Conectada num cartão no canto da tela,
por cima de qualquer app (YouTube, Netflix...), sem pausar o vídeo.

- Escuta `POST /aviso` na porta 7979 (JSON: `token`, `titulo`, `mensagem`, `segundos`).
- Só aceita pedidos com o token que o servidor da casa entrega na instalação.
- O servidor instala pelo ADB (Mais → aparelho → Controle → "Instalar nesta TV") e libera a permissão
  de aparecer por cima (`appops set br.casaconectada.avisos SYSTEM_ALERT_WINDOW allow`).

Para compilar (Debian/Ubuntu): `apt install android-sdk-build-tools android-sdk-platform-23 apksigner dalvik-exchange`
e `bash build.sh`. A chave de assinatura (`chave.jks`) não vai para o GitHub.
