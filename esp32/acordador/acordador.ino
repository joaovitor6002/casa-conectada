// Casa Conectada Acordador para ESP32
// Fica ligado 24h na tomada (gasta quase nada) e liga os computadores da casa pela rede (Wake-on-LAN)
// quando você aperta "Ligar" no app Casa Conectada Acesso. Não vê tela nem mexe em nada.
//
// Instalação: https://joaovitor6002.github.io/casa-conectada/acordador/ (pelo Chrome ou Edge, com o ESP32 no USB).
// A própria página pede o nome e a senha do Wi-Fi (protocolo Improv) e já coloca o acordador nos seus Favoritos.

#include <WiFi.h>
#include <WiFiUdp.h>
#include <Preferences.h>
#include <WebSocketsClient.h>
#include <ArduinoJson.h>
#include <ImprovWiFiLibrary.h>
#include <mbedtls/base64.h>

#define VERSAO "1.0"
#define LED 2

const char* SINAL_HOST = "0.peerjs.com";
const char* APP_URL = "https://joaovitor6002.github.io/casa-conectada/acesso/";

Preferences prefs;
WebSocketsClient ws;
WiFiUDP udp;
ImprovWiFi improv(&Serial);

String idAparelho;   // 9 números, sempre o mesmo pra este ESP32
String nome = "Acordador ESP32";
String meuMac;
String linkFavorito;
unsigned long ultimoBatimento = 0, ultimoSinal = 0, ultimaTentativaWifi = 0;
int sinaisNoMinuto = 0;
unsigned long inicioMinuto = 0;

String gerarId() {
  uint64_t mac = ESP.getEfuseMac();
  uint32_t n = 100000000UL + (uint32_t)((mac ^ (mac >> 24)) % 900000000ULL);
  return String(n);
}

String base64Url(const String& texto) {
  size_t tam = 0;
  unsigned char saida[700];
  if (mbedtls_base64_encode(saida, sizeof(saida) - 1, &tam, (const unsigned char*)texto.c_str(), texto.length()) != 0) return "";
  saida[tam] = 0;
  String r = String((char*)saida);
  r.replace("+", "-");
  r.replace("/", "_");
  r.replace("=", "");
  return r;
}

void piscar(int vezes) {
  for (int i = 0; i < vezes; i++) {
    digitalWrite(LED, HIGH);
    delay(80);
    digitalWrite(LED, LOW);
    delay(80);
  }
}

bool macValido(const String& m, uint8_t* bytes) {
  String s = m;
  s.replace(":", "");
  s.replace("-", "");
  if (s.length() != 12) return false;
  for (int i = 0; i < 6; i++) {
    char* fim;
    String par = s.substring(i * 2, i * 2 + 2);
    bytes[i] = (uint8_t)strtol(par.c_str(), &fim, 16);
    if (*fim != 0) return false;
  }
  return true;
}

void mandarPacoteMagico(const uint8_t* mac) {
  uint8_t pacote[102];
  memset(pacote, 0xFF, 6);
  for (int i = 0; i < 16; i++) memcpy(pacote + 6 + i * 6, mac, 6);
  IPAddress broadcastRede = WiFi.localIP() | ~WiFi.subnetMask();
  for (int vez = 0; vez < 3; vez++) {
    const IPAddress destinos[2] = {IPAddress(255, 255, 255, 255), broadcastRede};
    for (int d = 0; d < 2; d++) {
      for (int porta : {9, 7}) {
        udp.beginPacket(destinos[d], porta);
        udp.write(pacote, sizeof(pacote));
        udp.endPacket();
      }
    }
    delay(30);
  }
}

bool podeMandar() {  // no máximo 10 pedidos de ligar por minuto
  if (millis() - inicioMinuto > 60000) {
    inicioMinuto = millis();
    sinaisNoMinuto = 0;
  }
  return ++sinaisNoMinuto <= 10;
}

void responderPing(const String& origem, const String& conexao) {
  JsonDocument r;
  r["type"] = "ANSWER";
  r["dst"] = origem;
  JsonObject p = r["payload"].to<JsonObject>();
  p["sdp"]["type"] = "answer";
  p["sdp"]["sdp"] = "v=0\r\n";
  p["type"] = "media";
  p["browser"] = "casaconectada";
  p["connectionId"] = conexao.substring(0, 40);
  JsonObject m = p["metadata"].to<JsonObject>();
  m["t"] = "pong";
  m["nome"] = nome;
  m["versao"] = "acordador-esp32-" VERSAO;
  m["so"] = "esp32";
  m["acordador"] = true;
  m["so_acordador"] = true;
  m["macs"].to<JsonArray>().add(meuMac);
  String txt;
  serializeJson(r, txt);
  ws.sendTXT(txt);
}

void aoMensagem(uint8_t* dados, size_t tam) {
  JsonDocument m;
  if (deserializeJson(m, dados, tam)) return;
  String tipo = m["type"] | "";
  if (tipo == "OPEN") {
    Serial.printf("Pronto. ID: %s %s %s\n", idAparelho.substring(0, 3).c_str(), idAparelho.substring(3, 6).c_str(), idAparelho.substring(6).c_str());
    piscar(2);
    return;
  }
  if (tipo != "OFFER") return;
  String origem = m["src"] | "";
  JsonObject p = m["payload"];
  String t = p["metadata"]["t"] | "";
  if (t == "ping") {
    responderPing(origem, p["connectionId"] | "");
  } else if (t == "acordar" && podeMandar()) {
    JsonArray macs = p["metadata"]["macs"];
    int n = 0;
    for (JsonVariant v : macs) {
      uint8_t mac[6];
      if (n < 4 && macValido(v.as<String>(), mac)) {
        mandarPacoteMagico(mac);
        Serial.printf("Sinal de ligar pra %s\n", v.as<const char*>());
        n++;
      }
    }
    if (n) piscar(4);
  }
}

void aoEventoWs(WStype_t tipo, uint8_t* dados, size_t tam) {
  if (tipo == WStype_TEXT) aoMensagem(dados, tam);
  else if (tipo == WStype_CONNECTED) Serial.println("Conectado no ponto de encontro");
  else if (tipo == WStype_DISCONNECTED) Serial.println("Sem conexão com o ponto de encontro, tentando de novo...");
}

void ligarPontoDeEncontro() {
  char token[13];
  snprintf(token, sizeof(token), "%08lx%04x", (unsigned long)esp_random(), (unsigned)(esp_random() & 0xFFFF));
  String caminho = "/peerjs?key=peerjs&id=cc-" + idAparelho + "&token=" + token + "&version=1.5.4";
  ws.beginSSL(SINAL_HOST, 443, caminho.c_str());
  ws.onEvent(aoEventoWs);
  ws.setReconnectInterval(5000);
}

bool conectarWifi(const char* ssid, const char* senha) {
  WiFi.mode(WIFI_STA);
  WiFi.setHostname("casa-acordador");
  WiFi.begin(ssid, senha);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
  return WiFi.status() == WL_CONNECTED;
}

void aoReceberWifi(const char* ssid, const char* senha) {  // chamado pela página de instalação (Improv)
  prefs.putString("ssid", ssid);
  prefs.putString("senha", senha);
  ligarPontoDeEncontro();
}

bool conectarImprov(const char* ssid, const char* senha) { return conectarWifi(ssid, senha); }

void setup() {
  pinMode(LED, OUTPUT);
  Serial.begin(115200);
  prefs.begin("acordador", false);
  idAparelho = prefs.getString("id", "");
  if (idAparelho.length() != 9) {
    idAparelho = gerarId();
    prefs.putString("id", idAparelho);
  }
  WiFi.mode(WIFI_STA);
  meuMac = WiFi.macAddress();
  String fav = "[{\"i\":\"" + idAparelho + "\",\"n\":\"" + nome + "\",\"m\":[]}]";
  linkFavorito = String(APP_URL) + "#fav=" + base64Url(fav);

  improv.setDeviceInfo(ImprovTypes::ChipFamily::CF_ESP32, "Casa Conectada Acordador", VERSAO, nome.c_str(), linkFavorito.c_str());
  improv.setCustomConnectWiFi(conectarImprov);
  improv.onImprovConnected(aoReceberWifi);

  Serial.printf("\nCasa Conectada Acordador %s - ID %s\n", VERSAO, idAparelho.c_str());
  String ssid = prefs.getString("ssid", "");
  if (ssid.length() && conectarWifi(ssid.c_str(), prefs.getString("senha", "").c_str())) {
    Serial.printf("Wi-Fi ok: %s\n", WiFi.localIP().toString().c_str());
    ligarPontoDeEncontro();
  } else {
    Serial.println("Sem Wi-Fi configurado: use a página de instalação pra configurar.");
  }
}

void loop() {
  improv.handleSerial();
  if (WiFi.status() == WL_CONNECTED) {
    ws.loop();
    if (millis() - ultimoBatimento > 5000) {
      ultimoBatimento = millis();
      ws.sendTXT("{\"type\":\"HEARTBEAT\"}");
    }
  } else if (prefs.getString("ssid", "").length() && millis() - ultimaTentativaWifi > 15000) {
    ultimaTentativaWifi = millis();
    WiFi.reconnect();  // a internet caiu: tenta voltar sozinho
  }
  delay(5);
}
