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

# mcumgr_flutter (actualizar el firmware de Halo, igual que Noa) aplica el plugin Wire sin version y trae
# librerias con metadatos de Kotlin 2.4: se declaran aqui como en el settings.gradle.kts de Noa.
ajustes_gradle = app / "android" / "settings.gradle.kts"
if ajustes_gradle.exists():
    t = ajustes_gradle.read_text()
    if "com.squareup.wire" not in t:
        t = re.sub(r"(\nplugins \{\n)", r'\1    id("com.squareup.wire") version "7.1.0" apply false\n', t, count=1)
    m = re.search(r'id\("org\.jetbrains\.kotlin\.android"\) version "(\d+)\.(\d+)[^"]*"', t)
    if m and (int(m.group(1)), int(m.group(2))) < (2, 4):
        t = t[:m.start()] + 'id("org.jetbrains.kotlin.android") version "2.4.20"' + t[m.end():]
    ajustes_gradle.write_text(t)
    print("settings.gradle.kts:", [l for l in t.splitlines() if "id(" in l])
s = gradle.read_text()

s = re.sub(r"minSdk\s*=\s*[^\n]+", "minSdk = 26", s, count=1)
# mcumgr_flutter (firmware de Halo) y sus librerias piden compilar contra Android 37 (es compatible hacia atras)
s = re.sub(r"compileSdk\s*=\s*[^\n]+", "compileSdk = 37", s, count=1)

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

# capa de datos de Wear OS: manda las notas de voz a la app del reloj
if "play-services-wearable" not in s:
    s += '\ndependencies {\n    implementation("com.google.android.gms:play-services-wearable:19.0.0")\n}\n'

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
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.ContactsContract
import android.provider.Settings
import android.telephony.SmsManager
import java.text.Normalizer
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioTrack
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.net.HttpURLConnection
import java.net.URL

class MainActivity : FlutterActivity(), SensorEventListener {
    private var silenciado = false
    private val flujos = intArrayOf(AudioManager.STREAM_MUSIC, AudioManager.STREAM_NOTIFICATION,
        AudioManager.STREAM_SYSTEM)

    // ---- voz de la llamada: PCM directo a un AudioTrack de "comunicacion" (como una llamada de verdad).
    // Sigue la salida del modo llamada (auricular junto a la oreja, altavoz lejos) sin preparar archivos ni
    // pelear con la ruta; es lo que hace que se oiga con el telefono pegado al oido.
    @Volatile private var pista: AudioTrack? = null
    @Volatile private var escritosFrames = 0L  // audio mandado a la pista actual (para saber cuanto falta)
    private var pistaTasa = 0
    private val escritor = java.util.concurrent.Executors.newSingleThreadExecutor()

    private fun pistaLista(tasa: Int): AudioTrack {
        val actual = pista
        if (actual != null && pistaTasa == tasa) return actual
        actual?.let { try { it.stop(); it.release() } catch (e: Exception) { } }
        val minimo = AudioTrack.getMinBufferSize(tasa, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val nueva = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setSampleRate(tasa).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(maxOf(minimo * 2, tasa / 5))
            .setTransferMode(AudioTrack.MODE_STREAM).build()
        salidaPreferida()?.let { nueva.setPreferredDevice(it) }
        nueva.play()
        pista = nueva
        pistaTasa = tasa
        escritosFrames = 0L
        return nueva
    }

    // La salida que toca: auricular junto a la oreja, altavoz lejos. Se le dice directo a la pista, porque en
    // algunos Samsung una pista ya abierta no sigue el cambio del modo llamada y la voz no se oia en la oreja.
    private fun salidaPreferida(): AudioDeviceInfo? {
        externaSalida()?.let { return it }  // carro (Android Auto / Bluetooth), audifonos: ahi va la voz
        val tipo = if (cerca) AudioDeviceInfo.TYPE_BUILTIN_EARPIECE else AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
        return try { am().getDevices(AudioManager.GET_DEVICES_OUTPUTS).firstOrNull { it.type == tipo } } catch (e: Exception) { null }
    }

    // Lo que no es el telefono: el carro por Bluetooth (Android Auto usa el manos libres del carro para la voz),
    // audifonos Bluetooth, de cable o USB. Si hay uno, la llamada con Halo suena ahi y usa su microfono, como una
    // llamada normal (antes se forzaba el altavoz del telefono y en el carro se oia por el telefono).
    private val tiposExternos = setOf(AudioDeviceInfo.TYPE_BLUETOOTH_SCO, 26 /* TYPE_BLE_HEADSET */,
        AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET,
        21 /* TYPE_BUS (carros) */, 23 /* TYPE_HEARING_AID */)

    private fun externaComunicacion(): AudioDeviceInfo? {
        if (Build.VERSION.SDK_INT < 31) return null
        return try {
            val d = am().availableCommunicationDevices
            // el carro o un Bluetooth primero; luego cable o USB
            d.firstOrNull { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO || it.type == 26 || it.type == 21 }
                ?: d.firstOrNull { it.type in tiposExternos }
        } catch (e: Exception) { null }
    }

    private fun externaSalida(): AudioDeviceInfo? {
        return try {
            val salidas = am().getDevices(AudioManager.GET_DEVICES_OUTPUTS)
            externaComunicacion()?.let { c -> salidas.firstOrNull { it.type == c.type } ?: c }
                ?: salidas.firstOrNull { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO && scoActivo }
                ?: salidas.firstOrNull { it.type == AudioDeviceInfo.TYPE_WIRED_HEADSET || it.type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES || it.type == AudioDeviceInfo.TYPE_USB_HEADSET }
        } catch (e: Exception) { null }
    }

    private var scoActivo = false

    // Cada respuesta tiene su numero. Al interrumpir cambia: lo que estaba en la fila de la respuesta anterior ya no se
    // escribe. Antes "parar" esperaba su turno detras de todas las frases que ya habian llegado: tocabas la pantalla, Halo
    // seguia hablando hasta el final y, como la app ya estaba escuchando, se oia a si mismo.
    @Volatile private var turnoVoz = 0

    private fun callar() {
        turnoVoz++
        val p = pista
        try { p?.pause(); p?.flush() } catch (e: Exception) { }  // se calla ya; la pista se suelta en su hilo
        escritor.execute { pistaParar() }
    }

    /** Escribe todo, aunque la pista se pause un momento (al pasar a la oreja se cortaba el resto de la frase). */
    private fun escribirTodo(p: AudioTrack, datos: ByteArray, turno: Int): Int {
        var hecho = 0
        var vacios = 0
        while (hecho < datos.size && turno == turnoVoz) {
            val n = p.write(datos, hecho, datos.size - hecho, AudioTrack.WRITE_BLOCKING)
            if (n < 0) return if (hecho > 0) hecho else n
            hecho += n
            if (n == 0) {
                if (++vacios > 100) break  // 2 s sin poder escribir nada: no se queda esperando para siempre
                Thread.sleep(20)
            } else {
                vacios = 0
            }
        }
        return hecho
    }

    private fun pistaParar() {
        val p = pista ?: return
        pista = null
        escritosFrames = 0L
        try { p.pause(); p.flush(); p.stop(); p.release() } catch (e: Exception) { }
    }

    // ---- modo llamada: al pegar el telefono a la oreja la voz sale por el auricular (solo tu la oyes)
    private var enLlamada = false
    private var enTelefono = false  // hay una llamada telefonica de verdad encima de la de Halo
    private var cerca = false
    private var volumenSubido = false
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

    // La voz se quedaba quieta (la pista "sonando" pero sin avanzar) al pasar de altavoz a auricular: Halo
    // "se quedaba callado" en la oreja y seguia al separarlo. Si hay voz pendiente y no avanza en 0.6 s, se
    // la vuelve a arrancar en la salida que toca (sin perder lo que faltaba por sonar) y se avisa a la PC.
    private var cabezaVista = -1L
    private var quietoDesde = 0L
    private var atascos = 0
    private val vigilarAtasco = object : Runnable {
        override fun run() {
            if (!enLlamada) return
            try {
                val p = pista
                if (p != null && pistaTasa > 0 && p.playState == AudioTrack.PLAYSTATE_PLAYING) {
                    val cabeza = p.playbackHeadPosition.toLong() and 0xFFFFFFFFL
                    val pendiente = escritosFrames - cabeza
                    val ahora = SystemClock.elapsedRealtime()
                    if (pendiente > pistaTasa / 5 && cabeza == cabezaVista) {
                        if (quietoDesde == 0L) {
                            quietoDesde = ahora
                        } else if (ahora - quietoDesde >= 600) {
                            atascos++
                            try {
                                p.pause()
                                salidaPreferida()?.let { p.setPreferredDevice(it) }
                                p.play()
                            } catch (e: Exception) { }
                            canal?.invokeMethod("pcmInfo", mapOf("evento_nativo" to "atasco", "atascos" to atascos,
                                "cerca" to cerca, "salida" to (p.routedDevice?.type ?: -1),
                                "pendiente_ms" to pendiente * 1000 / pistaTasa))
                            quietoDesde = ahora
                        }
                    } else {
                        quietoDesde = 0L
                    }
                    cabezaVista = cabeza
                } else {
                    quietoDesde = 0L
                    cabezaVista = -1L
                }
            } catch (e: Exception) { }
            vigia.postDelayed(this, 300)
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

    private class EnUso : Exception("hay una llamada")

    /** Se le pregunta a la app justo antes de instalar. Sin respuesta, no se instala (se intenta despues). */
    private fun dejaInstalar(): Boolean {
        val listo = java.util.concurrent.CountDownLatch(1)
        val si = java.util.concurrent.atomic.AtomicBoolean(false)
        runOnUiThread {
            val c = canalAct
            if (c == null) {
                listo.countDown()
            } else {
                c.invokeMethod("puedeInstalar", null, object : MethodChannel.Result {
                    override fun success(result: Any?) { si.set(result == true); listo.countDown() }
                    override fun error(errorCode: String, errorMessage: String?, errorDetails: Any?) { listo.countDown() }
                    override fun notImplemented() { listo.countDown() }
                })
            }
        }
        return listo.await(10, java.util.concurrent.TimeUnit.SECONDS) && si.get()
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
                // la descarga tarda: mientras tanto pudo empezar una llamada, y Android cierra la app al instalar
                if (!dejaInstalar()) throw EnUso()
                val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                    (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
                val aviso = PendingIntent.getBroadcast(this, id, Intent(ACCION).setPackage(packageName), flags)
                s.commit(aviso.intentSender)
                s.close()
                runOnUiThread { result.success(true) }
            } catch (e: Exception) {
                try { sesion?.abandon() } catch (_: Exception) {}
                runOnUiThread { result.error(if (e is EnUso) "en_uso" else "actualizar", e.message ?: e.toString(), null) }
            }
        }.start()
    }

    // ---- el celular hace lo que pide la PC (despues de tu "si"): SMS, WhatsApp, llamar, Waze/Maps
    private var canalTel: MethodChannel? = null

    private fun permiso(p: String) = checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED

    private fun leeNotificaciones(): Boolean {
        val lista = Settings.Secure.getString(contentResolver, "enabled_notification_listeners") ?: ""
        return lista.contains(packageName)
    }

    private fun puedeAbrir() = Settings.canDrawOverlays(this) || Puente.adelante

    private fun capacidades(): List<String> {
        val c = mutableListOf("navegar", "whatsapp")
        if (permiso(android.Manifest.permission.READ_CONTACTS)) c.add("contacto")
        if (permiso(android.Manifest.permission.WRITE_CONTACTS)) c.add("contacto_editar")
        if (permiso(android.Manifest.permission.SEND_SMS)) c.add("sms")
        if (permiso(android.Manifest.permission.CALL_PHONE)) c.add("llamar")
        if (leeNotificaciones()) c.add("mensajes")
        if (Puente.leeArchivos()) c.add("notas_voz")
        if (Puente.acc != null) { c.add("pantalla"); c.add("accion") }
        return c
    }

    /** Abre otra app. Si Halo esta en segundo plano y Android no lo deja, deja un aviso para tocar. */
    private fun abrir(intent: Intent, titulo: String): Map<String, Any> {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (puedeAbrir()) {
            return try {
                startActivity(intent); mapOf("ok" to true)
            } catch (e: Exception) { mapOf("ok" to false, "detalle" to (e.message ?: "no se pudo abrir")) }
        }
        Puente.avisoParaAbrir(this, intent, titulo)
        return mapOf("ok" to true, "aviso" to true)
    }

    private fun plano(t: String) = Normalizer.normalize(t.lowercase(), Normalizer.Form.NFD)
        .replace(Regex("\\\\p{M}+"), "").trim()

    private fun contacto(nombre: String): Map<String, Any> {
        if (!permiso(android.Manifest.permission.READ_CONTACTS))
            return mapOf("ok" to false, "detalle" to "Falta el permiso de contactos (Ajustes de Halo > Celular)")
        val buscado = plano(nombre)
        val hallados = linkedMapOf<String, String>()
        contentResolver.query(ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            arrayOf(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME, ContactsContract.CommonDataKinds.Phone.NUMBER),
            null, null, null)?.use { c ->
            while (c.moveToNext()) {
                val n = c.getString(0)
                val num = c.getString(1)
                if (n != null && num != null) {
                    val p = plano(n)
                    val coincide = p == buscado || p.contains(buscado) ||
                        buscado.split(" ").all { it.isNotEmpty() && p.contains(it) }
                    if (coincide && !hallados.containsKey(n)) hallados[n] = num
                }
            }
        }
        val exacto = hallados.entries.firstOrNull { plano(it.key) == buscado }
        return when {
            exacto != null -> mapOf("ok" to true, "nombre" to exacto.key, "numero" to exacto.value)
            hallados.size == 1 -> hallados.entries.first().let { mapOf("ok" to true, "nombre" to it.key, "numero" to it.value) }
            hallados.isEmpty() -> mapOf("ok" to false, "detalle" to "No encontre a '$nombre' en tus contactos")
            else -> mapOf("ok" to false, "opciones" to hallados.entries.take(5).map { it.key + ": " + it.value })
        }
    }

    /** Fichas: agrega (o quita, para deshacer) datos comprobados a un contacto del celular. El contacto se encuentra
     *  por su numero (lo identifica sin duda) o por su nombre si hay uno solo; nunca se repite un dato que ya tiene. */
    private fun contactoEditar(numero: String, nombre: String, campos: Map<String, String>, quitar: Boolean): Map<String, Any> {
        if (!permiso(android.Manifest.permission.WRITE_CONTACTS))
            return mapOf("ok" to false, "detalle" to "Falta el permiso para editar contactos (Ajustes de Halo > Celular)")
        var cid: Long? = null
        val digitos = numero.filter { it.isDigit() }
        if (digitos.length >= 7) {
            contentResolver.query(Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(digitos)),
                arrayOf(ContactsContract.PhoneLookup._ID), null, null, null)?.use { c ->
                val ids = mutableSetOf<Long>()
                while (c.moveToNext()) ids.add(c.getLong(0))
                if (ids.size == 1) cid = ids.first()
            }
        }
        if (cid == null && nombre.isNotBlank()) {
            contentResolver.query(ContactsContract.Contacts.CONTENT_URI,
                arrayOf(ContactsContract.Contacts._ID, ContactsContract.Contacts.DISPLAY_NAME), null, null, null)?.use { c ->
                val ids = mutableListOf<Long>()
                while (c.moveToNext()) if (plano(c.getString(1) ?: "") == plano(nombre)) ids.add(c.getLong(0))
                if (ids.size == 1) cid = ids[0]
            }
        }
        val contacto = cid ?: return mapOf("ok" to false, "detalle" to "No encontre ese contacto sin duda en el celular")
        var raw: Long? = null
        var cuenta = ""
        contentResolver.query(ContactsContract.RawContacts.CONTENT_URI,
            arrayOf(ContactsContract.RawContacts._ID, ContactsContract.RawContacts.ACCOUNT_TYPE),
            "${ContactsContract.RawContacts.CONTACT_ID}=?", arrayOf(contacto.toString()), null)?.use { c ->
            while (c.moveToNext()) {
                val tipo = c.getString(1) ?: ""
                if (raw == null || tipo == "com.google") { raw = c.getLong(0); cuenta = tipo }
            }
        }
        val rid = raw ?: return mapOf("ok" to false, "detalle" to "Ese contacto no se puede editar")
        val mimes = mapOf(
            "trabajo" to ContactsContract.CommonDataKinds.Organization.CONTENT_ITEM_TYPE,
            "cargo" to ContactsContract.CommonDataKinds.Organization.CONTENT_ITEM_TYPE,
            "direccion" to ContactsContract.CommonDataKinds.StructuredPostal.CONTENT_ITEM_TYPE,
            "web" to ContactsContract.CommonDataKinds.Website.CONTENT_ITEM_TYPE,
            "telefono" to ContactsContract.CommonDataKinds.Phone.CONTENT_ITEM_TYPE,
            "correo" to ContactsContract.CommonDataKinds.Email.CONTENT_ITEM_TYPE)
        // lo que ya tiene: (mime, valor plano) -> id de la fila
        val ya = mutableMapOf<Pair<String, String>, Long>()
        contentResolver.query(ContactsContract.Data.CONTENT_URI,
            arrayOf(ContactsContract.Data._ID, ContactsContract.Data.MIMETYPE, ContactsContract.Data.DATA1, ContactsContract.Data.DATA4),
            "${ContactsContract.Data.RAW_CONTACT_ID}=?", arrayOf(rid.toString()), null)?.use { c ->
            while (c.moveToNext()) {
                val m = c.getString(1) ?: ""
                for (i in listOf(2, 3)) c.getString(i)?.let { v ->
                    ya[m to plano(v)] = c.getLong(0)
                    if (m == ContactsContract.CommonDataKinds.Phone.CONTENT_ITEM_TYPE) ya[m to v.filter { it.isDigit() }.takeLast(10)] = c.getLong(0)
                }
            }
        }
        val ops = ArrayList<android.content.ContentProviderOperation>()
        val hechos = mutableListOf<String>()
        for ((campo, valor) in campos) {
            val mime = mimes[campo] ?: continue
            val clave = if (campo == "telefono") valor.filter { it.isDigit() }.takeLast(10) else plano(valor)
            val fila = ya[mime to clave]
            if (quitar) {
                if (fila != null) {
                    ops.add(android.content.ContentProviderOperation.newDelete(
                        android.content.ContentUris.withAppendedId(ContactsContract.Data.CONTENT_URI, fila)).build())
                    hechos.add(campo)
                }
                continue
            }
            if (fila != null || valor.isBlank()) continue
            val b = android.content.ContentProviderOperation.newInsert(ContactsContract.Data.CONTENT_URI)
                .withValue(ContactsContract.Data.RAW_CONTACT_ID, rid).withValue(ContactsContract.Data.MIMETYPE, mime)
            when (campo) {
                "trabajo" -> b.withValue(ContactsContract.CommonDataKinds.Organization.COMPANY, valor)
                    .withValue(ContactsContract.CommonDataKinds.Organization.TYPE, ContactsContract.CommonDataKinds.Organization.TYPE_WORK)
                "cargo" -> b.withValue(ContactsContract.CommonDataKinds.Organization.TITLE, valor)
                    .withValue(ContactsContract.CommonDataKinds.Organization.TYPE, ContactsContract.CommonDataKinds.Organization.TYPE_WORK)
                "direccion" -> b.withValue(ContactsContract.CommonDataKinds.StructuredPostal.FORMATTED_ADDRESS, valor)
                    .withValue(ContactsContract.CommonDataKinds.StructuredPostal.TYPE, ContactsContract.CommonDataKinds.StructuredPostal.TYPE_WORK)
                "web" -> b.withValue(ContactsContract.CommonDataKinds.Website.URL, valor)
                    .withValue(ContactsContract.CommonDataKinds.Website.TYPE, ContactsContract.CommonDataKinds.Website.TYPE_WORK)
                "telefono" -> b.withValue(ContactsContract.CommonDataKinds.Phone.NUMBER, valor)
                    .withValue(ContactsContract.CommonDataKinds.Phone.TYPE, ContactsContract.CommonDataKinds.Phone.TYPE_WORK)
                "correo" -> b.withValue(ContactsContract.CommonDataKinds.Email.ADDRESS, valor)
                    .withValue(ContactsContract.CommonDataKinds.Email.TYPE, ContactsContract.CommonDataKinds.Email.TYPE_WORK)
            }
            ops.add(b.build())
            hechos.add(campo)
        }
        if (ops.isEmpty()) return mapOf("ok" to true, "hechos" to hechos, "cuenta" to cuenta, "nada" to true)
        return try {
            contentResolver.applyBatch(ContactsContract.AUTHORITY, ops)
            mapOf("ok" to true, "hechos" to hechos, "cuenta" to cuenta)
        } catch (e: Exception) { mapOf("ok" to false, "detalle" to (e.message ?: "no se pudo editar")) }
    }

    private fun sms(numero: String, texto: String): Map<String, Any> {
        if (!permiso(android.Manifest.permission.SEND_SMS))
            return mapOf("ok" to false, "detalle" to "Falta el permiso de SMS (Ajustes de Halo > Celular)")
        return try {
            val sm = if (Build.VERSION.SDK_INT >= 31) getSystemService(SmsManager::class.java)
                     else @Suppress("DEPRECATION") SmsManager.getDefault()
            sm.sendMultipartTextMessage(numero, null, sm.divideMessage(texto), null, null)
            mapOf("ok" to true)
        } catch (e: Exception) { mapOf("ok" to false, "detalle" to (e.message ?: "no se pudo enviar")) }
    }

    private fun whatsapp(chat: String?, numero: String?, texto: String): Map<String, Any> {
        if (!chat.isNullOrBlank()) {  // responder en el chat que te escribio: como desde el reloj
            val r = Puente.responder(this, chat, texto)
            if (r == null) return mapOf("ok" to true)
            if (numero.isNullOrBlank()) return mapOf("ok" to false, "detalle" to r)
        }
        if (numero.isNullOrBlank()) return mapOf("ok" to false, "detalle" to "Falta el numero")
        val digitos = numero.filter { it.isDigit() }.let { if (it.length == 10) "1$it" else it }
        val i = Intent(Intent.ACTION_VIEW,
            Uri.parse("https://api.whatsapp.com/send?phone=$digitos&text=" + Uri.encode(texto)))
        i.setPackage("com.whatsapp")
        val r = abrir(i, "Toca para abrir WhatsApp con tu mensaje")
        return if (r["ok"] == true) r + mapOf("abierto" to true) else r
    }

    private fun llamar(numero: String): Map<String, Any> {
        if (!permiso(android.Manifest.permission.CALL_PHONE))
            return mapOf("ok" to false, "detalle" to "Falta el permiso de llamadas (Ajustes de Halo > Celular)")
        return abrir(Intent(Intent.ACTION_CALL, Uri.parse("tel:" + Uri.encode(numero))), "Toca para llamar")
    }

    private fun navegar(destino: String, app: String?): Map<String, Any> {
        val q = Uri.encode(destino)
        val i = if (app == "maps") Intent(Intent.ACTION_VIEW, Uri.parse("google.navigation:q=$q")).setPackage("com.google.android.apps.maps")
                else Intent(Intent.ACTION_VIEW, Uri.parse("https://waze.com/ul?q=$q&navigate=yes")).setPackage("com.waze")
        if (i.resolveActivity(packageManager) == null) {  // sin la app: el navegador o cualquier mapa
            i.setPackage(null)
            if (app != "maps") i.data = Uri.parse("geo:0,0?q=$q")
        }
        return abrir(i, "Toca para abrir la ruta a $destino")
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
            // entro una llamada de verdad (suena o ya hablas): la voz y la salida son de esa llamada, Halo se aparta
            val ocupado = a.mode == AudioManager.MODE_IN_CALL || a.mode == AudioManager.MODE_RINGTONE
            if (ocupado != enTelefono) {
                enTelefono = ocupado
                if (ocupado) callar()
                canal?.invokeMethod("telefono", ocupado)
            }
            if (ocupado) return
            if (a.mode != AudioManager.MODE_IN_COMMUNICATION) a.mode = AudioManager.MODE_IN_COMMUNICATION
            if (cerca && !volumenSubido && externaComunicacion() == null) {
                volumenSubido = true  // una vez por cada vez que lo pegas: si luego lo bajas con los botones, se respeta
                // el volumen del auricular (llamadas) suele estar bajo o en 0: se sube para que se oiga
                // (en el auricular, casi al maximo: a 10/15 la voz puede quedar baja en la oreja)
                val max = a.getStreamMaxVolume(AudioManager.STREAM_VOICE_CALL)
                val meta = maxOf(1, max - 1)
                if (a.getStreamVolume(AudioManager.STREAM_VOICE_CALL) < meta) {
                    a.setStreamVolume(AudioManager.STREAM_VOICE_CALL, meta, 0)
                }
            }
            val externa = externaComunicacion()
            if (externa != null && Build.VERSION.SDK_INT >= 31) {
                // en el carro o con audifonos: todo por ahi (voz y microfono); la oreja no cuenta
                if (a.communicationDevice?.id != externa.id) a.setCommunicationDevice(externa)
            } else if (Build.VERSION.SDK_INT >= 31) {
                val tipo = if (cerca) AudioDeviceInfo.TYPE_BUILTIN_EARPIECE else AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
                val actual = a.communicationDevice
                if (actual?.type != tipo) {
                    a.availableCommunicationDevices.firstOrNull { it.type == tipo }?.let { a.setCommunicationDevice(it) }
                }
            } else if (a.isBluetoothScoAvailableOffCall &&
                a.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                    it.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP }) {
                // Android 11 o menos con el carro o audifonos Bluetooth: el manos libres
                if (!scoActivo) { a.isSpeakerphoneOn = false; a.startBluetoothSco(); a.isBluetoothScoOn = true; scoActivo = true }
            } else {
                if (a.isSpeakerphoneOn == cerca) a.isSpeakerphoneOn = !cerca
            }
            // y la voz que ya esta sonando va a esa misma salida
            val p = pista
            val d = salidaPreferida()
            if (p != null && d != null && p.preferredDevice?.id != d.id) p.setPreferredDevice(d)
        } catch (e: Exception) { }
    }

    @Suppress("DEPRECATION")
    private fun modoLlamada(si: Boolean) {
        if (si == enLlamada) return
        enLlamada = si
        val sm = getSystemService(Context.SENSOR_SERVICE) as SensorManager
        if (si) {
            cerca = false
            enTelefono = false
            volumenSubido = false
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
            atascos = 0
            vigia.postDelayed(vigilarAtasco, 300)
        } else {
            sm.unregisterListener(this)
            vigia.removeCallbacks(reafirmar)
            vigia.removeCallbacks(vigilarAtasco)
            try { bloqueoPantalla?.let { if (it.isHeld) it.release() } } catch (e: Exception) { }
            bloqueoPantalla = null
            cerca = false
            val a = am()
            try {
                if (scoActivo) { a.isBluetoothScoOn = false; a.stopBluetoothSco(); scoActivo = false }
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
            if (!cerca) volumenSubido = false
            rutear()
            canal?.invokeMethod("oreja", cerca)
        }
    }

    override fun onAccuracyChanged(s: Sensor?, a: Int) {}

    private var camaraVirtual: CamaraVirtual? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        // boveda: la llave queda en el chip seguro del celular y solo se usa con tu huella
        val huella = BovedaHuella(this)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "halo/boveda")
            .setMethodCallHandler { c, r -> huella.manejar(c, r) }
        // consultas oficiales en segundo plano (mientras hablas con Halo): una pagina detras de la pantalla
        val consulta = ConsultaFondo(this)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "halo/consulta")
            .setMethodCallHandler { c, r -> consulta.manejar(c, r) }
        // lentes virtuales: la camara sigue aunque se apague la pantalla (hasta Detener)
        val canalCam = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "halo/camara")
        val cam = CamaraVirtual(applicationContext, canalCam)
        camaraVirtual = cam
        canalCam.setMethodCallHandler { c, r -> cam.manejar(c, r) }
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
                "pcmEscribir" -> {
                    val datos = call.argument<ByteArray>("pcm") ?: ByteArray(0)
                    val tasa = call.argument<Int>("tasa") ?: 24000
                    val turno = turnoVoz
                    escritor.execute {
                        if (turno != turnoVoz) return@execute  // de una respuesta que ya se interrumpio
                        try {
                            val nueva = pista == null || pistaTasa != tasa
                            val p = pistaLista(tasa)
                            if (p.playState != AudioTrack.PLAYSTATE_PLAYING) p.play()
                            if (cerca) p.setVolume(1.0f)
                            val n = escribirTodo(p, datos, turno)
                            if (n > 0 && pista === p) escritosFrames += (n / 2).toLong()
                            if (nueva || n < 0) {
                                // para encontrar fallas (una vez por respuesta): a donde sale, con que volumen y,
                                // un segundo despues, si el audio de verdad avanzo
                                val a = am()
                                val cabeza = p.playbackHeadPosition
                                fun info(extra: Map<String, Any?>) = mapOf("escritos" to n,
                                    "salida" to (p.routedDevice?.type ?: -1), "preferida" to (p.preferredDevice?.type ?: -1),
                                    "estado" to p.playState, "modo" to a.mode, "cerca" to cerca,
                                    "vol_llamada" to a.getStreamVolume(AudioManager.STREAM_VOICE_CALL),
                                    "vol_max" to a.getStreamMaxVolume(AudioManager.STREAM_VOICE_CALL),
                                    "mudo" to a.isStreamMute(AudioManager.STREAM_VOICE_CALL),
                                    "com" to (if (Build.VERSION.SDK_INT >= 31) (a.communicationDevice?.type ?: -1) else -2)) + extra
                                vigia.post { canal?.invokeMethod("pcmInfo", info(mapOf("momento" to "inicio"))) }
                                vigia.postDelayed({
                                    try {
                                        val avance = p.playbackHeadPosition - cabeza
                                        canal?.invokeMethod("pcmInfo", info(mapOf("momento" to "1s", "avanzo_ms" to avance * 1000 / tasa,
                                            "cortes" to p.underrunCount)))
                                    } catch (e: Exception) { }
                                }, 1000)
                            }
                        } catch (e: Exception) {
                            vigia.post { canal?.invokeMethod("pcmInfo", mapOf("error" to e.toString())) }
                        }
                    }
                    result.success(true)
                }
                "pcmRestante" -> {
                    // ms de voz ya mandada que el altavoz todavia no toca
                    val p = pista
                    val ms = try {
                        if (p == null || pistaTasa <= 0) 0L
                        else maxOf(0L, escritosFrames - (p.playbackHeadPosition.toLong() and 0xFFFFFFFFL)) * 1000L / pistaTasa
                    } catch (e: Exception) { 0L }
                    result.success(ms.toInt())
                }
                "pcmParar" -> {
                    callar()
                    result.success(true)
                }
                "audifonos" -> {
                    // audifonos de cable, USB o Bluetooth: se puede leer en voz alta sin que nadie mas oiga
                    val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
                    val tipos = setOf(AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
                        AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
                        AudioDeviceInfo.TYPE_USB_HEADSET, 26 /* TYPE_BLE_HEADSET */)
                    result.success(am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any { it.type in tipos })
                }
                else -> result.notImplemented()
            }
        }
        canalTel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "halo/telefono")
        Puente.canal = canalTel
        canalTel!!.setMethodCallHandler { call, result ->
            fun t(k: String) = call.argument<String>(k) ?: ""
            when (call.method) {
                "capacidades" -> result.success(capacidades())
                "contacto" -> result.success(contacto(t("nombre")))
                "contacto_editar" -> result.success(contactoEditar(t("numero"), t("nombre"),
                    (call.argument<Map<String, Any>>("campos") ?: emptyMap()).mapValues { it.value.toString() },
                    call.argument<Boolean>("quitar") == true))
                "sms" -> result.success(sms(t("numero"), t("texto")))
                "whatsapp" -> result.success(whatsapp(call.argument<String>("chat"), call.argument<String>("numero"), t("texto")))
                "llamar" -> result.success(llamar(t("numero")))
                "navegar" -> result.success(navegar(t("destino"), call.argument<String>("app")))
                "pendientes" -> result.success(Puente.sacarPendientes())
                "notificar" -> { Puente.notificar(this, t("titulo"), t("texto"), call.argument<String>("audio"),
                    call.argument<String>("reemplaza"), call.argument<Boolean>("silencioso") == true); result.success(true) }
                "pantalla" -> result.success(Puente.acc?.pantalla()
                    ?: mapOf("ok" to false, "detalle" to "Falta activar 'Controlar el celular' (Ajustes de Halo > Celular)"))
                "accion" -> result.success(Puente.acc?.accion(t("que"), call.argument<Int>("n") ?: -1, t("texto"), t("app"))
                    ?: mapOf("ok" to false, "detalle" to "Falta activar 'Controlar el celular' (Ajustes de Halo > Celular)"))
                "permisosEspeciales" -> result.success(mapOf("notificaciones" to leeNotificaciones(),
                    "superponer" to Settings.canDrawOverlays(this), "accesibilidad" to (Puente.acc != null),
                    "archivos" to Puente.leeArchivos()))
                "abrirAjuste" -> {
                    val i = when (t("cual")) {
                        "superponer" -> Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
                        "accesibilidad" -> Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                        // notas de voz de WhatsApp: "Acceso a todos los archivos" para Halo Stack
                        "archivos" -> Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:$packageName"))
                        else -> Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
                    }
                    try { startActivity(i) } catch (_: Exception) { startActivity(Intent(Settings.ACTION_SETTINGS)) }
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

    override fun onResume() {
        super.onResume()
        Puente.adelante = true
    }

    override fun onPause() {
        Puente.adelante = false
        silenciar(false)
        super.onPause()
    }

    override fun onDestroy() {
        camaraVirtual?.cerrar()
        silenciar(false)
        modoLlamada(false)
        try { escritor.execute { pistaParar() }; escritor.shutdown() } catch (_: Exception) {}
        if (receptorListo) try { unregisterReceiver(receptor) } catch (_: Exception) {}
        if (Puente.canal === canalTel) Puente.canal = null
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
notificaciones = '''package %s

import android.app.Notification
import android.content.BroadcastReceiver
import android.media.AudioAttributes
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.RemoteInput
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import io.flutter.plugin.common.MethodChannel
import java.text.Normalizer

/** Lo que comparten la actividad y el lector de notificaciones. */
object Puente {
    @Volatile var canal: MethodChannel? = null
    @Volatile var adelante = false
    @Volatile var acc: Accesibilidad? = null
    private val pendientes = mutableListOf<Map<String, Any>>()
    private val respuestas = linkedMapOf<String, Notification.Action>()  // chat -> boton "responder"
    private val principal = Handler(Looper.getMainLooper())

    private fun plano(t: String) = Normalizer.normalize(t.lowercase(), Normalizer.Form.NFD)
        .replace(Regex("\\\\p{M}+"), "").trim()

    @Synchronized fun guardarRespuesta(chat: String, a: Notification.Action) {
        respuestas.remove(chat)
        respuestas[chat] = a
        while (respuestas.size > 60) respuestas.remove(respuestas.keys.first())
    }

    fun nuevo(d: Map<String, Any>) {
        principal.post {
            val c = canal
            if (c != null) c.invokeMethod("notificacion", d)
            else synchronized(pendientes) { pendientes.add(d); if (pendientes.size > 50) pendientes.removeAt(0) }
        }
    }

    fun sacarPendientes(): List<Map<String, Any>> = synchronized(pendientes) { val l = pendientes.toList(); pendientes.clear(); l }

    /** Responde en un chat de WhatsApp con el boton "responder" de su notificacion. Devuelve null si salio bien. */
    @Synchronized fun responder(ctx: Context, chat: String, texto: String): String? {
        val buscado = plano(chat)
        val entrada = respuestas.entries.lastOrNull { plano(it.key) == buscado }
            ?: respuestas.entries.lastOrNull { plano(it.key).contains(buscado) || buscado.contains(plano(it.key)) }
            ?: return "No tengo un mensaje reciente de $chat para responder (o falta activar 'Leer y responder mensajes')"
        val a = entrada.value
        val entradas = a.remoteInputs ?: return "Ese chat no permite responder desde la notificacion"
        return try {
            val i = Intent()
            val datos = Bundle()
            for (r in entradas) datos.putCharSequence(r.resultKey, texto)
            RemoteInput.addResultsToIntent(entradas, i, datos)
            a.actionIntent.send(ctx, 0, i)
            null
        } catch (e: Exception) { "No se pudo responder: " + (e.message ?: e.toString()) }
    }

    /** Aviso de Halo (correo importante, cita, buenos dias): notificacion propia con sonido. Con "audio" (una nota
     *  de voz guardada en el celular) lleva el boton "Escuchar": tambien aparece en el reloj y suena en el celular
     *  (o en los audifonos conectados). */
    @Volatile var oyente: Notificaciones? = null

    fun notificar(ctx: Context, titulo: String, texto: String, audio: String? = null, reemplaza: String? = null,
                  silencioso: Boolean = false) {
        if (audio.isNullOrBlank() || !java.io.File(audio).exists()) { publicar(ctx, titulo, texto, null, false, silencioso); return }
        // nota de voz: si el reloj tiene la app de Halo, se le manda (texto + audio) y alli suena en el reloj;
        // entonces la notificacion del telefono no se repite en el reloj (setLocalOnly)
        Thread {
            val enReloj = try { mandarAlReloj(ctx, titulo, texto, java.io.File(audio)) } catch (_: Exception) { false }
            Handler(Looper.getMainLooper()).post {
                publicar(ctx, titulo, texto, audio, enReloj, false)
                if (!reemplaza.isNullOrBlank()) quitarDeWhatsApp(reemplaza)
            }
        }.start()
    }

    /** La de Halo (texto + Escuchar) ya esta: se quita la de WhatsApp de esa nota de voz (en el telefono y, por
     *  eso, en el reloj), asi no llegan dos. Solo si esa notificacion no tenia otros mensajes. Quitarla no marca
     *  nada como leido. Si queda sola la notificacion resumen de WhatsApp, tambien se quita. */
    private fun quitarDeWhatsApp(clave: String) {
        val o = oyente ?: return
        try {
            o.cancelNotification(clave)
            val activas = o.activeNotifications ?: return
            val wa = activas.filter { it.packageName == "com.whatsapp" || it.packageName == "com.whatsapp.w4b" }
            val hijas = wa.filter { it.notification.flags and Notification.FLAG_GROUP_SUMMARY == 0 }
            if (hijas.isEmpty()) wa.forEach { o.cancelNotification(it.key) }
        } catch (_: Exception) {}
    }

    /** Manda la nota al reloj SOLO por Bluetooth: canal directo telefono-reloj (ChannelClient), sin guardar
     *  nada en la nube de Google. Si el reloj no esta conectado por Bluetooth ahora, no se manda (la notificacion
     *  del telefono queda como siempre). */
    private fun mandarAlReloj(ctx: Context, titulo: String, texto: String, f: java.io.File): Boolean {
        val w = com.google.android.gms.wearable.Wearable.getCapabilityClient(ctx)
        val caps = com.google.android.gms.tasks.Tasks.await(
            w.getCapability("halo_reloj", com.google.android.gms.wearable.CapabilityClient.FILTER_REACHABLE),
            5, java.util.concurrent.TimeUnit.SECONDS)
        val nodo = caps.nodes.firstOrNull { it.isNearby } ?: return false  // isNearby = conectado directo (Bluetooth)
        val canales = com.google.android.gms.wearable.Wearable.getChannelClient(ctx)
        val canal = com.google.android.gms.tasks.Tasks.await(canales.openChannel(nodo.id, "/nota"),
            10, java.util.concurrent.TimeUnit.SECONDS)
        try {
            val salida = com.google.android.gms.tasks.Tasks.await(canales.getOutputStream(canal),
                10, java.util.concurrent.TimeUnit.SECONDS)
            java.io.DataOutputStream(java.io.BufferedOutputStream(salida)).use { d ->
                val audio = f.readBytes()
                d.writeUTF(titulo.take(200))
                d.writeUTF(texto.take(4000))
                d.writeInt(audio.size)
                d.write(audio)
            }
        } finally {
            try { canales.close(canal) } catch (_: Exception) {}
        }
        return true
    }

    private fun publicar(ctx: Context, titulo: String, texto: String, audio: String?, soloTelefono: Boolean,
                         silencioso: Boolean = false) {
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        // el resumen de lo que no merecia interrumpirte va por un canal que no suena ni vibra
        val canal = if (silencioso) "halo_resumen" else "halo_avisos"
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(NotificationChannel("halo_avisos", "Avisos de Halo", NotificationManager.IMPORTANCE_HIGH))
            nm.createNotificationChannel(NotificationChannel("halo_resumen", "Resumen de Halo (sin sonido)", NotificationManager.IMPORTANCE_LOW))
        }
        val abrir = ctx.packageManager.getLaunchIntentForPackage(ctx.packageName)
        val pi = PendingIntent.getActivity(ctx, 7, abrir, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = (if (Build.VERSION.SDK_INT >= 26) Notification.Builder(ctx, canal)
                 else @Suppress("DEPRECATION") Notification.Builder(ctx))
            .setSmallIcon(ctx.applicationInfo.icon)
            .setContentTitle(titulo)
            .setContentText(texto)
            .setStyle(Notification.BigTextStyle().bigText(texto))
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setLocalOnly(soloTelefono)
            .apply {
                if (!audio.isNullOrBlank() && java.io.File(audio).exists()) {
                    val oir = Intent(ctx, EscucharNota::class.java).putExtra("ruta", audio)
                    val po = PendingIntent.getBroadcast(ctx, audio.hashCode(), oir,
                        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                    addAction(Notification.Action.Builder(null, "▶ Escuchar", po).build())
                }
            }
            .build()
        try { nm.notify(5000 + (System.currentTimeMillis() %% 1000).toInt(), n) } catch (_: SecurityException) {}
    }

    /** Permiso "Acceso a todos los archivos" (para leer las notas de voz que WhatsApp ya guardo en el celular). */
    fun leeArchivos(): Boolean = Build.VERSION.SDK_INT >= 30 && android.os.Environment.isExternalStorageManager()

    private val notasEnviadas = java.util.Collections.synchronizedSet(mutableSetOf<String>())

    /** La nota de voz recien llegada: WhatsApp la descarga sola en el celular, asi que se lee el archivo sin abrir
     *  el chat (no aparece como leido para quien la mando). La mas nueva de los ultimos 3 minutos que no se haya
     *  enviado ya. */
    fun notaDeVozNueva(): java.io.File? {
        if (!leeArchivos()) return null
        val raiz = android.os.Environment.getExternalStorageDirectory()
        val carpetas = listOf(
            "Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Voice Notes",
            "Android/media/com.whatsapp.w4b/WhatsApp Business/Media/WhatsApp Business Voice Notes",
            "WhatsApp/Media/WhatsApp Voice Notes")
        val limite = System.currentTimeMillis() - 180_000
        val candidatas = carpetas.map { java.io.File(raiz, it) }.filter { it.isDirectory }
            .flatMap { c -> (c.listFiles() ?: arrayOf()).flatMap { s -> if (s.isDirectory) (s.listFiles() ?: arrayOf()).toList() else listOf(s) } }
            .filter { it.isFile && it.lastModified() >= limite && it.length() in 1..8_000_000 && it.absolutePath !in notasEnviadas }
        val f = candidatas.maxByOrNull { it.lastModified() } ?: return null
        notasEnviadas.add(f.absolutePath)
        return f
    }

    /** Android no deja abrir apps desde segundo plano: un aviso que abre la app al tocarlo. */
    fun avisoParaAbrir(ctx: Context, intent: Intent, titulo: String) {
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26)
            nm.createNotificationChannel(NotificationChannel("halo_acciones", "Acciones de Halo", NotificationManager.IMPORTANCE_HIGH))
        val pi = PendingIntent.getActivity(ctx, (System.currentTimeMillis() %% 100000).toInt(), intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = (if (Build.VERSION.SDK_INT >= 26) Notification.Builder(ctx, "halo_acciones")
                 else @Suppress("DEPRECATION") Notification.Builder(ctx))
            .setSmallIcon(ctx.applicationInfo.icon)
            .setContentTitle("Halo Stack")
            .setContentText(titulo)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .build()
        try { nm.notify(4300 + (System.currentTimeMillis() %% 100).toInt(), n) } catch (_: SecurityException) {}
    }
}

/** Controlar el celular (como un asistente con manos): lee lo que hay en pantalla y toca, escribe o
 *  desliza. Solo actua cuando la PC lo pide por un pedido tuyo; lo delicado (enviar, pagar, borrar...)
 *  necesita tu "si" antes. */
class Accesibilidad : android.accessibilityservice.AccessibilityService() {
    private val nodos = mutableListOf<android.view.accessibility.AccessibilityNodeInfo>()

    override fun onServiceConnected() { Puente.acc = this }
    override fun onAccessibilityEvent(e: android.view.accessibility.AccessibilityEvent?) {}
    override fun onInterrupt() {}
    override fun onDestroy() {
        if (Puente.acc === this) Puente.acc = null
        super.onDestroy()
    }

    private fun plano(t: String) = Normalizer.normalize(t.lowercase(), Normalizer.Form.NFD)
        .replace(Regex("\\\\p{M}+"), "").trim()

    fun pantalla(): Map<String, Any> {
        nodos.clear()
        val lista = mutableListOf<Map<String, Any>>()
        val raiz = rootInActiveWindow ?: return mapOf("ok" to false, "detalle" to "No veo la pantalla (esta bloqueada?)")
        fun rec(n: android.view.accessibility.AccessibilityNodeInfo?, prof: Int) {
            if (n == null || prof > 40 || nodos.size >= 180) return
            val t = n.text?.toString()?.trim() ?: ""
            val d = n.contentDescription?.toString()?.trim() ?: ""
            if (n.isVisibleToUser && (t.isNotEmpty() || d.isNotEmpty() || n.isClickable || n.isEditable || n.isScrollable)) {
                nodos.add(n)
                lista.add(mapOf("n" to (nodos.size - 1), "t" to t.take(80), "d" to d.take(60),
                    "c" to n.isClickable, "e" to n.isEditable, "s" to n.isScrollable))
            }
            for (i in 0 until n.childCount) rec(n.getChild(i), prof + 1)
        }
        rec(raiz, 0)
        return mapOf("ok" to true, "app" to (raiz.packageName?.toString() ?: ""), "nodos" to lista)
    }

    private fun tocarEn(n: android.view.accessibility.AccessibilityNodeInfo): Boolean {
        var x: android.view.accessibility.AccessibilityNodeInfo? = n
        while (x != null && !x.isClickable) x = x.parent
        if (x != null && x.performAction(android.view.accessibility.AccessibilityNodeInfo.ACTION_CLICK)) return true
        val r = android.graphics.Rect()
        n.getBoundsInScreen(r)
        val camino = android.graphics.Path()
        camino.moveTo(r.exactCenterX(), r.exactCenterY())
        val gesto = android.accessibilityservice.GestureDescription.Builder()
            .addStroke(android.accessibilityservice.GestureDescription.StrokeDescription(camino, 0, 60)).build()
        return dispatchGesture(gesto, null, null)
    }

    fun accion(tipo: String, n: Int, texto: String, app: String): Map<String, Any> {
        val nodo = nodos.getOrNull(n)
        val ok: Boolean = when (tipo) {
            "atras" -> performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK)
            "inicio" -> performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_HOME)
            "abrir" -> {
                val buscado = plano(app)
                val lanzador = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                val apps = packageManager.queryIntentActivities(lanzador, 0)
                val hallada = apps.firstOrNull { plano(it.loadLabel(packageManager).toString()) == buscado }
                    ?: apps.firstOrNull { plano(it.loadLabel(packageManager).toString()).contains(buscado) }
                if (hallada == null) return mapOf("ok" to false, "detalle" to "No encontre la app $app")
                val i = packageManager.getLaunchIntentForPackage(hallada.activityInfo.packageName)
                    ?: return mapOf("ok" to false, "detalle" to "No se puede abrir $app")
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                startActivity(i)
                true
            }
            "tocar" -> nodo != null && tocarEn(nodo)
            "escribir" -> {
                val campo = if (nodo != null && nodo.isEditable) nodo
                            else rootInActiveWindow?.findFocus(android.view.accessibility.AccessibilityNodeInfo.FOCUS_INPUT)
                val datos = Bundle()
                datos.putCharSequence(android.view.accessibility.AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, texto)
                campo != null && campo.performAction(android.view.accessibility.AccessibilityNodeInfo.ACTION_SET_TEXT, datos)
            }
            "deslizar" -> {
                val desl = (if (nodo != null && nodo.isScrollable) nodo else nodos.firstOrNull { it.isScrollable })
                val accionScroll = if (texto == "arriba") android.view.accessibility.AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                                   else android.view.accessibility.AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                desl != null && desl.performAction(accionScroll)
            }
            else -> return mapOf("ok" to false, "detalle" to "accion desconocida: $tipo")
        }
        return if (ok) mapOf("ok" to true) else mapOf("ok" to false, "detalle" to "No pude $tipo")
    }
}

/** Lee las notificaciones de WhatsApp y SMS (con tu permiso) para contarte que llego y poder responder. */
class Notificaciones : NotificationListenerService() {
    private val apps = mapOf(
        "com.whatsapp" to "whatsapp", "com.whatsapp.w4b" to "whatsapp",
        "com.samsung.android.messaging" to "sms", "com.google.android.apps.messaging" to "sms",
        "com.discord" to "discord")

    /** Que hiciste con la notificacion: la abriste (tocar) o la deslizaste sin abrir. Solo eso (sin texto): asi
     *  Halo aprende que chats y grupos sigues. Lo que quita WhatsApp solo o Halo no cuenta. */
    override fun onNotificationRemoved(sbn: StatusBarNotification, rankingMap: RankingMap, reason: Int) {
        val app = apps[sbn.packageName] ?: return
        val n = sbn.notification ?: return
        if (n.flags and Notification.FLAG_GROUP_SUMMARY != 0) return
        val como = when (reason) {
            REASON_CLICK -> "abrio"
            REASON_CANCEL -> "descarto"
            else -> return
        }
        val ex = n.extras ?: return
        val titulo = ex.getCharSequence(Notification.EXTRA_TITLE)?.toString() ?: return
        val grupo = ex.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)?.toString()
        val chat = grupo ?: titulo.substringBefore(": ").substringBefore(" (")
        if (chat.isBlank()) return
        val esGrupo = grupo != null ||
            (Build.VERSION.SDK_INT >= 28 && ex.getBoolean(Notification.EXTRA_IS_GROUP_CONVERSATION, false))
        Puente.nuevo(mapOf<String, Any>("app" to app, "chat" to chat, "de" to chat, "texto" to "",
            "quitada" to como, "grupo" to esGrupo, "cuando" to (System.currentTimeMillis() / 1000.0)))
    }

    private val voz = Regex("🎤|mensaje de voz|nota de voz|voice message", RegexOption.IGNORE_CASE)

    override fun onListenerConnected() { Puente.oyente = this }
    override fun onListenerDisconnected() { if (Puente.oyente === this) Puente.oyente = null }

    /** Esta notificacion de WhatsApp trae SOLO notas de voz (ningun texto que te perderias si se quita). */
    private fun soloNotas(ex: Bundle, texto: String): Boolean {
        val msgs = if (Build.VERSION.SDK_INT >= 24)
            ex.getParcelableArray(Notification.EXTRA_MESSAGES)?.mapNotNull { (it as? Bundle)?.getCharSequence("text")?.toString() }
        else null
        return if (msgs.isNullOrEmpty()) voz.containsMatchIn(texto) else msgs.all { voz.containsMatchIn(it) }
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        val app = apps[sbn.packageName] ?: return
        val n = sbn.notification ?: return
        if (n.flags and Notification.FLAG_GROUP_SUMMARY != 0) return
        val ex = n.extras ?: return
        val titulo = ex.getCharSequence(Notification.EXTRA_TITLE)?.toString() ?: return
        val texto = ex.getCharSequence(Notification.EXTRA_TEXT)?.toString() ?: return
        val grupo = ex.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)?.toString()
        // en grupos el titulo suele ser "Grupo: Persona"
        val chat = grupo ?: titulo.substringBefore(": ").substringBefore(" (")
        val de = if (grupo != null) titulo.substringAfter(": ", titulo) else chat
        if (texto.isBlank() || chat.isBlank()) return
        n.actions?.firstOrNull { it.remoteInputs?.isNotEmpty() == true }?.let { Puente.guardarRespuesta(chat, it) }
        val esGrupo = grupo != null ||
            (Build.VERSION.SDK_INT >= 28 && ex.getBoolean(Notification.EXTRA_IS_GROUP_CONVERSATION, false))
        val datos = mapOf<String, Any>("app" to app, "chat" to chat, "de" to de, "texto" to texto,
            "cuando" to (sbn.postTime / 1000.0), "grupo" to esGrupo)
        val esNota = app == "whatsapp" && !esGrupo && voz.containsMatchIn(texto)
        if (!esNota || !Puente.leeArchivos()) { Puente.nuevo(datos); return }
        val conClave = if (soloNotas(ex, texto)) datos + ("wa_clave" to sbn.key) else datos
        // nota de voz de un chat personal: se espera un momento a que WhatsApp termine de guardarla
        Thread {
            var f: java.io.File? = null
            for (i in 0 until 8) { Thread.sleep(1000); f = Puente.notaDeVozNueva(); if (f != null) break }
            val extra = if (f != null) try {
                mapOf("nota_voz" to android.util.Base64.encodeToString(f.readBytes(), android.util.Base64.NO_WRAP),
                      "nota_ruta" to f.absolutePath)
            } catch (_: Exception) { emptyMap<String, String>() } else emptyMap<String, String>()
            Puente.nuevo(conClave + extra)
        }.start()
    }
}

/** Boton "Escuchar" de la notificacion (en el celular o desde el reloj): reproduce la nota de voz. */
class EscucharNota : BroadcastReceiver() {
    companion object { private var reproductor: android.media.MediaPlayer? = null }

    override fun onReceive(ctx: Context, intent: Intent) {
        val ruta = intent.getStringExtra("ruta") ?: return
        try {
            reproductor?.release()
            reproductor = android.media.MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                setDataSource(ruta)
                setOnCompletionListener { it.release(); if (reproductor === it) reproductor = null }
                prepare()
                start()
            }
        } catch (e: Exception) {
            android.widget.Toast.makeText(ctx, "No pude reproducir la nota de voz", android.widget.Toast.LENGTH_SHORT).show()
        }
    }
}
''' % ns
BOVEDA_KT = r'''package PAQUETE

import android.app.Activity
import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.Base64
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.Mac
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Boveda de Halo en el celular. La llave maestra se guarda cifrada con una llave del chip seguro (Android Keystore)
 * que SOLO se puede usar despues de tu huella (biometria fuerte). Si cambian las huellas del celular, esa llave se
 * invalida y hay que volver a activar la huella con tu contrasena.
 * - firmar: con tu huella firma un reto de la PC (asi la PC sabe que pusiste el dedo) sin que la llave salga.
 * - leer: con tu huella entrega la llave (solo para abrir la boveda en una PC nueva o restaurar una copia).
 */
class BovedaHuella(private val act: Activity) {
    private val alias = "halo_boveda"
    private fun prefs() = act.getSharedPreferences("halo_boveda", Context.MODE_PRIVATE)

    private fun estado(): String {
        if (Build.VERSION.SDK_INT < 30) return "android_viejo"
        val bm = act.getSystemService(BiometricManager::class.java) ?: return "sin_huella"
        return when (bm.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG)) {
            BiometricManager.BIOMETRIC_SUCCESS -> "si"
            BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> "sin_huella_registrada"
            else -> "sin_huella"
        }
    }

    private fun almacen(): KeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun llaveNueva(): SecretKey {
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setUserAuthenticationRequired(true)
            .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
            .setInvalidatedByBiometricEnrollment(true)
            .build())
        return gen.generateKey()
    }

    private fun borrar() {
        try { almacen().deleteEntry(alias) } catch (e: Exception) { }
        prefs().edit().clear().apply()
    }

    private fun pedir(cipher: Cipher, subtitulo: String, alTerminar: (Cipher?, String?) -> Unit) {
        var listo = false
        fun fin(c: Cipher?, e: String?) { if (!listo) { listo = true; alTerminar(c, e) } }
        val prompt = BiometricPrompt.Builder(act)
            .setTitle("Halo · Bóveda")
            .setSubtitle(subtitulo)
            .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
            .setNegativeButton("Cancelar", act.mainExecutor) { _, _ -> fin(null, "cancelado") }
            .build()
        prompt.authenticate(BiometricPrompt.CryptoObject(cipher), CancellationSignal(), act.mainExecutor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(r: BiometricPrompt.AuthenticationResult) {
                    fin(r.cryptoObject?.cipher, null)
                }
                override fun onAuthenticationError(codigo: Int, msg: CharSequence) {
                    fin(null, msg.toString())
                }
            })
    }

    /** Prepara el descifrado (o null si no hay llave / se invalido). */
    private fun descifrador(): Pair<Cipher?, String?> {
        val iv = prefs().getString("iv", null) ?: return Pair(null, "sin_llave")
        val llave = almacen().getKey(alias, null) as? SecretKey ?: return Pair(null, "sin_llave")
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        return try {
            c.init(Cipher.DECRYPT_MODE, llave, GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
            Pair(c, null)
        } catch (e: KeyPermanentlyInvalidatedException) {
            borrar()
            Pair(null, "invalidada")
        }
    }

    fun manejar(call: MethodCall, result: MethodChannel.Result) {
        var respondido = false
        fun ok(v: Any?) { if (!respondido) { respondido = true; result.success(v) } }
        fun mal(c: String, m: String) { if (!respondido) { respondido = true; result.error(c, m, null) } }
        try {
            if (call.method == "estado") {
                ok(mapOf("estado" to estado(), "guardada" to prefs().contains("datos")))
                return
            }
            if (call.method == "borrar") { borrar(); ok(true); return }
            if (estado() != "si") { mal("sin_huella", "Este celular no tiene huella disponible"); return }
            when (call.method) {
                "guardar" -> {
                    val datos = Base64.decode(call.argument<String>("llave") ?: "", Base64.NO_WRAP)
                    borrar()
                    val c = Cipher.getInstance("AES/GCM/NoPadding")
                    c.init(Cipher.ENCRYPT_MODE, llaveNueva())
                    pedir(c, "Pon tu huella para guardar la llave de tu bóveda en este celular") { cc, err ->
                        if (cc == null) { borrar(); mal("cancelado", err ?: "cancelado"); return@pedir }
                        try {
                            val ct = cc.doFinal(datos)
                            prefs().edit().putString("iv", Base64.encodeToString(cc.iv, Base64.NO_WRAP))
                                .putString("datos", Base64.encodeToString(ct, Base64.NO_WRAP)).apply()
                            ok(true)
                        } catch (e: Exception) { borrar(); mal("error", e.toString()) }
                    }
                }
                "firmar", "leer" -> {
                    val (c, err) = descifrador()
                    if (c == null) {
                        mal(err ?: "sin_llave", if (err == "invalidada")
                            "Cambiaron las huellas del celular: vuelve a activar la huella en la Bóveda"
                        else "La huella no está activada en este celular")
                        return
                    }
                    val datos = Base64.decode(prefs().getString("datos", "") ?: "", Base64.NO_WRAP)
                    pedir(c, call.argument<String>("motivo") ?: "Pon tu huella") { cc, e ->
                        if (cc == null) { mal("cancelado", e ?: "cancelado"); return@pedir }
                        try {
                            val llave = cc.doFinal(datos)
                            if (call.method == "leer") {
                                ok(Base64.encodeToString(llave, Base64.NO_WRAP))
                            } else {
                                val mac = Mac.getInstance("HmacSHA256")
                                mac.init(SecretKeySpec(llave, "HmacSHA256"))
                                val firma = mac.doFinal((call.argument<String>("texto") ?: "").toByteArray(Charsets.UTF_8))
                                java.util.Arrays.fill(llave, 0.toByte())
                                ok(Base64.encodeToString(firma, Base64.NO_WRAP))
                            }
                        } catch (x: Exception) { mal("error", x.toString()) }
                    }
                }
                else -> result.notImplemented()
            }
        } catch (e: Exception) { mal("error", e.toString()) }
    }
}
'''

CONSULTA_KT = r'''package PAQUETE

import android.annotation.SuppressLint
import android.app.Activity
import android.os.Handler
import android.os.Looper
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.json.JSONArray

/**
 * Consulta oficial (corte, USCIS) hecha por el celular sin mostrar nada: una pagina de verdad (WebView) puesta
 * DETRAS de la pantalla de Halo, para que funcione mientras hablas o manejas. Halo llena, consulta y lee el
 * resultado. Si la pagina pide "no soy un robot", NO se resuelve: se devuelve "robot" y el usuario la hace luego.
 */
class ConsultaFondo(private val act: Activity) {
    private val ui = Handler(Looper.getMainLooper())

    // ---------------------------------------------------------------- navegador del celular (lo maneja Halo)
    private var nav: WebView? = null
    private var navPend: MethodChannel.Result? = null
    private var navCargado: (() -> Unit)? = null
    private var navUso = 0L

    @SuppressLint("SetJavaScriptEnabled")
    private fun navegador(): WebView {
        nav?.let { return it }
        val contenedor = act.findViewById<FrameLayout>(android.R.id.content)
        val w = WebView(act)
        w.settings.javaScriptEnabled = true
        w.settings.domStorageEnabled = true
        w.addJavascriptInterface(object {
            @JavascriptInterface
            fun postMessage(m: String) {
                ui.post { val r = navPend; navPend = null; r?.success(m) }
            }
        }, "HaloWeb")
        w.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView?, u: String?) {
                val f = navCargado
                navCargado = null
                if (f != null) ui.postDelayed({ f() }, 1500)
            }
        }
        // detras de la pantalla de Halo, del tamano de la pantalla
        contenedor.addView(w, 0, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT))
        nav = w
        return w
    }

    private fun web(call: MethodCall, result: MethodChannel.Result) {
        val url = call.argument<String>("url") ?: ""
        val js = call.argument<String>("js") ?: ""
        ui.post {
            navPend?.success(null)
            navPend = result
            val w = navegador()
            navUso = System.currentTimeMillis()
            var hecho = false
            val correr: () -> Unit = { if (!hecho) { hecho = true; w.evaluateJavascript(js, null) } }
            if (url.isNotEmpty()) {
                navCargado = correr
                w.loadUrl(url)
                ui.postDelayed({ correr() }, 25000)
            } else {
                correr()
            }
            ui.postDelayed({
                if (navPend === result) { navPend = null; result.error("tiempo", "la pagina no respondio", null) }
            }, 70000)
            ui.postDelayed({
                if (System.currentTimeMillis() - navUso > 14 * 60000) {
                    val contenedor = act.findViewById<FrameLayout>(android.R.id.content)
                    nav?.let { contenedor.removeView(it); it.destroy() }
                    nav = null
                }
            }, 15 * 60000L)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    fun manejar(call: MethodCall, result: MethodChannel.Result) {
        if (call.method == "web") { web(call, result); return }
        if (call.method != "hacer") { result.notImplemented(); return }
        val url = call.argument<String>("url") ?: ""
        val llenar = call.argument<String>("llenar") ?: ""
        val consultar = call.argument<String>("consultar") ?: ""
        val listo = Regex(call.argument<String>("listo_si") ?: "(?!)", RegexOption.IGNORE_CASE)
        ui.post {
            var terminado = false
            var consultado = false
            var llenando = false
            var intentos = 0
            var vueltas = 0
            var conRobot = 0
            val contenedor = act.findViewById<FrameLayout>(android.R.id.content)
            val web = WebView(act)
            fun fin(estado: String, texto: String) {
                if (terminado) return
                terminado = true
                ui.post {
                    try { contenedor.removeView(web); web.destroy() } catch (e: Exception) { }
                }
                result.success(mapOf("estado" to estado, "texto" to texto))
            }
            fun texto(alTener: (String) -> Unit) {
                web.evaluateJavascript("document.body ? document.body.innerText : ''") { r ->
                    alTener(try { JSONArray("[" + (r ?: "\"\"") + "]").getString(0) } catch (e: Exception) { r ?: "" })
                }
            }
            fun vigilar() {
                if (terminado) return
                if (vueltas++ > 120) { fin("fallo", "no salio el resultado"); return }
                texto { t ->
                    if (listo.containsMatchIn(t)) {
                        ui.postDelayed({ texto { t2 -> fin("listo", t2) } }, 800)
                    } else {
                        web.evaluateJavascript("[...document.querySelectorAll('iframe')].some(f => " +
                            "/captcha|challenge|turnstile/i.test(f.src || f.title || ''))") { r ->
                            conRobot = if (r == "true") conRobot + 1 else 0
                            if (conRobot > 12) fin("robot", t) else ui.postDelayed({ vigilar() }, 1000)
                        }
                    }
                }
            }
            fun llenarYa() {
                if (terminado || consultado || llenando) return
                llenando = true
                web.evaluateJavascript(llenar, null)
            }
            web.settings.javaScriptEnabled = true
            web.settings.domStorageEnabled = true
            web.addJavascriptInterface(object {
                @JavascriptInterface
                fun postMessage(m: String) {
                    ui.post {
                        val que = m.substringBefore("|")
                        val r = m.substringAfter("|", "")
                        if (que == "llenar") {
                            llenando = false
                            if (r.startsWith("listo")) {
                                consultado = true
                                web.evaluateJavascript(consultar, null)
                            } else if (intentos++ < 20) {
                                ui.postDelayed({ llenarYa() }, 2000)
                            } else {
                                fin("fallo", "no se pudo llenar: " + r)
                            }
                        } else if (que == "consultar") {
                            ui.postDelayed({ vigilar() }, 1000)
                        }
                    }
                }
            }, "HaloCanal")
            web.webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView?, u: String?) {
                    if (!consultado) ui.postDelayed({ llenarYa() }, 1200)
                }
            }
            // detras de la pantalla de Halo (la tapa), con tamano de pantalla para que la pagina se dibuje normal
            contenedor.addView(web, 0, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT))
            web.loadUrl(url)
            ui.postDelayed({ fin("fallo", "se acabo el tiempo") }, 240000)
        }
    }
}
'''

CAMARA_KT = r'''package PAQUETE

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import android.view.OrientationEventListener
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.ByteArrayOutputStream

/**
 * Camara de los lentes virtuales. No depende de ninguna pantalla: sigue con el celular bloqueado o en otra app
 * (la protege el servicio en primer plano de tipo camara). Manda unas 3 imagenes JPEG por segundo a Flutter. Si
 * otra app le quita la camara, lo intenta de nuevo cada 3 segundos hasta que se detiene.
 */
class CamaraVirtual(private val ctx: Context, private val canal: MethodChannel) {
    private val ui = Handler(Looper.getMainLooper())
    @Volatile private var activa = false
    private var hilo: HandlerThread? = null
    private var h: Handler? = null
    // lo de abajo solo se toca desde el hilo de la camara
    private var camara: CameraDevice? = null
    private var sesion: CameraCaptureSession? = null
    private var lector: ImageReader? = null
    private var lectorFoto: ImageReader? = null
    private var pideFoto: MethodChannel.Result? = null
    private var ultimo = 0L
    private var ultimaImagen = 0L
    private var abriendoDesde = 0L
    private var sinFoto = false
    private var sensor = 90
    @Volatile private var giro = 0  // como esta sostenido el celular: 0, 90, 180, 270
    private var orientacion: OrientationEventListener? = null

    fun manejar(c: MethodCall, r: MethodChannel.Result) {
        when (c.method) {
            "abrir" -> { abrir(); r.success(true) }
            "cerrar" -> { cerrar(); r.success(true) }
            "foto" -> foto(r)
            else -> r.notImplemented()
        }
    }

    /** Una foto grande (para leer un papel) sin parar el video. Contesta el JPEG, o null si no se pudo en 4 s. */
    private fun foto(r: MethodChannel.Result) {
        val hh = h
        if (!activa || hh == null) { r.success(null); return }
        hh.post {
            val c = camara
            val s = sesion
            val l = lectorFoto
            if (c == null || s == null || l == null || pideFoto != null) {
                ui.post { r.success(null) }
                return@post
            }
            pideFoto = r
            try {
                val p = c.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE)
                p.addTarget(l.surface)
                p.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
                p.set(CaptureRequest.JPEG_ORIENTATION, (sensor + giro) % 360)
                p.set(CaptureRequest.JPEG_QUALITY, 88.toByte())
                s.capture(p.build(), null, hh)
                hh.postDelayed({ if (pideFoto === r) entregarFoto(null) }, 4000)
            } catch (_: Exception) {
                entregarFoto(null)
            }
        }
    }

    private fun entregarFoto(b: ByteArray?) {
        val r = pideFoto ?: return
        pideFoto = null
        ui.post { r.success(b) }
    }

    private fun alLlegarFoto(l: ImageReader) {
        val im = try { l.acquireLatestImage() } catch (_: Exception) { null } ?: return
        try {
            val buf = im.planes[0].buffer
            val b = ByteArray(buf.remaining())
            buf.get(b)
            entregarFoto(b)
        } catch (_: Exception) {
            entregarFoto(null)
        } finally {
            im.close()
        }
    }

    private fun abrir() {
        if (activa) return
        activa = true
        val t = HandlerThread("camara-virtual").also { it.start() }
        hilo = t
        val hh = Handler(t.looper)
        h = hh
        orientacion = object : OrientationEventListener(ctx) {
            override fun onOrientationChanged(o: Int) {
                if (o != ORIENTATION_UNKNOWN) giro = (o + 45) / 90 * 90 % 360
            }
        }.also { if (it.canDetectOrientation()) it.enable() }
        hh.post(vigilar)
    }

    fun cerrar() {
        if (!activa) return
        activa = false
        orientacion?.disable()
        orientacion = null
        val t = hilo
        h?.removeCallbacksAndMessages(null)
        h?.post {
            soltar()
            t?.quitSafely()
        }
        hilo = null
        h = null
    }

    /** Cada 3 segundos: si no hay camara, o lleva 6 segundos sin dar imagenes, se (re)abre. */
    private val vigilar = object : Runnable {
        override fun run() {
            if (!activa) return
            val ahora = SystemClock.elapsedRealtime()
            val abriendo = abriendoDesde != 0L && ahora - abriendoDesde < 6000
            if (!abriendo && (camara == null || ahora - ultimaImagen > 6000)) {
                soltar()
                conectar()
            }
            h?.postDelayed(this, 3000)
        }
    }

    private fun soltar() {
        try { sesion?.close() } catch (_: Exception) {}
        try { camara?.close() } catch (_: Exception) {}
        try { lector?.close() } catch (_: Exception) {}
        try { lectorFoto?.close() } catch (_: Exception) {}
        lectorFoto = null
        entregarFoto(null)
        sesion = null
        camara = null
        lector = null
        abriendoDesde = 0L
    }

    private fun falla(e: String) {
        if (activa) ui.post { canal.invokeMethod("error", e) }
    }

    @SuppressLint("MissingPermission")
    private fun conectar() {
        val hh = h ?: return
        try {
            val m = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
            val id = m.cameraIdList.firstOrNull {
                m.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK
            } ?: m.cameraIdList.firstOrNull() ?: return falla("este celular no tiene camara")
            val info = m.getCameraCharacteristics(id)
            sensor = info.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90
            // la mas cercana a 640x480: se ve bien y viaja rapido
            val medida = info.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
                ?.getOutputSizes(ImageFormat.YUV_420_888)
                ?.minByOrNull { Math.abs(it.width - 640) + Math.abs(it.height - 480) }
                ?: return falla("la camara no da imagenes")
            val l = ImageReader.newInstance(medida.width, medida.height, ImageFormat.YUV_420_888, 3)
            l.setOnImageAvailableListener({ alLlegar(it) }, hh)
            lector = l
            // para leer papeles: una foto de unos 5 megapixeles. Si este celular no puede con las dos, sigue solo el video
            val grande = if (sinFoto) null else info.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
                ?.getOutputSizes(ImageFormat.JPEG)
                ?.minByOrNull { Math.abs(it.width - 2560) + Math.abs(it.height - 1920) }
            lectorFoto = grande?.let {
                ImageReader.newInstance(it.width, it.height, ImageFormat.JPEG, 2).also { f ->
                    f.setOnImageAvailableListener({ x -> alLlegarFoto(x) }, hh)
                }
            }
            abriendoDesde = SystemClock.elapsedRealtime()
            m.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(c: CameraDevice) {
                    if (!activa || lector !== l) { c.close(); return }
                    camara = c
                    empezar(c, l, hh)
                }
                override fun onDisconnected(c: CameraDevice) {
                    c.close()
                    if (lector === l) { soltar(); falla("otra app la esta usando") }
                }
                override fun onError(c: CameraDevice, e: Int) {
                    c.close()
                    if (lector === l) { soltar(); falla("error $e") }
                }
            }, hh)
        } catch (e: Exception) {
            soltar()
            falla(e.message ?: e.toString())
        }
    }

    @Suppress("DEPRECATION")
    private fun empezar(c: CameraDevice, l: ImageReader, hh: Handler) {
        try {
            c.createCaptureSession(listOfNotNull(l.surface, lectorFoto?.surface), object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(s: CameraCaptureSession) {
                    if (!activa || camara !== c) { s.close(); return }
                    try {
                        val p = c.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW)
                        p.addTarget(l.surface)
                        p.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
                        s.setRepeatingRequest(p.build(), null, hh)
                        sesion = s
                        ultimaImagen = SystemClock.elapsedRealtime()
                        abriendoDesde = 0L
                    } catch (e: Exception) {
                        soltar()
                        falla(e.message ?: e.toString())
                    }
                }
                override fun onConfigureFailed(s: CameraCaptureSession) {
                    if (camara === c) { sinFoto = true; soltar(); falla("no se pudo configurar") }
                }
            }, hh)
        } catch (e: Exception) {
            if (lectorFoto != null) sinFoto = true  // quiza no puede con las dos salidas: solo el video
            soltar()
            falla(e.message ?: e.toString())
        }
    }

    private fun alLlegar(l: ImageReader) {
        val im = try { l.acquireLatestImage() } catch (_: Exception) { null } ?: return
        try {
            val ahora = SystemClock.elapsedRealtime()
            ultimaImagen = ahora
            if (!activa || ahora - ultimo < 300) return
            ultimo = ahora
            val jpeg = aJpeg(im)
            ui.post { if (activa) canal.invokeMethod("cuadro", jpeg) }
        } catch (e: Exception) {
            falla(e.message ?: e.toString())
        } finally {
            im.close()
        }
    }

    /** YUV de la camara a JPEG, ya derecho segun como esta sostenido el celular. */
    private fun aJpeg(im: Image): ByteArray {
        val w = im.width
        val alto = im.height
        val nv21 = ByteArray(w * alto * 3 / 2)
        val y = im.planes[0]
        for (f in 0 until alto) {
            y.buffer.position(f * y.rowStride)
            y.buffer.get(nv21, f * w, w)
        }
        val u = im.planes[1]
        val v = im.planes[2]
        var i = w * alto
        for (f in 0 until alto / 2) for (c in 0 until w / 2) {
            nv21[i++] = v.buffer.get(f * v.rowStride + c * v.pixelStride)
            nv21[i++] = u.buffer.get(f * u.rowStride + c * u.pixelStride)
        }
        val crudo = ByteArrayOutputStream()
        YuvImage(nv21, ImageFormat.NV21, w, alto, null).compressToJpeg(Rect(0, 0, w, alto), 85, crudo)
        val grados = (sensor + giro) % 360
        if (grados == 0) return crudo.toByteArray()
        val b = BitmapFactory.decodeByteArray(crudo.toByteArray(), 0, crudo.size())
        val derecho = Bitmap.createBitmap(b, 0, 0, b.width, b.height, Matrix().apply { postRotate(grados.toFloat()) }, true)
        val sal = ByteArrayOutputStream()
        derecho.compress(Bitmap.CompressFormat.JPEG, 75, sal)
        if (derecho !== b) derecho.recycle()
        b.recycle()
        return sal.toByteArray()
    }
}
'''

principal = app / "android" / "app" / "src" / "main"
destinos = list(principal.rglob("MainActivity.kt")) + list(principal.rglob("MainActivity.java"))
for d in destinos:
    d.unlink()
carpeta = principal.joinpath("kotlin", *ns.split("."))
carpeta.mkdir(parents=True, exist_ok=True)
(carpeta / "MainActivity.kt").write_text(actividad)
(carpeta / "Actualizada.kt").write_text(actualizada)
(carpeta / "Notificaciones.kt").write_text(notificaciones)
(carpeta / "Boveda.kt").write_text(BOVEDA_KT.replace("PAQUETE", ns))
(carpeta / "ConsultaFondo.kt").write_text(CONSULTA_KT.replace("PAQUETE", ns))
(carpeta / "CamaraVirtual.kt").write_text(CAMARA_KT.replace("PAQUETE", ns))
print("MainActivity escrita en", carpeta)
