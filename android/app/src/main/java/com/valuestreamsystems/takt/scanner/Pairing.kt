package com.valuestreamsystems.takt.scanner

import java.net.URI
import java.net.URLDecoder

data class PairingLink(val server: String, val code: String)

/** Reading the pairing QR code and deciding which addresses the app will talk to. */
object Pairing {

    /** The QR code on the supervisor's screen says: takt://pair?u=<Takt address>&c=<one-time code>. */
    fun parse(text: String, allowCleartext: Boolean): PairingLink? {
        val t = text.trim()
        if (!t.startsWith("takt://pair?", ignoreCase = true)) return null
        val params = t.substringAfter('?').split('&').mapNotNull { part ->
            val i = part.indexOf('=')
            if (i <= 0) null
            else try {
                part.substring(0, i) to URLDecoder.decode(part.substring(i + 1), "UTF-8")
            } catch (e: IllegalArgumentException) {
                null
            }
        }.toMap()
        val server = normaliseServer(params["u"] ?: return null, allowCleartext) ?: return null
        val code = normaliseCode(params["c"] ?: return null)
        return if (code.isEmpty()) null else PairingLink(server, code)
    }

    fun normaliseCode(code: String): String = code.uppercase().filter { it in 'A'..'Z' || it in '0'..'9' }

    /**
     * A Takt address as scheme://host[:port], or null if the app must not use it.
     * HTTPS only, except that development builds may use plain HTTP.
     */
    fun normaliseServer(input: String, allowCleartext: Boolean): String? {
        var s = input.trim()
        if (s.isEmpty()) return null
        if (!s.contains("://")) s = "https://$s"
        return origin(s, allowCleartext)
    }

    /** True when [url] is on the Takt server this scanner is paired with. */
    fun sameOrigin(server: String, url: String): Boolean = origin(url, true) == server

    private fun origin(url: String, allowCleartext: Boolean): String? {
        val uri = try {
            URI(url)
        } catch (e: Exception) {
            return null
        }
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "https" && !(allowCleartext && scheme == "http")) return null
        val host = uri.host?.lowercase() ?: return null
        if (uri.userInfo != null) return null
        val port = if (uri.port == -1) "" else ":${uri.port}"
        return "$scheme://$host$port"
    }
}
