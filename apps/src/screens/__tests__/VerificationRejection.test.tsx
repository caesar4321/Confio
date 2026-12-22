import React from 'react';
import renderer, {act} from 'react-test-renderer';
import {Text, TouchableOpacity, Linking} from 'react-native';
import {startDiditVerification} from '../../services/diditService';

let mockBusiness = false;
let mockDocuments: any[] | null = [];
let mockBusinessStatus: string | null = 'rejected';
let mockAnyStatus: string | null = null;
let mockPersonalStatus: string | null = 'rejected';
const mockCreateSession = jest.fn();
const mockSyncSession = jest.fn();
const mockBrowserSession = jest.fn();
const mockResume = jest.fn();
let mockActions: any[] | null = null;
const mockRefetch = jest.fn().mockResolvedValue({});
const mockReason = 'El documento no coincide con tu identidad verificada.';
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('@apollo/client', () => ({
  gql: (parts: TemplateStringsArray) => parts.join(''),
  useMutation: (query: string) => [query === 'create' ? mockCreateSession : query === 'browser' ? mockBrowserSession : query === 'resume' ? mockResume : mockSyncSession],
  useQuery: (query: string) => ({loading: false, refetch: mockRefetch, data:
    query.includes('MyIdentityDocumentActions') ? (mockActions ? {myIdentityDocuments: mockActions} : undefined)
      : query.includes('MyIdentityDocuments') ? (mockDocuments === null ? {} : {myIdentityDocuments: mockDocuments})
      : query === 'personal' ? {myPersonalKycStatus: {status: mockPersonalStatus, statusDetail: mockPersonalStatus ? mockReason : null}}
        : query === 'business' ? {businessKycStatus: mockBusinessStatus ? {status: mockBusinessStatus, statusDetail: mockReason} : null}
          : query === 'any' ? {myKycStatus: {status: mockAnyStatus, statusDetail: 'Personal verification'}}
            : query === 'identity' ? {myIdentityStatus: {verifiedDocumentCountries: ['PY']}} : {},
  }),
}));
let mockRouteParams: any;
const mockSetParams = jest.fn();
let mockFocused = true;
const mockNavListeners: Record<string, (event?: any) => void> = {};
const mockNavigation = {setParams: mockSetParams, isFocused: () => mockFocused,
  addListener: (event: string, listener: () => void) => { mockNavListeners[event] = listener; return () => { delete mockNavListeners[event]; }; }};
jest.mock('@react-navigation/native', () => ({
  useNavigation: () => mockNavigation, useFocusEffect: () => {}, useRoute: () => ({params: mockRouteParams}),
}));
let mockAccountLoading = false;
jest.mock('../../contexts/AccountContext', () => ({useAccount: () => ({activeAccount: mockAccountLoading ? null : {
  type: mockBusiness ? 'business' : 'personal', business: {id: '1', name: 'Business'},
}})}));
jest.mock('../../hooks/useRampCountry', () => ({useRampCountry: () => ({countryCode: 'PY', isBlocked: false})}));
jest.mock('../../apollo/queries', () => ({GET_ME: 'me', GET_MY_KYC_STATUS: 'any', GET_MY_PERSONAL_KYC_STATUS: 'personal', GET_BUSINESS_KYC_STATUS: 'business', GET_MY_IDENTITY_STATUS: 'identity'}));
jest.mock('../../apollo/mutations', () => ({
  CREATE_DIDIT_VERIFICATION_SESSION: 'create', CREATE_DIDIT_BROWSER_VERIFICATION_SESSION: 'browser', RESUME_DIDIT_VERIFICATION: 'resume', SYNC_DIDIT_VERIFICATION_SESSION: 'sync',
}));
jest.mock('../../services/diditService', () => ({startDiditVerification: jest.fn(),
  getDiditResultSessionId: jest.requireActual('../../services/diditService').getDiditResultSessionId,
  getDiditErrorMessage: jest.requireActual('../../services/diditService').getDiditErrorMessage,
  openDiditSessionUrl: jest.requireActual('../../services/diditService').openDiditSessionUrl}));
jest.mock('../../services/analyticsService', () => ({AnalyticsService: {logEvent: jest.fn()}}));
const mockReportEnd = jest.fn();
const mockReportLaunched = jest.fn();
jest.mock('../../services/verificationReport', () => ({verificationReport: () => ({launched: mockReportLaunched, end: mockReportEnd})}));
jest.mock('../../navigation/Header', () => ({Header: () => null}));
jest.mock('../../components/common/Button', () => ({Button: 'Button'}));
jest.mock('../../components/common/InlineBanner', () => ({InlineBanner: () => null}));

import VerificationScreen from '../VerificationScreen';

beforeEach(() => { (startDiditVerification as jest.Mock).mockReset(); mockReportEnd.mockReset(); mockReportLaunched.mockReset(); mockFocused = true; mockActions = null; mockResume.mockReset(); mockRouteParams = undefined; mockSetParams.mockReset(); mockAccountLoading = false; mockBusiness = false; mockDocuments = []; mockBusinessStatus = 'rejected'; mockAnyStatus = null; mockPersonalStatus = 'rejected'; });

it.each(['verified', 'pending', 'rejected'])('does not use %s personal KYC for an unverified business', async personalStatus => {
  mockBusiness = true;
  mockBusinessStatus = null;
  mockAnyStatus = personalStatus;
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  const texts = tree.root.findAllByType(Text).map(n => n.props.children);
  expect(texts).toContain('Sin verificar');
  expect(texts).not.toContain('Personal verification');
  expect(texts).not.toContain('Tu negocio está verificado.');
  expect(texts).not.toContain('Verifica tu identidad');
  await act(async () => tree.unmount());
});

it.each([false, true])('retains the rejection reason on a document card (additional=%s)', async additional => {
  mockDocuments = [{id: '1', documentType: 'national_id', issuingCountry: 'PY', status: 'rejected',
    isAdditional: additional, localCountries: [], rejectedReason: mockReason}];
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(tree.root.findAllByType(Text).some(n => n.props.children === mockReason)).toBe(true);
  await act(async () => tree.unmount());
});

it.each([false, true])('retains the rejection reason in status views (business=%s)', async business => {
  mockBusiness = business;
  mockDocuments = null;
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(tree.root.findAllByType(Text).some(n => n.props.children === mockReason)).toBe(true);
  await act(async () => tree.unmount());
});

it.each(['In Review', 'Awaiting User', 'Resubmission Requested'])('keeps business %s in progress', async status => {
  mockBusiness = true;
  mockBusinessStatus = status;
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  const texts = tree.root.findAllByType(Text).map(n => n.props.children);
  expect(texts).toContain('En revisión');
  expect(texts).not.toContain('Sin verificar');
  await act(async () => tree.unmount());
});

it('opens a server-bound hosted business session instead of the personal native SDK', async () => {
  mockBusiness = true;
  mockBusinessStatus = 'pending';
  mockCreateSession.mockResolvedValue({data: {createDiditVerificationSession: {success: true,
    session: {sessionId: 'kyb-1', sessionUrl: 'https://verify.didit.me/session/kyb-1'}}}});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  await act(async () => { await tree.root.findByType('Button' as any).props.onPress(); });
  expect(open).toHaveBeenCalledWith('https://verify.didit.me/session/kyb-1');
  expect(startDiditVerification).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
  open.mockRestore();
});

it('does not open a generic workflow or an untrusted hosted URL', async () => {
  mockBusiness = true;
  mockCreateSession.mockResolvedValue({data: {createDiditVerificationSession: {success: true,
    session: {sessionId: 'kyb-1', sessionUrl: 'https://verify.didit.me/u/generic'}}}});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  await act(async () => { await tree.root.findByType('Button' as any).props.onPress(); });
  expect(open).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
  open.mockRestore();
});

it('never uses latest business verification for an unverified personal account', async () => {
  mockDocuments = null;
  mockPersonalStatus = null;
  mockAnyStatus = 'verified';
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(tree.root.findAllByType(Text).map(n => n.props.children)).toContain('Sin verificar');
  await act(async () => tree.unmount());
});

const browserLink = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAll(n => n.props.accessibilityRole === 'button' && typeof n.props.onPress === 'function'
    && n.findAllByType(Text).some(t => String(t.props.children).includes('navegador')), {deep: false});

it('offers personal verification on Didit\'s page in the browser', async () => {
  mockPersonalStatus = null;
  mockBrowserSession.mockResolvedValue({data: {createDiditVerificationSession: {success: true,
    session: {sessionId: 'web-1', sessionUrl: 'https://verify.didit.me/session/web-1'}}}});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  const links = browserLink(tree);
  expect(links).toHaveLength(1);
  await act(async () => { await links[0].props.onPress(); });
  expect(open).toHaveBeenCalledWith('https://verify.didit.me/session/web-1');
  expect(startDiditVerification).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
  open.mockRestore();
});

it('never opens an untrusted link from the browser fallback', async () => {
  mockPersonalStatus = null;
  mockBrowserSession.mockResolvedValue({data: {createDiditVerificationSession: {success: true,
    session: {sessionId: 'web-1', sessionUrl: 'https://evil.example/session/web-1'}}}});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  await act(async () => { await browserLink(tree)[0].props.onPress(); });
  expect(open).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
  open.mockRestore();
});

it('keeps the browser fallback off business accounts and additional documents', async () => {
  mockBusiness = true;
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(browserLink(tree)).toHaveLength(0);
  await act(async () => tree.unmount());

  mockBusiness = false;
  mockDocuments = [{id: '1', documentType: 'passport', issuingCountry: 'CO', status: 'rejected',
    isAdditional: true, localCountries: [], rejectedReason: mockReason},
  {id: '2', documentType: 'national_id', issuingCountry: 'PY', status: 'verified',
    isAdditional: false, localCountries: [], rejectedReason: null}];
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(browserLink(tree)).toHaveLength(0);
  await act(async () => tree.unmount());
});

it('syncs the session Didit\'s redirect names, then clears it', async () => {
  mockPersonalStatus = null;
  mockSyncSession.mockReset().mockResolvedValue({data: {syncDiditVerificationSession: {success: true, verificationStatus: 'pending'}}});
  mockRouteParams = {verificationSessionId: 'web-2', status: 'Approved'};
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(mockSyncSession).toHaveBeenCalledTimes(1);
  expect(mockSyncSession).toHaveBeenCalledWith({variables: {sessionId: 'web-2'}});
  expect(mockSetParams).toHaveBeenCalledWith({verificationSessionId: undefined, status: undefined});
  await act(async () => tree.unmount());
});

it.each([
  ['an extra document', true, 'Listo: tu documento quedó verificado.', 0],
  ['the primary document', false, 'Tu identidad quedó verificada correctamente.', 2],
])('reports %s verified from the browser as itself', async (_label, isAdditional, message, events) => {
  const {AnalyticsService} = jest.requireMock('../../services/analyticsService');
  AnalyticsService.logEvent.mockClear();
  mockSyncSession.mockReset().mockResolvedValue({data: {syncDiditVerificationSession: {
    success: true, verificationStatus: 'verified', statusDetail: 'Tu identidad quedó verificada correctamente.', verification: {id: 42}}}});
  mockRefetch.mockResolvedValueOnce({}).mockResolvedValueOnce({}).mockResolvedValueOnce({data: {myIdentityDocuments: [
    {id: '42', documentType: 'passport', issuingCountry: 'CO', status: 'verified', isAdditional, localCountries: [], rejectedReason: null}]}});
  mockRouteParams = {verificationSessionId: 'web-doc'};
  const banners: any[] = [];
  const banner = jest.requireMock('../../components/common/InlineBanner');
  const original = banner.InlineBanner;
  banner.InlineBanner = (props: any) => { banners.push(props.message); return null; };
  try {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<VerificationScreen />); });
    expect(banners).toContain(message);
    expect(AnalyticsService.logEvent).toHaveBeenCalledTimes(events);
    await act(async () => tree.unmount());
  } finally {
    banner.InlineBanner = original;
    mockRefetch.mockReset().mockResolvedValue({});
  }
});

it('claims no identity and no conversion when the documents cannot be refreshed', async () => {
  const {AnalyticsService} = jest.requireMock('../../services/analyticsService');
  AnalyticsService.logEvent.mockClear();
  mockSyncSession.mockReset().mockResolvedValue({data: {syncDiditVerificationSession: {
    success: true, verificationStatus: 'verified', statusDetail: 'Tu identidad quedó verificada correctamente.', verification: {id: 42}}}});
  mockRefetch.mockResolvedValueOnce({}).mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('Network request failed'));
  mockRouteParams = {verificationSessionId: 'web-doc'};
  const banners: any[] = [];
  const banner = jest.requireMock('../../components/common/InlineBanner');
  const original = banner.InlineBanner;
  banner.InlineBanner = (props: any) => { banners.push(props.message); return null; };
  try {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<VerificationScreen />); });
    expect(banners).toContain('Listo: tu verificación quedó registrada.');
    expect(AnalyticsService.logEvent).not.toHaveBeenCalled();
    await act(async () => tree.unmount());
  } finally {
    banner.InlineBanner = original;
    mockRefetch.mockReset().mockResolvedValue({});
  }
});

it('ignores a malformed redirected session id', async () => {
  mockSyncSession.mockReset();
  mockRouteParams = {verificationSessionId: '../admin'};
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(mockSyncSession).not.toHaveBeenCalled();
  expect(mockSetParams).toHaveBeenCalled();
  await act(async () => tree.unmount());
});

it('leaves business redirects to the webhook', async () => {
  mockBusiness = true;
  mockSyncSession.mockReset();
  mockRouteParams = {verificationSessionId: 'kyb-8', status: 'Approved'};
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(mockSyncSession).not.toHaveBeenCalled();
  expect(mockSetParams).toHaveBeenCalled();
  await act(async () => tree.unmount());
});

it('waits for the active account before handling a redirect', async () => {
  mockBusiness = true;
  mockAccountLoading = true;
  mockSyncSession.mockReset();
  mockRouteParams = {verificationSessionId: 'kyb-cold', status: 'Approved'};
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(mockSetParams).not.toHaveBeenCalled();
  mockAccountLoading = false;
  await act(async () => { tree.update(<VerificationScreen />); });
  expect(mockSyncSession).not.toHaveBeenCalled();
  expect(mockSetParams).toHaveBeenCalled();
  await act(async () => tree.unmount());
});

it('never shows the session link when no browser can open it', async () => {
  mockPersonalStatus = null;
  mockBrowserSession.mockResolvedValue({data: {createDiditVerificationSession: {success: true,
    session: {sessionId: 'web-4', sessionUrl: 'https://verify.didit.me/session/web-4'}}}});
  const open = jest.spyOn(Linking, 'openURL').mockRejectedValue(
    new Error("Could not open URL 'https://verify.didit.me/session/web-4': No Activity found"));
  const banners: any[] = [];
  const banner = jest.requireMock('../../components/common/InlineBanner');
  const original = banner.InlineBanner;
  banner.InlineBanner = (props: any) => { banners.push(props.message); return null; };
  try {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<VerificationScreen />); });
    await act(async () => { await browserLink(tree)[0].props.onPress(); });
    expect(banners.length).toBeGreaterThan(0);
    expect(banners.some(m => String(m).includes('verify.didit.me'))).toBe(false);
    await act(async () => tree.unmount());
  } finally {
    banner.InlineBanner = original;
    open.mockRestore();
  }
});

it('keeps a failed redirect sync quiet and refreshes instead', async () => {
  mockSyncSession.mockReset().mockResolvedValue({data: {syncDiditVerificationSession: {success: false, error: 'Didit session does not match'}}});
  mockRefetch.mockClear();
  mockRouteParams = {verificationSessionId: 'kyb-under-personal'};
  const banners: any[] = [];
  const banner = jest.requireMock('../../components/common/InlineBanner');
  const original = banner.InlineBanner;
  banner.InlineBanner = (props: any) => { banners.push(props.message); return null; };
  try {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<VerificationScreen />); });
    expect(mockSyncSession).toHaveBeenCalledTimes(1);
    expect(mockRefetch).toHaveBeenCalled();
    expect(banners).toHaveLength(0);
    await act(async () => tree.unmount());
  } finally {
    banner.InlineBanner = original;
  }
});

it('keeps the browser fallback on a document under review, beside "¿Te equivocaste?"', async () => {
  mockDocuments = [{id: '1', documentType: 'national_id', issuingCountry: 'PY', status: 'pending',
    isAdditional: false, localCountries: [], rejectedReason: null}];
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(browserLink(tree)).toHaveLength(1);
  await act(async () => tree.unmount());
});

it('offers the browser fallback on an expired country document', async () => {
  mockDocuments = [{id: '1', documentType: 'national_id', issuingCountry: 'PY', status: 'expired',
    isAdditional: false, localCountries: [], rejectedReason: null}];
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  expect(browserLink(tree)).toHaveLength(1);
  await act(async () => tree.unmount());
});

describe('a document a reviewer sent back', () => {
  const pendingDoc = {id: '7', documentType: 'national_id', issuingCountry: 'PY', status: 'pending',
    isAdditional: false, localCountries: []};
  const render = async () => {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<VerificationScreen />); });
    return tree;
  };
  const texts = (tree: renderer.ReactTestRenderer) => tree.root.findAllByType(Text).map(n => n.props.children);

  it('asks for the step instead of saying it is under review', async () => {
    mockDocuments = [pendingDoc];
    mockActions = [{id: '7', actionRequired: true, actionDetail: 'Repite la selfie.'}];
    const tree = await render();
    expect(texts(tree)).toContain('Repite la selfie.');
    expect(texts(tree)).toContain('Falta un paso');
    expect(texts(tree)).not.toContain('Estamos revisando este documento. Te avisaremos apenas termine.');
    await act(async () => tree.unmount());
  });

  it('continues the same session in the browser', async () => {
    mockDocuments = [pendingDoc];
    mockActions = [{id: '7', actionRequired: true, actionDetail: 'Repite la selfie.'}];
    mockCreateSession.mockClear();
    mockResume.mockResolvedValue({data: {resumeDiditVerification: {success: true, sessionUrl: 'https://verify.didit.me/session/abc123'}}});
    const openURL = jest.spyOn(Linking, 'openURL').mockResolvedValue(true as any);
    const tree = await render();
    const button = tree.root.findByProps({title: 'Continuar verificación'});
    await act(async () => { await button.props.onPress(); });
    expect(mockResume).toHaveBeenCalledWith({variables: {verificationId: '7'}});
    expect(openURL).toHaveBeenCalledWith('https://verify.didit.me/session/abc123');
    expect(mockCreateSession).not.toHaveBeenCalled();
    openURL.mockRestore();
    await act(async () => tree.unmount());
  });

  it('stays under review on a server without the new fields', async () => {
    mockDocuments = [pendingDoc];
    const tree = await render();
    expect(texts(tree)).toContain('Estamos revisando este documento. Te avisaremos apenas termine.');
    await act(async () => tree.unmount());
  });
});

// Both ways into a first verification: the document card, and the button shown
// when the server doesn't send the documents list.
describe.each([
  ['document card', [], (n: renderer.ReactTestInstance) => (n.type as any) === TouchableOpacity
    && n.findAll(t => t.props.children === 'Documento de identidad o pasaporte').length > 0],
  ['fallback button', null, (n: renderer.ReactTestInstance) => (n.type as any) === 'Button' && n.props.title === 'Verificar con Didit'],
] as [string, any, (n: renderer.ReactTestInstance) => boolean][])('from the %s', (_entry, documents, isStart) => {
  it.each([
    ['stays', true, false, 1, 'cancelled'],
    ['leaves', false, false, 0, 'failed'],
    ['leaves and comes back', true, 'blur', 0, 'failed'],
    ['is still swiping back', true, 'closing', 0, 'failed'],
    ['starts swiping back, then cancels', true, 'swipe cancelled', 0, 'failed'],
    ['is unmounted without a blur', true, 'unmount', 0, 'failed'],
  ] as const)('opens Didit for a personal session only if the user stays on the screen (%s)', async (_case, focused, leave, launches, ending) => {
    mockPersonalStatus = null;
    mockDocuments = documents;
    // Like the real service: marks the launch, then the user cancels.
    (startDiditVerification as jest.Mock).mockReset().mockImplementation(async (_token: string, onLaunch?: () => void) => {
      onLaunch?.();
      return {type: 'cancelled'};
    });
    let createSession!: (value: any) => void;
    mockCreateSession.mockReset().mockReturnValue(new Promise(resolve => { createSession = resolve; }));
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<VerificationScreen />); });
    let press!: Promise<void>;
    const start = tree.root.findAll(isStart);
    expect(start).toHaveLength(1);
    await act(async () => { press = start[0].props.onPress(); });
    // The user leaves (or stays) while the session is being created.
    if (leave === 'blur') act(() => mockNavListeners.blur());
    if (leave === 'closing' || leave === 'swipe cancelled') act(() => mockNavListeners.transitionStart({data: {closing: true}}));
    // Back again, or the swipe was cancelled (iOS then sends only gestureCancel): neither revives the press.
    if (leave === 'blur') act(() => { mockNavListeners.focus?.(); mockNavListeners.transitionStart({data: {closing: false}}); });
    if (leave === 'swipe cancelled') act(() => mockNavListeners.gestureCancel?.());
    if (leave === 'unmount') act(() => tree.unmount());
    mockFocused = focused;
    await act(async () => {
      createSession({data: {createDiditVerificationSession: {success: true,
        session: {sessionId: 'kyc-1', sessionToken: 'token-1'}}}});
      await press;
    });
    expect(startDiditVerification).toHaveBeenCalledTimes(launches);
    // With the session's token (not its id) and the report's launch mark.
    if (launches) expect(startDiditVerification).toHaveBeenCalledWith('token-1', mockReportLaunched);
    // A start abandoned before launch still ends its report.
    expect(mockReportLaunched).toHaveBeenCalledTimes(launches);
    expect(mockReportEnd.mock.calls).toEqual([[ending]]);
    if (leave !== 'unmount') await act(async () => tree.unmount());
  });
});

it('counts unmounts in a layout effect, whose cleanup runs during the unmount commit', () => {
  // A passive effect's cleanup can run after a pending session resolves; the
  // test renderer flushes both kinds alike, so the choice is checked at source.
  const source: string = require('fs').readFileSync(require('path').join(__dirname, '..', '..', 'hooks', 'useStayedOnScreen.ts'), 'utf8');
  expect(source.replace(/\s+/g, ' ')).toMatch(/React\.useLayoutEffect\(\(\) => \{ const left = .*return \(\) => \{ offBlur\(\); offTransition\(\); left\(\); \}; \}, \[navigation\]\);/);
});

it('opens Didit on a new press after a start abandoned by leaving and coming back', async () => {
  mockPersonalStatus = null;
  mockDocuments = null;
  (startDiditVerification as jest.Mock).mockResolvedValue({type: 'cancelled'});
  const session = {data: {createDiditVerificationSession: {success: true, session: {sessionId: 'kyc-1', sessionToken: 'token-1'}}}};
  let createSession!: (value: any) => void;
  mockCreateSession.mockReset()
    .mockReturnValueOnce(new Promise(resolve => { createSession = resolve; }))
    .mockResolvedValue(session);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<VerificationScreen />); });
  const press = () => tree.root.findAll(n => (n.type as any) === 'Button' && n.props.title === 'Verificar con Didit')[0].props.onPress();
  let first!: Promise<void>;
  await act(async () => { first = press(); });
  act(() => mockNavListeners.blur());
  await act(async () => { createSession(session); await first; });
  expect(startDiditVerification).not.toHaveBeenCalled();
  // Back on the screen, the user presses again: this start opens Didit.
  await act(async () => { await press(); });
  expect(startDiditVerification).toHaveBeenCalledTimes(1);
  await act(async () => tree.unmount());
});

describe('a personal verification result', () => {
  const launch = async (native: any) => {
    mockPersonalStatus = null;
    mockDocuments = null;
    (startDiditVerification as jest.Mock).mockResolvedValue(native);
    mockCreateSession.mockReset().mockResolvedValue({data: {createDiditVerificationSession: {success: true,
      session: {sessionId: 'kyc-created', sessionToken: 'token-1'}}}});
    mockSyncSession.mockReset().mockResolvedValue({data: {syncDiditVerificationSession: {success: true, verificationStatus: 'In Review'}}});
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<VerificationScreen />); });
    const start = tree.root.findAll(n => (n.type as any) === 'Button' && n.props.title === 'Verificar con Didit');
    await act(async () => { await start[0].props.onPress(); });
    return tree;
  };

  it('syncs the session Didit returns when it completes', async () => {
    const tree = await launch({type: 'completed', sessionId: 'kyc-returned', status: 'Pending'});
    expect(mockSyncSession).toHaveBeenCalledWith({variables: {sessionId: 'kyc-returned'}});
    expect(mockReportEnd).toHaveBeenCalledWith('completed');
    await act(async () => tree.unmount());
  });

  it('shows Didit\'s Spanish message and syncs nothing when it fails', async () => {
    const native = {type: 'failed', errorType: 'retryBlocked', errorMessage: 'Retry blocked'};
    const tree = await launch(native);
    expect(mockSyncSession).not.toHaveBeenCalled();
    expect(mockReportEnd).toHaveBeenCalledWith('failed');
    const expected = jest.requireActual('../../services/diditService').getDiditErrorMessage(native);
    expect(expected).toBeTruthy();
    expect(tree.root.findAll(n => n.props.variant === 'error' && n.props.message === expected).length).toBeGreaterThan(0);
    await act(async () => tree.unmount());
  });
});
