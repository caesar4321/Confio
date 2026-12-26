package com.Confio.Confio

import android.content.Intent
import android.graphics.BitmapFactory
import android.util.Base64
import java.io.ByteArrayOutputStream
import com.facebook.react.bridge.Arguments
import android.net.Uri
import android.os.Build
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.modules.core.DeviceEventManagerModule
import com.facebook.react.uimanager.ViewManager
import java.io.File
import java.lang.ref.WeakReference

/**
 * "Compartir → Confío" for an image (a store's or app's payment QR, a
 * screenshot). The activity hands the shared image here; JS copies it out,
 * reads the QR and opens the same Pagar flow as a scan. Nothing is paid here:
 * the person still reviews and confirms on the payment screen.
 */
class ConfioShareIntentModule(private val reactContext: ReactApplicationContext) :
  ReactContextBaseJavaModule(reactContext) {

  companion object {
    private const val EVENT = "ConfioSharedImage"
    private const val MAX_BYTES = 20L * 1024 * 1024

    @Volatile private var note: String? = null
    @Volatile private var audio: Uri? = null
    @Volatile private var pending: Uri? = null
    @Volatile private var current: WeakReference<ConfioShareIntentModule>? = null

    /** Called by MainActivity for its launch intent and every new intent. */
    fun handleIntent(intent: Intent?) {
      if (intent == null || intent.action != Intent.ACTION_SEND) return
      val mime = intent.type ?: return
      note = null
      audio = null
      pending = null
      if (mime == "text/plain") {
        note = try { intent.getStringExtra(Intent.EXTRA_TEXT)?.takeIf { it.length in 1..4000 } } catch (_: Exception) { null }
        intent.action = Intent.ACTION_MAIN
        current?.get()?.notifyJs()
        return
      }
      if (!mime.startsWith("image/") && !mime.startsWith("audio/") && mime != "application/ogg") return
      // The extras come from another app: a malformed bundle must never crash Confío.
      val uri: Uri? = try {
        // The typed overload is unreliable on API 33; use it from 34 on.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
          intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        } else {
          @Suppress("DEPRECATION")
          intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)
        }
      } catch (e: Exception) {
        null
      }
      // Delivered once: a recreated activity must not open the same share again.
      intent.action = Intent.ACTION_MAIN
      if (uri == null || uri.scheme != "content") return
      if (mime.startsWith("image/")) pending = uri else audio = uri
      current?.get()?.notifyJs()
    }
  }

  init {
    current = WeakReference(this)
  }

  override fun getName(): String = "ConfioShareIntent"

  private fun notifyJs() {
    if (reactContext.hasActiveReactInstance()) {
      reactContext
        .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
        .emit(EVENT, null)
    }
  }

  @ReactMethod
  fun consumeFio(promise: Promise) {
    val text = note
    val clip = audio
    note = null
    audio = null
    if (text == null && clip == null) { promise.resolve(null); return }
    Thread {
      try {
        val value = text ?: run {
          val bytes = ByteArrayOutputStream()
          reactContext.contentResolver.openInputStream(requireNotNull(clip))!!.use { stream ->
            val buf = ByteArray(16384)
            while (true) {
              val n = stream.read(buf)
              if (n < 0) break
              require(bytes.size() + n <= 1500000)
              bytes.write(buf, 0, n)
            }
          }
          Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP)
        }
        promise.resolve(Arguments.createMap().apply {
          putString("kind", if (text == null) "audio" else "reply")
          putString("value", value)
        })
      } catch (e: Exception) { promise.reject("FIO_IMPORT", "Invalid attachment") }
    }.start()
  }

  @ReactMethod
  fun receiptImage(uri: String, promise: Promise) {
    Thread {
      try {
        val file = File(requireNotNull(Uri.parse(uri).path)).canonicalFile
        require(file.parentFile == reactContext.cacheDir.canonicalFile && file.name.startsWith("shared-qr-"))
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, opts)
        require(opts.outWidth in 1..32000 && opts.outHeight in 1..32000)
        while (maxOf(opts.outWidth, opts.outHeight) / opts.inSampleSize.coerceAtLeast(1) > 1700)
          opts.inSampleSize = opts.inSampleSize.coerceAtLeast(1) * 2
        opts.inJustDecodeBounds = false
        val bitmap = requireNotNull(BitmapFactory.decodeFile(file.path, opts))
        val bytes = ByteArrayOutputStream()
        bitmap.compress(android.graphics.Bitmap.CompressFormat.JPEG, 80, bytes)
        bitmap.recycle()
        require(bytes.size() <= 1750000)
        promise.resolve(Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP))
      } catch (e: Exception) { promise.reject("FIO_IMAGE", "Invalid image") }
    }.start()
  }

  /** The shared image copied to the app's cache (file:// uri), or null. */
  @ReactMethod
  fun consumeSharedImage(promise: Promise) {
    val uri = pending
    if (uri == null) {
      promise.resolve(null)
      return
    }
    pending = null
    Thread {
      // Only the newest share is ever read: earlier copies (screenshots of
      // checkouts and bank apps) do not stay in the cache.
      reactContext.cacheDir.listFiles { f -> f.name.startsWith("shared-qr-") }?.forEach { it.delete() }
      try {
        val file = File(reactContext.cacheDir, "shared-qr-${System.currentTimeMillis()}")
        val input = reactContext.contentResolver.openInputStream(uri)
          ?: throw IllegalStateException("Shared image is not readable")
        input.use { source ->
          file.outputStream().use { target ->
            val buffer = ByteArray(64 * 1024)
            var total = 0L
            while (true) {
              val read = source.read(buffer)
              if (read < 0) break
              total += read
              if (total > MAX_BYTES) throw IllegalStateException("Shared image is too large")
              target.write(buffer, 0, read)
            }
          }
        }
        promise.resolve(Uri.fromFile(file).toString())
      } catch (e: Exception) {
        promise.reject("SHARE_READ_FAILED", e.message, e)
      }
    }.start()
  }

  /** The copy is only for reading the QR: removed as soon as that is done. */
  @ReactMethod
  fun releaseSharedImage(uri: String) {
    val path = Uri.parse(uri).path ?: return
    val file = File(path)
    if (file.parentFile == reactContext.cacheDir && file.name.startsWith("shared-qr-")) file.delete()
  }

  @ReactMethod
  fun addListener(eventName: String) {}

  @ReactMethod
  fun removeListeners(count: Double) {}
}

class ConfioShareIntentPackage : ReactPackage {
  override fun createNativeModules(reactContext: ReactApplicationContext): MutableList<NativeModule> =
    mutableListOf(ConfioShareIntentModule(reactContext))

  override fun createViewManagers(reactContext: ReactApplicationContext): MutableList<ViewManager<*, *>> =
    mutableListOf()
}
