package io.buferturn.app

object WebLinksChecks {
    @JvmStatic fun main(args: Array<String>) {
        fun eq(input: String, vararg expected: String) = check(WebLinks.extract(input) == expected.toList()) { "Unexpected extraction: $input" }
        eq("https://example.com/a?q=a%20b&x=2#mark.", "https://example.com/a?q=a%20b&x=2#mark")
        eq("(https://example.com/wiki/Foo_(bar)).", "https://example.com/wiki/Foo_(bar)")
        eq("HTTP://Example.COM/a https://b.test:65535/?x=A#b HTTP://Example.COM/a","http://Example.COM/a","https://b.test:65535/?x=A#b")
        eq("http://[::1]:80/a http://localhost http://127.0.0.1 https://xn--e1afmkfd.xn--p1ai/a",
            "http://[::1]:80/a","http://localhost","http://127.0.0.1","https://xn--e1afmkfd.xn--p1ai/a")
        eq("http://a.test\r\nhttps://b.test\nhttp://c.test", "http://a.test","https://b.test","http://c.test")
        eq("https://127.0.0.1/ https://123.example/", "https://127.0.0.1/", "https://123.example/")
        listOf("https://12345/", "https://127.1/", "https://0127.0.0.1/", "https://256.2.3.4/",
            "https://0x7f000001/", "http://0x7f.0.0.1/", "https://429496729600/",
            "www.a.test","ftp://a.test","data:text/html,x","javascript:https://a.test","a-https://a.test",
            "https://a.test/%0astuff","https://a.test/%5Cstuff","https://a.test/%ff%7f","https://a.test/%QG",
            "https://evil@a.test","https://a.test:","https://a.test:+2","https://a.test:65536",
            "https://a.test:0","https://a.test/-\\evil","https://a.test/\u0000evil","https://a.test/\u0080evil",
            "https://a.test/\revil","https://a.test/\tevil","https://例え.test","https://[fe80::1%25wlan0]",
            "https://a.test/" + "a".repeat(2048)).forEach { eq(it) }
        // The shared desktop/mobile cases: reject shorthand with and without a port, keep genuine DNS names.
        listOf("0xc0.0.2.1", "0xc0000201", "0Xc0.0x0.0x2.1", "192.0.0X2.1", "192.0.2", "192.513",
            "3221225985", "0192.0.2.1", "192.00.2.1", "192.0.0.0255", "256.0.0.1",
            "0x100000000", "192.0.2.1.5").forEach { host ->
            eq("https://$host/")
            eq("https://$host:8443/path")
        }
        listOf("192.0.2.1", "0.0.0.0", "255.255.255.255", "[2001:db8::1]", "0xc0.0.2.1.example.org",
            "0xz.example.org", "example.org").forEach { host -> eq("https://$host/", "https://$host/") }
        val capped = (1..12).map { "https://a.test/$it" }
        eq(capped.joinToString(" "), *capped.take(8).toTypedArray())
        var opens = 0
        check(!WebLinks.activate("javascript:alert(1)") { opens++ })
        check(opens == 0)
        check(WebLinks.activate("HTTPS://EXAMPLE.COM/x#frag") { launched ->
            check(launched == "https://EXAMPLE.COM/x#frag"); opens++
        })
        check(opens == 1)
        check(!WebLinks.activate("https://example.com") { throw IllegalStateException("unavailable") })
        val events = mutableListOf<String>()
        val open: (String) -> Unit = { events.add("open:$it") }
        val choose: (List<String>) -> Unit = { events.add("choose:" + it.joinToString("|")) }
        WebLinks.route(WebLinks.extract("ordinary text"), open, choose)
        check(events.isEmpty())
        WebLinks.route(WebLinks.extract("tap https://example.com/a."), open, choose)
        check(events == listOf("open:https://example.com/a"))
        events.clear()
        WebLinks.route(WebLinks.extract("https://example.com/a https://example.com/b"), open, choose)
        check(events == listOf("choose:https://example.com/a|https://example.com/b"))
        println("WebLinksChecks passed")
    }
}
