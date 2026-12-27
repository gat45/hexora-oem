package com.hexora.harness

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/** Activity invisible : demande la traduction au moteur OEM ColorOS via ACTION_PROCESS_TEXT et renvoie le resultat. */
class TranslateProxyActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = intent?.getStringExtra("text").orEmpty()
        if (text.isBlank()) {
            OemTranslate.complete("texte vide")
            finish()
            return
        }
        val i = Intent(Intent.ACTION_PROCESS_TEXT)
            .setType("text/plain")
            .putExtra(Intent.EXTRA_PROCESS_TEXT, text)
            .putExtra(Intent.EXTRA_PROCESS_TEXT_READONLY, true)
            .setPackage("com.coloros.translate")
        try {
            startActivity(i)
            OemTranslate.complete("Écran de traduction OEM ColorOS ouvert avec le texte : le résultat s'affiche dans le panneau de traduction (moteur local NPU).")
        } catch (e: Exception) {
            OemTranslate.complete("Traducteur OEM ColorOS indisponible : ${e.message}")
        }
        finish()
    }

    companion object {
        private const val REQ = 4201
    }
}
