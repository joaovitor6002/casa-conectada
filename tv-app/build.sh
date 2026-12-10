#!/bin/bash
set -e
SDK=/usr/lib/android-sdk; JAR=$SDK/platforms/android-23/android.jar; BT=$SDK/build-tools/29.0.3
rm -rf out && mkdir -p out/classes out/gen
$BT/aapt package -f -m -J out/gen -M AndroidManifest.xml -S res -I $JAR
javac --release 8 -nowarn -classpath $JAR -d out/classes $(find src out/gen -name "*.java") 2>&1 | grep -v "^Picked up\|warning" || true
dalvik-exchange --dex --output=out/classes.dex out/classes
$BT/aapt package -f -M AndroidManifest.xml -S res -I $JAR -F out/base.apk
(cd out && $BT/aapt add base.apk classes.dex >/dev/null)
$BT/zipalign -f 4 out/base.apk out/alinhado.apk
[ -f chave.jks ] || keytool -genkeypair -keystore chave.jks -storepass casaconectada -keypass casaconectada -alias casa -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Casa Conectada" 2>&1 | grep -v Picked
$BT/apksigner sign --ks chave.jks --ks-pass pass:casaconectada --key-pass pass:casaconectada --out tv-avisos.apk out/alinhado.apk 2>&1 | grep -v Picked || true
$BT/apksigner verify tv-avisos.apk 2>&1 | grep -v Picked && ls -la tv-avisos.apk
