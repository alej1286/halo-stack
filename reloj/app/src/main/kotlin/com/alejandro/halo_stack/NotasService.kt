package com.alejandro.halo_stack

import android.util.Log
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.ChannelClient
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import java.io.BufferedInputStream
import java.io.ByteArrayInputStream
import java.io.DataInputStream
import java.util.concurrent.TimeUnit

/** Llega una nota de voz desde el telefono por un canal directo de Bluetooth (ruta /nota): titulo, texto y audio.
 *  Se guarda en el reloj y se avisa. Nada pasa por la nube. */
class NotasService : WearableListenerService() {
    override fun onChannelOpened(canal: ChannelClient.Channel) {
        if (canal.path != "/nota") return
        val canales = Wearable.getChannelClient(this)
        try {
            val entrada = Tasks.await(canales.getInputStream(canal), 15, TimeUnit.SECONDS)
            DataInputStream(BufferedInputStream(entrada)).use { d ->
                val titulo = d.readUTF()
                val texto = d.readUTF()
                val n = d.readInt()
                if (n <= 0 || n > 10_000_000) return
                val audio = ByteArray(n)
                d.readFully(audio)
                val nota = Notas.guardar(this, System.currentTimeMillis().toString(), titulo, texto,
                    ByteArrayInputStream(audio))
                Notas.notificar(this, nota)
            }
        } catch (e: Exception) {
            Log.w("Halo", "no pude recibir la nota de voz: $e")
        } finally {
            try { canales.close(canal) } catch (_: Exception) {}
        }
    }
}
