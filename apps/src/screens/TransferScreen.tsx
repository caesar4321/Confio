import React, { useState, useEffect, useCallback, useMemo, memo, useRef } from 'react';
import { View, StyleSheet, TouchableOpacity, Platform, Modal, Image, RefreshControl, ActivityIndicator, SectionList, Alert, Linking, AppState, InteractionManager } from 'react-native';
import { Text, TextInput } from '../components/common/AppText';
import Contacts from 'react-native-contacts';
import { useNavigation, useFocusEffect } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { MainStackParamList } from '../types/navigation';
import { RouteSheet, RouteOptionRow, type RouteOption } from '../components/RouteSheet';
import { AdvancedCard, LocalRailsCard, RouteCard } from '../components/RouteCard';
import { UsernameRecipientModal } from '../components/UsernameRecipientModal';
import { useSavingsPortfolio } from '../hooks/useSavingsPortfolio';
import cUSDPlusLogo from '../assets/png/cUSDPlus.png';
import USDTLogo from '../assets/png/USDT.png';
import Icon from 'react-native-vector-icons/Feather';
import cUSDLogo from '../assets/png/cUSD.png';
import CONFIOLogo from '../assets/png/CONFIO.png';
import USDCLogo from '../assets/png/USDC.png';
import { parsePhoneNumber } from 'libphonenumber-js';
import ContactService, {
  contactService,
  getDefaultPhoneRegion,
  hasDefaultPhoneRegion,
  type ContactSyncProgress as ContactSyncProgressState,
  type ContactReadResult,
} from '../services/contactService';
import { androidBlockedIsSettingsOnly, nextNeverAskInARow, quietReadAllowed, returnFloor, since } from '../utils/contactReadRules';
import { ContactSyncProgress } from '../components/common/ContactSyncProgress';
import { ContactPermissionModal } from '../components/ContactPermissionModal';
import { InviteEmployeeModal } from '../components/InviteEmployeeModal';
import { useContactNames } from '../hooks/useContactName';
import { useLocalRailOptions } from '../hooks/useLocalRailOptions';
import { useKoyweReplaced } from '../hooks/useKoyweReplaced';
import { useRampFlows } from '../hooks/useRampFlows';
import {
  COMING_SOON_NOTE,
} from '../config/localRails';
import { useApolloClient, useMutation, gql, useQuery } from '@apollo/client';
import { useAuth } from '../contexts/AuthContext';
import { useAccount } from '../contexts/AccountContext';
import { GET_MY_BALANCES, INVITE_EMPLOYEE, GET_CURRENT_BUSINESS_EMPLOYEES, GET_CURRENT_BUSINESS_INVITATIONS, CANCEL_INVITATION, GET_PENDING_PAYROLL_ITEMS } from '../apollo/queries';
import { getCountryByIso } from '../utils/countries';
import { colors } from '../config/theme';
import { InlineBanner } from '../components/common/InlineBanner';

// Utility function to format phone number with country code
const formatPhoneNumber = (phoneNumber?: string, phoneCountry?: string): string => {
  if (!phoneNumber) return '';

  // If we have a country code, format it
  if (phoneCountry) {
    const country = getCountryByIso(phoneCountry);
    if (country) {
      const countryCode = country[1]; // country[1] is the phone code (e.g., '+54')
      return `${countryCode} ${phoneNumber}`;
    }
  }

  return phoneNumber;
};

type TransferScreenNavigationProp = NativeStackNavigationProp<MainStackParamList>;


// Memoized ContactCard component moved outside to prevent recreation
type EmployeeRow = {
  id: string;
  user: { id: string; username: string; firstName?: string; lastName?: string; phoneNumber?: string; phoneCountry?: string };
  role: string;
  isActive: boolean;
  effectivePermissions: Record<string, boolean>;
};

type InvitationRow = {
  id: string;
  role: string;
  displayInvitee?: string;
  employeeUsername?: string;
  employeeName?: string;
  employeePhone?: string;
  employeePhoneCountry?: string;
};

type TransferItem =
  | { id: string; kind: 'username'; username: string }
  | { id: string; kind: 'number'; phone: string }
  | { id: string; kind: 'recent' }
  | { id: string; kind?: undefined; normalizedPhones?: string[] };

type TransferSection = {
  title: string;
  count: number;
  data: TransferItem[];
  isEmployees?: boolean;
  isLoading?: boolean;
  isSearch?: boolean;
  showInfo?: boolean;
};

interface ContactCardProps {
  contact: any;
  /** This sender confirmed the account behind the number (SavedRecipient). */
  isSaved?: boolean;
  onPress: (contact: any) => void;
}

interface EmployeeCardProps {
  contact: any;
  onPress: (contact: any) => void;
  onRemove: (contact: any) => void;
  onCancelInvitation: (contact: any) => void;
}

const getContactCardLabel = (contact: any, isSaved: boolean) =>
  `${isSaved ? 'Contacto en Confío' : 'Contacto'}: ${contact.name}. ${contact.phone || 'Sin teléfono'}`;

const getEmployeeCardLabel = (contact: any) =>
  `${contact.isInvitation ? 'Invitación pendiente' : 'Empleado'}: ${contact.name}. ${contact.phone || 'Sin teléfono'}. Rol ${getRoleLabel(contact.role)}`;

const getRoleLabel = (role: string) => {
  switch (role) {
    case 'cashier': return 'Cajero';
    case 'manager': return 'Gerente';
    case 'admin': return 'Administrador';
    default: return role;
  }
};

const EmployeeCard = memo(({ contact, onPress, onRemove, onCancelInvitation }: EmployeeCardProps) => {
  const isInvitation = contact.isInvitation;
  const role = getRoleLabel(contact.role);

  return (
    <TouchableOpacity
      style={styles.contactCard}
      onPress={() => onPress(contact)}
      accessibilityRole="button"
      accessibilityLabel={getEmployeeCardLabel(contact)}
      accessibilityHint={contact.isInvitation ? 'Abre las opciones de la invitación pendiente.' : 'Abre el detalle del empleado.'}
    >
      <View style={[
        styles.avatarContainer,
        { backgroundColor: isInvitation ? colors.warning.background : colors.primaryLight }
      ]}>
        <Text style={[
          styles.avatarText,
          { color: isInvitation ? colors.warning.icon : colors.primaryDark }
        ]}>
          {contact.avatar}
        </Text>
      </View>

      <View style={styles.contactInfo}>
        <Text style={styles.contactName}>{contact.name}</Text>
        <Text style={styles.contactPhone}>{contact.phone}</Text>
        <Text style={styles.employeeRole}>{role}</Text>
      </View>

      <View style={styles.employeeActionContainer}>
        {isInvitation ? (
          <TouchableOpacity
            style={styles.cancelButton}
            onPress={(e) => {
              e.stopPropagation();
              onCancelInvitation(contact);
            }}
            accessibilityRole="button"
            accessibilityLabel={`Cancelar invitación para ${contact.name}`}
          >
            <Icon name="x" size={20} color={colors.danger} />
          </TouchableOpacity>
        ) : (
          <TouchableOpacity
            style={styles.moreButton}
            onPress={(e) => {
              e.stopPropagation();
              onRemove(contact);
            }}
            accessibilityRole="button"
            accessibilityLabel={`Ver opciones de ${contact.name}`}
          >
            <Icon name="more-vertical" size={20} color={colors.text.secondary} />
          </TouchableOpacity>
        )}
      </View>
    </TouchableOpacity>
  );
});

// A contact is just a person: whether money goes direct or by WhatsApp link
// is worked out on the amount screen (resolveRecipientForPhone), never
// guessed here. Contacts this sender confirmed carry a "Confío" tag.
const ContactCard = memo(({ contact, isSaved = false, onPress }: ContactCardProps) => (
  <TouchableOpacity
    style={styles.contactCard}
    onPress={() => onPress(contact)}
    accessibilityRole="button"
    accessibilityLabel={getContactCardLabel(contact, isSaved)}
    accessibilityHint="Abre el envío a este contacto."
  >
    <View style={[styles.avatarContainer, { backgroundColor: isSaved ? colors.primaryLight : colors.border }]}>
      <Text style={[styles.avatarText, { color: isSaved ? colors.primaryDark : colors.text.secondary }]}>
        {contact.avatar}
      </Text>
    </View>
    <View style={styles.contactInfo}>
      <Text style={styles.contactName} numberOfLines={1}>{contact.name}</Text>
      <Text style={styles.contactPhone}>{contact.phone}</Text>
    </View>
    {isSaved ? (
      <View style={styles.savedTag}>
        <Text style={styles.savedTagText}>Confío</Text>
      </View>
    ) : null}
    <Icon name="chevron-right" size={18} color={colors.text.light} />
  </TouchableOpacity>
), (prevProps, nextProps) => prevProps.contact.id === nextProps.contact.id
  && prevProps.isSaved === nextProps.isSaved);

// Someone this sender has moved money with (sendPeople.recent): sends direct.
const RecentCard = memo(({ person, onPress }: { person: any; onPress: (person: any) => void }) => (
  <TouchableOpacity
    style={styles.contactCard}
    onPress={() => onPress(person)}
    accessibilityRole="button"
    accessibilityLabel={`Enviar a ${person.displayName}`}
  >
    <View style={[styles.avatarContainer, { backgroundColor: colors.primaryLight }]}>
      <Text style={[styles.avatarText, { color: colors.primaryDark }]}>
        {(person.displayName || person.username || '?').replace(/^@/, '').charAt(0).toUpperCase()}
      </Text>
    </View>
    <View style={styles.contactInfo}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 4 }}>
        <Text noTranslate style={[styles.contactName, { flexShrink: 1 }]} numberOfLines={1}>{person.displayName}</Text>
      </View>
      <Text style={styles.contactPhone}>
        {person.receivesByQrOnly ? 'Cobra con QR' : `@${person.username}`}
      </Text>
    </View>
    <Icon name="chevron-right" size={18} color={colors.text.light} />
  </TouchableOpacity>
));

// What the search field typed, when it is a handle or a number rather than a name.
const SearchActionCard = ({ title, subtitle, icon, onPress }: {
  title: string; subtitle: string; icon: string; onPress: () => void;
}) => (
  <TouchableOpacity style={styles.contactCard} onPress={onPress} accessibilityRole="button" accessibilityLabel={title}>
    <View style={[styles.avatarContainer, { backgroundColor: colors.primaryLight }]}>
      <Icon name={icon} size={18} color={colors.primaryDark} />
    </View>
    <View style={styles.contactInfo}>
      <Text style={styles.contactName} numberOfLines={1}>{title}</Text>
      <Text style={styles.contactPhone}>{subtitle}</Text>
    </View>
    <Icon name="chevron-right" size={18} color={colors.text.light} />
  </TouchableOpacity>
);

// Enviar's people (send/link_invite.py): its own query, so a server that does
// not know it yet cannot fail the screen's other queries.
const SEND_PEOPLE = gql`
  query SendPeople {
    sendPeople {
      recent { userId username displayName identityVerified receivesByQrOnly statusTier isReferralVerified }
      savedPhoneKeys
    }
  }
`;

/** "+573001234567" → "57:3001234567", the server's phone_key
 *  (users/phone_utils.canonicalize_phone_digits): Argentina drops the
 *  mobile 9 and a trunk 0. */
const phoneKeyOf = (e164?: string | null): string => {
  try {
    const parsed = e164 && e164.startsWith('+') ? parsePhoneNumber(e164) : null;
    if (!parsed?.isValid()) return '';
    let national = String(parsed.nationalNumber);
    if (parsed.countryCallingCode === '54') {
      if (national.startsWith('0') && national.length >= 11) national = national.slice(1);
      if (national.startsWith('9') && national.length >= 11) national = national.slice(1);
    }
    return `${parsed.countryCallingCode}:${national}`;
  } catch {
    return '';
  }
};

/** A typed number, international with "+" or local to the user's country. */
const typedNumberE164 = (text: string): string => {
  const trimmed = text.trim();
  if (!/^\+?[\d\s()-]{7,}$/.test(trimmed)) return '';
  try {
    const parsed = trimmed.startsWith('+')
      ? parsePhoneNumber(trimmed)
      : parsePhoneNumber(trimmed, (getDefaultPhoneRegion() || undefined) as any);
    return parsed?.isValid() ? parsed.format('E.164') : '';
  } catch {
    return '';
  }
};

// Address-book reads, kept per contacts owner (module-level: survive
// remounts). The last successful read spaces out the quiet refreshes; the
// last failed quiet read waits a minute before the next try, so one that
// fails every time does not re-read the whole address book on every focus.
let lastSilentContactSync = 0;
let lastSilentContactSyncOwner: string | null = null;
let lastFailedSilentContactRead = 0;
let lastFailedSilentContactReadOwner: string | null = null;
const SILENT_CONTACT_RETRY_MS = 60 * 1000;
// How long a spinner or the loading overlay waits for a read. The read itself
// is never cancelled (native reads cannot be): past this the screen lets go,
// keeps its list, and shows the read's list when it ends.
const CONTACT_READ_SCREEN_WAIT_MS = 45 * 1000;
// One failure alert for one failed read, even when several waits end on it.
let lastContactFailureAlertAt = 0;
// Android "never ask again" answers in a row: the second one means Settings
// only, even on a phone too slow for the 500 ms rule.
let androidNeverAskInARow = 0;
// When the app last went to the background: a read that started before it
// cannot have the contact she just added, so a pull or return reads afresh.
let readSeqAtLastBackground = 0;
// Recorded app-wide, whichever screen is open: a contact added in the phone's
// Contacts app while Enviar was not in front must still be picked up.
// Marked on leaving and again on coming back: a read that started while the
// app was away (JS keeps running on Android) cannot have what she added then.
// One subscription per module load (Fast Refresh re-runs this file).
const markHolder = globalThis as { __confioContactsBackgroundMark?: { remove: () => void } };
markHolder.__confioContactsBackgroundMark?.remove();
// Only a real trip to the background counts: on iOS 'inactive' alone
// (Control Center, a system alert, Face ID) is not one.
let lastAppStateForMark: string | null = AppState?.currentState ?? null;
let wentToBackgroundAt = 0;
let lastTripAwayMs = 0;
markHolder.__confioContactsBackgroundMark = AppState?.addEventListener?.('change', (next) => {
  if (next === 'background') {
    readSeqAtLastBackground = contactService.nextReadSeq;
    wentToBackgroundAt = Date.now();
  } else if (next === 'active' && lastAppStateForMark === 'background') {
    const now = Date.now();
    // A clock moved back counts as a long trip.
    lastTripAwayMs = since(now, wentToBackgroundAt);
    readSeqAtLastBackground = contactService.nextReadSeq;
  }
  lastAppStateForMark = next;
});

// A failed read the person started counts like a failed quiet one: the quiet
// reads then wait a minute instead of re-reading on every focus.
const markContactsReadFailed = () => {
  lastFailedSilentContactRead = Date.now();
  lastFailedSilentContactReadOwner = contactService.contactListKey;
};

const markContactsRead = () => {
  lastSilentContactSync = Date.now();
  lastSilentContactSyncOwner = contactService.contactListKey;
};

// Create isolated SearchInput component to prevent keyboard issues
const SearchInput = React.memo(({
  onSearchChange,
  isBusinessAccount
}: {
  onSearchChange: (text: string) => void;
  isBusinessAccount: boolean;
}) => {
  const [localValue, setLocalValue] = useState('');
  const debounceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Update local state when typing
  const handleLocalChange = useCallback((text: string) => {
    setLocalValue(text);

    // Debounce the parent update
    if (debounceTimer.current) {
      clearTimeout(debounceTimer.current);
    }

    debounceTimer.current = setTimeout(() => {
      onSearchChange(text);
    }, 300); // 300ms debounce
  }, [onSearchChange]);

  // Cleanup timer on unmount
  useEffect(() => {
    return () => {
      if (debounceTimer.current) {
        clearTimeout(debounceTimer.current);
      }
    };
  }, []);

  return (
    <TextInput
      style={styles.searchInput}
      placeholder={isBusinessAccount ? "Empleados o @usuario" : "Nombre, @usuario o número"}
      placeholderTextColor={colors.text.secondary}
      value={localValue}
      onChangeText={handleLocalChange}
      autoCorrect={false}
      autoCapitalize="none"
      returnKeyType="search"
      blurOnSubmit={false}
      accessibilityLabel={isBusinessAccount ? 'Buscar empleados' : 'Buscar por nombre, usuario o número'}
    />
  );
});

export const TransferScreen = () => {
  const navigation = useNavigation<TransferScreenNavigationProp>();
  const apolloClient = useApolloClient();
  const [searchTerm, setSearchTerm] = useState('');
  const [banner, setBanner] = useState<{ message: string; variant: 'error' | 'success' } | null>(null);
  const dismissBanner = useCallback(() => setBanner(null), []);

  // Test users mutation

  // Import useAccount to check account type
  const { activeAccount } = useAccount();
  const { userProfile: user } = useAuth();

  // Check if this is a business account or confirmed personal account
  const isBusinessAccount = activeAccount?.type === 'business';
  const isPersonalAccount = activeAccount?.type === 'personal';

  // State for employee pagination
  const [employeesState, setEmployeesState] = useState<{
    employees: EmployeeRow[];
    cursor: string | null;
    hasNextPage: boolean;
    loading: boolean;
    refreshing: boolean;
  }>({
    employees: [],
    hasNextPage: true,
    cursor: null,
    loading: false,
    refreshing: false
  });

  // Fetch employees and invitations for business accounts using JWT context
  const { data: employeesData, loading: employeesLoading, error: employeesError, refetch: refetchEmployees, fetchMore } = useQuery(GET_CURRENT_BUSINESS_EMPLOYEES, {
    variables: {
      includeInactive: false,
      first: 20 // Initial page size
    },
    skip: !isBusinessAccount,
    fetchPolicy: 'cache-and-network',
    errorPolicy: 'all',
    onCompleted: (data) => {
      if (data?.currentBusinessEmployees) {
        const employees = data.currentBusinessEmployees;
        setEmployeesState(prev => ({
          ...prev,
          employees: employees,
          hasNextPage: employees.length === 20, // If we got a full page, assume there might be more
          cursor: employees.length > 0 ? employees[employees.length - 1].id : null,
          loading: false,
          refreshing: false
        }));
      }
    },
    onError: () => {
      setEmployeesState(prev => ({ ...prev, loading: false, refreshing: false }));
    },
  });

  const { data: invitationsData, loading: invitationsLoading, error: invitationsError, refetch: refetchInvitations } = useQuery(GET_CURRENT_BUSINESS_INVITATIONS, {
    variables: { status: 'pending' },
    skip: !isBusinessAccount,
    fetchPolicy: 'cache-and-network',
    errorPolicy: 'all',
    onError: () => {},
  });

  // Pending payroll items for delegates (personal account context)
  const { data: pendingPayrollData } = useQuery(GET_PENDING_PAYROLL_ITEMS, {
    skip: !isPersonalAccount,
    fetchPolicy: 'cache-and-network',
  });
  const pendingPayrollCount = isPersonalAccount ? (pendingPayrollData?.pendingPayrollItems?.length || 0) : 0;

  const [inviteEmployee] = useMutation(INVITE_EMPLOYEE);
  const [cancelInvitation] = useMutation(CANCEL_INVITATION);

  // Stable callback for search updates
  const handleSearchChange = useCallback((text: string) => {
    setSearchTerm(text);
  }, []);
  const [showTokenSelection, setShowTokenSelection] = useState(false);
  const [showFriendTokenSelection, setShowFriendTokenSelection] = useState(false);
  const [selectedFriend, setSelectedFriend] = useState<any>(null);
  const [showPermissionModal, setShowPermissionModal] = useState(false);
  const [showInviteModal, setShowInviteModal] = useState(false);
  const [isLoadingContacts, setIsLoadingContacts] = useState(false);
  const [syncProgress, setSyncProgress] = useState<ContactSyncProgressState | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  // The personal pull's own spinner: a contacts read must not hold the
  // business list's spinner or refresh button after an account switch.
  const [contactsRefreshing, setContactsRefreshing] = useState(false);
  // This screen is showing a sync the person started (pull, button,
  // permission grant): a second tap does nothing, and quiet reads wait. The
  // read itself is shared through contactService.readContacts().
  const foregroundContactSyncRef = useRef(false);
  const wentToBackgroundRef = useRef(false);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);
  // Alerts only while Enviar is the screen in front: it stays mounted under
  // the screens it opens. The list itself still updates behind them.
  const focusedRef = useRef(false);
  useFocusEffect(useCallback(() => {
    focusedRef.current = true;
    return () => { focusedRef.current = false; };
  }, []));
  // Contacts alerts belong to the personal account's list: not after a
  // switch to a business account (a ref: async paths outlive the render).
  const personalAccountRef = useRef(isPersonalAccount);
  personalAccountRef.current = isPersonalAccount;
  const canAlert = () => mountedRef.current && focusedRef.current && personalAccountRef.current;
  // An alert right after the permission explainer closes: iOS drops an alert
  // shown while a modal is still animating away, so it waits for that.
  const explainerClosingUntilRef = useRef(0);
  const alertAfterExplainer = (show: () => void) => {
    setTimeout(() => {
      InteractionManager.runAfterInteractions(() => { if (canAlert()) show(); });
    }, 450);
  };
  // Every contacts alert goes through here.
  const showContactAlert = (show: () => void) => {
    if (Date.now() < explainerClosingUntilRef.current) alertAfterExplainer(show);
    else if (canAlert()) show();
  };
  const showProfileNotReadyAlert = () => {
    Alert.alert(
      'País del teléfono no disponible',
      'Espera a que termine de cargar tu perfil e intenta sincronizar de nuevo. Confío no adivinará el país de tus contactos.',
    );
  };
  const [contactsFromDevice, setContactsFromDevice] = useState<any[]>([]);
  const [hasContactPermission, setHasContactPermission] = useState<boolean | null>(null);
  const [isInitialLoad, setIsInitialLoad] = useState(true);

  // Batch all contact state into a single object for performance
  const [contactsData, setContactsData] = useState<{
    friends: any[];
    nonConfioFriends: any[];
    allContacts: any[];
    isLoaded: boolean;
  }>({ friends: [], nonConfioFriends: [], allContacts: [], isLoaded: false });

  // Check contact permission on mount - only for confirmed personal accounts
  useEffect(() => {
    if (!isPersonalAccount) {
      return;
    }
    const startTime = Date.now();
    checkContactPermission().then(() => {
    });
  }, [isPersonalAccount]);

  // Monitor contact loading in background - only for personal accounts
  useEffect(() => {
    if (!isPersonalAccount || !isInitialLoad || !hasContactPermission || contactsData.isLoaded) {
      return;
    }

    let checkCount = 0;

    // Check for contacts every 100ms until loaded
    const checkInterval = setInterval(async () => {
      checkCount++;
      const checkStart = Date.now();
      const contacts = await contactService.getAllContacts();

      if (contacts.length > 0) {
        const displayStart = Date.now();
        await displayContacts(contacts);
        setIsInitialLoad(false);
        clearInterval(checkInterval);
      }
    }, 100);

    // Clear interval after 5 seconds to prevent infinite checking
    setTimeout(() => {
      clearInterval(checkInterval);
      setIsInitialLoad(false);
    }, 5000);

    return () => clearInterval(checkInterval);
  }, [hasContactPermission, isInitialLoad, contactsData.isLoaded, isPersonalAccount]);

  // Check and request contact permission
  const checkContactPermission = async () => {
    try {
      const hasPermission = await contactService.hasContactPermission();
      setHasContactPermission(hasPermission);

      if (hasPermission) {
        const getContactsStart = Date.now();

        // Get initial contacts (may be empty if still loading)
        const contacts = await contactService.getAllContacts();

        if (contacts.length > 0) {
          // Display immediately if available
          const displayStart = Date.now();
          await displayContacts(contacts);
          setIsInitialLoad(false);
        }

        // A silent refresh follows on focus (silentSyncContacts).
      } else {
        // Explicitly reflect denied status in state so UI can react properly
        setHasContactPermission(false);
        // Check if user has previously denied
        const storedStatus = await contactService.getStoredPermissionStatus();
        if (!storedStatus || storedStatus === 'pending') {
          // Show permission modal if not previously denied
          setShowPermissionModal(true);
        }
      }
    } catch (error) {
    }
  };

  // No longer need the query here since contacts are checked during sync

  // Display contacts from cache or fresh sync - OPTIMIZED WITH SINGLE STATE UPDATE
  // Whose saved list (owner and phone country) is on screen.
  const displayedContactListKeyRef = useRef<string | null>(null);
  const displayContacts = async (allContacts: any[]) => {
    const startTime = Date.now();
    displayedContactListKeyRef.current = contactService.contactListKey;

    if (allContacts.length === 0) {
      setContactsData({ friends: [], nonConfioFriends: [], allContacts: [], isLoaded: true });
      return;
    }

    const formatStart = Date.now();

    // Format contacts using the cached Confío status
    const formattedContacts = allContacts.map((contact, index) => {
      const e164Phone = contact.normalizedPhones?.find((phone: string) => phone.startsWith('+'));
      const selectedPhone = contact.isOnConfio && contact.confioMatchedPhone
        ? contact.confioMatchedPhone
        : e164Phone;
      const legacyExplicitMatch = selectedPhone && contact.phoneNumbers?.some((rawPhone: string) => {
        const trimmed = rawPhone.trim();
        return trimmed.startsWith('+') && `+${trimmed.replace(/\D/g, '')}` === selectedPhone;
      });
      const phoneWasInferred = selectedPhone
        ? contact.inferredE164Phones?.includes(selectedPhone) ?? !legacyExplicitMatch
        : false;
      return {
        id: contact.isOnConfio && contact.confioUserId ? contact.confioUserId : `contact_${index}`,
        name: contact.name || 'Sin nombre',
        avatar: contact.name ? contact.name.charAt(0).toUpperCase() : '?',
        phone: selectedPhone || (contact.phoneNumbers && contact.phoneNumbers[0] ? contact.phoneNumbers[0] : ''),
        normalizedPhones: contact.normalizedPhones || [],
        isOnConfio: contact.isOnConfio || false,
        userId: contact.confioUserId || null,
        contactRecordId: contact.id,
        confioUsername: contact.confioUsername || null,
        confioFirstName: contact.confioFirstName || null,
        confioLastName: contact.confioLastName || null,
        confioMatchedPhone: contact.confioMatchedPhone || null,
        // Older caches predate match provenance. Treat those matches as
        // inferred once so an upgrade cannot bypass recipient confirmation.
        confioMatchWasInferred: contact.confioMatchWasInferred ?? (Boolean(contact.isOnConfio) && phoneWasInferred),
        phoneWasInferred,
        algorandAddress: contact.confioAlgorandAddress || null,
        statusTier: (contact as any).statusTier || null,
        isReferralVerified: (contact as any).isReferralVerified || false,
      };
    });


    // Split into Confío users and non-Confío users
    const splitStart = Date.now();
    const confioUsers = formattedContacts.filter(contact => contact.isOnConfio);
    const nonConfioUsers = formattedContacts.filter(contact => !contact.isOnConfio);


    // SINGLE STATE UPDATE - This is the key optimization!
    const setStateStart = Date.now();
    setContactsData({
      friends: confioUsers,
      nonConfioFriends: nonConfioUsers,
      allContacts: allContacts,
      isLoaded: true
    });

  };

  // The last list stays. Only a real failure to read the address book is
  // told; a sync that stopped because something was not ready, or because a
  // newer one replaced it, stays quiet.
  const restoreContactsAfterFailedSync = async (failed: boolean) => {
    if (failed) markContactsReadFailed();
    try {
      const cached = await contactService.getAllContacts();
      // An empty answer here means the saved list is not loaded yet (a
      // changed phone country): the list on screen stays rather than empty,
      // and the saved list is shown once its load from storage ends.
      if (cached.length > 0) {
        await displayContacts(cached);
      } else if (contactService.hasLoadedContacts
          && displayedContactListKeyRef.current !== contactService.contactListKey) {
        // Loaded and truly empty for her now (a new phone country): a list
        // read for another person or country must not stay on screen.
        if (mountedRef.current) await displayContacts([]);
      } else if (contactService.contactOwner && !contactService.hasLoadedContacts) {
        // Waits for the load already running (no new one per try); stops
        // once it ends, even with an empty list.
        for (let tries = 0; tries < 5 && mountedRef.current; tries += 1) {
          await new Promise(resolve => setTimeout(resolve, 400));
          if (!contactService.hasLoadedContacts) continue;
          const loaded = await contactService.getAllContacts();
          // Empty, too, when the list on screen is another owner's/country's.
          if (mountedRef.current && (loaded.length > 0
              || displayedContactListKeyRef.current !== contactService.contactListKey)) {
            await displayContacts(loaded);
          }
          break;
        }
      }
    } catch {
      // The list on screen stays.
    }
    if (failed && since(Date.now(), lastContactFailureAlertAt) > 5000) {
      // Counted only when it is really shown: a dropped one blocks nothing.
      showContactAlert(() => {
        if (since(Date.now(), lastContactFailureAlertAt) <= 5000) return;
        lastContactFailureAlertAt = Date.now();
        Alert.alert(
          'No pudimos leer tus contactos',
          'Conservamos la última lista. Inténtalo de nuevo en un momento.',
        );
      });
    }
  };

  // Waits for a read, but at most CONTACT_READ_SCREEN_WAIT_MS: 'slow' then.
  // After that the screen stops taking its progress, and the read's end is
  // still handled: the list is shown (or a real failure told) if this screen
  // is still there.
  // Asked for by her (pull, button, grant): only a read started now counts
  // (one already running may predate an edit she made in another window).
  const readContactsForScreen = async (
    onProgress?: (progress: ContactSyncProgressState) => void,
  ): Promise<ContactReadResult | 'slow'> => {
    let listening = true;
    const read = contactService.readContacts(
      onProgress ? (progress) => { if (listening) onProgress(progress); } : undefined,
      { fromSeq: contactService.nextReadSeq },
    );
    let timer: ReturnType<typeof setTimeout> | undefined;
    const slow = new Promise<'slow'>((resolve) => {
      timer = setTimeout(() => resolve('slow'), CONTACT_READ_SCREEN_WAIT_MS);
    });
    try {
      const result = await Promise.race([read, slow]);
      if (result === 'slow') {
        listening = false;
        read.then(async (late) => {
          if (late === 'ok') markContactsRead();
          if (!mountedRef.current) {
            if (late === 'failed') markContactsReadFailed();
            return;
          }
          if (late === 'ok') {
            await displayContacts(await contactService.getAllContacts());
          } else {
            // Not read after all: the saved list, and a real failure told.
            await restoreContactsAfterFailedSync(late === 'failed');
          }
        }).catch(() => {});
      }
      return result;
    } finally {
      clearTimeout(timer);
    }
  };

  // A quiet read asked for while a sync she started held the screen (she
  // came back to the app meanwhile) runs once that sync ends: the sync may
  // have started before she left, so it can miss what she added.
  // The smallest gap asked for while owed (null: none owed).
  const quietReadOwedRef = useRef<number | null>(null);
  const silentSyncRef = useRef<(minGapMs: number, owed?: boolean) => Promise<void>>(async () => {});
  const releaseForegroundContactSync = () => {
    foregroundContactSyncRef.current = false;
    const owedGap = quietReadOwedRef.current;
    if (owedGap !== null) {
      quietReadOwedRef.current = null;
      // Owed: the sync that just ended stamped the success gap, but if it
      // started before she came back it does not count against this read.
      if (mountedRef.current) setTimeout(() => { silentSyncRef.current(owedGap, true).catch(() => {}); }, 0);
    }
  };

  // A sync the person is waiting for (button, permission just granted): the
  // loading overlay with its progress. The caller holds
  // foregroundContactSyncRef.

  const runForegroundContactSync = async () => {
    setIsLoadingContacts(true);
    setSyncProgress(null);
    try {
      const result = await readContactsForScreen(setSyncProgress);
      // Recorded even if she left Enviar: the quiet reads' waits count it.
      if (result === 'ok') markContactsRead();
      else if (result === 'failed') markContactsReadFailed();
      if (!mountedRef.current) return;
      if (result === 'slow') {
        showContactAlert(() => Alert.alert(
          'Seguimos leyendo tus contactos',
          'Tu lista se actualizará sola cuando termine.',
        ));
      } else if (result === 'ok') {
        await displayContacts(await contactService.getAllContacts());
      } else if (result === 'not_ready' && (!hasDefaultPhoneRegion() || !contactService.contactOwner)) {
        // The phone country or the profile is not loaded yet: say so.
        showContactAlert(showProfileNotReadyAlert);
      } else if (result === 'not_ready') {
        // Not read for another reason (the permission check answered no):
        // the saved list stays, nothing wrong is claimed.
        await restoreContactsAfterFailedSync(false);
      } else {
        await restoreContactsAfterFailedSync(result === 'failed');
      }
    } catch (error) {
      // The read reports its failure as a result; a throw here came after
      // it (showing the list), so nothing is counted as a failed read.
      await restoreContactsAfterFailedSync(false);
    } finally {
      setIsLoadingContacts(false);
      setSyncProgress(null);
    }
  };

  // Sync contacts with device
  const syncContacts = async () => {
    // Only for personal accounts
    if (!isPersonalAccount) {
      return;
    }

    if (!hasDefaultPhoneRegion()) {
      showContactAlert(showProfileNotReadyAlert);
      return;
    }

    if (foregroundContactSyncRef.current) return;
    foregroundContactSyncRef.current = true;
    try {
      await runForegroundContactSync();
    } finally {
      releaseForegroundContactSync();
    }
  };

  const showContactSettingsAlert = () => {
    if (!canAlert()) return;
    Alert.alert(
      'Permisos de Contactos',
      Platform.OS === 'android'
        ? 'Para sincronizar contactos, ve a Ajustes > Aplicaciones > Confío > Permisos > Contactos y permite el acceso.'
        : 'Para sincronizar contactos, ve a Configuración > Confío > Contactos y activa el acceso.',
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Abrir Configuración', onPress: () => Linking.openSettings() }
      ]
    );
  };

  // Handle permission allow
  const handlePermissionAllow = async () => {
    setShowPermissionModal(false);
    explainerClosingUntilRef.current = Date.now() + 1000;
    try {
      // Android also answers "never ask again" when a first dialog is just
      // dismissed. Settings-only means no dialog could be answered: the
      // answer came back faster than a person can tap. (Android still opens
      // and closes its permission screen then, so leaving the front proves
      // nothing.)
      const startedAt = Date.now();
      let result = await contactService.requestContactPermissionResult();
      if (Platform.OS === 'android') {
        androidNeverAskInARow = nextNeverAskInARow(result, androidNeverAskInARow);
        if (result === 'blocked' && !androidBlockedIsSettingsOnly(since(Date.now(), startedAt), androidNeverAskInARow)) {
          result = 'denied';
        }
      }
      if (result === 'error') {
        // Nothing is known: the state on screen stays, no downgrade.
        alertAfterExplainer(() => {
          Alert.alert('No pudimos pedir el permiso', 'Inténtalo de nuevo en un momento.');
        });
        return;
      }
      if (result === 'granted') {
        const grantReadSeq = contactService.nextReadSeq;
        // The read after a grant counts as after her return (Android's
        // permission dialog sent the app away and back before the answer).
        readSeqAtLastBackground = grantReadSeq;
        setIsInitialLoad(false);
        setHasContactPermission(true);
        contactService.storePermissionStatus('granted').catch(() => {});
        // The account may have switched while the system dialog was up.
        if (personalAccountRef.current) {
          if (hasDefaultPhoneRegion()) {
            // Taken only now: a request that never answers (the activity was
            // recreated) must not hold every refresh on this screen.
            if (!foregroundContactSyncRef.current) {
              foregroundContactSyncRef.current = true;
              try {
                await runForegroundContactSync();
              } finally {
                releaseForegroundContactSync();
              }
            } else {
              // A sync already showing started before the grant: read again,
              // after it if it is still running (it may have found no access).
              contactService.readContacts(undefined, { fromSeq: grantReadSeq }).then(async (late) => {
                if (late === 'failed') markContactsReadFailed();
                if (late !== 'ok') return;
                markContactsRead();
                if (mountedRef.current) await displayContacts(await contactService.getAllContacts());
              }).catch(() => {});
            }
          } else {
            alertAfterExplainer(showProfileNotReadyAlert);
          }
        }
      } else {
        setHasContactPermission(false);
        contactService.storePermissionStatus('denied').catch(() => {});
        // Asking again would show nothing: only Settings can turn it on.
        if (result === 'blocked') alertAfterExplainer(showContactSettingsAlert);
      }
    } catch {
      // The state on screen stays; the buttons can ask again.
    }
  };

  // Handle permission deny
  const handlePermissionDeny = async () => {
    setShowPermissionModal(false);
    // If system permission is not granted, this denial refers to OS permission
    if (!hasContactPermission) {
      setHasContactPermission(false);
      await contactService.storePermissionStatus('denied');
    }
  };

  // Access turned on outside this screen (Settings, another screen): only a
  // definite grant counts, and it is stored. True when access is on now.
  const adoptSystemContactGrant = async (): Promise<boolean> => {
    let granted = false;
    try {
      granted = await contactService.hasContactPermission();
    } catch {
      granted = false;
    }
    if (granted) {
      setIsInitialLoad(false);
      setHasContactPermission(true);
      contactService.storePermissionStatus('granted').catch(() => {});
    }
    return granted;
  };

  // Contacts permission is missing: the same path as the shield button.
  // Never the OS prompt directly: the explainer comes first.
  // The real system status decides, not the stored flag (the keychain
  // survives a reinstall).
  const askForContactPermission = async () => {
    let sysStatus: string;
    try {
      sysStatus = await Contacts.checkPermission();
    } catch {
      sysStatus = 'undefined';
    }
    if (sysStatus === 'authorized') {
      contactService.storePermissionStatus('granted').catch(() => {});
      setIsInitialLoad(false);
      setHasContactPermission(true);
      await syncContacts();
      return;
    }
    if (sysStatus === 'denied' && Platform.OS === 'ios') {
      showContactAlert(showContactSettingsAlert);
    } else {
      setShowPermissionModal(true);
    }
  };

  // Pull to refresh (fromButton = false) and the refresh buttons
  // (fromButton = true). A pull refreshes quietly what it can, keeping the
  // list on screen; a button press shows the loading overlay and explains
  // what is missing.
  const handleRefresh = async (fromButton: boolean = true) => {
    if (isBusinessAccount) {
      // Use the dedicated employee refresh function for business accounts
      setRefreshing(true);
      try {
        await refreshEmployees();
      } finally {
        setRefreshing(false);
      }
      return;
    }

    if (!isPersonalAccount) return;

    // A sync the person started is already running: it ends the spinner.
    if (foregroundContactSyncRef.current) return;

    refetchSendPeople().catch(() => {});

    if (hasContactPermission !== true) {
      // The pull's spinner stays while access is checked.
      if (!fromButton) setContactsRefreshing(true);
      const adopted = await adoptSystemContactGrant();
      if (!adopted) {
        if (fromButton) await askForContactPermission();
        else setContactsRefreshing(false);
        return;
      }
    }

    if (fromButton) {
      await syncContacts();
      return;
    }

    // A button may have started a sync while this pull was checking access.
    if (!hasDefaultPhoneRegion() || foregroundContactSyncRef.current) {
      setContactsRefreshing(false);
      return;
    }
    foregroundContactSyncRef.current = true;
    setContactsRefreshing(true);
    try {
      const result = await readContactsForScreen();
      if (result === 'slow') {
        // The list stays; it updates itself when the read ends.
      } else if (result === 'ok') {
        markContactsRead();
        await displayContacts(await contactService.getAllContacts());
      } else {
        await restoreContactsAfterFailedSync(result === 'failed');
      }
    } catch {
      // The read reports its failure as a result; a throw here came after
      // it (showing the list), so nothing is counted as a failed read.
      await restoreContactsAfterFailedSync(false);
    } finally {
      releaseForegroundContactSync();
      setContactsRefreshing(false);
    }
  };

  // Contacts stay on the phone, so reading the address book is cheap: it
  // refreshes on its own, silently, when Enviar opens (at most every 10
  // minutes) and when the app comes back to the front while Enviar is open
  // (at most every minute; that is when someone has just added a contact).
  // Pull-to-refresh reads it at once. A failed silent read keeps the last
  // list quietly and is retried after a minute.
  const silentSyncContacts = useCallback(async (minGapMs: number, owed = false) => {
    if (!isPersonalAccount || !hasContactPermission || !hasDefaultPhoneRegion()) return;
    if (foregroundContactSyncRef.current) {
      quietReadOwedRef.current = Math.min(quietReadOwedRef.current ?? Infinity, minGapMs);
      return;
    }
    // Gaps are kept per person and phone country.
    const owner = contactService.contactListKey;
    const now = Date.now();
    // A read already running (another screen, a slow one left behind):
    // join it, so this screen shows its list.
    // (Only a read started since she last left the app counts: an older one
    // is waited for and then read afresh.)
    const joining = contactService.isReadingFrom(readSeqAtLastBackground);
    // Only a successful read for this same person spaces them out: one made
    // for another login does not count. A failed one waits a minute; one
    // that only stopped ('skipped': not ready, replaced) does not.
    // The last good read started before she left the app: it cannot have a
    // contact she added meanwhile, so the gap holds this one at most a
    // minute, and an owed one not at all (the failure wait still holds).
    const lastOkPredatesBackground = !contactService.lastOkReadStartedFrom(readSeqAtLastBackground);
    if (!quietReadAllowed({
      joining, owner, now, minGapMs,
      lastOkPredatesBackground,
      returnFloorMs: returnFloor(owed, lastTripAwayMs, SILENT_CONTACT_RETRY_MS),
      lastOk: lastSilentContactSync, lastOkOwner: lastSilentContactSyncOwner,
      lastFailed: lastFailedSilentContactRead, lastFailedOwner: lastFailedSilentContactReadOwner,
      failedRetryMs: SILENT_CONTACT_RETRY_MS,
    })) return;
    try {
      const result = await contactService.readContacts(undefined, { fromSeq: readSeqAtLastBackground });
      if (result === 'ok') {
        markContactsRead();
        if (mountedRef.current) await displayContacts(await contactService.getAllContacts());
      } else {
        if (result === 'failed') markContactsReadFailed();
        // The saved list, quietly (the read may have kept it from loading).
        if (mountedRef.current) await restoreContactsAfterFailedSync(false);
      }
    } catch {
      // The cached list stays.
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isPersonalAccount, hasContactPermission]);
  silentSyncRef.current = silentSyncContacts;

  useFocusEffect(
    useCallback(() => {
      silentSyncContacts(10 * 60 * 1000);
      // Access may have been turned on while Enviar was hidden under another
      // screen; a grant re-runs this effect, which then reads.
      let cancelledCheck = false;
      if (isPersonalAccount && hasContactPermission === false) {
        contactService.hasContactPermission().then((granted) => {
          if (cancelledCheck || !granted) return;
          setIsInitialLoad(false);
          setHasContactPermission(true);
          contactService.storePermissionStatus('granted').catch(() => {});
        }).catch(() => {});
      }
      // Back to the front after going to the background: the person may have
      // added a contact or changed the permission in Settings. On iOS,
      // Control Center and system alerts only pass through 'inactive' and do
      // not count; on Android any pause (a permission dialog, a share sheet)
      // reports 'background', which costs at most one quiet read a minute.
      let cancelled = false;
      // Back in front while another screen was on top: that return is over.
      if (AppState.currentState === 'active') wentToBackgroundRef.current = false;
      const subscription = AppState.addEventListener('change', (next) => {
        if (next === 'background') {
          // A ref: a dependency change while in the background re-subscribes
          // and must not forget it.
          wentToBackgroundRef.current = true;
          return;
        }
        if (next !== 'active' || !wentToBackgroundRef.current) return;
        wentToBackgroundRef.current = false;
        if (!isPersonalAccount) return;
        contactService.hasContactPermission().then((granted) => {
          if (cancelled) return;
          // A "no" here proves nothing (never asked, or a read error; a
          // revoked permission restarts the app anyway): only a grant counts.
          if (granted && hasContactPermission !== true) {
            // The changed permission re-runs this effect, which reads again.
            setIsInitialLoad(false);
            setHasContactPermission(true);
            contactService.storePermissionStatus('granted').catch(() => {});
          } else if (granted) {
            silentSyncContacts(60 * 1000);
          }
        }).catch(() => {});
      });
      return () => {
        cancelled = true;
        cancelledCheck = true;
        subscription.remove();
      };
    }, [silentSyncContacts, isPersonalAccount, hasContactPermission])
  );

  // The USDT send option is an EXIT and stays visible whenever the user
  // holds anything (exits are never gated).
  const {
    savings: savingsInfo, usdtBalanceUsd: walletUsdtUsd, cusdBalanceUsd,
  } = useSavingsPortfolio();
  const cusdDepositsPaused = savingsInfo.cusdDepositsPaused;
  const savingsExitVisible =
    savingsInfo.enabled || savingsInfo.balanceUsd > 0 || cusdBalanceUsd > 0 || walletUsdtUsd > 0;

  // Enviar con dirección: the token list, shown inline under Avanzado —
  // exactly like Recibir's (it used to be one row that opened a sheet).
  const cryptoSendOptions: RouteOption[] = useMemo(() => [
    // BSC lineup leads (cUSD phase-out, 2026-07-31): the Algorand
    // cUSD/CONFIO address-sends are deprecated — the only Algorand
    // exit left is USDC, funded by redeeming the old cUSD.
    // cUSD+ is deliberately ABSENT from the address sheet. It is an
    // accumulating share, not a transferable payment unit, and an
    // address-send of it is almost always a mistake the user cannot
    // undo. Sending cUSD+ to a person still works through the contact
    // flow, where the recipient is a Confío account rather than a raw
    // address typed by hand.
    {
      icon: 'zap',
      image: CONFIOLogo,
      title: 'Confío · $CONFIO',
      subtitle: 'Red BNB Smart Chain (BEP-20) · moneda de gobernanza y utilidad',
      onPress: () => {
        navigation.navigate('SendUsdt', { token: 'confio' });
      },
    },
    {
      icon: 'send',
      image: USDTLogo,
      title: 'Tether · USDT',
      subtitle: savingsInfo.enabled
        ? 'Red BNB Smart Chain (BEP-20) · desde tu saldo disponible'
        : 'Red BNB Smart Chain (BEP-20) · desde tu Confío Dollar',
      onPress: () => {
        navigation.navigate('SendUsdt', { token: 'usdt' });
      },
    },
    {
      icon: 'dollar-sign',
      image: USDCLogo,
      title: 'USD Coin · USDC',
      subtitle: 'Red Algorand · desde tu Antiguo Confío Dollar (cUSD)',
      onPress: () => handleSendTokenSelection('usdc'),
    },
  ], [savingsInfo.enabled, navigation]);

  // Local rails (bancos y billeteras) — shared with the Recibir screen.
  const { sendPrimary, sendMore } = useLocalRailOptions();

  // "A mi propia cuenta" — the old Home Retirar, same world picker.
  const { data: legacyBalancesData } = useQuery(GET_MY_BALANCES, { fetchPolicy: 'cache-first' });
  const { openWithdrawFlow, sheets: rampSheets, isRampBlocked } = useRampFlows({
    legacyCusdBalance: parseFloat(legacyBalancesData?.myBalances?.cusd || '0'),
  });
  // QR Bolivia takes over the own-account withdrawal for Bolivians while it is on.
  const koyweReplaced = useKoyweReplaced();



  function handleSendTokenSelection(tokenType: 'cusd' | 'confio' | 'usdc') {
    navigation.navigate('SendWithAddress', { tokenType });
  }

  const [usernameModalVisible, setUsernameModalVisible] = useState(false);

  const handleSendToFriend = (friend: any) => {
    // Include Algorand address if available
    const friendWithAddress = {
      ...friend,
      algorandAddress: friend.algorandAddress || null
    };
    setSelectedFriend(friendWithAddress);
    setShowFriendTokenSelection(true);
  };

  const handleFriendTokenSelection = (tokenType: 'cusd' | 'confio' | 'cusd_plus') => {
    setShowFriendTokenSelection(false);
    navigation.navigate('SendToFriend', { friend: selectedFriend, tokenType });
  };

  const handleInviteFriend = (friend: any) => {
    // For non-Confío friends, we can still send them money with an invitation
    setSelectedFriend(friend);
    setShowFriendTokenSelection(true);
  };

  // Filter friends based on search term - Memoized to prevent keyboard dismissal
  const filteredConfioFriends = useMemo(() =>
    contactsData.friends
      .filter(friend =>
        friend.name.toLowerCase().includes(searchTerm.toLowerCase()) ||
        friend.phone.includes(searchTerm)
      )
      .sort((a, b) => a.name.localeCompare(b.name)),
    [contactsData.friends, searchTerm]
  );

  const filteredNonConfioFriends = useMemo(() =>
    contactsData.nonConfioFriends
      .filter(friend =>
        friend.name.toLowerCase().includes(searchTerm.toLowerCase()) ||
        friend.phone.includes(searchTerm)
      )
      .sort((a, b) => a.name.localeCompare(b.name)),
    [contactsData.nonConfioFriends, searchTerm]
  );

  // Recientes and the "Confío" tags. The address book stays on the phone:
  // the server only answers which numbers this sender already confirmed.
  const { data: sendPeopleData, refetch: refetchSendPeople } = useQuery(SEND_PEOPLE, {
    skip: !isPersonalAccount,
    fetchPolicy: 'cache-and-network',
    errorPolicy: 'all',
  });
  // A save or "olvidar" on the amount screen changes both lists: refresh on return.
  useFocusEffect(useCallback(() => {
    if (isPersonalAccount) refetchSendPeople().catch(() => {});
  }, [isPersonalAccount, refetchSendPeople]));
  const savedPhoneKeys = useMemo(
    () => new Set<string>(sendPeopleData?.sendPeople?.savedPhoneKeys || []),
    [sendPeopleData],
  );
  const recentPeople = useMemo(() => {
    const term = searchTerm.trim().replace(/^@/, '').toLowerCase();
    return (sendPeopleData?.sendPeople?.recent || []).filter((person: any) => !term
      || String(person.displayName || '').toLowerCase().includes(term)
      || String(person.username || '').toLowerCase().includes(term));
  }, [sendPeopleData, searchTerm]);
  // Every contact in one list, A to Z (no "on Confío" split any more).
  const filteredContacts = useMemo(
    () => [...filteredConfioFriends, ...filteredNonConfioFriends].sort((a, b) => a.name.localeCompare(b.name)),
    [filteredConfioFriends, filteredNonConfioFriends],
  );
  const searchUsername = /^@[A-Za-z0-9_.]{2,}$/.test(searchTerm.trim()) ? searchTerm.trim().slice(1) : '';
  const searchNumber = searchUsername ? '' : typedNumberE164(searchTerm);
  const [usernamePrefill, setUsernamePrefill] = useState('');

  const handleRecentPress = useCallback((person: any) => {
    if (person.receivesByQrOnly) {
      Alert.alert('Cobra con QR', `${person.displayName} cobra con QR. Pídele su código de Cobrar para pagarle.`);
      return;
    }
    // The person first: your history together, then Enviar from there.
    navigation.navigate('FriendDetail', {
      friendId: String(person.userId),
      friendName: person.displayName,
      friendAvatar: (person.displayName || person.username || '?').replace(/^@/, '').charAt(0).toUpperCase(),
      isOnConfio: true,
      friendConfioUsername: person.username,
      friendConfioFirstName: person.displayName,
      friendStatusTier: person.statusTier || null,
      friendIsReferralVerified: Boolean(person.isReferralVerified),
    } as any);
  }, [navigation]);

  const handleNumberPress = useCallback((e164: string) => {
    handleSendToFriend({
      id: `number_${e164}`,
      name: e164,
      avatar: '#',
      phone: e164,
      normalizedPhones: [e164],
      isOnConfio: false,
    });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleFriendPress = (contact: any) => {
    // Navigate all friends to FriendDetail, regardless of Confío status
    navigation.navigate('FriendDetail', {
      friendId: contact.userId || contact.id,
      friendName: contact.name,
      friendAvatar: contact.avatar,
      friendPhone: contact.phone,
      isOnConfio: contact.isOnConfio || false,
      friendContactRecordId: contact.contactRecordId || null,
      friendConfioUsername: contact.confioUsername || null,
      friendConfioFirstName: contact.confioFirstName || null,
      friendConfioLastName: contact.confioLastName || null,
      friendConfioMatchedPhone: contact.confioMatchedPhone || null,
      friendConfioMatchWasInferred: contact.confioMatchWasInferred || false,
      friendPhoneWasInferred: contact.phoneWasInferred || false,
      friendStatusTier: contact.statusTier || null,
      friendIsReferralVerified: contact.isReferralVerified || false,
    });
  };

  // Memoized callbacks to prevent recreation on every render
  const handleFriendPressCallback = useCallback((contact: any) => {
    handleFriendPress(contact);
  }, []);

  const handleSendToFriendCallback = useCallback((contact: any) => {
    handleSendToFriend(contact);
  }, []);

  const handleInviteFriendCallback = useCallback((contact: any) => {
    handleInviteFriend(contact);
  }, []);

  // Employee management handlers
  const handleEmployeePress = useCallback((contact: any) => {
    if (contact.isInvitation) {
      // Show invitation details
      Alert.alert(
        'Invitación Pendiente',
        `Invitación enviada a ${contact.name} (${contact.phone})\nRol: ${getRoleLabel(contact.role)}`,
        [
          { text: 'Cancelar Invitación', onPress: () => handleCancelInvitation(contact), style: 'destructive' },
          { text: 'Cerrar', style: 'cancel' }
        ]
      );
    } else {
      // Navigate directly to employee detail screen
      navigation.navigate('EmployeeDetail', {
        employeeId: contact.id,
        employeeName: contact.name,
        employeePhone: contact.phone,
        employeeRole: contact.role,
        isActive: contact.isActive,
        employeeData: contact.employeeData || contact.employee
      });
    }
  }, [navigation]);

  // Activate/deactivate and remove are BUILT — they live on EmployeeDetail
  // (UPDATE_BUSINESS_EMPLOYEE / REMOVE_BUSINESS_EMPLOYEE), which also carries
  // the role and permission editors. These two used to raise a "Funcionalidad
  // Pendiente" alert behind a TODO: the remove one fired *after* a destructive
  // confirmation, so the user answered "¿Estás seguro?" and nothing happened.
  // Send both to the screen that can actually do the work instead.
  const openEmployeeDetail = useCallback((contact: any) => {
    navigation.navigate('EmployeeDetail', {
      employeeId: contact.id,
      employeeName: contact.name,
      employeePhone: contact.phone,
      employeeRole: contact.role,
      isActive: contact.isActive,
      employeeData: contact.employeeData || contact.employee,
    });
  }, [navigation]);

  // Handle employee actions menu (three dots button)
  const handleEmployeeActions = useCallback((contact: any) => {
    Alert.alert(
      'Acciones del Empleado',
      `${contact.name}\nRol: ${getRoleLabel(contact.role)}\nEstado: ${contact.isActive ? 'Activo' : 'Inactivo'}`,
      [
        { text: contact.isActive ? 'Desactivar' : 'Activar', onPress: () => openEmployeeDetail(contact) },
        { text: 'Remover', onPress: () => openEmployeeDetail(contact), style: 'destructive' },
        { text: 'Cancelar', style: 'cancel' }
      ]
    );
  }, [openEmployeeDetail]);

  const handleCancelInvitation = useCallback(async (contact: any) => {
    try {
      const result = await cancelInvitation({
        variables: { invitationId: contact.invitationData.id }
      });

      if (result.data?.cancelInvitation?.success) {
        setBanner({ variant: 'success', message: 'Invitación cancelada correctamente.' });
        // Refresh invitations
        refetchInvitations();
      } else {
        setBanner({ variant: 'error', message: result.data?.cancelInvitation?.errors?.[0] || 'No se pudo cancelar la invitación' });
      }
    } catch (error) {
      setBanner({ variant: 'error', message: 'No se pudo cancelar la invitación. Intenta de nuevo.' });
    }
  }, [cancelInvitation, refetchInvitations]);

  // Employee infinite scroll functions
  const loadMoreEmployees = useCallback(async () => {
    if (!employeesState.hasNextPage || employeesState.loading || !isBusinessAccount || !employeesState.cursor) {
      return;
    }

    setEmployeesState(prev => ({ ...prev, loading: true }));

    try {
      const result = await fetchMore({
        variables: {
          includeInactive: false,
          first: 20,
          after: employeesState.cursor.toString()
        }
      });

      if (result.data?.currentBusinessEmployees) {
        const newEmployees = result.data.currentBusinessEmployees;
        setEmployeesState(prev => ({
          ...prev,
          employees: [...prev.employees, ...newEmployees],
          hasNextPage: newEmployees.length === 20,
          cursor: newEmployees.length > 0 ? newEmployees[newEmployees.length - 1].id : prev.cursor,
          loading: false
        }));
      }
    } catch (error) {
      setEmployeesState(prev => ({ ...prev, loading: false }));
    }
  }, [employeesState.hasNextPage, employeesState.loading, employeesState.cursor, isBusinessAccount, fetchMore]);

  const refreshEmployees = useCallback(async () => {
    if (!isBusinessAccount) return;

    setEmployeesState(prev => ({ ...prev, refreshing: true }));

    try {
      const result = await refetchEmployees({
        includeInactive: false,
        first: 20
      });

      if (result.data?.currentBusinessEmployees) {
        const employees = result.data.currentBusinessEmployees;
        setEmployeesState({
          employees: employees,
          hasNextPage: employees.length === 20,
          cursor: employees.length > 0 ? employees[employees.length - 1].id : null,
          loading: false,
          refreshing: false
        });
      }

      // Also refresh invitations
      refetchInvitations();
    } catch (error) {
      setEmployeesState(prev => ({ ...prev, refreshing: false }));
    }
  }, [isBusinessAccount, refetchEmployees, refetchInvitations]);


  // Prepare sections for SectionList
  const sections = useMemo(() => {
    // For business accounts, show employees section (but not for employees themselves)
    if (isBusinessAccount && !activeAccount?.isEmployee) {
      // Show loading state
      if (employeesLoading || invitationsLoading) {
        return [{
          title: 'EMPLEADOS',
          count: 0,
          data: [],
          isEmployees: true,
          isLoading: true
        }];
      }
      const employees = employeesState.employees || [];
      const invitations: InvitationRow[] = invitationsData?.currentBusinessInvitations || [];

      // Format employees for display - exclude the business owner
      const employeeContacts = employees
        .filter(employee => {
          // Filter out the business owner (current user)
          const currentUserId = user?.id;
          return employee.user.id !== currentUserId;
        })
        .map(employee => ({
          id: `employee-${employee.id}`,
          name: `${employee.user.firstName || ''} ${employee.user.lastName || ''}`.trim() || employee.user.username,
          phone: formatPhoneNumber(employee.user.phoneNumber, employee.user.phoneCountry),
          avatar: (employee.user.firstName?.[0] || employee.user.username?.[0] || 'E').toUpperCase(),
          role: employee.role,
          isActive: employee.isActive,
          permissions: employee.effectivePermissions,
          isEmployee: true,
          employeeData: employee
        }));

      // Format pending invitations
      const invitationContacts = invitations.map(invitation => ({
        id: `invitation-${invitation.id}`,
        name: invitation.displayInvitee || invitation.employeeUsername || invitation.employeeName || 'Invitación pendiente',
        phone: invitation.employeePhone ? formatPhoneNumber(invitation.employeePhone, invitation.employeePhoneCountry) : '',
        avatar: '?',
        role: invitation.role,
        isInvitation: true,
        invitationData: invitation
      }));

      // Filter by search term
      const filteredEmployees = searchTerm
        ? employeeContacts.filter(contact =>
          contact.name.toLowerCase().includes(searchTerm.toLowerCase()) ||
          contact.phone.includes(searchTerm)
        )
        : employeeContacts;

      const filteredInvitations = searchTerm
        ? invitationContacts.filter(contact =>
          contact.name.toLowerCase().includes(searchTerm.toLowerCase()) ||
          contact.phone.includes(searchTerm)
        )
        : invitationContacts;

      const sections: TransferSection[] = [];
      // A business pays @usuarios too (the old "A alguien en Confío" card).
      if (searchUsername) {
        sections.push({ title: 'Usuario', count: 1, isSearch: true,
          data: [{ id: `search_user_${searchUsername}`, kind: 'username', username: searchUsername }] });
      }

      if (filteredEmployees.length > 0 || filteredInvitations.length > 0) {
        sections.push({
          title: 'EMPLEADOS',
          count: filteredEmployees.length + filteredInvitations.length,
          data: [...filteredEmployees, ...filteredInvitations],
          isEmployees: true
        });
      }

      return sections;
    }

    const sectionData: TransferSection[] = [];

    // What the search typed, when it is a handle or a number.
    if (searchUsername) {
      sectionData.push({ title: 'Usuario', count: 1, isSearch: true,
        data: [{ id: `search_user_${searchUsername}`, kind: 'username', username: searchUsername }] });
    } else if (searchNumber) {
      sectionData.push({ title: 'Número', count: 1, isSearch: true,
        data: [{ id: `search_number_${searchNumber}`, kind: 'number', phone: searchNumber }] });
    }

    if (recentPeople.length > 0) {
      sectionData.push({
        title: 'Recientes',
        count: recentPeople.length,
        data: recentPeople.map((person: any) => ({ ...person, id: `recent_${person.userId}`, kind: 'recent' })),
      });
    }

    if (filteredContacts.length > 0) {
      sectionData.push({
        title: 'Tus contactos',
        count: filteredContacts.length,
        data: filteredContacts,
      });
    }

    return sectionData;
  }, [filteredContacts, recentPeople, searchUsername, searchNumber, isBusinessAccount, activeAccount, employeesLoading, invitationsLoading, employeesState.employees, user?.id, invitationsData, searchTerm]);

  const renderSectionHeader = useCallback(({ section }: { section: TransferSection }) => (
    <View style={styles.section}>
      <View style={styles.sectionHeader}>
        <Text style={[styles.sectionTitle, section.isEmployees && styles.employeeSectionTitle]}>{section.title}</Text>
        <View style={styles.sectionHeaderRight}>
          {section.isLoading ? (
            <ActivityIndicator size="small" color={colors.primary} />
          ) : (
            <View style={styles.sectionCount}>
              <Text style={styles.sectionCountText}>{section.count}</Text>
            </View>
          )}
          {section.isEmployees && !section.isLoading && (
            <TouchableOpacity
              style={styles.addEmployeeHeaderButton}
              onPress={() => setShowInviteModal(true)}
              accessibilityRole="button"
              accessibilityLabel="Añadir empleado"
            >
              <Icon name="user-plus" size={16} color={colors.primary} />
            </TouchableOpacity>
          )}
        </View>
      </View>

      {section.showInfo && (
        <View style={styles.infoCard}>
          <View style={styles.infoCardContent}>
            <View style={styles.infoIconContainer}>
              <Icon name="clock" size={16} color={colors.white} />
            </View>
            <View style={styles.infoTextContainer}>
              <Text style={styles.infoTitle}>Envío con invitación</Text>
              <Text style={styles.infoDescription}>
                Envía dinero y tu amigo recibirá una invitación por WhatsApp.
                Tendrá <Text style={styles.infoBold}>7 días</Text> para crear su cuenta y reclamar el dinero.
              </Text>
            </View>
          </View>
        </View>
      )}

      {section.isEmployees && section.count === 0 && !activeAccount?.isEmployee && (
        <View style={styles.employeeInfoCard}>
          <View style={styles.infoCardContent}>
            <View style={[styles.infoIconContainer, { backgroundColor: colors.primary }]}>
              <Icon name="user-plus" size={16} color={colors.white} />
            </View>
            <View style={styles.infoTextContainer}>
              <Text style={styles.infoTitle}>Añade tu primer empleado</Text>
              <Text style={styles.infoDescription}>
                Los empleados pueden recibir pagos en nombre de tu negocio. Solo tú, como propietario, tienes control para enviar dinero.
              </Text>
            </View>
          </View>

          <TouchableOpacity
            style={styles.addEmployeeFromInfoButton}
            onPress={() => {
              setShowInviteModal(true);
            }}
            accessibilityRole="button"
            accessibilityLabel="Añadir empleado"
          >
            <Icon name="user-plus" size={16} color={colors.white} style={{ marginRight: 8 }} />
            <Text style={styles.addEmployeeFromInfoButtonText}>Añadir empleado</Text>
          </TouchableOpacity>
        </View>
      )}
    </View>
  ), []);

  const renderItem = useCallback(({ item, section }: { item: TransferItem; section: TransferSection }) => {
    // For business accounts showing employees
    if (section.isEmployees) {
      return (
        <EmployeeCard
          contact={item}
          onPress={handleEmployeePress}
          onRemove={handleEmployeeActions}
          onCancelInvitation={handleCancelInvitation}
        />
      );
    }

    if (item.kind === 'username') {
      return (
        <SearchActionCard
          icon="at-sign"
          title={`Buscar @${item.username}`}
          subtitle="Enviar a un usuario de Confío"
          onPress={() => { setUsernamePrefill(item.username); setUsernameModalVisible(true); }}
        />
      );
    }
    if (item.kind === 'number') {
      return (
        <SearchActionCard
          icon="phone"
          title={`Enviar al ${item.phone}`}
          subtitle="Te mostramos si ya le enviaste antes"
          onPress={() => handleNumberPress(item.phone)}
        />
      );
    }
    if (item.kind === 'recent') {
      return <RecentCard person={item} onPress={handleRecentPress} />;
    }

    return (
      <ContactCard
        contact={item}
        isSaved={(item.normalizedPhones || []).some((phone: string) => savedPhoneKeys.has(phoneKeyOf(phone)))}
        onPress={handleSendToFriendCallback}
      />
    );
  }, [handleSendToFriendCallback, handleRecentPress, handleNumberPress, savedPhoneKeys, handleEmployeePress, handleEmployeeActions, handleCancelInvitation]);

  // Create a stable header component that won't cause re-renders
  // An ELEMENT, not a component defined inside the memo: a new function type
  // on every recompute made React remount the whole header, which reset the
  // cards' own state (the "Más países" sheet closed and "Avanzado" collapsed
  // whenever a contact refresh finished).
  const ListHeaderComponent = useMemo(() => {
    const HeaderContent = (
      <>

        {/* Pending payroll banner removed (handled elsewhere) */}

        {/* Send options */}
        <View style={styles.actionSection}>
          {isBusinessAccount && !activeAccount?.isEmployee && (
            <TouchableOpacity
              style={styles.addEmployeeActionButton}
              onPress={() => navigation.navigate('PayrollHome' as any)}
              accessibilityRole="button"
              accessibilityLabel="Abrir nómina"
            >
              <View style={styles.actionButtonContent}>
                <View style={[styles.actionIconContainer, { backgroundColor: colors.secondary }]}>
                  <Icon name="dollar-sign" size={20} color={colors.white} />
                </View>
                <View style={styles.actionTextContainer}>
                  <Text style={styles.actionButtonTitle}>Nómina</Text>
                  <Text style={styles.actionButtonSubtitle}>Paga a tu equipo automáticamente</Text>
                </View>
              </View>
              <Icon name="chevron-right" size={20} color={colors.text.light} />
            </TouchableOpacity>
          )}

          {/* Show permission prompt if user denied but there are no contacts - only for personal accounts */}
          {isPersonalAccount && hasContactPermission === false && contactsData.friends.length === 0 && contactsData.nonConfioFriends.length === 0 && (
            <TouchableOpacity
              style={styles.permissionPrompt}
              disabled={contactsRefreshing || isLoadingContacts}
              onPress={askForContactPermission}
              accessibilityRole="button"
              accessibilityLabel="Activar contactos"
            >
              <View style={styles.permissionPromptIcon}>
                <Icon name="shield" size={20} color={colors.primary} />
              </View>
              <View style={styles.permissionPromptContent}>
                <Text style={styles.permissionPromptTitle}>Activar contactos</Text>
                <Text style={styles.permissionPromptText}>
                  Permite el acceso para ver los nombres de tus amigos
                </Text>
              </View>
              <Icon name="chevron-right" size={20} color={colors.text.light} />
            </TouchableOpacity>
          )}

          {activeAccount?.isEmployee && !activeAccount?.employeePermissions?.sendFunds ? (
            // Employee without sendFunds: nothing to send from here
            <View style={styles.employeeWelcomeContainer}>
              <View style={styles.employeeWelcomeIcon}>
                <Icon name="users" size={40} color={colors.secondaryDark} />
              </View>
              <Text style={styles.employeeWelcomeTitle}>
                Equipo {activeAccount?.business?.name}
              </Text>
              <Text style={styles.employeeWelcomeText}>
                ¡Bienvenido! Como {activeAccount?.employeeRole === 'cashier' ? 'cajero' : activeAccount?.employeeRole === 'manager' ? 'gerente' : activeAccount?.employeeRole === 'admin' ? 'administrador' : 'parte del equipo'}, eres fundamental para el éxito del negocio.
                {'\n\n'}
                {activeAccount?.employeePermissions?.acceptPayments ?
                  '💡 Consejo: Usa el botón "Cobrar" para recibir pagos de los clientes de forma rápida y segura.' :
                  'Tu rol está enfocado en otras áreas importantes del negocio.'}
              </Text>
            </View>
          ) : (
            <View style={styles.actionButtons}>
              {/* Built from the same cards as Recibir, mirrored. Bank and
                  wallet rails are the owner's alone (every local-money
                  mutation is owner_only server-side, CreateRampOrder refuses
                  employees), so an employee with sendFunds gets the cash
                  directory and crypto only. */}
              <UsernameRecipientModal
                visible={usernameModalVisible}
                initialUsername={usernamePrefill}
                onClose={() => { setUsernameModalVisible(false); setUsernamePrefill(''); }}
                onFound={friend => {
                  setUsernameModalVisible(false);
                  handleSendToFriend(friend);
                }}
              />
              {!activeAccount?.isEmployee && (
                <LocalRailsCard
                  label="A UN BANCO O BILLETERA"
                  primary={sendPrimary}
                  more={sendMore}
                  moreTitle="¿A dónde quieres enviar?"
                  // Mirrors Recibir: the own-money row (the old Retirar)
                  // always leads, then rails to other people. Hidden where no
                  // ramp provider operates — the cash card is the way out.
                  leading={isRampBlocked || koyweReplaced.withdraw ? [] : [{
                    id: 'own_account',
                    icon: 'download',
                    title: 'A mi propia cuenta',
                    subtitle: 'Retira a tu banco o billetera',
                    onPress: openWithdrawFlow,
                  }]}
                />
              )}
              <RouteCard label="EN EFECTIVO">
                <RouteOptionRow
                  first
                  option={{
                    id: 'cash_directory',
                    icon: 'map-pin',
                    title: 'Efectivo con un agente',
                    subtitle: 'Financieras locales verificadas cerca de ti',
                    onPress: () => navigation.navigate('Financieras'),
                  }}
                />
              </RouteCard>
              {/* "dirección", never "wallet": in Argentina a billetera IS
                  Mercado Pago / Naranja X. */}
              <AdvancedCard subtitle="Enviar a una dirección cripto" options={cryptoSendOptions} />
            </View>
          )}
        </View>
      </>
    );

    return HeaderContent;
  }, [searchTerm, hasContactPermission, isLoadingContacts, refreshing, contactsRefreshing, contactsData.friends.length, contactsData.nonConfioFriends.length, cryptoSendOptions, handleRefresh, isBusinessAccount, isPersonalAccount, sendPrimary, sendMore, openWithdrawFlow, isRampBlocked, koyweReplaced.withdraw, activeAccount?.isEmployee, navigation]);

  const ListEmptyComponent = useCallback(() => {
    // For business accounts
    if (isBusinessAccount) {
      // Check if there was an error loading employees  
      if ((employeesError || invitationsError) && !activeAccount?.isEmployee) {
        return (
          <View style={styles.emptyState}>
            <View style={styles.emptyIconContainer}>
              <Icon name="alert-circle" size={32} color={colors.danger} />
            </View>
            <Text style={styles.emptyTitle}>Error al cargar empleados</Text>
            <Text style={styles.emptyDescription}>
              No se pudieron cargar los empleados. Por favor, intenta de nuevo.
              {employeesError?.message && `\n\nError: ${employeesError.message}`}
            </Text>
            <TouchableOpacity
              style={styles.retryButton}
              onPress={() => {
                refetchEmployees();
                refetchInvitations();
              }}
              accessibilityRole="button"
              accessibilityLabel="Reintentar carga de empleados"
            >
              <Icon name="refresh-cw" size={20} color={colors.white} style={{ marginRight: 8 }} />
              <Text style={styles.retryButtonText}>Reintentar</Text>
            </TouchableOpacity>
          </View>
        );
      }

      // Check if user is an employee - just return null to hide the section
      if (activeAccount?.isEmployee) {
        return null;
      }

      // Business owner view
      return (
        <View style={styles.emptyState}>
          <View style={styles.emptyIconContainer}>
            <Icon name="users" size={32} color={colors.text.light} />
          </View>
          <Text style={styles.emptyTitle}>Añade tu primer empleado</Text>
          <Text style={styles.emptyDescription}>
            Los empleados pueden recibir pagos en nombre de tu negocio. Solo tú, como propietario, tienes control para enviar dinero.
          </Text>

          <TouchableOpacity
            style={styles.addEmployeeButton}
            onPress={() => {
              setShowInviteModal(true);
            }}
            accessibilityRole="button"
            accessibilityLabel="Añadir empleado"
          >
            <Icon name="user-plus" size={20} color={colors.white} style={{ marginRight: 8 }} />
            <Text style={styles.addEmployeeButtonText}>Añadir empleado</Text>
          </TouchableOpacity>
        </View>
      );
    }

    if (searchTerm) {
      return (
        <View style={styles.emptyState}>
          <View style={styles.emptyIconContainer}>
            <Icon name="users" size={32} color={colors.text.light} />
          </View>
          <Text style={styles.emptyTitle}>No se encontraron contactos</Text>
          <Text style={styles.emptyDescription}>
            No hay contactos que coincidan con "{searchTerm}"
          </Text>
        </View>
      );
    }

    if (!isInitialLoad && !isLoadingContacts) {
      return (
        <View style={styles.emptyState}>
          <View style={styles.emptyIconContainer}>
            <Icon name="users" size={32} color={colors.text.light} />
          </View>
          <Text style={styles.emptyTitle}>
            {hasContactPermission === false ? 'Acceso a contactos denegado' : 'No hay contactos'}
          </Text>
          <Text style={styles.emptyDescription}>
            {hasContactPermission === false
              ? 'Permite el acceso a tus contactos para enviar dinero fácilmente a tus amigos'
              : 'Sincroniza tus contactos para empezar a enviar dinero'}
          </Text>

          <View style={styles.emptyButtonsContainer}>
            {hasContactPermission === false ? (
              <TouchableOpacity
                style={styles.permissionButton}
                disabled={contactsRefreshing || isLoadingContacts}
                onPress={askForContactPermission}
                accessibilityRole="button"
                accessibilityLabel="Permitir acceso a contactos"
              >
                <Icon name="shield" size={20} color={colors.white} style={{ marginRight: 8 }} />
                <Text style={styles.permissionButtonText}>Permitir acceso a contactos</Text>
              </TouchableOpacity>
            ) : (
              <TouchableOpacity
                style={styles.permissionButton}
                onPress={() => handleRefresh(true)}
                disabled={contactsRefreshing || isLoadingContacts}
                accessibilityRole="button"
                accessibilityLabel="Sincronizar contactos"
              >
                <Icon name="refresh-cw" size={20} color={colors.white} style={{ marginRight: 8 }} />
                <Text style={styles.permissionButtonText}>Sincronizar contactos</Text>
              </TouchableOpacity>
            )}

            {/* Button to guide to settings on iOS or show modal on Android */}
            {hasContactPermission === false && (
              <TouchableOpacity
                style={styles.secondaryButton}
                disabled={contactsRefreshing || isLoadingContacts}
                onPress={() => setShowPermissionModal(true)}
                accessibilityRole="button"
                accessibilityLabel="Ver información de privacidad"
              >
                <Text style={styles.secondaryButtonText}>
                  Ver información de privacidad
                </Text>
              </TouchableOpacity>
            )}
          </View>
        </View>
      );
    }

    return null;
  }, [searchTerm, isInitialLoad, isLoadingContacts, refreshing, contactsRefreshing, hasContactPermission, handleRefresh, isBusinessAccount, isPersonalAccount, activeAccount, employeesError, invitationsError, refetchEmployees, refetchInvitations]);

  // Enviar is a pushed screen now, so an account switch can leave it mounted
  // under an employee who may not send (it used to be a tab that unmounted
  // with the switch). Render nothing actionable — no contacts, no rails.
  if (activeAccount?.isEmployee && !activeAccount?.employeePermissions?.sendFunds) {
    return (
      <View style={[styles.container, { padding: 20 }]}>
        <View style={styles.employeeWelcomeContainer}>
          <View style={styles.employeeWelcomeIcon}>
            <Icon name="lock" size={32} color={colors.secondaryDark} />
          </View>
          <Text style={styles.employeeWelcomeTitle}>Sin permiso para enviar</Text>
          <Text style={styles.employeeWelcomeText}>
            Tu rol en {activeAccount?.business?.name || 'el negocio'} no incluye enviar dinero. Pídele al dueño que active este permiso.
          </Text>
        </View>
      </View>
    );
  }

  return (
    <>
      <View style={styles.container}>
        {/* Move search bar outside of SectionList to prevent keyboard issues */}
        <View style={styles.searchSection}>
          <View style={styles.searchBarContainer}>
            <View style={styles.searchBar}>
              <Icon name="search" size={20} color={colors.text.light} style={styles.searchIcon} />
              <SearchInput
                onSearchChange={handleSearchChange}
                isBusinessAccount={isBusinessAccount}
              />
            </View>

            {/* Business: refresh the employee list. Personal: only the
                permission shield when contacts are off (contacts refresh on
                their own). */}
            {(isBusinessAccount || hasContactPermission === false) && (
            <TouchableOpacity
              style={styles.syncButton}
              onPress={async () => {
                if (isBusinessAccount) {
                  // For business accounts, refresh employees
                  handleRefresh(true);
                  return;
                }

                if (!isPersonalAccount) {
                  return;
                }

                if (hasContactPermission) {
                  handleRefresh(true); // This will sync contacts
                } else {
                  await askForContactPermission();
                }
              }}
              disabled={isBusinessAccount ? refreshing : (isLoadingContacts || contactsRefreshing)}
              accessibilityRole="button"
              accessibilityLabel={isBusinessAccount || hasContactPermission ? 'Actualizar contactos' : 'Permisos de contactos'}
            >
              <Icon
                name={isBusinessAccount || hasContactPermission ? "refresh-cw" : "shield"}
                size={20}
                color={(isBusinessAccount ? refreshing : (isLoadingContacts || contactsRefreshing)) ? colors.text.light : colors.primary}
              />
            </TouchableOpacity>
            )}
          </View>

          {/* Test user creation button removed */}
        </View>

        {banner && (
          <InlineBanner
            message={banner.message}
            variant={banner.variant}
            onDismiss={dismissBanner}
            autoHideMs={banner.variant === 'success' ? 2500 : undefined}
            style={{ marginHorizontal: 16, marginTop: 8, marginBottom: 0 }}
          />
        )}

        <SectionList
          sections={sections}
          renderItem={renderItem}
          renderSectionHeader={renderSectionHeader}
          ListHeaderComponent={ListHeaderComponent}
          ListEmptyComponent={ListEmptyComponent}
          keyExtractor={(item, index) => item.id || `contact-${index}`}
          getItemLayout={(data, index) => (
            { length: 80, offset: 80 * index, index }
          )}
          stickySectionHeadersEnabled={false}
          contentContainerStyle={{ paddingBottom: 24 }}
          refreshControl={(isBusinessAccount || isPersonalAccount) ? (
            <RefreshControl
              refreshing={isBusinessAccount ? refreshing : contactsRefreshing}
              onRefresh={() => handleRefresh(false)}
              tintColor={colors.primary}
            />
          ) : undefined}
          onEndReached={isBusinessAccount ? loadMoreEmployees : undefined}
          onEndReachedThreshold={0.1}
          ListFooterComponent={isBusinessAccount && employeesState.loading ? (
            <View style={{ paddingVertical: 16, alignItems: 'center' }}>
              <ActivityIndicator size="small" color={colors.primary} />
            </View>
          ) : null}
          initialNumToRender={20}
          maxToRenderPerBatch={10}
          windowSize={21}
          removeClippedSubviews={true}
        />

        {rampSheets}
        <RouteSheet
          visible={showFriendTokenSelection}
          title={`¿Qué moneda quieres enviar a ${selectedFriend?.name || 'tu contacto'}?`}
          onClose={() => setShowFriendTokenSelection(false)}
          options={[
            // The BSC dollar leads (phase-out: cUSD+ IS the primary dollar).
            // Offered for friends who aren't on Confío yet too — a send to
            // them locks cUSD+ in the BSC invite escrow until they join.
            // Still gated on the sender actually holding BSC dollars.
            ...(savingsExitVisible ? [{
              icon: 'dollar-sign',
              image: cUSDPlusLogo,
              title: 'Confío Dollar+ · $cUSD+',
              subtitle: 'Tu dólar principal · llega al instante',
              onPress: () => handleFriendTokenSelection('cusd_plus'),
            }] : []),
            {
              icon: 'dollar-sign',
              image: cUSDLogo,
              title: cusdDepositsPaused
                ? 'Antiguo Confío Dollar · $cUSD'
                : 'Confío Dollar · $cUSD',
              subtitle: 'Red Algorand',
              onPress: () => handleFriendTokenSelection('cusd'),
            },
            {
              icon: 'zap',
              image: CONFIOLogo,
              title: 'Confío · $CONFIO',
              subtitle: 'Moneda de gobernanza y utilidad · red BNB Smart Chain',
              onPress: () => handleFriendTokenSelection('confio'),
            },
          ]}
        />
      </View>

      {/* Beautiful Contact Permission Modal */}
      <ContactPermissionModal
        visible={showPermissionModal}
        onAllow={handlePermissionAllow}
        onDeny={handlePermissionDeny}
        onClose={() => setShowPermissionModal(false)}
      />

      {/* Employee Invitation Modal */}
      {isBusinessAccount && (
        <InviteEmployeeModal
          visible={showInviteModal}
          onClose={() => setShowInviteModal(false)}
          onSuccess={() => {
            setShowInviteModal(false);
            // Refresh both employees and invitations data
            refetchEmployees();
            refetchInvitations();
          }}
        />
      )}

      {/* Loading overlay - only show for manual refresh and for personal accounts */}
      {isPersonalAccount && (isLoadingContacts || (isInitialLoad && hasContactPermission && !contactsData.isLoaded)) && (
        <View style={styles.loadingOverlay}>
          <ContactSyncProgress
            progress={syncProgress}
            fallbackLabel={isInitialLoad ? 'Cargando contactos...' : 'Sincronizando contactos...'}
          />
        </View>
      )}
    </>
  );
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.white,
  },
  payrollBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#EEF2FF',
    borderRadius: 12,
    padding: 12,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: colors.border,
  },
  payrollBannerIcon: {
    width: 32,
    height: 32,
    borderRadius: 16,
    backgroundColor: colors.secondary,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 10,
  },
  payrollBannerTitle: {
    fontSize: 14,
    fontWeight: '700',
    color: colors.text.primary,
  },
  payrollBannerSubtitle: {
    fontSize: 12,
    color: colors.text.secondary,
  },
  searchSection: {
    paddingHorizontal: 16,
    paddingTop: 24,
    paddingBottom: 12,
    backgroundColor: colors.white,
    borderBottomWidth: 1,
    borderBottomColor: colors.neutralDark,
  },
  searchBarContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  searchBar: {
    flex: 1,
    backgroundColor: colors.neutral,
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: 16,
  },
  syncButton: {
    backgroundColor: colors.neutral,
    padding: 12,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
  },
  testButton: {
    backgroundColor: colors.secondary,
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: 12,
    marginTop: 12,
  },
  testButtonText: {
    color: colors.white,
    fontSize: 14,
    fontWeight: '600',
  },
  searchIcon: {
    marginRight: 12,
  },
  searchInput: {
    flex: 1,
    fontSize: 16,
    color: colors.text.primary,
  },
  actionSection: {
    paddingHorizontal: 16,
    marginBottom: 16,
  },
  actionButtons: {
    // Same rhythm as Recibir's cards.
    gap: 14,
  },
  employeeWelcomeContainer: {
    backgroundColor: colors.neutral,
    borderRadius: 16,
    padding: 24,
    alignItems: 'center',
  },
  employeeWelcomeIcon: {
    width: 80,
    height: 80,
    borderRadius: 40,
    backgroundColor: colors.violetLight,
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: 16,
  },
  employeeWelcomeTitle: {
    fontSize: 20,
    fontWeight: '600',
    color: colors.text.primary,
    textAlign: 'center',
    marginBottom: 8,
  },
  employeeWelcomeText: {
    fontSize: 14,
    color: colors.text.secondary,
    textAlign: 'center',
    lineHeight: 20,
  },
  actionButtonContent: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  actionIconContainer: {
    backgroundColor: colors.primary,
    padding: 12,
    borderRadius: 999,
    marginRight: 16,
  },
  actionTextContainer: {
    flex: 1,
  },
  actionButtonTitle: {
    fontWeight: '500',
    color: colors.text.primary,
    fontSize: 16,
  },
  actionButtonSubtitle: {
    fontSize: 13,
    color: colors.text.secondary,
  },
  section: {
    paddingHorizontal: 16,
    marginBottom: 16,
  },
  sectionHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 12,
  },
  sectionHeaderRight: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  addEmployeeHeaderButton: {
    padding: 4,
    borderRadius: 8,
    backgroundColor: colors.primaryLight,
  },
  sectionTitle: {
    fontSize: 13,
    fontWeight: '600',
    color: colors.text.secondary,
    letterSpacing: 1,
    textTransform: 'uppercase',
  },
  sectionCount: {
    backgroundColor: colors.neutralDark,
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 999,
  },
  sectionCountText: {
    fontSize: 11,
    color: colors.text.light,
  },
  contactsList: {
    gap: 2,
  },
  contactCard: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 8,
    paddingHorizontal: 20,
  },
  avatarContainer: {
    width: 48,
    height: 48,
    borderRadius: 24,
    marginRight: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarText: {
    fontWeight: '500',
    fontSize: 18,
  },
  contactInfo: {
    flex: 1,
  },
  contactName: {
    fontWeight: '500',
    color: colors.text.primary,
    fontSize: 16,
  },
  contactPhone: {
    fontSize: 13,
    color: colors.text.secondary,
  },
  savedTag: {
    paddingHorizontal: 8, paddingVertical: 3, borderRadius: 10, marginRight: 6,
    backgroundColor: colors.primaryLight,
  },
  savedTagText: { fontSize: 11, fontWeight: '700', color: colors.flowIn.textSmall },
  // Row affordances are soft chips, not filled buttons: a list of dozens of
  // people should read as people, not as a wall of CTAs. Color still carries
  // the signal (emerald = send now, violet = invite funnel).
  sendButton: {
    backgroundColor: colors.primarySoft,
    padding: 12,
    borderRadius: 999,
  },
  inviteButton: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.violetLight,
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 999,
  },
  inviteButtonText: {
    color: colors.violet,
    fontWeight: '600',
    fontSize: 13,
  },
  employeeRole: {
    fontSize: 12,
    color: colors.primaryDark,
    marginTop: 2,
  },
  employeeActionContainer: {
    alignItems: 'center',
    justifyContent: 'center',
    alignSelf: 'center',
  },
  moreButton: {
    padding: 8,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.neutral,
    minWidth: 36,
    minHeight: 36,
  },
  infoCard: {
    backgroundColor: colors.violetLight,
    borderColor: colors.violet,
    borderWidth: 1,
    padding: 16,
    borderRadius: 16,
    marginBottom: 12,
  },
  infoCardContent: {
    flexDirection: 'row',
    alignItems: 'flex-start',
  },
  infoIconContainer: {
    backgroundColor: colors.violet,
    padding: 8,
    borderRadius: 999,
    marginRight: 12,
    marginTop: 2,
  },
  infoTextContainer: {
    flex: 1,
  },
  infoTitle: {
    fontWeight: '500',
    color: colors.secondaryDark,
    marginBottom: 4,
  },
  infoDescription: {
    fontSize: 13,
    color: colors.secondaryDark,
    lineHeight: 18,
  },
  infoBold: {
    fontWeight: 'bold',
  },
  emptyState: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 16,
    paddingVertical: 40,
  },
  emptyIconContainer: {
    width: 64,
    height: 64,
    backgroundColor: colors.neutralDark,
    borderRadius: 32,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 16,
  },
  emptyTitle: {
    fontWeight: '500',
    color: colors.text.primary,
    marginBottom: 8,
    fontSize: 16,
  },
  emptyDescription: {
    fontSize: 13,
    color: colors.text.secondary,
    textAlign: 'center',
    maxWidth: 240,
  },
  modalOverlay: {
    flex: 1,
    backgroundColor: 'rgba(0, 0, 0, 0.5)',
    justifyContent: 'center',
    alignItems: 'center',
    padding: 20,
  },
  modalContent: {
    backgroundColor: colors.white,
    borderRadius: 20,
    padding: 24,
    width: '100%',
    maxWidth: 400,
    ...Platform.select({
      ios: {
        shadowColor: '#000',
        shadowOffset: { width: 0, height: 4 },
        shadowOpacity: 0.25,
        shadowRadius: 8,
      },
      android: {
        elevation: 8,
      },
    }),
  },
  modalHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 16,
  },
  modalTitle: {
    fontSize: 20,
    fontWeight: '600',
    color: colors.text.primary,
  },
  modalSubtitle: {
    fontSize: 14,
    color: colors.text.secondary,
    marginBottom: 24,
    lineHeight: 20,
  },
  tokenOptions: {
    gap: 12,
    marginBottom: 8,
  },
  tokenOption: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: colors.neutral,
    borderRadius: 12,
    padding: 16,
    borderWidth: 1,
    borderColor: colors.border,
  },
  tokenInfo: {
    flexDirection: 'row',
    alignItems: 'center',
    flex: 1,
  },
  tokenLogo: {
    width: 48,
    height: 48,
    borderRadius: 24,
    marginRight: 16,
  },
  tokenDetails: {
    flex: 1,
  },
  tokenName: {
    fontSize: 16,
    fontWeight: '600',
    color: colors.text.primary,
    marginBottom: 2,
  },
  tokenSymbol: {
    fontSize: 14,
    fontWeight: '500',
    color: colors.text.secondary,
    marginBottom: 4,
  },
  tokenDescription: {
    fontSize: 12,
    color: colors.text.secondary,
    lineHeight: 16,
  },
  cancelButton: {
    backgroundColor: colors.neutralDark,
    borderRadius: 12,
    padding: 16,
    alignItems: 'center',
    marginTop: 16,
  },
  cancelButtonText: {
    fontSize: 16,
    fontWeight: '500',
    color: colors.text.secondary,
  },
  loadingOverlay: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: 'rgba(255, 255, 255, 0.9)',
    justifyContent: 'center',
    alignItems: 'center',
    zIndex: 999,
  },
  loadingText: {
    marginTop: 12,
    fontSize: 16,
    color: colors.text.secondary,
  },
  permissionButton: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.primary,
    paddingHorizontal: 20,
    paddingVertical: 12,
    borderRadius: 999,
    marginTop: 24,
  },
  permissionButtonText: {
    color: colors.white,
    fontWeight: '600',
    fontSize: 16,
  },
  emptyButtonsContainer: {
    alignItems: 'center',
    marginTop: 16,
  },
  secondaryButton: {
    marginTop: 12,
    paddingVertical: 8,
  },
  secondaryButtonText: {
    color: colors.primary,
    fontSize: 14,
    fontWeight: '500',
    textDecorationLine: 'underline',
  },
  permissionPrompt: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.primaryLight,
    borderRadius: 16,
    padding: 16,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: colors.primary,
  },
  permissionPromptIcon: {
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: colors.white,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 12,
  },
  permissionPromptContent: {
    flex: 1,
  },
  permissionPromptTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: colors.primaryDark,
    marginBottom: 2,
  },
  permissionPromptText: {
    fontSize: 13,
    color: colors.primaryDark,
    opacity: 0.8,
  },
  addEmployeeButton: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.primary,
    paddingHorizontal: 24,
    paddingVertical: 12,
    borderRadius: 999,
    marginTop: 24,
  },
  addEmployeeButtonText: {
    color: colors.white,
    fontWeight: '600',
    fontSize: 16,
  },
  retryButton: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.danger,
    paddingHorizontal: 24,
    paddingVertical: 12,
    borderRadius: 999,
    marginTop: 24,
  },
  retryButtonText: {
    color: colors.white,
    fontWeight: '600',
    fontSize: 16,
  },
  employeeSectionTitle: {
    // Same style as sectionTitle but could be customized if needed
  },
  addEmployeeActionButton: {
    width: '100%',
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: colors.neutral,
    borderRadius: 16,
    paddingVertical: 16,
    paddingHorizontal: 16,
    marginBottom: 8,
  },
  employeeInfoCard: {
    backgroundColor: colors.primaryLight,
    borderColor: colors.primary,
    borderWidth: 1,
    padding: 16,
    borderRadius: 16,
    marginBottom: 12,
  },
  addEmployeeFromInfoButton: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.primary,
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: 12,
    marginTop: 12,
    alignSelf: 'flex-start',
  },
  addEmployeeFromInfoButtonText: {
    color: colors.white,
    fontWeight: '600',
    fontSize: 14,
  },
});
