#!/bin/sh
# Builds Netra-I.apk with the Android SDK build tools only (no Gradle).
set -e
cd "$(dirname "$0")"
SDK=${ANDROID_HOME:-$HOME/Android/Sdk}
BT=$SDK/build-tools/35.0.0
JAR=$SDK/platforms/android-34/android.jar
rm -rf build && mkdir -p build/res build/classes build/dex
$BT/aapt2 compile --dir res -o build/res
$BT/aapt2 link -o build/base.apk -I $JAR --manifest AndroidManifest.xml --java build/gen build/res/*.flat
javac --release 11 -classpath $JAR -d build/classes build/gen/in/cdac/netra/R.java src/in/cdac/netra/*.java
$BT/d8 --lib $JAR --min-api 24 --output build/dex build/classes/in/cdac/netra/*.class
cp build/base.apk build/unsigned.apk
(cd build/dex && zip -q ../unsigned.apk classes.dex)
$BT/zipalign -f 4 build/unsigned.apk build/aligned.apk
[ -f netra-debug.keystore ] || keytool -genkeypair -keystore netra-debug.keystore -storepass android -keypass android \
  -alias netra -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Netra-I Debug" >/dev/null 2>&1
$BT/apksigner sign --ks netra-debug.keystore --ks-pass pass:android --out Netra-I.apk build/aligned.apk
echo "Built $(pwd)/Netra-I.apk"
