package com.valuestreamsystems.takt.scanner

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.Bundle

/**
 * Barcodes from the built-in scanner of a Honeywell mobile computer, through
 * Honeywell's Data Collection Intent API. No Honeywell SDK is needed: the app
 * claims the scanner while it is on screen and the scan service broadcasts
 * each barcode to it.
 */
class HoneywellScanner(private val context: Context, private val onScan: (String) -> Unit) {

    private var claimed = false
    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != ACTION_BARCODE) return
            val data = intent.getStringExtra("data")
            if (!data.isNullOrEmpty()) onScan(data)
        }
    }

    fun claim() {
        if (claimed) return
        claimed = true
        val filter = IntentFilter(ACTION_BARCODE)
        // the broadcast comes from the scan service, which is another app
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.registerReceiver(receiver, filter, Context.RECEIVER_EXPORTED)
        } else {
            context.registerReceiver(receiver, filter)
        }
        val properties = Bundle().apply {
            putBoolean("DPR_DATA_INTENT", true)
            putString("DPR_DATA_INTENT_ACTION", ACTION_BARCODE)
            putBoolean("DPR_WEDGE", false) // otherwise the scan is also typed into the focused field
        }
        context.sendBroadcast(
            Intent(ACTION_CLAIM_SCANNER)
                .setPackage(SCAN_SERVICE)
                .putExtra(EXTRA_SCANNER, "dcs.scanner.imager")
                .putExtra(EXTRA_PROFILE, "DEFAULT")
                .putExtra(EXTRA_PROPERTIES, properties)
        )
    }

    fun release() {
        if (!claimed) return
        claimed = false
        context.unregisterReceiver(receiver)
        context.sendBroadcast(Intent(ACTION_RELEASE_SCANNER).setPackage(SCAN_SERVICE))
    }

    companion object {
        const val ACTION_BARCODE = "com.valuestreamsystems.takt.scanner.BARCODE"
        private const val ACTION_CLAIM_SCANNER = "com.honeywell.aidc.action.ACTION_CLAIM_SCANNER"
        private const val ACTION_RELEASE_SCANNER = "com.honeywell.aidc.action.ACTION_RELEASE_SCANNER"
        private const val EXTRA_SCANNER = "com.honeywell.aidc.extra.EXTRA_SCANNER"
        private const val EXTRA_PROFILE = "com.honeywell.aidc.extra.EXTRA_PROFILE"
        private const val EXTRA_PROPERTIES = "com.honeywell.aidc.extra.EXTRA_PROPERTIES"
        private const val SCAN_SERVICE = "com.intermec.datacollectionservice"
    }
}
