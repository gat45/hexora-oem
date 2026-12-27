package com.hexora.harness

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/**
 * Activity invisible : ouvre le panneau de traduction OEM ColorOS via ACTION_PROCESS_TEXT.
 * La reponse est correlee par reqId (une reponse tardive ne complete pas une autre demande).
 * L'ouverture du panneau n'est jamais enregistree comme une traduction (translated=false).
 */
class TranslateProxyActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val reqId = intent?.getStringExtra("reqId")
        val text = intent?.getStringExtra("text").orEmpty()
        if (text.isBlank()) {
            OemTranslate.complete(reqId, OemTranslate.errorResponse(reqId, "texte vide"))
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
            // Ne jamais presenter l'ouverture du panneau comme une traduction extraite.
            OemTranslate.complete(
                reqId,
                OemTranslate.panelOpenResponse(
                    reqId,
                    text,
                    "Panneau de traduction OEM ColorOS ouvert avec le texte. Traduction non extraite par le pont (aucun texte traduit retourne).",
                ),
            )
        } catch (e: Exception) {
            OemTranslate.complete(reqId, OemTranslate.errorResponse(reqId, "Traducteur OEM ColorOS indisponible : ${e.message}"))
        }
        finish()
    }
}
