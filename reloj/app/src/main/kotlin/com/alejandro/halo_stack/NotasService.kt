package com.alejandro.halo_stack

import android.util.Log
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.DataEvent
import com.google.android.gms.wearable.DataEventBuffer
import com.google.android.gms.wearable.DataMapItem
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import java.util.concurrent.TimeUnit

/** Llega una nota de voz desde el telefono (ruta /nota/<id>, con titulo, texto y el audio): se guarda en el reloj,
 *  se avisa y se borra del canal para que no se vuelva a mandar. */
class NotasService : WearableListenerService() {
    override fun onDataChanged(eventos: DataEventBuffer) {
        val items = eventos.filter { it.type == DataEvent.TYPE_CHANGED && it.dataItem.uri.path?.startsWith("/nota/") == true }
            .map { it.dataItem.freeze() }
        val datos = Wearable.getDataClient(this)
        for (item in items) {
            try {
                val dm = DataMapItem.fromDataItem(item).dataMap
                val asset = dm.getAsset("audio") ?: continue
                val id = item.uri.lastPathSegment ?: continue
                val fd = Tasks.await(datos.getFdForAsset(asset), 30, TimeUnit.SECONDS)
                val nota = fd.inputStream.use {
                    Notas.guardar(this, id, dm.getString("titulo") ?: "Nota de voz", dm.getString("texto") ?: "", it)
                }
                Notas.notificar(this, nota)
                datos.deleteDataItems(item.uri)
            } catch (e: Exception) {
                Log.w("Halo", "no pude recibir la nota de voz: $e")
            }
        }
    }
}
