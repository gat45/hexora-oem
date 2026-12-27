package com.hexora.harness

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/**
 * Activity invisible : ouvre le panneau de traduction OEM ColorOS via ACTION_PROCESS_TEXT.
 * La réponse est corrélée par reqId (une réponse tardive ne complète pas une autre demande).
 */
class TranslateProxyActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val reqId = intent?.getStringExtra("reqId")
        val text = intent?.getStringExtra("text").orEmpty()
        if (text.isBlank()) {
            OemTranslate.complete(reqId, "texte vide")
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
            OemTranslate.complete(reqId, "Écran de traduction OEM ColorOS ouvert avec le texte : le résultat s'affiche dans le panneau de traduction.")
        } catch (e: Exception) {
            OemTranslate.complete(reqId, "Traducteur OEM ColorOS indisponible : ${e.message}")
        }
        finish()
    }
}
