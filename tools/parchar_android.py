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
