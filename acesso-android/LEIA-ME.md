# Casa Conectada Acesso (Android)

App que deixa ver e controlar a tela do celular pelo site da Casa Conectada (aba **Remoto**).

- A tela é transmitida com o recurso oficial do Android (MediaProjection) e o chip de vídeo do celular (H.264).
- Os toques usam um serviço de acessibilidade que o dono do celular liga uma vez.
- **Toda vez** que alguém pede pra ver, o celular mostra quem é e o dono decide (e o Android ainda pergunta "Começar agora").
- Enquanto alguém está vendo, fica uma notificação com o botão **Encerrar**.

Montar: `./build.sh` (precisa do JDK, das build-tools e do `android.jar` da plataforma 34). A chave de assinatura não vai pro GitHub.
