/**
 * Secure storage service for OAuth subject
 * 
 * The OAuth subject is a non-secret user identifier from Google/Apple.
 * We store it securely to enable lazy generation of Algorand addresses
 * for different accounts without requiring re-authentication.
 * 
 * Security model:
 * - OAuth subject alone cannot derive private keys
 * - Requires server pepper (fetched per session) + salt to derive keys
 * - Stored with maximum keychain security + optional app-level encryption
 */

import * as Keychain from 'react-native-keychain';
import CryptoJS from 'crypto-js';
import DeviceInfo from 'react-native-device-info';
import {
  hasUsableInternetCredentials,
  softClearInternetCredentials,
} from '../utils/keychainInternetCredentials';

const OAUTH_KEYCHAIN_SERVICE = 'oauth.confio.app';
const OAUTH_SUBJECT_KEY = 'oauth_subject';
const OAUTH_PROVIDER_KEY = 'oauth_provider';

export interface StoredOAuthData {
  subject: string;
  provider: 'google' | 'apple';
  timestamp: number;
  /** The Confío user it signed in as. Absent on phones that signed in before 2026-12. */
  userId?: string;
}

class OAuthStorageService {
  /**
   * Generate a device-specific encryption key
   * This adds an extra layer of protection even if keychain is compromised
   */
  private getDeviceKey(): string {
    // Combine multiple device identifiers for the encryption key
    const deviceId = DeviceInfo.getUniqueId();
    const bundleId = DeviceInfo.getBundleId();
    const deviceName = DeviceInfo.getDeviceName();

    // Create a deterministic but device-specific key
    return CryptoJS.SHA256(`${deviceId}-${bundleId}-${deviceName}-confio-oauth`).toString();
  }

  /**
   * Store OAuth subject securely
   * 
   * @param oauthSubject - The OAuth subject from Google/Apple
   * @param provider - The OAuth provider (google or apple)
   * @param userId - The Confío user the server signed in for it
   */
  async storeOAuthSubject(
    oauthSubject: string,
    provider: 'google' | 'apple',
    userId?: string,
  ): Promise<void> {
    try {
      // Create the data object
      const data: StoredOAuthData = {
        subject: oauthSubject,
        provider: provider,
        timestamp: Date.now(),
        ...(userId ? { userId } : {}),
      };

      // Add app-level encryption
      const deviceKey = this.getDeviceKey();
      const encryptedData = CryptoJS.AES.encrypt(
        JSON.stringify(data),
        deviceKey
      ).toString();

      // Store in keychain with maximum security
      await Keychain.setInternetCredentials(
        OAUTH_KEYCHAIN_SERVICE,
        OAUTH_SUBJECT_KEY,
        encryptedData,
        {
          accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY,
          // Note: authenticatePrompt would require biometric every time
          // which might be too frequent for address generation
        }
      );    } catch (error) {
      console.error('OAuthStorage - Error storing OAuth subject:', error);
      throw error;
    }
  }

  /**
   * Retrieve OAuth subject
   * 
   * @returns The decrypted OAuth data or null if not found
   */
  async getOAuthSubject(): Promise<StoredOAuthData | null> {
    try {
      const credentials = await Keychain.getInternetCredentials(
        OAUTH_KEYCHAIN_SERVICE
      );

      if (!hasUsableInternetCredentials(credentials)) {
        return null;
      }

      // Decrypt the data
      const deviceKey = this.getDeviceKey();
      const decryptedBytes = CryptoJS.AES.decrypt(credentials.password, deviceKey);
      const decryptedData = decryptedBytes.toString(CryptoJS.enc.Utf8);

      if (!decryptedData) {
        console.error('OAuthStorage - Failed to decrypt OAuth subject');
        return null;
      }

      const data: StoredOAuthData = JSON.parse(decryptedData);

      // Validate the data
      if (!data.subject || !data.provider) {
        console.error('OAuthStorage - Invalid OAuth data structure');
        return null;
      }      return data;
    } catch (error) {
      console.error('OAuthStorage - Error retrieving OAuth subject:', error);
      return null;
    }
  }

  /**
   * Clear stored OAuth subject (used during sign out)
   */
  async clearOAuthSubject(): Promise<void> {
    try {
      await softClearInternetCredentials(OAUTH_KEYCHAIN_SERVICE);
    } catch (error) {
      console.error('OAuthStorage - Error clearing OAuth subject:', error);
      // Don't throw - this is part of cleanup
    }
  }

  /**
   * Check if OAuth subject is stored
   */
  async hasOAuthSubject(): Promise<boolean> {
    try {
      const data = await this.getOAuthSubject();
      return data !== null;
    } catch {
      return false;
    }
  }
}

export const oauthStorage = new OAuthStorageService();
