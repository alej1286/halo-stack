"""Ajusta el proyecto Android que genera `flutter create` (se corre en GitHub Actions).

- minSdk 26, solo arm64 (Galaxy S23 Ultra) para un APK mas chico
- compila liblc3 con CMake
- firma con una llave fija si hay secretos (asi las actualizaciones se instalan
  encima sin borrar la app); si no, con la llave de depuracion
"""
import os
import re
import sys
from pathlib import Path

app = Path(sys.argv[1] if len(sys.argv) > 1 else "app")
gradle = app / "android" / "app" / "build.gradle.kts"
s = gradle.read_text()

s = re.sub(r"minSdk\s*=\s*[^\n]+", "minSdk = 26", s, count=1)

if "externalNativeBuild" not in s:
    s = s.replace(
        "defaultConfig {",
        'defaultConfig {\n        ndk { abiFilters += listOf("arm64-v8a") }',
        1,
    )
    s = s.replace(
        "    buildTypes {",
        '    externalNativeBuild {\n        cmake {\n            path = file("src/main/cpp/CMakeLists.txt")\n'
        '            version = "3.22.1"\n        }\n    }\n\n    buildTypes {',
        1,
    )

# la revision "lint" de release falla con Java 17 en algunas librerias; no afecta a la app
if "checkReleaseBuilds" not in s:
    s = s.replace(
        "    buildTypes {",
        "    lint {\n        checkReleaseBuilds = false\n        abortOnError = false\n    }\n\n    buildTypes {",
        1,
    )

if os.environ.get("KEYSTORE_PATH") and "signingConfigs {" not in s:
    s = s.replace(
        "    buildTypes {",
        "    signingConfigs {\n"
        '        create("halo") {\n'
        '            storeFile = file(System.getenv("KEYSTORE_PATH"))\n'
        '            storePassword = System.getenv("KEYSTORE_PASSWORD")\n'
        '            keyAlias = System.getenv("KEY_ALIAS")\n'
        '            keyPassword = System.getenv("KEYSTORE_PASSWORD")\n'
        "        }\n    }\n\n    buildTypes {",
        1,
    )
    s = s.replace('signingConfig = signingConfigs.getByName("debug")',
                  'signingConfig = signingConfigs.getByName("halo")')

gradle.write_text(s)
print(s)

# MainActivity debe estar en el paquete del namespace
ns = re.search(r'namespace\s*=\s*"([^"]+)"', s).group(1)
print("namespace:", ns)

# MainActivity propia: canal "halo/audio" para silenciar los pitidos del reconocedor de voz
# durante una llamada (y devolver siempre el sonido, aunque la app se cierre a medias).
actividad = '''package %s

import android.content.Context
import android.media.AudioManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private var silenciado = false
    private val flujos = intArrayOf(AudioManager.STREAM_MUSIC, AudioManager.STREAM_NOTIFICATION,
        AudioManager.STREAM_SYSTEM)

    private fun silenciar(si: Boolean) {
        if (si == silenciado) return
        val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val dir = if (si) AudioManager.ADJUST_MUTE else AudioManager.ADJUST_UNMUTE
        for (f in flujos) {
            try { am.adjustStreamVolume(f, dir, 0) } catch (e: Exception) { }
        }
        silenciado = si
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "halo/audio").setMethodCallHandler { call, result ->
            when (call.method) {
                "silenciarPitidos" -> {
                    silenciar(call.argument<Boolean>("si") ?: false)
                    result.success(true)
                }
                else -> result.notImplemented()
            }
        }
    }

    override fun onPause() {
        silenciar(false)
        super.onPause()
    }

    override fun onDestroy() {
        silenciar(false)
        super.onDestroy()
    }
}
''' % ns
principal = app / "android" / "app" / "src" / "main"
destinos = list(principal.rglob("MainActivity.kt")) + list(principal.rglob("MainActivity.java"))
for d in destinos:
    d.unlink()
carpeta = principal.joinpath("kotlin", *ns.split("."))
carpeta.mkdir(parents=True, exist_ok=True)
(carpeta / "MainActivity.kt").write_text(actividad)
print("MainActivity escrita en", carpeta)
