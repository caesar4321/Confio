/**
 * Debug utility to check account IDs and their consistency
 */
import { AccountManager } from './accountManager';
import { AuthService } from '../services/authService';

export async function debugAccountIds() {
  const accountManager = AccountManager.getInstance();
  AuthService.getInstance();
  
  try {
    // Get all stored accounts
    const accounts = await accountManager.getStoredAccounts();
    
    for (const account of accounts) {
      // Parse the account ID to check format
      try {
        accountManager.parseAccountId(account.id);
      } catch (parseError) {
        console.error(`❌ Failed to parse account ID: ${parseError}`);
      }
    }
    
    // Check active account
    const activeContext = await accountManager.getActiveAccountContext();
    
    // Generate the expected account ID for the active context
    let expectedAccountId: string;
    if (activeContext.type === 'business' && activeContext.businessId) {
      expectedAccountId = `business_${activeContext.businessId}_${activeContext.index}`;
    } else {
      expectedAccountId = `${activeContext.type}_${activeContext.index}`;
    }
    
    // Find the matching account
    const activeAccount = accounts.find(acc => acc.id === expectedAccountId);
    void activeAccount;
    
  } catch (error) {
    console.error('Error in debugAccountIds:', error);
  }
}

/**
 * Fix account IDs to ensure they include business IDs
 */
export async function fixAccountIds() {
  const accountManager = AccountManager.getInstance();
  
  try {
    // Get all stored accounts
    const accounts = await accountManager.getStoredAccounts();
    
    for (const account of accounts) {
      if (account.type === 'business' && account.business?.id) {
        // Check if the account ID includes the business ID
        const expectedId = `business_${account.business.id}_${account.index}`;
        
        if (account.id !== expectedId) {
          // Update the account with the correct ID
          const updatedAccount = { ...account, id: expectedId };
          
          // Delete the old account entry
          await accountManager.deleteAccount(account.id);
          
          // Store with the new ID
          await accountManager.storeAccount(updatedAccount);
        }
      }
    }
  } catch (error) {
    console.error('Error fixing account IDs:', error);
  }
}
