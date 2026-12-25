package com.valuestreamsystems.takt.scanner

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingTest {

    @Test
    fun readsThePairingQrCode() {
        val link = Pairing.parse("takt://pair?u=https%3A%2F%2Ftakt-acme.example.com&c=K7MP2QXD", allowCleartext = false)
        assertEquals(PairingLink("https://takt-acme.example.com", "K7MP2QXD"), link)
    }

    @Test
    fun acceptsTheCodeAsShownWithADash() {
        assertEquals("K7MP2QXD", Pairing.normaliseCode(" k7mp-2qxd "))
        assertEquals("K7MP2QXD", Pairing.parse("takt://pair?c=k7mp-2qxd&u=https://Takt.Example.com/", false)?.code)
    }

    @Test
    fun ignoresBarcodesThatAreNotPairingCodes() {
        assertNull(Pairing.parse("08-03-2", false))
        assertNull(Pairing.parse("https://takt.example.com/?c=K7MP2QXD", false))
        assertNull(Pairing.parse("takt://pair?u=https://takt.example.com", false))
        assertNull(Pairing.parse("takt://pair?u=https://takt.example.com&c=--", false))
        assertNull(Pairing.parse("takt://pair?u=https://takt.example.com&c=%ZZ", false))
    }

    @Test
    fun releaseBuildsOnlyTalkToHttps() {
        assertNull(Pairing.parse("takt://pair?u=http%3A%2F%2Ftakt.example.com&c=K7MP2QXD", allowCleartext = false))
        assertNull(Pairing.normaliseServer("http://takt.example.com", allowCleartext = false))
        assertEquals("http://10.0.2.2:8000", Pairing.normaliseServer("http://10.0.2.2:8000/", allowCleartext = true))
        assertNull(Pairing.normaliseServer("ftp://takt.example.com", allowCleartext = true))
        assertNull(Pairing.normaliseServer("javascript:alert(1)", allowCleartext = true))
    }

    @Test
    fun typedAddressesGetHttpsAndLoseTheirPath() {
        assertEquals("https://takt.example.com", Pairing.normaliseServer("  Takt.Example.com/warehouse/tasks ", false))
        assertEquals("https://takt.example.com:8443", Pairing.normaliseServer("https://takt.example.com:8443/", false))
        assertNull(Pairing.normaliseServer("", false))
        assertNull(Pairing.normaliseServer("https://user:pw@takt.example.com", false))
    }

    @Test
    fun theWebViewStaysOnThePairedServer() {
        val server = "https://takt.example.com"
        assertTrue(Pairing.sameOrigin(server, "https://takt.example.com/warehouse/tasks"))
        assertTrue(Pairing.sameOrigin(server, "https://TAKT.example.com/assets/app.js?x=1"))
        assertFalse(Pairing.sameOrigin(server, "https://takt.example.com.evil.test/warehouse/tasks"))
        assertFalse(Pairing.sameOrigin(server, "https://evil.test/?next=https://takt.example.com"))
        assertFalse(Pairing.sameOrigin(server, "http://takt.example.com/warehouse/tasks"))
        assertFalse(Pairing.sameOrigin(server, "https://takt.example.com:8443/"))
        assertFalse(Pairing.sameOrigin(server, "intent://scan/#Intent;scheme=zxing;end"))
    }
}
