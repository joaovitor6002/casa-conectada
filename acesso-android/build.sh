#!/bin/bash
# Monta o casa-acesso.apk (precisa do android.jar da plataforma 34, do JDK e das build-tools).
set -e
cd "$(dirname "$0")"
JAR=${ANDROID_JAR:-/tmp/sdk/p34/android-34/android.jar}
BT=/usr/lib/android-sdk/build-tools/29.0.3
rm -rf out && mkdir -p out/classes out/gen
aapt2 compile --dir res -o out/res.zip
aapt2 link -I "$JAR" --manifest AndroidManifest.xml -o out/base.apk --java out/gen out/res.zip --auto-add-overlay
javac --release 8 -nowarn -classpath "$JAR" -d out/classes $(find src out/gen -name "*.java") 2>&1 | grep -v "^Picked up\|warning\|^Note:" || true
dalvik-exchange --dex --output=out/classes.dex out/classes
(cd out && zip -q -j base.apk classes.dex)
$BT/zipalign -f 4 out/base.apk out/alinhado.apk
[ -f chave.jks ] || keytool -genkeypair -keystore chave.jks -storepass casaconectada -keypass casaconectada -alias casa -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Casa Conectada" 2>&1 | grep -v Picked
$BT/apksigner sign --ks chave.jks --ks-pass pass:casaconectada --key-pass pass:casaconectada --out casa-acesso.apk out/alinhado.apk 2>&1 | grep -v Picked || true
$BT/apksigner verify casa-acesso.apk 2>&1 | grep -v Picked && ls -la casa-acesso.apk
