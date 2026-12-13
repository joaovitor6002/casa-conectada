# Casa Conectada Acesso (Android)

App que deixa ver e controlar a tela do celular (ou da TV Android) de dois jeitos:

1. **Pelo ID, de qualquer lugar** (desde a 2.0): igual ao programa do Windows. O app mostra um ID de 9 números;
   quem vai acessar abre https://joaovitor6002.github.io/casa-conectada/acesso/ e digita o ID. A imagem vai direto
   entre os aparelhos (WebRTC, com a biblioteca `io.github.webrtc-sdk:android`, licença BSD). Dá pra criar uma senha
   (aí não precisa aceitar no app), mas o Android sempre pede pra tocar em "Começar agora" pra transmitir a tela
   (a transmissão fica ligada até o acesso acabar, e mais 3 minutos se a conexão só cair).
   Na TV aparece no menu de apps (leanback). Baixar: https://joaovitor6002.github.io/casa-conectada/acesso/CasaConectadaAcesso.apk
2. **Pelo site da Casa Conectada** (aba **Remoto**), na rede de casa.

- A tela é transmitida com o recurso oficial do Android (MediaProjection) e o chip de vídeo do celular (H.264).
- Os toques usam um serviço de acessibilidade que o dono do celular liga uma vez.
- **Toda vez** que alguém pede pra ver, o celular mostra quem é e o dono decide (e o Android ainda pergunta "Começar agora").
- Enquanto alguém está vendo, fica uma notificação com o botão **Encerrar**.

Montar: `./build.sh` (precisa do JDK, das build-tools e do `android.jar` da plataforma 34; ele baixa o WebRTC e o d8 conferindo o SHA-1). A chave de assinatura não vai pro GitHub.
