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

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInstaller
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.net.HttpURLConnection
import java.net.URL

class MainActivity : FlutterActivity(), SensorEventListener {
    private var silenciado = false
    private val flujos = intArrayOf(AudioManager.STREAM_MUSIC, AudioManager.STREAM_NOTIFICATION,
        AudioManager.STREAM_SYSTEM)

    // ---- modo llamada: al pegar el telefono a la oreja la voz sale por el auricular (solo tu la oyes)
    private var enLlamada = false
    private var cerca = false
    private var bloqueoPantalla: PowerManager.WakeLock? = null
    private var canal: MethodChannel? = null
    private val vigia = Handler(Looper.getMainLooper())
    private val reafirmar = object : Runnable {
        override fun run() {
            if (!enLlamada) return
            rutear()          // si otra parte del sistema cambio la salida, se corrige
            vigia.postDelayed(this, 700)
        }
    }

    // ---- actualizar la app: baja el APK de tu PC y lo instala con el instalador de Android.
    // La primera vez Android pide confirmar; despues (Android 12+) se instala sin preguntar.
    private var canalAct: MethodChannel? = null
    private val ACCION = "halo.stack.INSTALACION"
    private var receptorListo = false
    private val receptor = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context, i: Intent) {
            when (i.getIntExtra(PackageInstaller.EXTRA_STATUS, -999)) {
                PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                    val confirmar: Intent? = if (Build.VERSION.SDK_INT >= 33)
                        i.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                    else @Suppress("DEPRECATION") i.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
                    if (confirmar != null) {
                        confirmar.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        startActivity(confirmar)
                    }
                    canalAct?.invokeMethod("estado", "confirmar")
                }
                PackageInstaller.STATUS_SUCCESS -> canalAct?.invokeMethod("estado", "listo")
                else -> canalAct?.invokeMethod("estado",
                    "error: " + (i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "desconocido"))
            }
        }
    }

    private fun escucharInstalacion() {
        if (receptorListo) return
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(receptor, IntentFilter(ACCION), Context.RECEIVER_NOT_EXPORTED)
        else registerReceiver(receptor, IntentFilter(ACCION))
        receptorListo = true
    }

    private fun instalar(url: String, result: MethodChannel.Result) {
        escucharInstalacion()
        Thread {
            var sesion: PackageInstaller.Session? = null
            try {
                val pi = packageManager.packageInstaller
                val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
                params.setAppPackageName(packageName)
                if (Build.VERSION.SDK_INT >= 31)
                    params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
                val id = pi.createSession(params)
                val s = pi.openSession(id)
                sesion = s
                val con = URL(url).openConnection() as HttpURLConnection
                con.connectTimeout = 15000
                con.readTimeout = 60000
                if (con.responseCode != 200) throw Exception("la PC respondio " + con.responseCode)
                val total = con.contentLengthLong
                con.inputStream.use { ent ->
                    s.openWrite("HaloStack.apk", 0, if (total > 0) total else -1).use { sal ->
                        val buf = ByteArray(1 shl 16)
                        var hecho = 0L
                        var ultimo = -1
                        while (true) {
                            val n = ent.read(buf)
                            if (n < 0) break
                            sal.write(buf, 0, n)
                            hecho += n
                            val pct = if (total > 0) (hecho * 100 / total).toInt() else -1
                            if (pct != ultimo) {
                                ultimo = pct
                                runOnUiThread { canalAct?.invokeMethod("progreso", pct) }
                            }
                        }
                        s.fsync(sal)
                    }
                }
                val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                    (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
                val aviso = PendingIntent.getBroadcast(this, id, Intent(ACCION).setPackage(packageName), flags)
                s.commit(aviso.intentSender)
                s.close()
                runOnUiThread { result.success(true) }
            } catch (e: Exception) {
                try { sesion?.abandon() } catch (_: Exception) {}
                runOnUiThread { result.error("actualizar", e.message ?: e.toString(), null) }
            }
        }.start()
    }

    private fun am() = getSystemService(Context.AUDIO_SERVICE) as AudioManager

    private fun silenciar(si: Boolean) {
        if (si == silenciado) return
        val dir = if (si) AudioManager.ADJUST_MUTE else AudioManager.ADJUST_UNMUTE
        for (f in flujos) {
            try { am().adjustStreamVolume(f, dir, 0) } catch (e: Exception) { }
        }
        silenciado = si
    }

    @Suppress("DEPRECATION")
    private fun rutear() {
        val a = am()
        try {
            if (a.mode != AudioManager.MODE_IN_COMMUNICATION) a.mode = AudioManager.MODE_IN_COMMUNICATION
            if (Build.VERSION.SDK_INT >= 31) {
                val tipo = if (cerca) AudioDeviceInfo.TYPE_BUILTIN_EARPIECE else AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
                val actual = a.communicationDevice
                if (actual?.type != tipo) {
                    a.availableCommunicationDevices.firstOrNull { it.type == tipo }?.let { a.setCommunicationDevice(it) }
                }
            } else {
                if (a.isSpeakerphoneOn == cerca) a.isSpeakerphoneOn = !cerca
            }
        } catch (e: Exception) { }
    }

    @Suppress("DEPRECATION")
    private fun modoLlamada(si: Boolean) {
        if (si == enLlamada) return
        enLlamada = si
        val sm = getSystemService(Context.SENSOR_SERVICE) as SensorManager
        if (si) {
            cerca = false
            sm.getDefaultSensor(Sensor.TYPE_PROXIMITY)?.let {
                sm.registerListener(this, it, SensorManager.SENSOR_DELAY_UI)
            }
            try {
                val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
                if (pm.isWakeLockLevelSupported(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK)) {
                    // apaga la pantalla junto a la oreja: la mejilla no toca botones
                    bloqueoPantalla = pm.newWakeLock(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK, "halo:oreja")
                        .apply { acquire(4 * 60 * 60 * 1000L) }
                }
            } catch (e: Exception) { }
            rutear()
            vigia.postDelayed(reafirmar, 700)
        } else {
            sm.unregisterListener(this)
            vigia.removeCallbacks(reafirmar)
            try { bloqueoPantalla?.let { if (it.isHeld) it.release() } } catch (e: Exception) { }
            bloqueoPantalla = null
            cerca = false
            val a = am()
            try {
                if (Build.VERSION.SDK_INT >= 31) {
                    a.clearCommunicationDevice()
                } else {
                    a.isSpeakerphoneOn = false
                }
                a.mode = AudioManager.MODE_NORMAL
            } catch (e: Exception) { }
        }
    }

    override fun onSensorChanged(e: SensorEvent) {
        val rango = e.sensor.maximumRange
        val ahora = e.values[0] < minOf(5f, rango)   // cerca de la oreja
        if (ahora != cerca) {
            cerca = ahora
            rutear()
            canal?.invokeMethod("oreja", cerca)
        }
    }

    override fun onAccuracyChanged(s: Sensor?, a: Int) {}

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        canal = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "halo/audio")
        canal!!.setMethodCallHandler { call, result ->
            when (call.method) {
                "silenciarPitidos" -> {
                    silenciar(call.argument<Boolean>("si") ?: false)
                    result.success(true)
                }
                "modoLlamada" -> {
                    modoLlamada(call.argument<Boolean>("si") ?: false)
                    result.success(true)
                }
                else -> result.notImplemented()
            }
        }
        canalAct = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "halo/actualizar")
        canalAct!!.setMethodCallHandler { call, result ->
            when (call.method) {
                "instalar" -> instalar(call.argument<String>("url") ?: "", result)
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
        modoLlamada(false)
        if (receptorListo) try { unregisterReceiver(receptor) } catch (_: Exception) {}
        super.onDestroy()
    }
}
''' % ns
actualizada = '''package %s

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build

/** Android avisa cuando la app termino de actualizarse: notificacion para abrirla de nuevo. */
class Actualizada : BroadcastReceiver() {
    override fun onReceive(ctx: Context, i: Intent) {
        if (i.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26)
            nm.createNotificationChannel(NotificationChannel("halo_actualizada", "Actualizaciones",
                NotificationManager.IMPORTANCE_DEFAULT))
        val abrir = ctx.packageManager.getLaunchIntentForPackage(ctx.packageName)
        val pi = PendingIntent.getActivity(ctx, 0, abrir, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = (if (Build.VERSION.SDK_INT >= 26) android.app.Notification.Builder(ctx, "halo_actualizada")
                 else @Suppress("DEPRECATION") android.app.Notification.Builder(ctx))
            .setSmallIcon(ctx.applicationInfo.icon)
            .setContentTitle("Halo Stack se actualizo")
            .setContentText("Toca para abrir la version nueva")
            .setContentIntent(pi)
            .setAutoCancel(true)
            .build()
        try { nm.notify(4243, n) } catch (_: SecurityException) {}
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
(carpeta / "Actualizada.kt").write_text(actualizada)
print("MainActivity escrita en", carpeta)
