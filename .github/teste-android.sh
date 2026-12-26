#!/bin/bash
# Instala o app num Android de mentira, abre, passeia pelas abas e reclama se ele fechar sozinho.
set -e
P=com.casaconectada.acesso
adb install -r docs/acesso/CasaConectadaAcesso.apk
adb logcat -c
adb shell monkey -p $P -c android.intent.category.LAUNCHER 1 >/dev/null
sleep 14
adb exec-out screencap -p > foto-android-1.png
T=$(adb shell wm size | grep -o '[0-9]*x[0-9]*' | tail -1); L=${T%x*}; A=${T#*x}
adb shell input tap $((L*5/6)) $((A*93/100)); sleep 3
adb exec-out screencap -p > foto-android-2.png
adb logcat -d > log.txt
if grep -A12 "FATAL EXCEPTION" log.txt | grep -q "$P"; then grep -A25 "FATAL EXCEPTION" log.txt | head -40; exit 1; fi
adb shell pidof $P || { echo "o app fechou sozinho"; tail -40 log.txt; exit 1; }
echo "ANDROID OK"
