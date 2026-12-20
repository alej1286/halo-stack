package com.alejandro.halo_stack

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Pantalla del reloj: una nota de voz (texto + Escuchar en el reloj) o la lista de las ultimas. */
class NotaActivity : Activity() {
    private var reproductor: MediaPlayer? = null
    private var boton: Button? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
        mostrar(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        mostrar(intent)
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun columna(): Pair<ScrollView, LinearLayout> {
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(22), dp(30), dp(22), dp(40))  // pantalla redonda: margenes amplios
        }
        val scroll = ScrollView(this).apply { addView(col); isFillViewport = true }
        scroll.requestFocus()  // la corona/bisel tambien desplaza
        return scroll to col
    }

    private fun texto(t: String, tam: Float, negrita: Boolean = false) = TextView(this).apply {
        text = t
        textSize = tam
        gravity = Gravity.CENTER
        if (negrita) setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dp(4), 0, dp(4))
    }

    private fun mostrar(intent: Intent) {
        parar()
        val id = intent.getStringExtra("id")
        val nota = id?.let { Notas.buscar(this, it) }
        val (scroll, col) = columna()
        if (nota == null) {
            col.addView(texto("Notas de voz", 16f, true))
            val lista = Notas.todas(this)
            if (lista.isEmpty()) col.addView(texto("Aun no llega ninguna. Aqui apareceran las notas de voz de WhatsApp, ya escritas.", 13f))
            val hora = SimpleDateFormat("d/M HH:mm", Locale.getDefault())
            for (n in lista) {
                col.addView(Button(this).apply {
                    text = "${n.titulo}\n${hora.format(Date(n.cuando))}"
                    isAllCaps = false
                    setOnClickListener { mostrar(Intent(this@NotaActivity, NotaActivity::class.java).putExtra("id", n.id)) }
                })
            }
        } else {
            col.addView(texto(nota.titulo, 15f, true))
            col.addView(texto(nota.texto, 14f))
            boton = Button(this).apply {
                text = "▶ Escuchar"
                setOnClickListener { if (reproductor?.isPlaying == true) parar() else escuchar(nota) }
            }
            col.addView(boton)
            col.addView(Button(this).apply {
                text = "Todas las notas"
                isAllCaps = false
                setOnClickListener { mostrar(Intent()) }
            })
            if (intent.getBooleanExtra("auto", false)) escuchar(nota)
        }
        setContentView(scroll)
    }

    /** Suena en el reloj (bocina o audifonos conectados al reloj). */
    private fun escuchar(n: Notas.Nota) {
        parar()
        try {
            reproductor = MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                setDataSource(n.archivo(this@NotaActivity).absolutePath)
                setOnCompletionListener { parar() }
                prepare()
                start()
            }
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            boton?.text = "⏸ Parar"
        } catch (e: Exception) {
            boton?.text = "No se pudo reproducir"
        }
    }

    private fun parar() {
        reproductor?.release()
        reproductor = null
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        boton?.text = "▶ Escuchar"
    }

    override fun onStop() {
        super.onStop()
        parar()
    }

}
