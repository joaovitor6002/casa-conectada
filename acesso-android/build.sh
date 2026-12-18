#!/bin/bash
# Monta o casa-acesso.apk (precisa do JDK, das build-tools e do android.jar da plataforma 34).
# Baixa (uma vez, conferindo o SHA-1 publicado) o WebRTC pra Android (io.github.webrtc-sdk, licença BSD)
# e o d8 do Google (com.android.tools:r8) pra converter as classes.
set -e
cd "$(dirname "$0")"
JAR=${ANDROID_JAR:-/tmp/sdk/p34/android-34/android.jar}
BT=/usr/lib/android-sdk/build-tools/29.0.3
WEBRTC_V=150.7871.10
R8_V=8.13.25
mkdir -p libs

baixar() {  # baixar <url> <arquivo>: baixa e confere o .sha1 que o repositório publica
  [ -f "$2" ] && return 0
  curl -sfL -o "$2.tmp" "$1"
  curl -sfL -o "$2.sha1" "$1.sha1"
  echo "$(cut -c1-40 "$2.sha1")  $2.tmp" | sha1sum -c --quiet
  mv "$2.tmp" "$2"
}
baixar "https://maven-central.storage-download.googleapis.com/maven2/io/github/webrtc-sdk/android/$WEBRTC_V/android-$WEBRTC_V.aar" libs/webrtc.aar
baixar "https://dl.google.com/android/maven2/com/android/tools/r8/$R8_V/r8-$R8_V.jar" libs/r8.jar

rm -rf out && mkdir -p out/classes out/gen out/webrtc out/dex out/apk
unzip -q -o libs/webrtc.aar classes.jar 'jni/arm64-v8a/*' 'jni/armeabi-v7a/*' -d out/webrtc
aapt2 compile --dir res -o out/res.zip
aapt2 link -I "$JAR" --manifest AndroidManifest.xml -o out/base.apk --java out/gen out/res.zip --auto-add-overlay -A assets
javac --release 8 -nowarn -Xlint:none -classpath "$JAR:out/webrtc/classes.jar" -d out/classes $(find src out/gen -name "*.java") 2>&1 \
  | grep -v "^Picked up\|^warning\|^Note:\|^[0-9]* warning" || true
[ -f out/classes/com/casaconectada/acesso/AcessoId.class ] || { echo "ERRO: não compilou"; exit 1; }
java -cp libs/r8.jar com.android.tools.r8.D8 --release --min-api 21 --lib "$JAR" --output out/dex \
  $(find out/classes -name '*.class') out/webrtc/classes.jar 2>&1 | grep -v "^Picked up\|Missing class\|^Warning" || true
(cd out/dex && zip -q ../base.apk classes*.dex)
mkdir -p out/apk/lib && cp -r out/webrtc/jni/* out/apk/lib/
(cd out/apk && zip -q -r ../base.apk lib)
$BT/zipalign -p -f 4 out/base.apk out/alinhado.apk
[ -f chave.jks ] || keytool -genkeypair -keystore chave.jks -storepass casaconectada -keypass casaconectada -alias casa -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Casa Conectada" 2>&1 | grep -v Picked
$BT/apksigner sign --ks chave.jks --ks-pass pass:casaconectada --key-pass pass:casaconectada --out casa-acesso.apk out/alinhado.apk 2>&1 | grep -v Picked || true
$BT/apksigner verify casa-acesso.apk 2>&1 | grep -v Picked || true
ls -la casa-acesso.apk
