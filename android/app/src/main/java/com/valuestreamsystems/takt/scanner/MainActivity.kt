package com.valuestreamsystems.takt.scanner

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject

/**
 * The handheld screens, served by the paired Takt instance and shown in a WebView
 * that will not leave that instance. Scans go straight to the page.
 */
class MainActivity : Activity() {
    private lateinit var vault: DeviceVault
    private lateinit var web: WebView
    private lateinit var offline: LinearLayout
    private lateinit var scanner: HoneywellScanner

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        vault = DeviceVault(this)
        if (!vault.isPaired) {
            goPair()
            return
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        scanner = HoneywellScanner(this) { text -> runOnUiThread { deliverScan(text) } }

        web = WebView(this).apply {
            setBackgroundColor(BACKGROUND)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            webViewClient = Guard()
            addJavascriptInterface(Bridge(), "TaktNative")
        }
        offline = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(BACKGROUND)
            visibility = View.GONE
            addView(TextView(context).apply {
                text = "Cannot reach Takt"
                textSize = 22f
                setTextColor(Color.WHITE)
                gravity = Gravity.CENTER
            })
            addView(TextView(context).apply {
                text = "Check the Wi-Fi connection, then try again."
                textSize = 15f
                setTextColor(DIM)
                gravity = Gravity.CENTER
                setPadding(0, 16, 0, 32)
            })
            addView(Button(context).apply {
                text = "Try again"
                setOnClickListener { load() }
            }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
        }
        setContentView(FrameLayout(this).apply {
            addView(web, MATCH_PARENT, MATCH_PARENT)
            addView(offline, MATCH_PARENT, MATCH_PARENT)
        })
        load()
    }

    private fun load() {
        offline.visibility = View.GONE
        web.loadUrl("${vault.server}/warehouse/tasks")
    }

    private fun goPair() {
        startActivity(Intent(this, PairActivity::class.java))
        finish()
    }

    private fun deliverScan(text: String) {
        web.evaluateJavascript("window.taktScan && window.taktScan(${JSONObject.quote(text)});", null)
    }

    override fun onResume() {
        super.onResume()
        if (::scanner.isInitialized) scanner.claim()
    }

    override fun onPause() {
        if (::scanner.isInitialized) scanner.release()
        super.onPause()
    }

    @Deprecated("A worker must not leave the task screen by accident")
    override fun onBackPressed() {
        // stay on the task screen
    }

    /** Keeps the WebView on the paired Takt instance. */
    private inner class Guard : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
            !Pairing.sameOrigin(vault.server, request.url.toString())

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) offline.visibility = View.VISIBLE
        }
    }

    /** What the handheld page may ask the app for. */
    private inner class Bridge {
        @JavascriptInterface
        fun deviceToken(): String = vault.token()

        @JavascriptInterface
        fun deviceName(): String = vault.deviceName

        /** Takt no longer accepts this scanner (revoked): forget the pairing and start again. */
        @JavascriptInterface
        fun unpair() {
            runOnUiThread {
                vault.clear()
                goPair()
            }
        }
    }

    private companion object {
        val BACKGROUND = Color.rgb(18, 21, 26)
        val DIM = Color.rgb(154, 165, 180)
    }
}
