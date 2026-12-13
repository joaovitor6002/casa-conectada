package com.casaconectada.acesso;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.security.SecureRandom;
import javax.net.ssl.SSLSocketFactory;
import android.util.Base64;

/** WebSocket bem simples (RFC 6455) pra conversar com o servidor da casa. */
public class WS {
    public interface Ouvinte {
        void texto(String s);
        void binario(byte[] b);
    }

    private final Socket sock;
    private final InputStream in;
    private final OutputStream out;
    private final SecureRandom aleatorio = new SecureRandom();
    private volatile boolean fechada = false;

    public WS(String endereco) throws IOException { this(endereco, "/api/agente"); }

    /** caminho: o que vai depois do endereço (ex.: /peerjs?key=...). */
    public WS(String endereco, String caminho) throws IOException {
        String url = endereco.trim();
        boolean seguro = url.startsWith("https://");
        if (url.contains("://")) url = url.substring(url.indexOf("://") + 3);
        int barra = url.indexOf('/');
        if (barra >= 0) url = url.substring(0, barra);
        String host = url;
        int porta = seguro ? 443 : 80;
        int dois = url.lastIndexOf(':');
        if (dois > 0) {
            host = url.substring(0, dois);
            porta = Integer.parseInt(url.substring(dois + 1));
        }
        Socket s;
        if (seguro) {
            Socket plano = new Socket();
            plano.connect(new InetSocketAddress(host, porta), 10000);
            s = ((SSLSocketFactory) SSLSocketFactory.getDefault()).createSocket(plano, host, porta, true);
            ((javax.net.ssl.SSLSocket) s).startHandshake();
        } else {
            s = new Socket();
            s.connect(new InetSocketAddress(host, porta), 10000);
        }
        s.setTcpNoDelay(true);
        s.setSoTimeout(20000);
        sock = s;
        in = s.getInputStream();
        out = s.getOutputStream();
        byte[] k = new byte[16];
        aleatorio.nextBytes(k);
        String chave = Base64.encodeToString(k, Base64.NO_WRAP);
        String pedido = "GET " + caminho + " HTTP/1.1\r\nHost: " + url + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                + "Sec-WebSocket-Key: " + chave + "\r\nSec-WebSocket-Version: 13\r\nUser-Agent: CasaConectada-Android/1.0\r\n\r\n";
        out.write(pedido.getBytes("UTF-8"));
        out.flush();
        StringBuilder cab = new StringBuilder();
        while (!cab.toString().endsWith("\r\n\r\n")) {
            int c = in.read();
            if (c < 0) throw new IOException("o servidor fechou a conexão");
            cab.append((char) c);
            if (cab.length() > 16384) throw new IOException("resposta estranha");
        }
        String primeira = cab.toString().split("\r\n")[0];
        if (!primeira.contains(" 101 ")) throw new IOException("o servidor não aceitou: " + primeira);
    }

    public void tempoLimite(int ms) throws IOException { sock.setSoTimeout(ms); }

    private int ler() throws IOException {
        int c = in.read();
        if (c < 0) throw new IOException("a conexão fechou");
        return c;
    }

    private byte[] lerN(int n) throws IOException {
        byte[] b = new byte[n];
        int lido = 0;
        while (lido < n) {
            int r = in.read(b, lido, n - lido);
            if (r < 0) throw new IOException("a conexão fechou");
            lido += r;
        }
        return b;
    }

    /** Fica lendo até a conexão cair. */
    public void escutar(Ouvinte ouvinte) throws IOException {
        ByteArrayOutputStream partes = new ByteArrayOutputStream();
        int tipo = 0;
        while (!fechada) {
            int b1 = ler(), b2 = ler();
            boolean fim = (b1 & 0x80) != 0;
            int op = b1 & 0x0F;
            long n = b2 & 0x7F;
            if (n == 126) n = ((long) ler() << 8) | ler();
            else if (n == 127) {
                n = 0;
                for (int i = 0; i < 8; i++) n = (n << 8) | ler();
            }
            if (n > 64L * 1024 * 1024) throw new IOException("mensagem grande demais");
            byte[] mascara = (b2 & 0x80) != 0 ? lerN(4) : null;
            byte[] dados = lerN((int) n);
            if (mascara != null) for (int i = 0; i < dados.length; i++) dados[i] ^= mascara[i & 3];
            if (op == 8) { fechar(); throw new IOException("o servidor fechou"); }
            if (op == 9) { enviar(10, dados); continue; }
            if (op == 10) continue;
            if (op == 1 || op == 2) { tipo = op; partes.reset(); }
            partes.write(dados);
            if (fim && tipo != 0) {
                byte[] tudo = partes.toByteArray();
                if (tipo == 1) ouvinte.texto(new String(tudo, "UTF-8"));
                else ouvinte.binario(tudo);
                tipo = 0;
            }
        }
    }

    public synchronized void enviar(int op, byte[] dados) throws IOException {
        if (fechada) throw new IOException("conexão fechada");
        int n = dados.length;
        ByteArrayOutputStream cab = new ByteArrayOutputStream(14);
        cab.write(0x80 | op);
        if (n < 126) cab.write(0x80 | n);
        else if (n < 65536) { cab.write(0x80 | 126); cab.write(n >> 8); cab.write(n & 0xFF); }
        else { cab.write(0x80 | 127); for (int i = 7; i >= 0; i--) cab.write((int) (((long) n >> (8 * i)) & 0xFF)); }
        byte[] m = new byte[4];
        aleatorio.nextBytes(m);
        cab.write(m, 0, 4);
        byte[] mascarado = new byte[n];
        for (int i = 0; i < n; i++) mascarado[i] = (byte) (dados[i] ^ m[i & 3]);
        out.write(cab.toByteArray());
        out.write(mascarado);
        out.flush();
    }

    public void texto(String s) throws IOException { enviar(1, s.getBytes("UTF-8")); }

    public void binario(byte[] b) throws IOException { enviar(2, b); }

    public void ping() throws IOException { enviar(9, new byte[] {'o', 'i'}); }

    public void fechar() {
        if (fechada) return;
        try { enviar(8, new byte[0]); } catch (Exception e) { /* já caiu */ }
        fechada = true;
        try { sock.close(); } catch (Exception e) { /* */ }
    }
}
