# Casa Conectada Acesso (o nosso AnyDesk)

- **Pra ser acessado (Windows):** baixe o `CasaConectadaAcesso.exe` em
  [Releases](https://github.com/joaovitor6002/casa-conectada/releases/latest) e abra. Ele mostra um ID de 9 números.
- **Pra acessar (iPhone, Android, Windows, Mac):** abra https://joaovitor6002.github.io/casa-conectada/acesso/,
  digite o ID e, se tiver, a senha. No celular dá pra instalar como app (Adicionar à Tela de Início).

Como funciona: os dois aparelhos se acham por um "ponto de encontro" gratuito (servidor PeerJS) e depois o vídeo
e os comandos vão **direto** de um pro outro (WebRTC, criptografado). Sem senha, o computador sempre pergunta
na tela antes de deixar entrar, e mostra uma barra com **Encerrar** enquanto alguém está acessando.
A senha nunca passa pela internet: os dois lados fazem a mesma conta (PBKDF2 + HMAC) com um número que muda a cada vez.

## O que tem

- **Programa do Windows:** abas Início (ID, acessar outro aparelho, quem está acessando agora), Catálogo de endereços,
  Histórico, Configurações (Geral, Segurança, Tela, Arquivos, Conexão) e Sobre. Fica perto do relógio do Windows
  quando a janela fecha. "Iniciar junto com o Windows" começa **desligado**.
- **Na hora de aceitar** dá pra escolher o que a pessoa pode fazer: controlar mouse e teclado, copiar e colar,
  mandar arquivos, bloquear o PC. Dá pra mudar durante o acesso também (e encerrar).
- **Chat** entre os dois lados.
- **App de acessar:** Início com recentes (com fotinha da tela), Favoritos, Ajustes; durante o acesso: Ações,
  Teclado, Exibição (qualidade, monitor), Copiar/colar, Arquivos, Chat, Foto, Gravar, Tela cheia, Encerrar.

A janela do programa é uma página servida só no próprio computador (127.0.0.1), protegida por uma chave que muda
a cada vez que o programa abre.

Rodar pelo código: `pip install aiortc pystray pillow` e `python acesso-pc/acesso.py`.
