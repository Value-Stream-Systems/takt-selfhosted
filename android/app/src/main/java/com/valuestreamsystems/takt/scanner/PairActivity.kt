package com.valuestreamsystems.takt.scanner

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** First run, and after a revoke: connect this scanner to a Takt instance. */
class PairActivity : Activity() {
    private lateinit var scanner: HoneywellScanner
    private lateinit var serverField: EditText
    private lateinit var codeField: EditText
    private lateinit var nameField: EditText
    private lateinit var status: TextView
    private lateinit var pairButton: Button
    private val allowCleartext = BuildConfig.DEBUG

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        scanner = HoneywellScanner(this) { text -> runOnUiThread { onScanned(text) } }
        val pad = (20 * resources.displayMetrics.density).toInt()
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        fun label(text: String, size: Float, color: Int = Color.WHITE) = TextView(this).apply {
            this.text = text
            textSize = size
            setTextColor(color)
            setPadding(0, pad / 2, 0, pad / 4)
        }
        fun field(hint: String, type: Int) = EditText(this).apply {
            this.hint = hint
            inputType = type
            isSingleLine = true
            layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT)
        }
        column.addView(label("Takt Warehouse", 16f, AMBER))
        column.addView(label("Pair this scanner", 26f))
        column.addView(label(
            "Ask a supervisor to open Scanners & PINs in Takt Warehouse and choose Pair a scanner. " +
                "Then scan the code on their screen.", 15f, DIM))
        column.addView(label("Or enter it by hand", 13f, DIM))
        serverField = field("Takt address", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        codeField = field("Pairing code", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS)
        nameField = field("Name for this scanner", InputType.TYPE_CLASS_TEXT).apply {
            setText("${Build.MANUFACTURER} ${Build.MODEL}".trim())
        }
        column.addView(serverField)
        column.addView(codeField)
        column.addView(nameField)
        pairButton = Button(this).apply {
            text = "Pair"
            setOnClickListener { pairFromFields() }
        }
        column.addView(pairButton)
        status = label("", 15f, AMBER).apply { gravity = Gravity.START }
        column.addView(status)
        setContentView(ScrollView(this).apply {
            setBackgroundColor(BACKGROUND)
            addView(column, MATCH_PARENT, WRAP_CONTENT)
        })
    }

    override fun onResume() {
        super.onResume()
        scanner.claim()
    }

    override fun onPause() {
        scanner.release()
        super.onPause()
    }

    private fun onScanned(text: String) {
        val link = Pairing.parse(text, allowCleartext)
        if (link == null) {
            status.text = "That is not a Takt pairing code."
            return
        }
        serverField.setText(link.server)
        codeField.setText(link.code)
        pair(link)
    }

    private fun pairFromFields() {
        val server = Pairing.normaliseServer(serverField.text.toString(), allowCleartext)
        val code = Pairing.normaliseCode(codeField.text.toString())
        when {
            server == null -> status.text = "Enter the Takt address, for example takt.example.com"
            code.isEmpty() -> status.text = "Enter the pairing code"
            else -> pair(PairingLink(server, code))
        }
    }

    private fun pair(link: PairingLink) {
        pairButton.isEnabled = false
        status.text = "Pairing…"
        val name = nameField.text.toString().trim().ifEmpty { Build.MODEL }
        Thread {
            val result = TaktApi.pair(link.server, link.code, name, "${Build.MANUFACTURER} ${Build.MODEL}".trim())
            runOnUiThread {
                pairButton.isEnabled = true
                when (result) {
                    is PairResult.Paired -> {
                        DeviceVault(this).save(link.server, result.name, result.token)
                        startActivity(Intent(this, MainActivity::class.java))
                        finish()
                    }
                    is PairResult.Failed -> status.text = result.message
                }
            }
        }.start()
    }

    private companion object {
        val BACKGROUND = Color.rgb(18, 21, 26)
        val AMBER = Color.rgb(240, 166, 56)
        val DIM = Color.rgb(154, 165, 180)
    }
}
