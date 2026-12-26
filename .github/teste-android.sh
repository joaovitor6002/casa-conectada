#!/bin/bash
# Instala o app num Android de mentira, abre, passeia pelas abas e reclama se ele fechar sozinho.
set -e
P=com.casaconectada.acesso
sleep 30  # o Android recém-ligado ainda está arrumando os aplicativos dele
adb install -r docs/acesso/CasaConectadaAcesso.apk
adb logcat -c
A=$(adb shell cmd package resolve-activity --brief $P | tail -1 | tr -d '\r')
for i in 1 2 3; do
  adb shell am start -W -n "$A" || true
  sleep 12
  adb shell pidof $P && break
done
adb exec-out screencap -p > foto-android-1.png
T=$(adb shell wm size | grep -o '[0-9]*x[0-9]*' | tail -1); L=${T%x*}; H=${T#*x}
adb shell pm grant $P android.permission.POST_NOTIFICATIONS 2>/dev/null || true
adb shell input tap $((L*5/6)) $((H*93/100)); sleep 4
adb exec-out screencap -p > foto-android-2.png
adb logcat -d > log.txt
if grep -A12 "FATAL EXCEPTION" log.txt | grep -q "$P"; then grep -A25 "FATAL EXCEPTION" log.txt | head -40; exit 1; fi
adb shell pidof $P || { echo "o app fechou sozinho"; grep " F DEBUG\| F libc\|jingle\|webrtc\|ndk_trans" log.txt | tail -60; exit 1; }
echo "ANDROID OK"
