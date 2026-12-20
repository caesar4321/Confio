package com.Confio.Confio

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.util.Log
import com.facebook.react.modules.network.OkHttpClientFactory
import com.facebook.react.modules.network.OkHttpClientProvider
import java.io.IOException
import java.net.Inet4Address
import java.net.InetAddress
import java.net.Proxy
import java.net.ProxySelector
import java.net.SocketAddress
import java.net.URI
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import okhttp3.ConnectionPool
import okhttp3.ConnectionSpec
import okhttp3.Dns
import okhttp3.OkHttpClient
import okhttp3.Protocol

/**
 * Some networks (observed: Telecom Argentina tethering, Telefónica Perú Wi-Fi)
 * advertise a global IPv6 address but silently drop IPv6 traffic. A client that
 * dials addresses one at a time, AAAA first, then stalls for a full connect
 * timeout per dead address before reaching IPv4. Two things bound that here:
 * OkHttp 5's fast fallback (on by default) races the next address 250 ms after
 * the first, so a dead route costs a quarter second whichever family is broken,
 * and the bounded connect timeout caps any address that is tried alone. OkHttp's
 * fast fallback re-interleaves this list IPv6 first, so the IPv4-first order
 * only matters if fast fallback is ever turned off; it is kept for that case.
 */
internal object Ipv4FirstDns : Dns {
  override fun lookup(hostname: String): List<InetAddress> =
      Dns.SYSTEM.lookup(hostname).sortedBy { if (it is Inet4Address) 0 else 1 }
}

class ConfioOkHttpClientFactory : OkHttpClientFactory {
  override fun createNewNetworkModuleClient(): OkHttpClient =
      OkHttpClientProvider.createClientBuilder()
          .connectTimeout(10, TimeUnit.SECONDS)
          .dns(Ipv4FirstDns)
          .build()
}

/**
 * Native SDKs that call `URL.openConnection()` in-process (Firebase Auth's
 * signInWithCredential/getIdToken, the App Check token exchange, Crashlytics
 * uploads, Firebase Installations) bypass the React Native client above and use
 * the platform HttpURLConnection, which dials one address at a time, every AAAA
 * before any A. Firebase sets a 60 s connect timeout per address and Google
 * publishes several AAAA records, so on a network that hands out IPv6 but drops
 * it, sign-in sat in SYN-SENT for minutes (observed 2026-12-20). Routing
 * http/https URL connections through OkHttp, whose fast fallback races
 * addresses, fixes that for the whole process.
 *
 * The client keeps the platform stack's behaviour where it can: HTTP/1.1 only
 * (the platform never negotiates h2, and a shared h2 connection with no read
 * timeout would let one silent socket stall every Google call at once), no read
 * timeout, cross-protocol redirects refused, one TLS spec with every TLS
 * version and cipher suite the device enables and no downgrade retry, a fresh
 * connection pool when the default network changes, UTF-8 header values
 * allowed, and no automatic replay of a request body (no 307/308 follow,
 * 408/503 retry or retry after a failure once the body was sent; the platform
 * does retry a buffered body after a connection failure). Deliberate
 * differences: callers that set no connect timeout (App Check) get 10 s per
 * attempt instead of the OS limit of minutes (getConnectTimeout() reports
 * 10000, not 0), and each write gives up after 60 s without progress, including
 * the caller's writes into the pipe that streamed request bodies pass through
 * (ObsoleteUrlFactory also cancels that pipe when the call fails, is
 * disconnected or interrupted, or the body comes up short), and an OkHttp
 * thread gives up with "connection abandoned" or a timeout when a caller
 * connect()s and then goes quiet, or stops writing a streamed body, for 5
 * minutes. A caller's own setConnectTimeout/setReadTimeout still wins. With no
 * read timeout, as on the platform, a network that passes the TCP handshake but
 * drops the TLS one (a path-MTU black hole) still hangs callers that set none;
 * this fixes the SYN black hole that was observed, not that case, and a
 * disconnect() that lands between an address's TCP connect and its TLS
 * handshake can miss that handshake (an OkHttp cancellation gap). A connect
 * failure the platform would not retry (a certificate failure, a malformed
 * proxy answer) ends the request as it does there, instead of OkHttp trying the
 * next address or route. When every address fails, the failure reported is the
 * last to complete, where the platform reports its last attempt in address
 * order (with addresses raced, a silent IPv6 drop can finish after a refused
 * IPv4 connect, giving a timeout where the platform gives the refusal). Things
 * that do not carry over: process-wide HttpsURLConnection defaults
 * (setDefaultSSLSocketFactory, setDefaultHostnameVerifier),
 * HttpURLConnection.setFollowRedirects, the default
 * CookieHandler/ResponseCache/Authenticator, and the synthetic response headers
 * (ObsoleteUrlFactory-Selected-Protocol and -Response-Source instead of
 * X-Android-*, and no X-Android-Sent-Millis or X-Android-Received-Millis); a
 * 103 Early Hints before the response is skipped where the platform returns the
 * 103, and two in a row fail with a ProtocolException where the platform
 * returns the first; URLs are canonicalized by OkHttp's HttpUrl, not the
 * platform's: internationalized hosts use OkHttp's IDNA mapping (faß.de becomes
 * xn--fa-hia.de where the platform's java.net.IDN gives fass.de) and an
 * apostrophe in a query is sent as %27 (a signed URL that signs the raw query
 * can fail); the SDKs here call fixed ASCII endpoints; getServerCertificates()
 * gives OkHttp's cleaned chain (which can end in the trusted root the server
 * did not send) where the platform gives the chain as presented;
 * getOutputStream() on a buffered (not streamed) body does not connect, so DNS,
 * TLS and cleartext-policy failures surface when the response is read, and
 * getServerCertificates()/getCipherSuite() are null until then; a numeric
 * Retry-After past Integer.MAX_VALUE reads as 2147483647; a request with a
 * Range header and no Accept-Encoding is not sent with gzip and transparently
 * decompressed, as the platform does for every request; a redirect whose
 * destination cannot be reached leaves getURL() and getRequestProperty() on the
 * previous hop, where the platform has moved them on; a TRACE that is
 * redirected becomes a GET on a 302 and is followed on a 307/308, where the
 * platform keeps TRACE and returns the 307/308; setRequestMethod() after the
 * request is built throws ProtocolException where the platform accepts it and
 * sends the old method; an interrupt that reaches a caller waiting on an OkHttp
 * thread (connect(), or the response to a streamed body) cancels the call and
 * throws InterruptedIOException where the platform ignores interrupts, while a
 * request run on the caller's own thread (no body, or a buffered one) is not
 * cancelled by an interrupt during a blocking socket read; an Expect:
 * 100-continue header is not sent, as the platform never waits for 100 Continue
 * anyway; once a request is running (after connect(), a streamed
 * getOutputStream(), or reading the response) later timeout, redirect and TLS
 * settings no longer apply to it, though their getters report the new values
 * (the platform still applies a later read timeout and redirect setting);
 * flush() on a streamed body hands the bytes to the OkHttp thread, which writes
 * them to the socket at once, so a socket failure shows up on a later write or
 * close rather than in that flush(); when the first URL goes through a proxy
 * (PAC included) fast fallback is off and routes are tried as the platform
 * tries them (the proxies in order, then a direct connection, each host's
 * addresses in the system resolver's order), but that choice is made once, so a
 * redirect to a host with a different PAC answer keeps it; a request without a
 * body is retried on a 408 whose Retry-After is absent or 0 or a 503 with
 * Retry-After: 0 (once per status, but alternating answers can repeat it up to
 * OkHttp's limit of 20 follow-ups), which the platform returns as is; a request
 * without a body whose fresh connection fails before the response (a reset,
 * say) is retried on another route, which can be an address that lost the race
 * and costs up to the connect timeout, where the platform gives up; a call's
 * failure seen while writing a streamed body comes back as a new IOException
 * (SocketTimeoutException or InterruptedIOException when it was one) with the
 * original as its cause, from the first write that reaches the pipe (writes
 * that fit the caller's 8 KiB buffer succeed until it flushes); and because the
 * proxy selector is read live, a redirect to a host whose PAC answer changed
 * can reuse a keep-alive connection opened under the old answer until it idles
 * out (5 minutes). TCP connects run on OkHttp threads (through a proxy, where
 * fast fallback is off, a request run on the caller's own thread connects on
 * it), so a caller's TrafficStats thread tag does not reach the sockets (usage
 * attribution only), and a caller that calls connect() on the main thread
 * blocks instead of getting NetworkOnMainThreadException. No SDK in this app
 * relies on any of these (checked 2026-12-20: Firebase Auth, App Check,
 * reCAPTCHA, Installations, Crashlytics and its CCT transport, Sessions,
 * Analytics measurement, FCM image download, play-services-auth revoke,
 * ads-identifier, react-native-maps tiles and KML download, android-maps-utils
 * KML/Street View fetches, React Native's FormData download of http(s) uris (a
 * plain stream copy); Fresco's HttpUrlConnectionNetworkFetcher is bundled but
 * unused, React Native wires its OkHttp fetcher; ML Kit's remote-model
 * URLWrapper is bundled but not expected to run, since barcode scanning uses a
 * bundled model or one Play services downloads out of process); audit a new
 * in-process HttpURLConnection user against this list. That check covers the
 * libraries bundled in the APK; Play services code loaded into the process at
 * run time (dynamite modules such as Maps) can only be checked on a device, and
 * the framework's own MediaPlayer HTTP streaming (MediaHTTPConnection) would go
 * through this client too; check it before the app plays remote audio or video
 * URLs.
 *
 * Must run before any URL object whose connections matter is constructed: a URL
 * keeps the handler it was built with (attachBaseContext, ahead of
 * FirebaseInitProvider). The client is built here, not lazily, so a failure to
 * build it leaves the platform stack in place instead of failing a later
 * request; the cost is one TLS context set up at launch. The JVM allows one
 * factory per process; if one is already set, or building the client fails,
 * whatever handlers were in place (the platform's, or that other factory) stay
 * and we log instead of crashing at launch.
 */
object ConfioHttpUrlConnection {
  private const val TAG = "ConfioHttpUrlConnection"

  fun install(context: Context) {
    try {
      val client =
          OkHttpClient.Builder()
              .dns(Ipv4FirstDns)
              .protocols(listOf(Protocol.HTTP_1_1))
              .connectionSpecs(
                  listOf(
                      ConnectionSpec.Builder(ConnectionSpec.MODERN_TLS)
                          .allEnabledTlsVersions()
                          .allEnabledCipherSuites()
                          .build(),
                      ConnectionSpec.CLEARTEXT))
              .connectTimeout(10, TimeUnit.SECONDS)
              .readTimeout(0, TimeUnit.MILLISECONDS)
              .writeTimeout(60, TimeUnit.SECONDS)
              .followSslRedirects(false)
              // Read the system selector per connection, as the platform does:
              // Android swaps it when a PAC proxy comes or goes.
              .proxySelector(LiveDefaultProxySelector)
              .build()
      val factory = ObsoleteUrlFactory(client)
      URL.setURLStreamHandlerFactory(factory)
      Log.i(TAG, "HttpURLConnection routed through OkHttp")
      renewPoolOnNetworkChange(context, factory)
    } catch (t: Throwable) {
      Log.w(TAG, "Not installed; the previous URL stream handlers stay", t)
    }
  }

  /**
   * The platform stack starts a new connection pool whenever the default network
   * changes. Without that, a keep-alive socket still bound to a Wi-Fi that went
   * dead (but stayed associated) would be reused after Android moved to mobile
   * data, and with no read timeout the request would wait forever. Evicting is
   * not enough: a connection busy at that moment would return to the pool
   * afterwards. So connections opened from now on get a fresh pool, and the old
   * pool closes its idle connections now; a connection busy at the switch goes
   * back to the old pool, where only connections created before the switch (or
   * a redirect of a call in flight) can reuse it until it idles out after 5
   * minutes. The platform's pool has the same per-connection capture.
   */
  private fun renewPoolOnNetworkChange(context: Context, factory: ObsoleteUrlFactory) {
    try {
      val connectivity = context.getSystemService(ConnectivityManager::class.java) ?: return
      // Closing sockets does I/O, so it runs on its own thread rather than the
      // process-wide ConnectivityThread that delivers these callbacks.
      val renewer =
          Executors.newSingleThreadExecutor { runnable ->
            Thread(runnable, "ConfioPoolRenewer").apply { isDaemon = true }
          }
      // The fresh pool is published at once on the callback thread, so no
      // request made after the callback can pick up the old one; only closing
      // the old pool's idle sockets is handed to the renewer.
      val renew = {
        val old = factory.client()
        factory.setClient(old.newBuilder().connectionPool(ConnectionPool()).build())
        renewer.execute { old.connectionPool.evictAll() }
      }
      connectivity.registerDefaultNetworkCallback(
          object : ConnectivityManager.NetworkCallback() {
            // Every report renews, the one Android sends right after
            // registering included: the network may have changed between the
            // factory going live and this registration. The cost is one extra
            // handshake at launch.
            override fun onAvailable(network: Network) = renew()

            override fun onLost(network: Network) = renew()
          })
    } catch (t: Throwable) {
      Log.w(TAG, "Network callback not registered; pooled connections survive network changes", t)
    }
  }
}

/** Delegates to whatever ProxySelector.getDefault() is at the time of each call. */
private object LiveDefaultProxySelector : ProxySelector() {
  override fun select(uri: URI): List<Proxy> =
      ProxySelector.getDefault()?.select(uri) ?: listOf(Proxy.NO_PROXY)

  override fun connectFailed(uri: URI, address: SocketAddress, failure: IOException) {
    ProxySelector.getDefault()?.connectFailed(uri, address, failure)
  }
}
