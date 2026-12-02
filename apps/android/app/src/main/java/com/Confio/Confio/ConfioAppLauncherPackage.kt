package com.Confio.Confio

import android.content.Intent
import com.facebook.react.ReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableArray
import com.facebook.react.uimanager.ViewManager

// Brings another installed app to the front, as its own icon would. A link
// ("whatsapp://") only opens an app that answers that exact link; the launch
// intent always does. The packages asked for must be in the manifest's <queries>.
class ConfioAppLauncherPackage : ReactPackage {
    override fun createNativeModules(context: ReactApplicationContext): List<NativeModule> = listOf(ConfioAppLauncherModule(context))
    override fun createViewManagers(context: ReactApplicationContext): List<ViewManager<*, *>> = emptyList()
}

class ConfioAppLauncherModule(private val context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
    override fun getName() = "ConfioAppLauncher"

    /** Opens the first of these packages that is installed. Resolves true when one was opened, false when none. */
    @ReactMethod
    fun open(packages: ReadableArray, promise: Promise) {
        for (index in 0 until packages.size()) {
            val name = packages.getString(index) ?: continue
            try {
                val intent = context.packageManager.getLaunchIntentForPackage(name) ?: continue
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                context.startActivity(intent)
                promise.resolve(true)
                return
            } catch (e: Exception) {
                // Not installed, disabled or not launchable: the next one.
            }
        }
        promise.resolve(false)
    }
}
