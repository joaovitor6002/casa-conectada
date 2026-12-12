# Casa Conectada Acesso (o nosso AnyDesk)

- **Pra ser acessado (Windows):** baixe o `CasaConectadaAcesso.exe` em
  [Releases](https://github.com/joaovitor6002/casa-conectada/releases/latest) e abra. Ele mostra um ID de 9 números.
- **Pra acessar (iPhone, Android, Windows, Mac):** abra https://joaovitor6002.github.io/casa-conectada/acesso/,
  digite o ID e, se tiver, a senha. No celular dá pra instalar como app (Adicionar à Tela de Início).

Como funciona: os dois aparelhos se acham por um "ponto de encontro" gratuito (servidor PeerJS) e depois o vídeo
e os comandos vão **direto** de um pro outro (WebRTC, criptografado). Sem senha, o computador sempre pergunta
na tela antes de deixar entrar, e mostra uma barra com **Encerrar** enquanto alguém está acessando.
A senha nunca passa pela internet: os dois lados fazem a mesma conta (PBKDF2 + HMAC) com um número que muda a cada vez.

Rodar pelo código: `pip install aiortc` e `python acesso-pc/acesso.py`.
