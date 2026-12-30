package com.Confio.Confio

import com.facebook.react.ReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.uimanager.ViewManager
import com.google.android.gms.auth.blockstore.Blockstore
import com.google.android.gms.auth.blockstore.RetrieveBytesRequest
import com.google.android.gms.common.ConnectionResult
import com.google.android.gms.common.api.ApiException
import com.google.android.gms.common.api.CommonStatusCodes

// Until May 2026 the wallet secret was kept in Google Block Store
// (react-native-block-store); the update that moved it to the Keystore copied
// nothing. This reads what an older version left there. Read only on purpose:
// for some phones it is the one copy on the device.
class ConfioBlockStorePackage : ReactPackage {
    override fun createNativeModules(context: ReactApplicationContext): List<NativeModule> = listOf(ConfioBlockStoreModule(context))
    override fun createViewManagers(context: ReactApplicationContext): List<ViewManager<*, *>> = emptyList()
}

/**
 * Whether this failure means there is nothing to read: Block Store's data lives
 * in Play Services and is gone with it. A Play Services that is there but too
 * old, refused or unsupported may have been fine when the wallet was saved, so
 * those are "could not tell", like API_NOT_CONNECTED alone, which stands for
 * nearly every failed connection.
 */
internal fun blockStoreIsAbsent(error: Exception): Boolean {
    val status = (error as? ApiException)?.status ?: return false
    return status.statusCode == CommonStatusCodes.API_NOT_CONNECTED &&
        status.connectionResult?.errorCode == ConnectionResult.SERVICE_MISSING
}

class ConfioBlockStoreModule(private val context: ReactApplicationContext) : ReactContextBaseJavaModule(context) {
    override fun getName() = "ConfioBlockStore"

    /** The text stored under this key, or null when there is none. Rejects when it could not be read. */
    @ReactMethod
    fun retrieve(key: String, promise: Promise) {
        try {
            val request = RetrieveBytesRequest.Builder().setKeys(listOf(key)).build()
            Blockstore.getClient(context).retrieveBytes(request)
                .addOnSuccessListener { response ->
                    promise.resolve(response.blockstoreDataMap[key]?.bytes?.let { String(it, Charsets.UTF_8) })
                }
                .addOnFailureListener { error ->
                    if (blockStoreIsAbsent(error)) promise.resolve(null)
                    // No detail: an exception text goes to logs.
                    else promise.reject("BLOCK_STORE_UNREADABLE", "Block Store could not be read")
                }
        } catch (e: Exception) {
            promise.reject("BLOCK_STORE_UNREADABLE", "Block Store could not be read")
        }
    }
}
