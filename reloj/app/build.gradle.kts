plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.alejandro.halo_stack"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.alejandro.halo_stack"  // igual que el telefono (requisito de la capa de datos)
        minSdk = 30
        targetSdk = 34
        versionCode = (System.getenv("NUMERO_VERSION") ?: "1").toInt()
        versionName = "1.0." + (System.getenv("NUMERO_VERSION") ?: "1")
    }

    signingConfigs {
        // la misma llave que la app del telefono: la de la compilacion (secreto) o la de depuracion guardada
        create("halo") {
            val ks = System.getenv("KEYSTORE_PATH")
            if (!ks.isNullOrBlank()) {
                storeFile = file(ks)
                storePassword = System.getenv("KEYSTORE_PASSWORD")
                keyAlias = System.getenv("KEY_ALIAS")
                keyPassword = System.getenv("KEYSTORE_PASSWORD")
            } else {
                storeFile = file(System.getProperty("user.home") + "/.android/debug.keystore")
                storePassword = "android"
                keyAlias = "androiddebugkey"
                keyPassword = "android"
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("halo")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    lint {
        checkReleaseBuilds = false
        abortOnError = false
    }
}

dependencies {
    implementation("com.google.android.gms:play-services-wearable:19.0.0")
}
