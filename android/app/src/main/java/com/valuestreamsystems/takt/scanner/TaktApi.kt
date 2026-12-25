package com.valuestreamsystems.takt.scanner

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

sealed class PairResult {
    data class Paired(val token: String, val name: String) : PairResult()
    data class Failed(val message: String) : PairResult()
}

object TaktApi {

    /** Trade a one-time pairing code for this scanner's own device token. Call off the main thread. */
    fun pair(server: String, code: String, name: String, platform: String): PairResult {
        val conn = try {
            URL("$server/api/auth/devices/pair").openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return PairResult.Failed("Cannot reach Takt at $server")
        }
        return try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 15_000
            conn.readTimeout = 15_000
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            val body = JSONObject().put("code", code).put("name", name).put("platform", platform).toString()
            conn.outputStream.use { it.write(body.toByteArray()) }
            val status = conn.responseCode
            val stream = if (status in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            val json = try {
                JSONObject(text)
            } catch (e: Exception) {
                JSONObject()
            }
            if (status in 200..299 && json.optString("token").isNotEmpty()) {
                PairResult.Paired(json.getString("token"), json.optString("name", name))
            } else {
                PairResult.Failed(json.optString("detail").ifEmpty { "Takt answered with an error ($status)" })
            }
        } catch (e: IOException) {
            PairResult.Failed("Cannot reach Takt at $server")
        } finally {
            conn.disconnect()
        }
    }
}
