/**
 * Debug utility to list and test Algorand address storage
 */
import * as Keychain from 'react-native-keychain';
import { AccountManager } from './accountManager';

export async function debugListAllStoredAddresses() {
  try {
    // List all possible account patterns
    const patterns = [
      // Personal accounts
      { key: 'algo_address_personal_0', desc: 'Personal Account (Index 0)' },
      { key: 'algo_address_personal_1', desc: 'Personal Account (Index 1)' },
      
      // Business accounts with IDs
      { key: 'algo_address_business_1_0', desc: 'Business 1 (Index 0)' },
      { key: 'algo_address_business_2_0', desc: 'Business 2 (Index 0)' },
      { key: 'algo_address_business_3_0', desc: 'Business 3 (Index 0)' },
      { key: 'algo_address_business_4_0', desc: 'Business 4 (Index 0)' },
      { key: 'algo_address_business_5_0', desc: 'Business 5 (Index 0)' },
      { key: 'algo_address_business_6_0', desc: 'Business 6 (Index 0)' },
      { key: 'algo_address_business_7_0', desc: 'Business 7 (Index 0)' },
      { key: 'algo_address_business_8_0', desc: 'Business 8 (Index 0)' },
      { key: 'algo_address_business_9_0', desc: 'Business 9 (Index 0)' },
      { key: 'algo_address_business_10_0', desc: 'Business 10 (Index 0)' },
    ];
    
    let foundCount = 0;
    const foundAddresses: { key: string; address: string; desc: string }[] = [];
    
    for (const pattern of patterns) {
      try {
        const credentials = await Keychain.getGenericPassword({
          service: 'com.confio.algorand.addresses',
        });
        
        if (credentials && credentials.username === pattern.key && credentials.password) {
          foundCount++;
          const address = credentials.password;
          foundAddresses.push({
            key: pattern.key,
            address: address,
            desc: pattern.desc
          });
        }
      } catch (e) {
        // Key doesn't exist - this is normal
      }
    }

    if (foundCount !== 0) {
      // Check for duplicates
      const addressMap = new Map<string, string[]>();
      foundAddresses.forEach(item => {
        if (!addressMap.has(item.address)) {
          addressMap.set(item.address, []);
        }
        addressMap.get(item.address)!.push(item.desc);
      });
      Array.from(addressMap.entries()).filter(([_, descs]) => descs.length > 1);
    }
    
    // Also check current account context
    try {
      const accountManager = AccountManager.getInstance();
      const context = await accountManager.getActiveAccountContext();

      // Generate expected cache key
      let expectedKey: string;
      if (context.type === 'business' && context.businessId) {
        expectedKey = `algo_address_business_${context.businessId}_${context.index}`;
      } else {
        expectedKey = `algo_address_${context.type}_${context.index}`;
      }

      // Check if this account has a stored address
      foundAddresses.find(item => item.key === expectedKey);
    } catch (error) {
      console.error('Error getting account context:', error);
    }
    
  } catch (error) {
    console.error('Error in debugListAllStoredAddresses:', error);
  }
}

export async function debugClearSpecificAddress(cacheKey: string) {
  try {
    const service = 'com.confio.algorand.addresses';
    const current = await Keychain.getGenericPassword({ service });
    if (current && current.username === cacheKey) {
      await Keychain.resetGenericPassword({ service });
    }
  } catch (error) {
    console.error('Error clearing address:', error);
  }
}

export async function debugStoreTestAddress(cacheKey: string, address: string) {
  try {
    await Keychain.setGenericPassword(
      cacheKey,
      address,
      {
        service: 'com.confio.algorand.addresses',
        accessible: Keychain.ACCESSIBLE.AFTER_FIRST_UNLOCK
      }
    );

    // Verify it was stored
    const credentials = await Keychain.getGenericPassword({
      service: 'com.confio.algorand.addresses',
    });
    if (!credentials || credentials.username !== cacheKey || credentials.password !== address) {
      throw new Error('Stored test address did not match the requested account');
    }
  } catch (error) {
    console.error('Error storing test address:', error);
  }
}
