/*
 * Copyright (C) 2014 Square, Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

// Vendored from Square's ObsoleteUrlFactory gist
// (https://gist.github.com/swankjesse/dd91c0a8854e1559b00f5fc9c7bfae70), the
// public-API replacement for OkHttp 3's OkUrlFactory, with these changes:
// package line, androidx Nullable, ThreadLocal.initialValue() instead of
// withInitial() (API 26; minSdk is 24), the demo main() removed, and fixes
// marked "Confío:" below: disconnect(), interrupts (in connect(),
// getResponse(), the synchronous execute or a body write), other unexpected
// throwables, failed calls, early responses and short streamed bodies cancel
// the call or its body pipe, and a failed call's writes report its real cause;
// an OkHttp thread stops waiting after 5 minutes for a caller to proceed past
// connect() or to keep writing a streamed body; setSSLSocketFactory works on
// Android 10+; usingProxy()/getPermission() handle direct and system-selected
// routes. Installed by ConfioHttpUrlConnection.install().
package com.Confio.Confio;

import java.io.FileNotFoundException;
import java.io.IOException;
import java.io.InputStream;
import java.io.InterruptedIOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetSocketAddress;
import java.net.MalformedURLException;
import java.net.ProtocolException;
import java.net.Proxy;
import java.net.ProxySelector;
import java.net.SocketPermission;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.net.URL;
import java.net.URLConnection;
import java.net.URLStreamHandler;
import java.net.URLStreamHandlerFactory;
import java.security.AccessControlException;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.Permission;
import java.security.Principal;
import java.security.cert.Certificate;
import java.text.DateFormat;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.util.TreeMap;
import java.util.concurrent.TimeUnit;
import androidx.annotation.Nullable;
import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;
import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.Dispatcher;
import okhttp3.Handshake;
import okhttp3.Headers;
import okhttp3.HttpUrl;
import okhttp3.Interceptor;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Protocol;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import okio.Buffer;
import okio.BufferedSink;
import okio.Okio;
import okio.Pipe;
import okio.Timeout;

import static java.net.HttpURLConnection.HTTP_NOT_MODIFIED;
import static java.net.HttpURLConnection.HTTP_NO_CONTENT;

/**
 * OkHttp 3.14 dropped support for the long-deprecated OkUrlFactory class, which allows you to use
 * the HttpURLConnection API with OkHttp's implementation. This class does the same thing using only
 * public APIs in OkHttp. It requires OkHttp 3.14 or newer (Confío: this copy uses fastFallback,
 * so OkHttp 5).
 *
 * <p>Rather than pasting this 1100 line gist into your source code, please upgrade to OkHttp's
 * request/response API. Your code will be shorter, easier to read, and you'll be able to use
 * interceptors.
 */
public final class ObsoleteUrlFactory implements URLStreamHandlerFactory, Cloneable {
  static final String SELECTED_PROTOCOL = "ObsoleteUrlFactory-Selected-Protocol";

  static final String RESPONSE_SOURCE = "ObsoleteUrlFactory-Response-Source";

  static final Set<String> METHODS = new LinkedHashSet<>(
      Arrays.asList("OPTIONS", "GET", "HEAD", "POST", "PUT", "DELETE", "TRACE", "PATCH"));

  static final TimeZone UTC = TimeZone.getTimeZone("GMT");

  static final int HTTP_CONTINUE = 100;

  /** Confío: how long an OkHttp thread waits on a caller that went quiet mid-request. */
  static final long ABANDONED_NANOS = TimeUnit.MINUTES.toNanos(5);

  static final ThreadLocal<DateFormat> STANDARD_DATE_FORMAT = new ThreadLocal<DateFormat>() {
    @Override protected DateFormat initialValue() {
      // Date format specified by RFC 7231 section 7.1.1.1.
      DateFormat rfc1123 = new SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss 'GMT'", Locale.US);
      rfc1123.setLenient(false);
      rfc1123.setTimeZone(UTC);
      return rfc1123;
    }
  };

  static final Comparator<String> FIELD_NAME_COMPARATOR = (a, b) -> {
    // @FindBugsSuppressWarnings("ES_COMPARING_PARAMETER_STRING_WITH_EQ")
    if (a == b) {
      return 0;
    } else if (a == null) {
      return -1;
    } else if (b == null) {
      return 1;
    } else {
      return String.CASE_INSENSITIVE_ORDER.compare(a, b);
    }
  };

  private volatile OkHttpClient client; // Confío: volatile, swapped on network changes.

  public ObsoleteUrlFactory(OkHttpClient client) {
    this.client = client;
  }

  public OkHttpClient client() {
    return client;
  }

  public ObsoleteUrlFactory setClient(OkHttpClient client) {
    this.client = client;
    return this;
  }

  /**
   * Returns a copy of this stream handler factory that includes a shallow copy of the internal
   * {@linkplain OkHttpClient HTTP client}.
   */
  @Override public ObsoleteUrlFactory clone() {
    return new ObsoleteUrlFactory(client);
  }

  public HttpURLConnection open(URL url) {
    return open(url, client.proxy());
  }

  HttpURLConnection open(URL url, @Nullable Proxy proxy) {
    String protocol = url.getProtocol();
    OkHttpClient copy = client.newBuilder()
        .proxy(proxy)
        .build();

    if (protocol.equals("http")) return new OkHttpURLConnection(url, copy);
    if (protocol.equals("https")) return new OkHttpsURLConnection(url, copy);
    throw new IllegalArgumentException("Unexpected protocol: " + protocol);
  }

  /**
   * Creates a URLStreamHandler as a {@link java.net.URL#setURLStreamHandlerFactory}.
   *
   * <p>This code configures OkHttp to handle all HTTP and HTTPS connections
   * created with {@link java.net.URL#openConnection()}: <pre>   {@code
   *
   *   OkHttpClient okHttpClient = new OkHttpClient();
   *   URL.setURLStreamHandlerFactory(new ObsoleteUrlFactory(okHttpClient));
   * }</pre>
   */
  @Override public URLStreamHandler createURLStreamHandler(final String protocol) {
    if (!protocol.equals("http") && !protocol.equals("https")) return null;

    return new URLStreamHandler() {
      @Override protected URLConnection openConnection(URL url) {
        return open(url);
      }

      @Override protected URLConnection openConnection(URL url, Proxy proxy) {
        return open(url, proxy);
      }

      @Override protected int getDefaultPort() {
        if (protocol.equals("http")) return 80;
        if (protocol.equals("https")) return 443;
        throw new AssertionError();
      }
    };
  }

  static String format(Date value) {
    return STANDARD_DATE_FORMAT.get().format(value);
  }

  static boolean permitsRequestBody(String method) {
    // Confío: TRACE too, as on the platform (not in the gist).
    return !(method.equals("GET") || method.equals("HEAD") || method.equals("TRACE"));
  }

  /** Returns true if the response must have a (possibly 0-length) body. See RFC 7231. */
  static boolean hasBody(Response response) {
    // HEAD requests never yield a body regardless of the response headers.
    if (response.request().method().equals("HEAD")) {
      return false;
    }

    int responseCode = response.code();
    if ((responseCode < HTTP_CONTINUE || responseCode >= 200)
        && responseCode != HTTP_NO_CONTENT
        && responseCode != HTTP_NOT_MODIFIED) {
      return true;
    }

    // If the Content-Length or Transfer-Encoding headers disagree with the response code, the
    // response is malformed. For best compatibility, we honor the headers.
    if (contentLength(response.headers()) != -1
        || "chunked".equalsIgnoreCase(response.header("Transfer-Encoding"))) {
      return true;
    }

    return false;
  }

  static long contentLength(Headers headers) {
    String s = headers.get("Content-Length");
    if (s == null) return -1;
    try {
      return Long.parseLong(s);
    } catch (NumberFormatException e) {
      return -1;
    }
  }

  static String responseSourceHeader(Response response) {
    if (response.networkResponse() == null) {
      return response.cacheResponse() == null
          ? "NONE"
          : "CACHE " + response.code();
    }
    return response.cacheResponse() == null
        ? "NETWORK " + response.code()
        : "CONDITIONAL_CACHE " + response.networkResponse().code();
  }

  static String statusLineToString(Response response) {
    return (response.protocol() == Protocol.HTTP_1_0 ? "HTTP/1.0" : "HTTP/1.1")
        + ' ' + response.code()
        + ' ' + response.message();
  }

  static String toHumanReadableAscii(String s) {
    for (int i = 0, length = s.length(), c; i < length; i += Character.charCount(c)) {
      c = s.codePointAt(i);
      if (c > '\u001f' && c < '\u007f') continue;

      Buffer buffer = new Buffer();
      buffer.writeUtf8(s, 0, i);
      buffer.writeUtf8CodePoint('?');
      for (int j = i + Character.charCount(c); j < length; j += Character.charCount(c)) {
        c = s.codePointAt(j);
        buffer.writeUtf8CodePoint(c > '\u001f' && c < '\u007f' ? c : '?');
      }
      return buffer.readUtf8();
    }
    return s;
  }

  static Map<String, List<String>> toMultimap(Headers headers, @Nullable String valueForNullKey) {
    Map<String, List<String>> result = new TreeMap<>(FIELD_NAME_COMPARATOR);
    for (int i = 0, size = headers.size(); i < size; i++) {
      String fieldName = headers.name(i);
      String value = headers.value(i);

      List<String> allValues = new ArrayList<>();
      List<String> otherValues = result.get(fieldName);
      if (otherValues != null) {
        allValues.addAll(otherValues);
      }
      allValues.add(value);
      result.put(fieldName, Collections.unmodifiableList(allValues));
    }
    if (valueForNullKey != null) {
      result.put(null, Collections.unmodifiableList(Collections.singletonList(valueForNullKey)));
    }
    return Collections.unmodifiableMap(result);
  }

  static String getSystemProperty(String key, @Nullable String defaultValue) {
    String value;
    try {
      value = System.getProperty(key);
    } catch (AccessControlException ex) {
      return defaultValue;
    }
    return value != null ? value : defaultValue;
  }

  static String defaultUserAgent() {
    String agent = getSystemProperty("http.agent", null);
    return agent != null ? toHumanReadableAscii(agent) : "ObsoleteUrlFactory";
  }

  static IOException propagate(Throwable throwable) throws IOException {
    if (throwable instanceof IOException) throw (IOException) throwable;
    if (throwable instanceof Error) throw (Error) throwable;
    if (throwable instanceof RuntimeException) throw (RuntimeException) throwable;
    throw new AssertionError();
  }

  static final class OkHttpURLConnection extends HttpURLConnection implements Callback {
    // These fields are confined to the application thread that uses HttpURLConnection.
    OkHttpClient client;
    final NetworkInterceptor networkInterceptor = new NetworkInterceptor();
    Headers.Builder requestHeaders = new Headers.Builder();
    Headers responseHeaders;
    boolean executed;
    volatile Call call; // Confío: volatile so disconnect() from another thread sees it.

    /** Like the superclass field of the same name, but a long and available on all platforms. */
    long fixedContentLength = -1L;

    // These fields are guarded by lock.
    private final Object lock = new Object();
    private Response response;
    private Throwable callFailure;
    Response networkResponse;
    boolean connectPending = true;
    Proxy proxy;
    Handshake handshake;

    OkHttpURLConnection(URL url, OkHttpClient client) {
      super(url);
      this.client = client;
    }

    @Override public void connect() throws IOException {
      // Confío: a connection that failed or was disconnected keeps failing, as
      // on the platform (not in the gist).
      synchronized (lock) {
        if (callFailure != null) throw propagate(callFailure);
      }
      if (executed) return;

      Call call = buildCall();
      executed = true;
      call.enqueue(this);

      synchronized (lock) {
        try {
          while (connectPending && response == null && callFailure == null) {
            lock.wait(); // Wait 'til the network interceptor is reached or the call fails.
          }
          if (callFailure != null) {
            throw propagate(callFailure);
          }
        } catch (InterruptedException e) {
          // Confío: cancel the call and release the dispatcher thread parked in
          // NetworkInterceptor.intercept or on the request-body pipe (not in the gist).
          cancelCall(call);
          networkInterceptor.proceed();
          // Confío: record it, so a later connect() or getResponse() fails too,
          // and drop a response that won the race to the lock.
          recordInterrupt();
          Thread.currentThread().interrupt(); // Retain interrupted status.
          throw new InterruptedIOException();
        }
      }
    }

    /** Confío: a Content-Length as OkHttp reads it (-1 when it does not parse). */
    static long parsedLength(String value) {
      try {
        return Long.parseLong(value);
      } catch (NumberFormatException e) {
        return -1L;
      }
    }

    /**
     * Confío: closing a discarded response can throw for a malformed one (a
     * negative Content-Length); nobody wants its body, so ignore that.
     */
    static void closeQuietly(Response response) {
      try {
        response.close();
      } catch (RuntimeException ignored) {
      }
    }

    /** Confío: called with lock held; an interrupted wait fails the connection for good. */
    private void recordInterrupt() {
      if (response != null) {
        closeQuietly(response);
        response = null;
      }
      if (callFailure == null) callFailure = new InterruptedIOException("interrupted");
    }

    @Override public void disconnect() {
      // Calling disconnect() before a connection exists should have no effect.
      // Confío: once the request exists, disconnect() is final: it is recorded
      // under the lock that publishes the call, so a call built concurrently is
      // never run, a later connect() fails, and an unread response is released
      // (not in the gist).
      Call current;
      Response unread = null;
      synchronized (lock) {
        if (request == null) return;
        current = call;
        if (response != null && !bodyHandedOut) {
          unread = response;
          bodyHandedOut = true; // Claimed: a second disconnect() leaves it alone.
        }
        if (callFailure == null) {
          callFailure = new IOException("Canceled");
          lock.notifyAll();
        }
      }
      if (current != null) {
        // Confío: cancel before releasing the interceptor, so a connect() followed
        // by disconnect() never sends the request (not in the gist).
        cancelCall(current);
        networkInterceptor.proceed(); // Unblock any waiting async thread.
      }
      // A body nobody reads is released only after the socket is closed, so
      // this never blocks; one handed to the caller is theirs to close.
      if (unread != null) {
        try {
          unread.close();
        } catch (RuntimeException ignored) {
        }
      }
    }

    /** Confío: the generic failure an abandoned body records; the call's own failure replaces it. */
    private @Nullable IOException abortFailure;

    /** Confío: whether getInputStream()/getErrorStream() gave the body away. Guarded by lock. */
    private boolean bodyHandedOut;

    private InputStream handOut(Response response) throws IOException {
      synchronized (lock) {
        // Decided under the lock disconnect() takes, so it never closes a body
        // that is being handed out.
        if (callFailure != null) throw propagate(callFailure);
        bodyHandedOut = true;
      }
      return new CheckedBodyStream(response.body().byteStream());
    }

    /**
     * Confío: OkHttp and Okio can throw IllegalStateException or
     * IllegalArgumentException reading or closing a malformed body (a chunk
     * size past Long.MAX_VALUE); callers catch IOException, as the platform
     * throws, so report a ProtocolException carrying the original (not in the
     * gist).
     */
    static final class CheckedBodyStream extends java.io.FilterInputStream {
      CheckedBodyStream(InputStream in) {
        super(in);
      }

      private static IOException malformed(RuntimeException e) {
        java.net.ProtocolException p =
            new java.net.ProtocolException("Unexpected response body (" + e.getMessage() + ")");
        p.initCause(e);
        return p;
      }

      @Override public int read() throws IOException {
        try {
          return in.read();
        } catch (IllegalStateException | IllegalArgumentException e) {
          throw malformed(e);
        }
      }

      @Override public int read(byte[] b, int off, int len) throws IOException {
        try {
          return in.read(b, off, len);
        } catch (IllegalStateException | IllegalArgumentException e) {
          throw malformed(e);
        }
      }

      @Override public long skip(long n) throws IOException {
        try {
          return in.skip(n);
        } catch (IllegalStateException | IllegalArgumentException e) {
          throw malformed(e);
        }
      }

      @Override public int available() throws IOException {
        try {
          return in.available();
        } catch (IllegalStateException | IllegalArgumentException e) {
          throw malformed(e);
        }
      }

      @Override public void close() throws IOException {
        try {
          in.close();
        } catch (IllegalStateException | IllegalArgumentException e) {
          throw malformed(e);
        }
      }
    }

    /**
     * Confío: a body the caller abandoned (short, timed out) ends the
     * connection, even before its call exists; release a parked OkHttp thread.
     */
    void bodyAborted() {
      synchronized (lock) {
        if (callFailure == null && response == null) {
          callFailure = abortFailure = new IOException("Request body was not completed");
          lock.notifyAll();
        }
      }
      networkInterceptor.proceed();
    }

    /**
     * Confío: Call.cancel() closes the socket but does not wake an OkHttp thread
     * reading a streamed body's pipe, so cancel the body too (not in the gist).
     */
    static void cancelCall(Call call) {
      call.cancel();
      RequestBody body = call.request().body();
      if (body instanceof OutputStreamRequestBody) ((OutputStreamRequestBody) body).cancel();
    }

    @Override public InputStream getErrorStream() {
      try {
        Response response = getResponse(true);
        if (hasBody(response) && response.code() >= HTTP_BAD_REQUEST) {
          return handOut(response);
        }
        return null;
      } catch (IOException e) {
        return null;
      }
    }

    Headers getHeaders() throws IOException {
      if (responseHeaders == null) {
        Response response = getResponse(true);
        Headers headers = response.headers();
        responseHeaders = headers.newBuilder()
            .add(SELECTED_PROTOCOL, response.protocol().toString())
            .add(RESPONSE_SOURCE, responseSourceHeader(response))
            .build();
      }
      return responseHeaders;
    }

    @Override public String getHeaderField(int position) {
      try {
        Headers headers = getHeaders();
        if (position < 0 || position >= headers.size()) return null;
        return headers.value(position);
      } catch (IOException e) {
        return null;
      }
    }

    @Override public String getHeaderField(String fieldName) {
      try {
        return fieldName == null
            ? statusLineToString(getResponse(true))
            : getHeaders().get(fieldName);
      } catch (IOException e) {
        return null;
      }
    }

    @Override public String getHeaderFieldKey(int position) {
      try {
        Headers headers = getHeaders();
        if (position < 0 || position >= headers.size()) return null;
        return headers.name(position);
      } catch (IOException e) {
        return null;
      }
    }

    @Override public Map<String, List<String>> getHeaderFields() {
      try {
        return toMultimap(getHeaders(), statusLineToString(getResponse(true)));
      } catch (IOException e) {
        return Collections.emptyMap();
      }
    }

    @Override public Map<String, List<String>> getRequestProperties() {
      if (connected) {
        throw new IllegalStateException(
            "Cannot access request header fields after connection is set");
      }

      return toMultimap(requestHeaders.build(), null);
    }

    @Override public InputStream getInputStream() throws IOException {
      if (!doInput) {
        throw new ProtocolException("This protocol does not support input");
      }

      Response response = getResponse(false);
      if (response.code() >= HTTP_BAD_REQUEST) throw new FileNotFoundException(url.toString());
      return handOut(response);
    }

    @Override public OutputStream getOutputStream() throws IOException {
      synchronized (lock) {
        // Confío: no body for a connection that already failed (not in the gist).
        if (callFailure != null) throw propagate(callFailure);
      }
      // Confío: only the request; a buffered body's call is made when it runs, so
      // redirect, timeout and TLS settings changed after this still apply (not in the gist).
      OutputStreamRequestBody requestBody = (OutputStreamRequestBody) buildRequest().body();
      if (requestBody == null) {
        throw new ProtocolException("method does not support a request body: " + method);
      }

      if (requestBody instanceof StreamedRequestBody) {
        connect();
        networkInterceptor.proceed();
      }

      if (requestBody.closed) {
        throw new ProtocolException("cannot write request body after response has been read");
      }

      return requestBody.outputStream;
    }

    @Override public Permission getPermission() {
      URL url = getURL();
      String hostname = url.getHost();
      int hostPort = url.getPort() != -1
          ? url.getPort()
          : HttpUrl.defaultPort(url.getProtocol());
      // Confío: use the proxy actually chosen; client.proxy() is null when the
      // system ProxySelector picks one (not in the gist).
      Proxy activeProxy = proxy != null ? proxy : client.proxy();
      if (usingProxy() && activeProxy != null
          && activeProxy.address() instanceof InetSocketAddress) {
        InetSocketAddress proxyAddress = (InetSocketAddress) activeProxy.address();
        hostname = proxyAddress.getHostName();
        hostPort = proxyAddress.getPort();
      }
      return new SocketPermission(hostname + ":" + hostPort, "connect, resolve");
    }

    @Override public String getRequestProperty(String field) {
      if (field == null) return null;
      synchronized (lock) { // Confío: follow-ups update it on an OkHttp thread.
        return requestHeaders.get(field);
      }
    }

    @Override public void setConnectTimeout(int timeoutMillis) {
      client = client.newBuilder()
          .connectTimeout(timeoutMillis, TimeUnit.MILLISECONDS)
          .build();
    }

    @Override public void setInstanceFollowRedirects(boolean followRedirects) {
      client = client.newBuilder()
          .followRedirects(followRedirects)
          .build();
    }

    @Override public boolean getInstanceFollowRedirects() {
      return client.followRedirects();
    }

    @Override public int getConnectTimeout() {
      return client.connectTimeoutMillis();
    }

    @Override public void setReadTimeout(int timeoutMillis) {
      client = client.newBuilder()
          .readTimeout(timeoutMillis, TimeUnit.MILLISECONDS)
          .build();
    }

    @Override public int getReadTimeout() {
      return client.readTimeoutMillis();
    }

    /** Confío: the request, frozen on first use; the gist built it with the call. */
    private volatile Request request;

    /**
     * Confío: when every route fails, OkHttp throws the first failure with the
     * later ones suppressed, in the order they completed; the platform throws
     * its last attempt's (and Firebase Auth maps a SocketTimeoutException to
     * its timeout error). When the thrown exception is a connect or DNS failure
     * of this call, the last such failure among those suppressed on it is
     * reported instead; anything else OkHttp suppressed there (a retried stale
     * connection's failure, say) is skipped.
     */
    IOException lastRouteFailure(IOException thrown) {
      Throwable[] suppressed = thrown.getSuppressed();
      if (!isRouteFailure(thrown)) return thrown;
      IOException last = thrown;
      for (Throwable t : suppressed) {
        // Skip what is not a route failure, such as an earlier stale pooled
        // connection's reset that OkHttp retried past.
        if (t instanceof IOException && isRouteFailure((IOException) t)) last = (IOException) t;
      }
      return last;
    }

    private boolean isRouteFailure(IOException e) {
      if (e instanceof java.net.UnknownHostException) return true; // DNS, before any connect
      synchronized (connectFailures) {
        return connectFailures.contains(e);
      }
    }

    /** Confío: the connect failures OkHttp reported for this call, by identity. */
    private final java.util.Set<IOException> connectFailures =
        java.util.Collections.newSetFromMap(new java.util.IdentityHashMap<>());

    /** Confío: the last failure OkHttp reported writing the request. */
    private volatile @Nullable IOException requestWriteFailure;

    /** Confío: a route failure the platform would not retry; it ends the call. */
    private volatile @Nullable IOException terminalConnectFailure;

    /**
     * Confío: the platform's StreamAllocation.isRecoverable for a failed connect,
     * less its interrupt rule: fast fallback cancels the routes that lose its
     * race, and that must never end the call.
     */
    static boolean platformRecovers(IOException e) {
      if (e instanceof ProtocolException) return false;
      if (e instanceof SSLHandshakeException
          && e.getCause() instanceof java.security.cert.CertificateException) {
        return false;
      }
      return !(e instanceof SSLPeerUnverifiedException);
    }

    /**
     * Confío: routes tried one at a time, as on the platform, so in the
     * system resolver's address order too: IPv4-first ordering only made sense
     * alongside fast fallback's race.
     */
    private static void sequentialRoutes(OkHttpClient.Builder clientBuilder) {
      clientBuilder.fastFallback(false);
      clientBuilder.dns(okhttp3.Dns.SYSTEM);
    }

    private Call buildCall() throws IOException {
      if (call != null) {
        return call;
      }
      Request request = buildRequest();
      OutputStreamRequestBody requestBody = (OutputStreamRequestBody) request.body();
      Call newCall = newCall(request, requestBody); // May evaluate PAC; not under the lock.
      synchronized (lock) {
        // Confío: a disconnect() or failure while it was built wins (not in the gist).
        if (callFailure != null) throw propagate(callFailure);
        call = newCall;
      }
      return newCall;
    }

    private Request buildRequest() throws IOException {
      if (request != null) {
        return request;
      }

      connected = true;
      if (doOutput) {
        if (method.equals("GET")) {
          method = "POST";
        } else if (!permitsRequestBody(method)) {
          throw new ProtocolException(method + " does not support writing");
        }
      }

      // Confío: defaults go on the request, not into the caller's properties,
      // as on the platform (not in the gist).
      Headers.Builder sentHeaders = requestHeaders.build().newBuilder();
      if (sentHeaders.get("User-Agent") == null) {
        sentHeaders.add("User-Agent", defaultUserAgent());
      }

      OutputStreamRequestBody requestBody = null;
      if (permitsRequestBody(method)) {
        String contentType = sentHeaders.get("Content-Type");
        if (contentType == null) {
          contentType = "application/x-www-form-urlencoded";
          sentHeaders.add("Content-Type", contentType);
        }

        boolean stream = fixedContentLength != -1L || chunkLength > 0;

        long contentLength = -1L;
        String contentLengthString = requestHeaders.get("Content-Length");
        if (fixedContentLength != -1L) {
          contentLength = fixedContentLength;
        } else if (contentLengthString != null && chunkLength <= 0) { // Confío: chunked wins, as on the platform
          try {
            contentLength = Long.parseLong(contentLengthString);
          } catch (NumberFormatException e) {
            contentLength = -1L; // Confío: unknown, as on the platform (not in the gist).
          }
        }

        if (!stream && contentLength > Integer.MAX_VALUE) {
          // Confío: the platform refuses to buffer this much (not in the gist).
          throw new IllegalStateException("Use setFixedLengthStreamingMode() or "
              + "setChunkedStreamingMode() for requests larger than 2 GiB.");
        }
        requestBody = stream
            ? new StreamedRequestBody(contentLength)
            : new BufferedRequestBody(contentLength);
        requestBody.timeout.timeout(client.writeTimeoutMillis(), TimeUnit.MILLISECONDS);
        requestBody.onAbort = this::bodyAborted; // Confío
      }

      HttpUrl url;
      try {
        url = HttpUrl.get(getURL().toString());
      } catch (IllegalArgumentException e) {
        // Confío: the platform reports a host it cannot parse as unknown (not in the gist).
        String message = e.getMessage();
        if (message != null && message.startsWith("Invalid URL host")) {
          UnknownHostException unknownHost = new UnknownHostException(getURL().getHost());
          unknownHost.initCause(e);
          throw unknownHost;
        }
        MalformedURLException malformedUrl = new MalformedURLException();
        malformedUrl.initCause(e);
        throw malformedUrl;
      }

      return request = new Request.Builder()
          .url(url)
          .headers(sentHeaders.build())
          .method(method, requestBody)
          .build();
    }

    private Call newCall(Request request, @Nullable OutputStreamRequestBody requestBody) {
      OkHttpClient.Builder clientBuilder = client.newBuilder();
      clientBuilder.interceptors().clear();
      clientBuilder.interceptors().add(UnexpectedException.INTERCEPTOR);
      clientBuilder.networkInterceptors().clear();
      clientBuilder.networkInterceptors().add(networkInterceptor);

      // Use a separate dispatcher so that limits aren't impacted. But use the same executor service!
      clientBuilder.dispatcher(new Dispatcher(client.dispatcher().executorService()));

      // Confío: on a route failure the platform does not recover from (a
      // certificate the route fails, a malformed proxy answer), the platform
      // stops, while OkHttp goes on to the next route: another address,
      // another proxy, or a direct connection. End the call there; onFailure
      // reports that failure (not in the gist).
      clientBuilder.eventListener(new okhttp3.EventListener() {
        @Override public void connectFailed(Call call, java.net.InetSocketAddress address,
            Proxy failedProxy, @Nullable okhttp3.Protocol protocol, IOException e) {
          synchronized (connectFailures) {
            connectFailures.add(e);
          }
          if (terminalConnectFailure == null && !platformRecovers(e)) {
            terminalConnectFailure = e;
            call.cancel();
          }
        }

        @Override public void requestHeadersStart(Call call) {
          requestWriteFailure = null; // a new exchange: forget a retried one's failure
        }

        @Override public void requestFailed(Call call, IOException e) {
          requestWriteFailure = e;
        }
      });

      // If we're currently not using caches, make sure the engine's client doesn't have one.
      if (!getUseCaches()) {
        clientBuilder.cache(null);
      }

      // Confío: fast fallback races routes, and with a proxy list (PAC) that
      // would race proxies too; the platform tries them in order (not in the gist).
      if (client.proxy() == null) {
        // Ask the selector once and route on that same answer.
        FirstAnswerProxySelector selector =
            new FirstAnswerProxySelector(client.proxySelector(), request.url());
        clientBuilder.proxySelector(selector);
        if (selector.usesProxy()) sequentialRoutes(clientBuilder);
      } else if (client.proxy().type() != Proxy.Type.DIRECT) {
        sequentialRoutes(clientBuilder);
      }

      Call newCall = clientBuilder.build().newCall(request);
      if (requestBody != null) requestBody.call = newCall; // Confío: lets a stuck body cancel it.
      return newCall;
    }

    private Response getResponse(boolean networkResponseOnError) throws IOException {
      synchronized (lock) {
        if (response != null) return response;
        if (callFailure != null) {
          // Confío: the gist returned the last network response here, which can
          // be a redirect or a 408/503 OkHttp was retrying when the call failed;
          // the platform throws the failure (not in the gist).
          throw propagate(callFailure);
        }
      }

      Call call = buildCall();

      // Confío: close (and so validate) the body before letting the request go,
      // so a short buffered body is never sent (the gist proceeded first).
      OutputStreamRequestBody requestBody = (OutputStreamRequestBody) call.request().body();
      if (requestBody != null) requestBody.outputStream.close();
      networkInterceptor.proceed();

      if (executed) {
        synchronized (lock) {
          try {
            while (response == null && callFailure == null) {
              lock.wait(); // Wait until the response is returned or the call fails.
            }
          } catch (InterruptedException e) {
            cancelCall(call); // Confío: don't leave the call running unattended (not in the gist).
            recordInterrupt();
            Thread.currentThread().interrupt(); // Retain interrupted status.
            throw new InterruptedIOException();
          }
        }
      } else {
        executed = true;
        try {
          onResponse(call, call.execute());
        } catch (IOException e) {
          onFailure(call, e);
        } catch (Throwable t) {
          // Confío: OkHttp 5's fast fallback can throw an undeclared
          // InterruptedException here, and anything else that escapes would leave
          // response and callFailure unset, so a later getErrorStream() would
          // wait forever. Record every outcome (not in the gist).
          cancelCall(call);
          if (t instanceof InterruptedException) {
            Thread.currentThread().interrupt(); // Retain interrupted status.
            onFailure(call, new InterruptedIOException("interrupted"));
          } else {
            onFailure(call, new UnexpectedException(t));
          }
        }
      }

      synchronized (lock) {
        if (callFailure != null) throw propagate(callFailure);
        if (response != null) return response;
      }

      throw new AssertionError();
    }

    @Override public boolean usingProxy() {
      // Confío: the route's proxy is Proxy.NO_PROXY for direct connections (not in the gist).
      if (proxy != null) return proxy.type() != Proxy.Type.DIRECT;
      Proxy clientProxy = client.proxy();
      return clientProxy != null && clientProxy.type() != Proxy.Type.DIRECT;
    }

    @Override public String getResponseMessage() throws IOException {
      return getResponse(true).message();
    }

    @Override public int getResponseCode() throws IOException {
      return getResponse(true).code();
    }

    @Override public void setRequestProperty(String field, String newValue) {
      if (connected) {
        throw new IllegalStateException("Cannot set request property after connection is made");
      }
      if (field == null) {
        throw new NullPointerException("field == null");
      }
      if (newValue == null) {
        return;
      }

      requestHeaders.removeAll(field);
      requestHeaders.addUnsafeNonAscii(field, androidHeaderValue(newValue)); // Confío
    }

    /**
     * Confío: the platform accepts UTF-8 header values and drops a trailing
     * CR/LF that old callers append; OkHttp rejects both. Keep the platform's
     * rules, which still refuse other control characters (not in the gist).
     */
    static String androidHeaderValue(String value) {
      int length = value.length();
      if (length >= 2 && value.charAt(length - 2) == '\r' && value.charAt(length - 1) == '\n') {
        value = value.substring(0, length - 2);
      } else if (length > 0
          && (value.charAt(length - 1) == '\n' || value.charAt(length - 1) == '\r')) {
        value = value.substring(0, length - 1);
      }
      for (int i = 0; i < value.length(); i++) {
        char c = value.charAt(i);
        if ((c <= '\u001f' && c != '\t') || c == '\u007f') {
          throw new IllegalArgumentException(String.format(
              "Unexpected char %#04x at %d in header value: %s", (int) c, i, value));
        }
      }
      return value;
    }

    @Override public void setIfModifiedSince(long newValue) {
      super.setIfModifiedSince(newValue);
      if (ifModifiedSince != 0) {
        requestHeaders.set("If-Modified-Since", format(new Date(ifModifiedSince)));
      } else {
        requestHeaders.removeAll("If-Modified-Since");
      }
    }

    @Override public void addRequestProperty(String field, String value) {
      if (connected) {
        throw new IllegalStateException("Cannot add request property after connection is made");
      }
      if (field == null) {
        throw new NullPointerException("field == null");
      }
      if (value == null) {
        return;
      }

      requestHeaders.addUnsafeNonAscii(field, androidHeaderValue(value)); // Confío
    }

    @Override public void setRequestMethod(String method) throws ProtocolException {
      if (connected) {
        // Confío: the request is already frozen, so a new method would not be
        // sent; refuse it rather than accept it silently as the platform does
        // (not in the gist).
        throw new ProtocolException("Can't reset method: already connected");
      }
      if (!METHODS.contains(method)) {
        throw new ProtocolException("Expected one of " + METHODS + " but was " + method);
      }
      this.method = method;
    }

    @Override public void setFixedLengthStreamingMode(int contentLength) {
      setFixedLengthStreamingMode((long) contentLength);
    }

    @Override public void setFixedLengthStreamingMode(long contentLength) {
      if (super.connected) throw new IllegalStateException("Already connected");
      if (chunkLength > 0) throw new IllegalStateException("Already in chunked mode");
      if (contentLength < 0) throw new IllegalArgumentException("contentLength < 0");
      this.fixedContentLength = contentLength;
      super.fixedContentLength = (int) Math.min(contentLength, Integer.MAX_VALUE);
    }

    @Override public void onFailure(Call call, IOException e) {
      Throwable cause = (e instanceof UnexpectedException) ? e.getCause() : e;
      // Confío: OkHttp 5.0.0-alpha.14 turns a failure writing long request
      // headers into an IllegalStateException from its codec when it then tries
      // to read a response; report the I/O failure instead (not in the gist).
      // OkHttp and Okio also throw IllegalStateException or
      // IllegalArgumentException for responses they cannot take (two
      // informational responses in a row, a negative status code, a proxy
      // CONNECT answer with a negative Content-Length), where the platform
      // throws an IOException. Callers catch IOException (Firebase
      // Installations does, and FCM then waits on its task forever), so report
      // a ProtocolException carrying the original.
      IOException writeFailure = requestWriteFailure;
      if (cause instanceof IllegalStateException && writeFailure != null) {
        cause = writeFailure;
      } else if (cause instanceof IllegalStateException || cause instanceof IllegalArgumentException) {
        java.net.ProtocolException malformed =
            new java.net.ProtocolException("Unexpected response (" + cause.getMessage() + ")");
        malformed.initCause(cause);
        cause = malformed;
      }
      // Confío: the call was cancelled for a route failure; report that.
      IOException routeFailure = terminalConnectFailure;
      if (routeFailure != null) {
        cause = routeFailure;
      } else if (cause instanceof IOException) {
        cause = lastRouteFailure((IOException) cause);
      }
      // Confío: nothing reads a streamed body's pipe any more; fail the caller's
      // writes now instead of after the write timeout. The body gets the cause
      // before callFailure is published, so a close() racing this never
      // completes cleanly, and writes report the real failure, not "canceled"
      // (not in the gist).
      RequestBody body = call.request().body();
      if (body instanceof OutputStreamRequestBody) {
        ((OutputStreamRequestBody) body).fail(
            cause instanceof IOException ? (IOException) cause : new IOException(cause));
      }
      synchronized (lock) {
        // Confío: keep a failure already recorded (an interrupt, a disconnect)
        // so it reads the same whenever this callback lands (not in the gist).
        if (this.callFailure == null || this.callFailure == abortFailure) this.callFailure = cause;
        lock.notifyAll();
      }
    }

    @Override public void onResponse(Call call, Response response) {
      synchronized (lock) {
        // Confío: a failure already recorded (an interrupted wait) wins; the
        // response arrived on a cancelled call, so release it (not in the gist).
        if (callFailure != null) {
          closeQuietly(response); // on OkHttp's thread: a throw would crash the app
          return;
        }
        this.response = response;
        this.handshake = response.handshake();
        this.url = response.request().url().url();
        lock.notifyAll();
      }
      // Confío: a server can answer before the body is fully sent; nothing reads
      // the pipe after this, so fail the caller's remaining writes at once
      // instead of after the write timeout. A no-op once the caller has closed
      // the body (not in the gist).
      RequestBody body = call.request().body();
      if (body instanceof OutputStreamRequestBody) ((OutputStreamRequestBody) body).cancel();
    }

    final class NetworkInterceptor implements Interceptor {
      // Guarded by HttpUrlConnection.this.
      private boolean proceed;
      private int hops; // Confío: network requests made so far, guarded by lock.

      public void proceed() {
        synchronized (lock) {
          this.proceed = true;
          lock.notifyAll();
        }
      }

      @Override public Response intercept(Chain chain) throws IOException {
        Request request = chain.request();

        synchronized (lock) {
          connectPending = false;
          proxy = chain.connection().route().proxy();

          handshake = chain.connection().handshake();
          lock.notifyAll();

          try {
            // Confío: a caller that connect()s and then abandons the connection
            // would park this thread and its socket forever (not in the gist).
            long deadline = System.nanoTime() + ABANDONED_NANOS;
            while (!proceed) {
              long remaining = deadline - System.nanoTime();
              if (remaining <= 0) throw new SocketTimeoutException("connection abandoned");
              TimeUnit.NANOSECONDS.timedWait(lock, remaining); // Wait until proceed() is called.
            }
          } catch (InterruptedException e) {
            Thread.currentThread().interrupt(); // Retain interrupted status.
            throw new InterruptedIOException();
          }
        }

        // Try to lock in the Content-Length before transmitting the request body.
        if (request.body() instanceof OutputStreamRequestBody) {
          OutputStreamRequestBody requestBody = (OutputStreamRequestBody) request.body();
          request = requestBody.prepareToSendRequest(request);
        }

        // Confío: OkHttp holds the body back until the server sends 100 Continue,
        // and with no read timeout a server that never does would hang the call;
        // the platform sends the body at once, so don't ask (not in the gist).
        String expect = request.header("Expect");
        if (expect != null && expect.equalsIgnoreCase("100-continue")) {
          request = request.newBuilder().removeHeader("Expect").build();
        }

        synchronized (lock) {
          // Confío: like the platform, report a follow-up's URL and request
          // headers once it is sent: a header OkHttp dropped on the way
          // (Authorization to another host, the body headers when a POST
          // becomes a GET) is gone (not in the gist).
          if (++hops > 1) {
            for (String name : new java.util.LinkedHashSet<>(requestHeaders.build().names())) {
              if (request.header(name) == null) requestHeaders.removeAll(name);
            }
            // The platform's follow-up carries the default User-Agent too.
            String userAgent = request.header("User-Agent");
            if (userAgent != null && requestHeaders.get("User-Agent") == null) {
              requestHeaders.addUnsafeNonAscii("User-Agent", userAgent);
            }
          }
          url = request.url().url();
        }

        Response response = chain.proceed(request);

        // Confío: a response can come back even when sending the headers
        // failed (an early 307/308 before a close); once there is one, the body
        // must not be replayed by a follow-up (not in the gist).
        if (request.body() instanceof OutputStreamRequestBody) {
          ((OutputStreamRequestBody) request.body()).writeStarted = true;
        }

        // Confío: a negative Content-Length makes OkHttp's fixed-length body
        // throw an IllegalArgumentException when closed, which can land on its
        // dispatcher thread and crash the app; fail the call with a
        // ProtocolException instead, dropping the connection (not in the gist).
        String contentLength = response.header("Content-Length");
        if (contentLength != null && parsedLength(contentLength) < -1L) {
          chain.call().cancel();
          closeQuietly(response);
          throw new java.net.ProtocolException("Invalid Content-Length: " + contentLength);
        }

        // Confío: OkHttp parses a numeric Retry-After on a 408 or 503 with
        // Integer.valueOf, which throws past Integer.MAX_VALUE; clamp it so the
        // caller gets the response instead of a crash (not in the gist).
        String retryAfter = response.header("Retry-After");
        if (retryAfter != null && retryAfter.matches("\\d+")) {
          try {
            Integer.parseInt(retryAfter);
          } catch (NumberFormatException e) {
            response = response.newBuilder()
                .header("Retry-After", Integer.toString(Integer.MAX_VALUE))
                .build();
          }
        }

        synchronized (lock) {
          networkResponse = response;
          url = response.request().url().url();
        }

        return response;
      }
    }
  }

  /**
   * Confío: answers the first URL's route lookup with the selection made when
   * the call was built, so the fast-fallback decision and the routes OkHttp
   * tries come from one PAC evaluation; other URLs (redirects) ask the
   * selector itself.
   */
  static final class FirstAnswerProxySelector extends ProxySelector {
    private final ProxySelector delegate;
    private final java.net.URI first;
    private final @Nullable List<Proxy> firstAnswer;
    private final @Nullable RuntimeException firstFailure;

    FirstAnswerProxySelector(ProxySelector delegate, HttpUrl url) {
      this.delegate = delegate;
      // The URI OkHttp's route selector asks about: scheme, host and port only.
      this.first = new HttpUrl.Builder().scheme(url.scheme()).host(url.host())
          .port(url.port()).build().uri();
      List<Proxy> answer = null;
      RuntimeException failure = null;
      try {
        answer = platformOrder(delegate.select(first));
      } catch (RuntimeException e) {
        failure = e; // Thrown again at route selection, as the platform's would be.
      }
      this.firstAnswer = answer;
      this.firstFailure = failure;
    }

    boolean usesProxy() {
      if (firstAnswer == null) return false;
      for (Proxy p : firstAnswer) {
        if (p != null && p.type() != Proxy.Type.DIRECT) return true;
      }
      return false;
    }

    @Override public List<Proxy> select(java.net.URI uri) {
      if (first.equals(uri)) {
        if (firstFailure != null) throw firstFailure;
        return firstAnswer;
      }
      return platformOrder(delegate.select(uri));
    }

    /**
     * The platform's route selector drops DIRECT from the selector's answer and
     * tries a direct connection last, so an unreachable proxy falls back to it;
     * OkHttp uses the answer as given.
     */
    static List<Proxy> platformOrder(@Nullable List<Proxy> selected) {
      List<Proxy> proxies = new java.util.ArrayList<>();
      if (selected != null) {
        for (Proxy p : selected) {
          if (p != null && !p.equals(Proxy.NO_PROXY)) proxies.add(p);
        }
      }
      proxies.add(Proxy.NO_PROXY);
      return proxies;
    }

    @Override public void connectFailed(java.net.URI uri, java.net.SocketAddress sa, IOException e) {
      delegate.connectFailed(uri, sa, e);
    }

    // OkHttp pools a connection only for an equal proxy selector, so two calls
    // that got the same answer must compare equal.
    @Override public boolean equals(@Nullable Object other) {
      if (other == this) return true;
      if (!(other instanceof FirstAnswerProxySelector)) return false;
      FirstAnswerProxySelector that = (FirstAnswerProxySelector) other;
      return delegate.equals(that.delegate)
          && first.equals(that.first)
          && (firstAnswer == null ? that.firstAnswer == null : firstAnswer.equals(that.firstAnswer))
          && firstFailure == null && that.firstFailure == null;
    }

    @Override public int hashCode() {
      int result = delegate.hashCode();
      result = 31 * result + first.hashCode();
      result = 31 * result + (firstAnswer != null ? firstAnswer.hashCode() : 0);
      return result;
    }
  }

  abstract static class OutputStreamRequestBody extends RequestBody {
    Timeout timeout;
    long expectedContentLength;
    OutputStream outputStream;
    boolean closed;

    void initOutputStream(BufferedSink sink, long expectedContentLength) {
      this.timeout = sink.timeout();
      this.expectedContentLength = expectedContentLength;

      // An output stream that writes to sink. If expectedContentLength is not -1, then this expects
      // exactly that many bytes to be written.
      this.outputStream = new OutputStream() {
        private long bytesReceived;

        @Override public void write(int b) throws IOException {
          write(new byte[] {(byte) b}, 0, 1);
        }

        @Override public void write(byte[] source, int offset, int byteCount) throws IOException {
          if (closed) throw new IOException("closed"); // Not IllegalStateException!

          if (expectedContentLength != -1L && bytesReceived + byteCount > expectedContentLength) {
            throw new ProtocolException("expected " + expectedContentLength
                + " bytes but received " + (bytesReceived + byteCount)); // Confío: parenthesised
          }

          bytesReceived += byteCount;
          try {
            sink.write(source, offset, byteCount);
          } catch (InterruptedIOException e) {
            // Confío: report the call's real failure; on a timeout or an
            // interrupt the body cannot complete, so cancel the call, which
            // frees the OkHttp thread and its socket (not in the gist).
            if (failure != null) throw realCause(e);
            abort();
            throw timeoutOrInterrupt(e);
          } catch (IOException e) {
            throw realCause(e);
          }
        }

        @Override public void flush() throws IOException {
          if (closed) return; // Weird, but consistent with historical behavior.
          try {
            sink.flush();
          } catch (InterruptedIOException e) {
            if (failure != null) throw realCause(e);
            abort(); // Confío: same as write() (not in the gist).
            throw timeoutOrInterrupt(e);
          } catch (IOException e) {
            throw realCause(e);
          }
        }

        @Override public void close() throws IOException {
          // Confío: the caller and the OkHttp thread (a buffered body's
          // prepareToSendRequest) can both close; one validates, the other
          // waits for it (not in the gist).
          synchronized (OutputStreamRequestBody.this) {
            closeOnce();
          }
        }

        private void closeOnce() throws IOException {
          if (closed) return; // Confío: idempotent, as Closeable asks (not in the gist).
          closed = true;

          if (expectedContentLength != -1L && bytesReceived < expectedContentLength) {
            IOException f = failure; // Confío: a failure from before this close, not our abort.
            abort(); // Confío: the body can never complete; cancel the call (not in the gist).
            if (f != null) throw realCause(f); // Confío: the real reason it stopped short.
            throw new ProtocolException("expected " + expectedContentLength
                + " bytes but received " + bytesReceived);
          }

          try {
            // Confío: flush first; Okio's close() closes the pipe (a clean end
            // of the body) even when writing the last bytes fails, so a failed
            // flush must abort before that can happen (not in the gist).
            sink.flush();
            sink.close();
            // Confío: the pipe can take the last bytes after the call failed;
            // report that failure rather than a clean close (not in the gist).
            IOException f = failure;
            if (f != null) throw realCause(f);
          } catch (InterruptedIOException e) {
            if (failure != null) throw realCause(e);
            abort(); // Confío: same as write() (not in the gist).
            throw timeoutOrInterrupt(e);
          } catch (IOException e) {
            throw realCause(e);
          }
        }
      };
    }

    /** Confío: an interrupt stays an InterruptedIOException; a timeout is a SocketTimeoutException. */
    static InterruptedIOException timeoutOrInterrupt(InterruptedIOException e) {
      if (Thread.currentThread().isInterrupted()) return new InterruptedIOException(e.getMessage());
      return new SocketTimeoutException(e.getMessage());
    }

    /**
     * Confío: a pipe cancelled by a failed call reports that call's failure (not
     * in the gist). Always a fresh exception with the failure as its cause:
     * write, flush, close and getResponse() can each report it, and throwing one
     * instance twice makes try-with-resources fail with "Self-suppression not
     * permitted".
     */
    IOException realCause(IOException e) {
      IOException f = failure;
      if (f == null) return e;
      IOException fresh;
      if (f instanceof SocketTimeoutException) {
        fresh = new SocketTimeoutException(f.getMessage());
      } else if (f instanceof InterruptedIOException) {
        fresh = new InterruptedIOException(f.getMessage());
      } else {
        fresh = new IOException(f.getMessage());
      }
      fresh.initCause(f);
      return fresh;
    }

    @Override public long contentLength() {
      return expectedContentLength;
    }

    @Override public final @Nullable MediaType contentType() {
      return null; // Let the caller provide this in a regular header.
    }

    public Request prepareToSendRequest(Request request) throws IOException {
      return request;
    }

    /** Confío: the call's failure, set before the body is cancelled for it. */
    volatile IOException failure;

    /** Confío: fails a body whose call failed, keeping the cause for the caller. */
    void fail(IOException cause) {
      failure = cause;
      cancel();
    }

    /** Confío: fails a body that will never complete. Buffered bodies need nothing. */
    void cancel() {
    }

    /** Confío: whether OkHttp has started sending the body; from then on it is one-shot. */
    volatile boolean writeStarted;

    /** Confío: the call sending this body, set once the call is built. */
    volatile @Nullable Call call;

    /**
     * Confío: a body the caller can no longer finish. Cancelling only the pipe
     * would leave an OkHttp thread blocked reading the response (no read timeout)
     * when the server never answers, so cancel the call too.
     */
    void abort() {
      cancel();
      Call c = call;
      if (c != null) c.cancel();
      // A call that already failed records its own failure; don't hide it
      // behind a generic one.
      Runnable release = onAbort;
      if (release != null && failure == null) release.run();
    }

    /** Confío: ends the connection and releases a parked OkHttp thread. */
    volatile @Nullable Runnable onAbort;
  }

  static final class BufferedRequestBody extends OutputStreamRequestBody {
    final Buffer buffer = new Buffer();
    long contentLength = -1L;

    BufferedRequestBody(long expectedContentLength) {
      initOutputStream(buffer, expectedContentLength);
    }

    /**
     * Confío: OkHttp replays a body that is not one-shot on a 307/308 (to
     * whatever host Location names), on a 408 or 503 it chooses to retry, and
     * after a connection failure. The platform does none of the first three for
     * a request with a body, so once the body has started going out it is
     * one-shot; before that (a stale pooled socket failing on the headers) a
     * retry is still allowed, as on the platform (not in the gist).
     */
    @Override public boolean isOneShot() {
      return writeStarted;
    }

    @Override public long contentLength() {
      return contentLength;
    }

    @Override public Request prepareToSendRequest(Request request) throws IOException {
      if (request.header("Content-Length") != null) return request;

      outputStream.close();
      contentLength = buffer.size();
      return request.newBuilder()
          .removeHeader("Transfer-Encoding")
          .header("Content-Length", Long.toString(buffer.size()))
          .build();
    }

    @Override public void writeTo(BufferedSink sink) throws IOException {
      // Confío: the headers go out first, so a stale pooled socket fails while
      // the body is still retryable (not in the gist).
      sink.flush();
      writeStarted = true;
      buffer.copyTo(sink.buffer(), 0, buffer.size());
    }
  }

  static final class StreamedRequestBody extends OutputStreamRequestBody {
    private final Pipe pipe = new Pipe(8192);

    StreamedRequestBody(long expectedContentLength) {
      initOutputStream(Okio.buffer(pipe.sink()), expectedContentLength);
      // Confío: the OkHttp thread gives up on a caller that stops writing
      // without closing or disconnecting (not in the gist).
      pipe.source().timeout().timeout(ABANDONED_NANOS, TimeUnit.NANOSECONDS);
    }

    /**
     * Confío: the pipe can be read once, so one-shot once reading starts;
     * before that (a stale pooled socket failing on the headers) OkHttp may
     * retry on a new connection, as the platform does (the gist was always
     * one-shot).
     */
    @Override public boolean isOneShot() {
      return writeStarted;
    }

    @Override void cancel() {
      pipe.cancel(); // Fails the OkHttp thread's pending pipe read and the caller's writes.
    }

    @Override public void writeTo(BufferedSink sink) throws IOException {
      Buffer buffer = new Buffer();
      sink.flush(); // Confío: send the request headers before waiting for the body (not in the gist).
      writeStarted = true;
      while (pipe.source().read(buffer, 8192) != -1L) {
        sink.write(buffer, buffer.size());
        // Confío: the caller's flush() reaches the pipe only; pass it on to the
        // socket, as the platform's direct sink does (not in the gist).
        sink.flush();
      }
    }
  }

  abstract static class DelegatingHttpsURLConnection extends HttpsURLConnection {
    private final HttpURLConnection delegate;

    DelegatingHttpsURLConnection(HttpURLConnection delegate) {
      super(delegate.getURL());
      this.delegate = delegate;
    }

    protected abstract Handshake handshake();

    @Override public abstract void setHostnameVerifier(HostnameVerifier hostnameVerifier);

    @Override public abstract HostnameVerifier getHostnameVerifier();

    @Override public abstract void setSSLSocketFactory(SSLSocketFactory sslSocketFactory);

    @Override public abstract SSLSocketFactory getSSLSocketFactory();

    @Override public String getCipherSuite() {
      Handshake handshake = handshake();
      return handshake != null ? handshake.cipherSuite().javaName() : null;
    }

    @Override public Certificate[] getLocalCertificates() {
      Handshake handshake = handshake();
      if (handshake == null) return null;
      List<Certificate> result = handshake.localCertificates();
      return !result.isEmpty() ? result.toArray(new Certificate[result.size()]) : null;
    }

    @Override public Certificate[] getServerCertificates() {
      Handshake handshake = handshake();
      if (handshake == null) return null;
      List<Certificate> result = handshake.peerCertificates();
      return !result.isEmpty() ? result.toArray(new Certificate[result.size()]) : null;
    }

    @Override public Principal getPeerPrincipal() {
      Handshake handshake = handshake();
      return handshake != null ? handshake.peerPrincipal() : null;
    }

    @Override public Principal getLocalPrincipal() {
      Handshake handshake = handshake();
      return handshake != null ? handshake.localPrincipal() : null;
    }

    @Override public void connect() throws IOException {
      connected = true;
      delegate.connect();
    }

    @Override public void disconnect() {
      delegate.disconnect();
    }

    @Override public InputStream getErrorStream() {
      return delegate.getErrorStream();
    }

    @Override public String getRequestMethod() {
      return delegate.getRequestMethod();
    }

    @Override public int getResponseCode() throws IOException {
      return delegate.getResponseCode();
    }

    @Override public String getResponseMessage() throws IOException {
      return delegate.getResponseMessage();
    }

    @Override public void setRequestMethod(String method) throws ProtocolException {
      delegate.setRequestMethod(method);
    }

    @Override public boolean usingProxy() {
      return delegate.usingProxy();
    }

    @Override public boolean getInstanceFollowRedirects() {
      return delegate.getInstanceFollowRedirects();
    }

    @Override public void setInstanceFollowRedirects(boolean followRedirects) {
      delegate.setInstanceFollowRedirects(followRedirects);
    }

    @Override public boolean getAllowUserInteraction() {
      return delegate.getAllowUserInteraction();
    }

    @Override public Object getContent() throws IOException {
      return delegate.getContent();
    }

    @Override public Object getContent(Class[] types) throws IOException {
      return delegate.getContent(types);
    }

    @Override public String getContentEncoding() {
      return delegate.getContentEncoding();
    }

    @Override public int getContentLength() {
      return delegate.getContentLength();
    }

    // Should only be invoked on Java 8+ or Android API 24+.
    @Override public long getContentLengthLong() {
      return delegate.getContentLengthLong();
    }

    @Override public String getContentType() {
      return delegate.getContentType();
    }

    @Override public long getDate() {
      return delegate.getDate();
    }

    @Override public boolean getDefaultUseCaches() {
      return delegate.getDefaultUseCaches();
    }

    @Override public boolean getDoInput() {
      return delegate.getDoInput();
    }

    @Override public boolean getDoOutput() {
      return delegate.getDoOutput();
    }

    @Override public long getExpiration() {
      return delegate.getExpiration();
    }

    @Override public String getHeaderField(int pos) {
      return delegate.getHeaderField(pos);
    }

    @Override public Map<String, List<String>> getHeaderFields() {
      return delegate.getHeaderFields();
    }

    @Override public Map<String, List<String>> getRequestProperties() {
      return delegate.getRequestProperties();
    }

    @Override public void addRequestProperty(String field, String newValue) {
      delegate.addRequestProperty(field, newValue);
    }

    @Override public String getHeaderField(String key) {
      return delegate.getHeaderField(key);
    }

    // Should only be invoked on Java 8+ or Android API 24+.
    @Override public long getHeaderFieldLong(String field, long defaultValue) {
      return delegate.getHeaderFieldLong(field, defaultValue);
    }

    @Override public long getHeaderFieldDate(String field, long defaultValue) {
      return delegate.getHeaderFieldDate(field, defaultValue);
    }

    @Override public int getHeaderFieldInt(String field, int defaultValue) {
      return delegate.getHeaderFieldInt(field, defaultValue);
    }

    @Override public String getHeaderFieldKey(int position) {
      return delegate.getHeaderFieldKey(position);
    }

    @Override public long getIfModifiedSince() {
      return delegate.getIfModifiedSince();
    }

    @Override public InputStream getInputStream() throws IOException {
      return delegate.getInputStream();
    }

    @Override public long getLastModified() {
      return delegate.getLastModified();
    }

    @Override public OutputStream getOutputStream() throws IOException {
      return delegate.getOutputStream();
    }

    @Override public Permission getPermission() throws IOException {
      return delegate.getPermission();
    }

    @Override public String getRequestProperty(String field) {
      return delegate.getRequestProperty(field);
    }

    @Override public URL getURL() {
      return delegate.getURL();
    }

    @Override public boolean getUseCaches() {
      return delegate.getUseCaches();
    }

    @Override public void setAllowUserInteraction(boolean newValue) {
      delegate.setAllowUserInteraction(newValue);
    }

    @Override public void setDefaultUseCaches(boolean newValue) {
      delegate.setDefaultUseCaches(newValue);
    }

    @Override public void setDoInput(boolean newValue) {
      delegate.setDoInput(newValue);
    }

    @Override public void setDoOutput(boolean newValue) {
      delegate.setDoOutput(newValue);
    }

    // Should only be invoked on Java 8+ or Android API 24+.
    @Override public void setFixedLengthStreamingMode(long contentLength) {
      delegate.setFixedLengthStreamingMode(contentLength);
    }

    @Override public void setIfModifiedSince(long newValue) {
      delegate.setIfModifiedSince(newValue);
    }

    @Override public void setRequestProperty(String field, String newValue) {
      delegate.setRequestProperty(field, newValue);
    }

    @Override public void setUseCaches(boolean newValue) {
      delegate.setUseCaches(newValue);
    }

    @Override public void setConnectTimeout(int timeoutMillis) {
      delegate.setConnectTimeout(timeoutMillis);
    }

    @Override public int getConnectTimeout() {
      return delegate.getConnectTimeout();
    }

    @Override public void setReadTimeout(int timeoutMillis) {
      delegate.setReadTimeout(timeoutMillis);
    }

    @Override public int getReadTimeout() {
      return delegate.getReadTimeout();
    }

    @Override public String toString() {
      return delegate.toString();
    }

    @Override public void setFixedLengthStreamingMode(int contentLength) {
      delegate.setFixedLengthStreamingMode(contentLength);
    }

    @Override public void setChunkedStreamingMode(int chunkLength) {
      delegate.setChunkedStreamingMode(chunkLength);
    }
  }

  static final class OkHttpsURLConnection extends DelegatingHttpsURLConnection {
    private final OkHttpURLConnection delegate;

    OkHttpsURLConnection(URL url, OkHttpClient client) {
      this(new OkHttpURLConnection(url, client));
    }

    OkHttpsURLConnection(OkHttpURLConnection delegate) {
      super(delegate);
      this.delegate = delegate;
    }

    @Override protected Handshake handshake() {
      // Confío: null, not a throw, once a buffered body was handed out (not in the gist).
      if (delegate.call == null && delegate.request == null) {
        throw new IllegalStateException("Connection has not yet been established");
      }

      return delegate.handshake;
    }

    @Override public void setHostnameVerifier(HostnameVerifier hostnameVerifier) {
      delegate.client = delegate.client.newBuilder()
          .hostnameVerifier(hostnameVerifier)
          .build();
    }

    @Override public HostnameVerifier getHostnameVerifier() {
      return delegate.client.hostnameVerifier();
    }

    @Override public void setSSLSocketFactory(SSLSocketFactory sslSocketFactory) {
      if (sslSocketFactory == null) {
        throw new IllegalArgumentException("sslSocketFactory == null");
      }
      // This fails in JDK 9 because OkHttp is unable to extract the trust manager.
      // Confío: Android 10+ fails the same way, where the platform stack accepts
      // any factory. The socket factory's own trust manager still validates the
      // handshake; OkHttp uses this system one only to clean certificate chains,
      // so with a factory that trusts a private CA, getServerCertificates() and
      // getPeerPrincipal() can return null (not in the gist).
      OkHttpClient.Builder builder = delegate.client.newBuilder();
      try {
        builder.sslSocketFactory(sslSocketFactory);
      } catch (RuntimeException e) {
        builder.sslSocketFactory(sslSocketFactory, systemTrustManager());
      }
      delegate.client = builder.build();
    }

    private static X509TrustManager systemTrustManager() {
      try {
        TrustManagerFactory factory =
            TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        factory.init((KeyStore) null);
        for (TrustManager manager : factory.getTrustManagers()) {
          if (manager instanceof X509TrustManager) return (X509TrustManager) manager;
        }
      } catch (GeneralSecurityException e) {
        throw new IllegalStateException("No system X509TrustManager", e);
      }
      throw new IllegalStateException("No system X509TrustManager");
    }

    @Override public SSLSocketFactory getSSLSocketFactory() {
      return delegate.client.sslSocketFactory();
    }
  }

  static final class UnexpectedException extends IOException {
    static final Interceptor INTERCEPTOR = chain -> {
      try {
        return chain.proceed(chain.request());
      } catch (Error | RuntimeException e) {
        throw new UnexpectedException(e);
      }
    };

    UnexpectedException(Throwable cause) {
      super(cause);
    }
  }
}
