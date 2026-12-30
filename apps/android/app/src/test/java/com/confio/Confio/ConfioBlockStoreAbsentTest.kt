package com.Confio.Confio

import com.google.android.gms.common.ConnectionResult
import com.google.android.gms.common.Feature
import com.google.android.gms.common.api.ApiException
import com.google.android.gms.common.api.CommonStatusCodes
import com.google.android.gms.common.api.Status
import com.google.android.gms.common.api.UnsupportedApiCallException
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** "Absent" lets sign-in give a new wallet, so only a phone that cannot hold one may say it. */
class ConfioBlockStoreAbsentTest {
    private fun notConnected(code: Int) = ApiException(Status(ConnectionResult(code), "x"))

    @Test
    fun phonesWithoutPlayServices() {
        assertTrue(blockStoreIsAbsent(notConnected(ConnectionResult.SERVICE_MISSING)))
    }

    @Test
    fun aPlayServicesThatMayHaveSavedItBefore() {
        assertFalse(blockStoreIsAbsent(UnsupportedApiCallException(Feature("blockstore", 3L))))
        assertFalse(blockStoreIsAbsent(ApiException(Status(40002)))) // FEATURE_NOT_SUPPORTED
        listOf(ConnectionResult.SERVICE_INVALID, ConnectionResult.API_UNAVAILABLE)
            .forEach { assertFalse("$it", blockStoreIsAbsent(notConnected(it))) }
    }

    @Test
    fun failuresThatSayNothingAboutWhatIsStored() {
        listOf(
            ConnectionResult.TIMEOUT, ConnectionResult.INTERNAL_ERROR, ConnectionResult.NETWORK_ERROR,
            ConnectionResult.SERVICE_UPDATING, ConnectionResult.SERVICE_DISABLED,
            ConnectionResult.SERVICE_VERSION_UPDATE_REQUIRED,
        ).forEach {
            assertTrue("$it", notConnected(it).statusCode == CommonStatusCodes.API_NOT_CONNECTED)
            assertFalse("$it", blockStoreIsAbsent(notConnected(it)))
        }
        assertFalse(blockStoreIsAbsent(ApiException(Status(CommonStatusCodes.API_NOT_CONNECTED))))
        assertFalse(blockStoreIsAbsent(ApiException(Status(CommonStatusCodes.INTERNAL_ERROR))))
        assertFalse(blockStoreIsAbsent(IllegalStateException("x")))
    }
}
