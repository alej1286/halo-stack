package com.alejandro.halo_stack

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.InputStream

/** Las notas de voz que llegaron al reloj (las ultimas 20): audio en archivos + un indice con nombre y texto. */
object Notas {
    private const val MAX = 20
    private const val CANAL = "notas_voz"

    data class Nota(val id: String, val titulo: String, val texto: String, val cuando: Long) {
        fun archivo(ctx: Context) = File(carpeta(ctx), "$id.opus")
    }

    private fun carpeta(ctx: Context) = File(ctx.filesDir, "notas").apply { mkdirs() }
    private fun indice(ctx: Context) = File(carpeta(ctx), "indice.json")

    @Synchronized
    fun todas(ctx: Context): List<Nota> = try {
        val a = JSONArray(indice(ctx).readText())
        (0 until a.length()).map { a.getJSONObject(it) }
            .map { Nota(it.getString("id"), it.optString("titulo"), it.optString("texto"), it.optLong("cuando")) }
    } catch (_: Exception) { emptyList() }

    fun buscar(ctx: Context, id: String) = todas(ctx).firstOrNull { it.id == id }

    @Synchronized
    fun guardar(ctx: Context, id: String, titulo: String, texto: String, audio: InputStream): Nota {
        val n = Nota(id, titulo, texto, System.currentTimeMillis())
        n.archivo(ctx).outputStream().use { audio.copyTo(it) }
        val lista = (listOf(n) + todas(ctx).filter { it.id != id }).take(MAX)
        // se borran los audios que ya no estan en la lista
        val vivos = lista.map { "${it.id}.opus" }.toSet()
        carpeta(ctx).listFiles()?.filter { it.name.endsWith(".opus") && it.name !in vivos }?.forEach { it.delete() }
        val a = JSONArray()
        lista.forEach { a.put(JSONObject().put("id", it.id).put("titulo", it.titulo).put("texto", it.texto).put("cuando", it.cuando)) }
        indice(ctx).writeText(a.toString())
        return n
    }

    /** Aviso en el reloj con el texto; al tocarlo (o "Escuchar") se abre y suena en el reloj. */
    fun notificar(ctx: Context, n: Nota) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CANAL, "Notas de voz", NotificationManager.IMPORTANCE_HIGH))
        val abrir = Intent(ctx, NotaActivity::class.java).putExtra("id", n.id).putExtra("auto", true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pi = PendingIntent.getActivity(ctx, n.id.hashCode(), abrir,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val aviso = Notification.Builder(ctx, CANAL)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(n.titulo)
            .setContentText(n.texto)
            .setStyle(Notification.BigTextStyle().bigText(n.texto))
            .setContentIntent(pi)
            .addAction(Notification.Action.Builder(null, "▶ Escuchar", pi).build())
            .setAutoCancel(true)
            .build()
        try { nm.notify(n.id.hashCode(), aviso) } catch (_: SecurityException) {}
    }
}
