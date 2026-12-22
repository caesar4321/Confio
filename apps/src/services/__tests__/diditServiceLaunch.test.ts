// How each platform starts Didit. iOS (old architecture) can only reach the
// method our patch-package patch exports; Android goes through the real JS
// wrapper, with TurboModuleRegistry.getEnforcing faked. That stands in for
// React Native's own lookup (the old-architecture NativeModules fallback);
// that MainApplication.kt registers the package is checked separately below.

const fs = require('fs');
const os = require('os');
const path = require('path');
const {execFileSync} = require('child_process');
const {env} = require('process');

export {}; // a module, so these names stay local to this file

const APP_ROOT: string = path.resolve(__dirname, '../../..');
const WRAPPER = '@didit-protocol/sdk-react-native';

type Service = typeof import('../diditService');

function loadService(platform: 'ios' | 'android', reactNative: Record<string, unknown>): Service {
  let service: Service;
  jest.isolateModules(() => {
    jest.doMock('react-native', () => ({Platform: {OS: platform}, Linking: {}, NativeModules: {}, ...reactNative}));
    service = require('../diditService');
  });
  return service!;
}

afterEach(() => {
  jest.resetModules();
  jest.dontMock('react-native');
});

describe('iOS', () => {
  it('calls the patched bridge method with the token and a null config', async () => {
    const startVerification = jest.fn().mockResolvedValue({type: 'completed', sessionId: 's-1'});
    const nativeModule = {startVerification};
    const onLaunch = jest.fn();
    const {startDiditVerification} = loadService('ios', {NativeModules: {SdkReactNative: nativeModule}});

    await expect(startDiditVerification('  tok-1  ', onLaunch)).resolves.toEqual({type: 'completed', sessionId: 's-1'});
    expect(startVerification).toHaveBeenCalledWith('tok-1', null);
    expect(startVerification.mock.contexts[0]).toBe(nativeModule);
    expect(onLaunch).toHaveBeenCalledTimes(1);
  });

  it('fails before launch when the bridge method is missing', async () => {
    const onLaunch = jest.fn();
    const {startDiditVerification} = loadService('ios', {NativeModules: {SdkReactNative: {}}});

    await expect(startDiditVerification('tok-1', onLaunch)).rejects.toThrow('Didit SDK is not installed in the iOS app build.');
    expect(onLaunch).not.toHaveBeenCalled();
  });
});

describe('Android, through the real wrapper', () => {
  function withNative(startVerification: jest.Mock) {
    const native = {startVerification};
    const getEnforcing = jest.fn((name: string) => {
      if (name !== 'SdkReactNative') throw new Error(`unexpected module ${name}`);
      return native;
    });
    return loadService('android', {TurboModuleRegistry: {getEnforcing}});
  }

  it('starts with the token and an empty config and reads the completed session', async () => {
    const start = jest.fn().mockResolvedValue({type: 'completed', sessionId: 's-2', status: 'Approved'});
    const service = withNative(start);
    const onLaunch = jest.fn();

    const result = await service.startDiditVerification({sessionToken: 'tok-2'}, onLaunch);

    expect(start).toHaveBeenCalledWith('tok-2', {});
    expect(onLaunch).toHaveBeenCalledTimes(1);
    expect(result.type).toBe('completed');
    expect(service.getDiditResultSessionId(result)).toBe('s-2');
  });

  it('fails before launch when the native module is not registered', async () => {
    const getEnforcing = jest.fn(() => {
      throw new Error("TurboModuleRegistry.getEnforcing(...): 'SdkReactNative' could not be found.");
    });
    const service = loadService('android', {TurboModuleRegistry: {getEnforcing}});
    const onLaunch = jest.fn();

    await expect(service.startDiditVerification('tok-0', onLaunch)).rejects.toThrow('Didit SDK is not installed in the mobile app build.');
    expect(onLaunch).not.toHaveBeenCalled();
  });

  it('reports a cancel as cancelled', async () => {
    const service = withNative(jest.fn().mockResolvedValue({type: 'cancelled'}));

    const result = await service.startDiditVerification('tok-3');

    expect(result.type).toBe('cancelled');
    expect(service.getDiditResultSessionId(result, 'created-3')).toBe('created-3');
  });

  it.each([
    ['networkError', /conexión a internet/],
    ['sessionExpired', /expiró/],
    ['cameraAccessDenied', /cámara/],
    ['retryBlocked', /máximo de intentos/],
  ])('explains %s in Spanish', async (errorType, message) => {
    const service = withNative(
      jest.fn().mockResolvedValue({type: 'failed', errorType, errorMessage: 'x'}),
    );

    const result = await service.startDiditVerification('tok-4');

    expect(result.type).toBe('failed');
    expect(service.getDiditErrorMessage(result)).toMatch(message);
  });
});

describe('Android: one verification at a time', () => {
  const androidWith = (start: jest.Mock) =>
    loadService('android', {TurboModuleRegistry: {getEnforcing: () => ({startVerification: start})}});

  it('refuses a start made from inside the first start\'s launch callback', async () => {
    let settle!: (value: unknown) => void;
    const start = jest.fn().mockImplementationOnce(() => new Promise(resolve => { settle = resolve; }));
    const service = androidWith(start);
    let reentrant!: Promise<unknown>;

    const first = service.startDiditVerification('tok-a', () => {
      reentrant = service.startDiditVerification('tok-b');
    });
    await expect(reentrant).rejects.toThrow('Ya hay una verificación abierta');
    expect(start).toHaveBeenCalledTimes(1);
    expect(start.mock.calls[0][0]).toBe('tok-a');

    settle({type: 'cancelled'});
    await expect(first).resolves.toMatchObject({type: 'cancelled'});
  });

  it.each([
    ['a different token', 'tok-b'],
    ['the same token', 'tok-a'],
  ])('refuses %s before launching it, and allows a start after the first settles', async (_label, secondToken) => {
    let settle!: (value: unknown) => void;
    const start = jest.fn()
      .mockImplementationOnce(() => new Promise(resolve => { settle = resolve; }))
      .mockResolvedValue({type: 'cancelled'});
    const service = androidWith(start);
    const firstLaunch = jest.fn();
    const secondLaunch = jest.fn();

    const first = service.startDiditVerification('tok-a', firstLaunch);
    await expect(service.startDiditVerification(secondToken, secondLaunch)).rejects.toThrow(/Ya hay una verificación abierta/);
    expect(secondLaunch).not.toHaveBeenCalled();
    expect(start).toHaveBeenCalledTimes(1);

    settle({type: 'cancelled'});
    await expect(first).resolves.toMatchObject({type: 'cancelled'});
    await expect(service.startDiditVerification('tok-c')).resolves.toMatchObject({type: 'cancelled'});
    expect(firstLaunch).toHaveBeenCalledTimes(1);
  });

  it('allows a new start after the first one throws', async () => {
    const service = androidWith(jest.fn()
      .mockRejectedValueOnce(new Error('native boom'))
      .mockResolvedValue({type: 'cancelled'}));

    await expect(service.startDiditVerification('tok-a')).rejects.toThrow('native boom');
    await expect(service.startDiditVerification('tok-b')).resolves.toMatchObject({type: 'cancelled'});
  });

  it('allows a new start after the launch callback throws', async () => {
    const start = jest.fn().mockResolvedValue({type: 'cancelled'});
    const service = androidWith(start);

    await expect(service.startDiditVerification('tok-a', () => { throw new Error('report boom'); }))
      .rejects.toThrow('report boom');
    await expect(service.startDiditVerification('tok-b')).resolves.toMatchObject({type: 'cancelled'});
  });
});

describe('iOS: a new start is never blocked', () => {
  const iosWith = (start: jest.Mock) =>
    loadService('ios', {NativeModules: {SdkReactNative: {startVerification: start}}});

  it('lets a second start through while the first is still open, so the bridge can clear a stuck screen', async () => {
    // As the bridge does: the stalled first start settles, as cancelled, when the second replaces it.
    let settleReplaced!: (value: unknown) => void;
    const start = jest.fn()
      .mockImplementationOnce(() => new Promise(resolve => { settleReplaced = resolve; }))
      .mockImplementationOnce(async () => {
        settleReplaced({type: 'cancelled'});
        return {type: 'completed', sessionId: 's-b'};
      });
    const service = iosWith(start);
    const secondLaunch = jest.fn();

    const first = service.startDiditVerification('tok-a');
    await expect(service.startDiditVerification('tok-b', secondLaunch)).resolves.toEqual({type: 'completed', sessionId: 's-b'});
    await expect(first).resolves.toEqual({type: 'cancelled'});
    expect(secondLaunch).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledTimes(2);
  });

  it('hands each caller exactly what the bridge returns for it, even when starts overlap', async () => {
    let finishFirst!: (value: unknown) => void;
    const start = jest.fn()
      .mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve; }))
      .mockResolvedValue({type: 'completed', sessionId: 's-b'});
    const service = iosWith(start);

    const first = service.startDiditVerification('tok-a');
    await expect(service.startDiditVerification('tok-b')).resolves.toEqual({type: 'completed', sessionId: 's-b'});
    finishFirst({type: 'completed', sessionId: 's-a'}); // a result the bridge delivers late
    await expect(first).resolves.toEqual({type: 'completed', sessionId: 's-a'});
  });

  it('leaves a finished start alone when the next one begins', async () => {
    const start = jest.fn()
      .mockResolvedValueOnce({type: 'completed', sessionId: 's-a'})
      .mockResolvedValueOnce({type: 'completed', sessionId: 's-b'});
    const service = iosWith(start);

    await expect(service.startDiditVerification('tok-a')).resolves.toEqual({type: 'completed', sessionId: 's-a'});
    await expect(service.startDiditVerification('tok-b')).resolves.toEqual({type: 'completed', sessionId: 's-b'});
  });

  it('passes a native rejection through', async () => {
    const service = iosWith(jest.fn().mockRejectedValue(new Error('bridge boom')));

    await expect(service.startDiditVerification('tok-a')).rejects.toThrow('bridge boom');
  });
});

// Didit shows the biometric consent screen (BIPA/CUBI/HB 24-1130) only from
// native 4.10.0; a downgrade below it would drop the screen without any error.
describe('native Didit SDK version', () => {
  // Stable releases only: a prerelease (4.16.2-beta.1) never meets the floor.
  const atLeast = (version: string, min: number[]) => {
    if (!/^\d+(\.\d+)*$/.test(version)) return false;
    const parts = version.split('.').map(Number);
    for (let i = 0; i < min.length; i++) {
      if ((parts[i] ?? 0) !== min[i]) return (parts[i] ?? 0) > min[i];
    }
    return true;
  };

  it.each([
    ['4.10.0', true],
    ['4.16.2', true],
    ['5.0.0', true],
    ['4.9.9', false],
    ['3.99.0', false],
    ['4.16.2-beta.1', false],
    ['4.10.0-rc.1', false],
  ])('treats %s as %s against the 4.10.0 floor', (version, expected) => {
    expect(atLeast(version, [4, 10, 0])).toBe(expected);
  });

  it('is at least 4.10.0 on both platforms, as pinned by the wrapper', () => {
    const pins = JSON.parse(
      fs.readFileSync(path.join(APP_ROOT, 'node_modules', WRAPPER, 'package.json'), 'utf8'),
    ).diditNativeSdkVersions;
    expect(atLeast(pins.ios, [4, 10, 0])).toBe(true);
    expect(atLeast(pins.android, [4, 10, 0])).toBe(true);
    // One native release on both platforms: the Android guard and the iOS
    // lockfile each enforce their own pin, so parity is checked here.
    expect(pins.android).toBe(pins.ios);
  });

  it('is the Core variant, at exactly the wrapper\'s pin, in the iOS lockfile', () => {
    const podfile: string = fs.readFileSync(path.join(APP_ROOT, 'ios', 'Podfile'), 'utf8');
    // All three overrides, set before use_native_modules! loads the wrapper's
    // podspec, so an environment variable can't add a second SDK copy.
    const loadsModules = podfile.search(/^\s*config = use_native_modules!/m);
    expect(loadsModules).toBeGreaterThan(0);
    for (const setting of [/^\$DiditSdkIosVariant = 'core'$/m, /^\$DiditSdkIosLocationEnabled = false$/m,
      /^\$DiditSdkIosLinkage = 'cocoapods'$/m]) {
      const at = podfile.search(setting);
      expect(at).toBeGreaterThanOrEqual(0);
      expect(at).toBeLessThan(loadsModules);
    }
    const pin: string = JSON.parse(
      fs.readFileSync(path.join(APP_ROOT, 'node_modules', WRAPPER, 'package.json'), 'utf8'),
    ).diditNativeSdkVersions.ios;
    const lock: string = fs.readFileSync(path.join(APP_ROOT, 'ios', 'Podfile.lock'), 'utf8');
    const pods = [...lock.matchAll(/^ {2}- DiditSDK\/(\S+) \((\S+)\)$/gm)];
    expect(pods.map(m => [m[1], m[2]])).toEqual([['Core', pin]]);
    expect(atLeast(pin, [4, 10, 0])).toBe(true);
  });
});

describe('Android manual linking', () => {
  it('registers the Didit package in MainApplication.kt', () => {
    const main: string = fs.readFileSync(
      path.join(APP_ROOT, 'android/app/src/main/java/com/Confio/Confio/MainApplication.kt'), 'utf8');
    expect(main).toMatch(/^import com\.sdkreactnative\.SdkReactNativePackage$/m);
    expect(main).toMatch(/^\s+add\(SdkReactNativePackage\(\)\)$/m);
  });

  it('includes, depends on and keeps autolinking off for the wrapper', () => {
    const settings: string = fs.readFileSync(path.join(APP_ROOT, 'android/settings.gradle'), 'utf8');
    expect(settings).toMatch(/^include ':didit-sdk-react-native'$/m);
    expect(settings).toContain("project(':didit-sdk-react-native').projectDir = new File(rootProject.projectDir, '../node_modules/@didit-protocol/sdk-react-native/android')");
    const app: string = fs.readFileSync(path.join(APP_ROOT, 'android/app/build.gradle'), 'utf8');
    expect(app).toMatch(/^\s+implementation\(project\(':didit-sdk-react-native'\)\) \{$/m);
    expect(app).toContain("exclude group: 'me.didit', module: 'didit-sdk-wallet'");
    // Autolinking on as well would register the package twice.
    const config = require(path.join(APP_ROOT, 'react-native.config.js'));
    expect(config.dependencies['@didit-protocol/sdk-react-native'].platforms.android).toBeNull();
  });

  it('creates the module eagerly, so module order is runtime order', () => {
    const pkg: string = fs.readFileSync(path.join(APP_ROOT,
      'node_modules/@didit-protocol/sdk-react-native/android/src/main/java/com/sdkreactnative/SdkReactNativePackage.kt'), 'utf8');
    expect(pkg.replace(/\/\/[^\n]*/g, '').replace(/\s+/g, ' '))
      .toContain('ReactModuleInfo( SdkReactNativeModule.NAME, SdkReactNativeModule.NAME, false, true, false, true )');
  });

  it('returns the module under the name JS looks up', () => {
    const wrapper = path.join(APP_ROOT, 'node_modules/@didit-protocol/sdk-react-native');
    const kotlin = (file: string): string => fs.readFileSync(
      path.join(wrapper, 'android/src/main/java/com/sdkreactnative', file), 'utf8').replace(/\s+/g, ' ');
    expect(kotlin('SdkReactNativePackage.kt')).toContain('return if (name == SdkReactNativeModule.NAME) { SdkReactNativeModule(reactContext) } else { null }');
    expect(kotlin('SdkReactNativeModule.kt')).toContain('const val NAME = NativeSdkReactNativeSpec.NAME');
    // Codegen takes the spec's NAME from this lookup.
    expect(fs.readFileSync(path.join(wrapper, 'src/NativeSdkReactNative.ts'), 'utf8')).toMatch(/getEnforcing<Spec>\(\s*'SdkReactNative'\s*\)/);
  });
});

// The fixes our patch makes to Didit's native bridges (beyond the iOS
// old-architecture entry point), checked on the installed, patched sources.
describe('native bridge fixes', () => {
  const installedRoot: string = path.join(APP_ROOT, 'node_modules', WRAPPER);

  it('iOS settles a replaced, unclaimed start as cancelled and leaves a claimed one alone', () => {
    const swift: string = fs.readFileSync(path.join(installedRoot, 'ios', 'DiditSdkBridge.swift'), 'utf8');
    const settle = swift.match(/private func settleReplacedPresentation\(\) \{[\s\S]*?\n {4}\}/);
    expect(settle).not.toBeNull();
    // The open completion is taken before it is cleared, then settled once as cancelled.
    expect(settle![0].replace(/\s+/g, ' ')).toBe('private func settleReplacedPresentation() { let replaced = pendingCompletion pendingCompletion = nil guard !hasDeliveredResult, let replaced = replaced else { return } hasDeliveredResult = true replaced(["type": "cancelled"]) }');
    const flat = swift.replace(/\/\/[^\n]*/g, '').replace(/\s+/g, ' ');
    // Settled before the generation moves on; the new completion is pending at once.
    expect(flat).toContain('let generation = beginPresentation() pendingCompletion = completion');
    // A replacement presents only after the dismissal in flight is over, and only if still current.
    expect(flat).toContain('if let stale = stale { dismissHost(stale, then: present) } else if dismissingHost != nil { afterDismissal.append(present) } else { present() }');
    // One dismissal at a time: a repeat request joins it, another host waits for it.
    expect(flat).toContain('if current === host { afterDismissal.append(continuation) } else { afterDismissal.append { [weak self] in self?.dismissHost(host, then: continuation) } } return');
    // A first request for a host starts its dismissal (with a fresh attempt count).
    expect(flat).toContain('dismissingHost = host afterDismissal.append(continuation) dismissalAttempts = 0 requestDismissal(host) }');
    // Each request is finished once, by UIKit's completion or by its timeout.
    expect(flat).toContain('dismissalToken += 1 let token = dismissalToken if mayDismiss(host), Self.dismissFromPresenter(host, completion: { [weak self] in self?.finishDismissal(token, confirmed: true) }) { dismissalAttempts += 1 } DispatchQueue.main.asyncAfter(deadline: .now() + Self.dismissalTimeout) { [weak self] in self?.finishDismissal(token, confirmed: false) }');
    expect(flat).toContain('private static let dismissalTimeout: TimeInterval = 2 private static let maxDismissalAttempts = 3');
    // A timeout with the host still attached asks again; once attempts run out
    // the host is kept for the next start to dismiss, never dropped on screen.
    expect(flat).toContain('guard let host = dismissingHost, dismissalToken == token else { return } if host.presentingViewController != nil && mayDismiss(host) { if confirmed { return } if dismissalAttempts < Self.maxDismissalAttempts { requestDismissal(host) return } leftoverHost = host');
    expect(flat).toContain('} let waiting = afterDismissal afterDismissal = [] dismissingHost = nil waiting.forEach { $0() }');
    expect(flat).toContain('let stale = hostingController ?? leftoverHost ?? takeOverAttachedHost() hostingController = nil leftoverHost = nil');
    // A leftover host is retried on its own, with no user start needed.
    expect(flat).toContain('leftoverHost = host DispatchQueue.main.asyncAfter(deadline: .now() + Self.dismissalTimeout) { [weak self] in self?.retryLeftoverDismissal(host) }');
    expect(flat).toContain('private func retryLeftoverDismissal(_ host: UIViewController) { guard leftoverHost === host, dismissingHost == nil else { return } guard host.presentingViewController != nil, mayDismiss(host) else { leftoverHost = nil return } leftoverHost = nil dismissHost(host) {} }');
    // Nothing is presented over a leftover host: the start fails and the next one retries the dismissal.
    expect(flat).toContain('if leftoverHost != nil || !Self.attachedHosts().isEmpty { failPresentation( generation: generation, message: "The previous verification screen is still open.", completion: completion ) return } guard let rootVC = Self.findRootViewController()');
    // A native result is claimed the moment it arrives, so a later replacement
    // can't also settle it as cancelled.
    expect(flat).toContain('guard claimResultDelivery(for: generation) else { return } tearDownThenResolve( generation: generation, result: Self.mapVerificationResult(result), completion: completion )');
    expect(flat).toContain('guard let self = self, self.isStillCurrent(generation) else { return } self.presentHost(');
    // The SDK flow starts only for the current presentation.
    expect(flat).toContain('rootVC.present(hostingVC, animated: false) { [weak self] in guard let self = self, self.isStillCurrent(generation), self.ownsHost(hostingVC) else { return } startAction() }');
    // A refused presentation settles as failed instead of hanging.
    expect(flat).toContain('if hostingVC.presentingViewController == nil { if hostingController === hostingVC { hostingController = nil } failPresentation( generation: generation, message: "The verification screen could not be presented.", completion: completion ) }');
    expect(flat).toContain('private func failPresentation( generation: Int, message: String, completion: @escaping @Sendable (NSDictionary) -> Void ) { guard claimResultDelivery(for: generation) else { return } let error: NSDictionary = [ "type": "failed", "errorType": "unknown", "errorMessage": message ] completion(error) }');
    // The native result fields (the service reads type, sessionId and errorType; never the English errorMessage).
    expect(flat).toContain('.diditVerification { result in onResult(result) }'); // Didit's result reaches the bridge
    expect(flat).toContain('case .completed(let session): return [ "type": "completed", "sessionId": session.sessionId, "status": statusString(session.status) ]');
    expect(flat).toContain('case .cancelled(let session): let dict = NSMutableDictionary() dict["type"] = "cancelled" if let session = session { dict["sessionId"] = session.sessionId');
    expect(flat).toContain('case .failed(let error, let session): let dict = NSMutableDictionary() dict["type"] = "failed" dict["errorType"] = mapErrorType(error) dict["errorMessage"] = error.localizedDescription if let session = session { dict["sessionId"] = session.sessionId');
    // Didit's retry-blocked error reaches JS by name, for its own Spanish message.
    expect(flat).toContain('case .retryBlocked: return "retryBlocked"');
    // So do the other errors the service explains in Spanish.
    expect(flat).toContain('case .sessionExpired: return "sessionExpired" case .networkError: return "networkError" case .cameraAccessDenied: return "cameraAccessDenied"');
    // A presentation's result callback carries that presentation's own generation.
    expect(flat).toContain('let bridgeView = DiditBridgeView( onResult: { [weak self] result in self?.deliverResult(result, generation: generation, completion: completion) } )');
    // Hosts are owned process-wide from presentation on, so a bridge created by
    // a reload sees (and takes over) a host the old one left, before or after
    // the old one's invalidation; invalidation abandons all hosts it still owns
    // to one static loop that dismisses unowned hosts until they detach.
    expect(flat).toContain('private static let hostOwners = NSMapTable<UIViewController, DiditSdkBridge>.weakToWeakObjects()');
    expect(flat).toContain('self.hostingController = hostingVC Self.hostOwners.setObject(self, forKey: hostingVC)');
    expect(flat).toContain('let stale = hostingController ?? leftoverHost ?? takeOverAttachedHost()');
    expect(flat).toContain('if leftoverHost != nil || !Self.attachedHosts().isEmpty { failPresentation(');
    // Taking a host over retires its old owner (a runtime being replaced).
    expect(flat).toContain('private func takeOverAttachedHost() -> UIViewController? { guard let host = Self.attachedHosts().first(where: { !ownsHost($0) }) else { return nil } let previousOwner = Self.hostOwners.object(forKey: host) Self.hostOwners.setObject(self, forKey: host) previousOwner?.retire() return host }');
    expect(flat).toContain('guard let self = self, self.isStillCurrent(generation), self.ownsHost(hostingVC) else { return } startAction()');
    // A retired bridge (invalidated, or replaced by a takeover) ends every
    // presentation, current or queued, starts nothing new and dismisses nothing.
    // The JS token reaches Didit's token overload unchanged.
    expect(flat).toContain('public func startVerification( token: String, config: NSDictionary?, completion: @escaping @Sendable (NSDictionary) -> Void ) { let parsed = ParsedConfig(config) DispatchQueue.main.async { [weak self] in guard let self = self else { return } self.presentVerification(completion: completion) { MainActor.assumeIsolated { DiditSdk.shared.startVerification( token: token, configuration: parsed.toConfiguration() ) } } } }');
    // Only the newest bridge (a reload creates one) presents; an older one
    // retires on its next start instead of taking a newer bridge's host.
    expect(flat).toContain('public override init() { Self.newestSerial += 1 serial = Self.newestSerial super.init() }');
    expect(flat).toContain('settleReplacedPresentation() retireIfSuperseded() guard !isRetired else {');
    expect(flat).toContain('private func retireIfSuperseded() { if serial != Self.newestSerial && !isRetired { retire() } }');
    // Both deferred steps (a queued presentation, UIKit's presentation
    // completion that starts Didit) recheck that the bridge is still newest.
    expect(flat).toContain('private func isStillCurrent(_ generation: Int) -> Bool { retireIfSuperseded() return !isRetired && presentationGeneration == generation }');
    expect(flat).toContain('let present: () -> Void = { [weak self] in guard let self = self, self.isStillCurrent(generation) else { return } self.presentHost(');
    expect(flat).toContain('private func retire() { isRetired = true settleReplacedPresentation() presentationGeneration += 1 Self.dismissAbandonedHosts() }');
    expect(flat).toContain('private func mayDismiss(_ host: UIViewController) -> Bool { !isRetired && ownsHost(host) }');
    expect(flat).toContain('guard !isRetired else { completion([ "type": "failed", "errorType": "unknown", "errorMessage": "Another verification started." ]) return } let generation = beginPresentation()');
    expect(flat).toContain('public func invalidate() { DispatchQueue.main.async { self.retire() self.afterDismissal = [] self.hostingController = nil self.leftoverHost = nil self.dismissingHost = nil } }');
    expect(flat).toContain('private static func dismissAbandonedHosts() { guard !isDismissingAbandoned else { return } isDismissingAbandoned = true abandonedDismissalPass() }');
    expect(flat).toContain('private static func attachedHosts() -> [UIViewController] { (hostOwners.keyEnumerator().allObjects as? [UIViewController] ?? []) .filter { $0.presentingViewController != nil } }');
    expect(flat).toContain('private func ownsHost(_ host: UIViewController) -> Bool { Self.hostOwners.object(forKey: host) === self }');
    // Dismissal requests are rate-limited per host process-wide on a monotonic
    // clock (a retired bridge, the abandoned-host loop and a new bridge don't
    // stack them); one UIKit hasn't completed within the window is presumed
    // dropped and sent again, by design.
    expect(flat).toContain('private static func dismissFromPresenter(_ controller: UIViewController, completion: (() -> Void)? = nil) -> Bool { let now = ProcessInfo.processInfo.systemUptime if let last = lastDismissalRequest.object(forKey: controller)?.doubleValue, now - last < dismissalRequestWindow { return false } lastDismissalRequest.setObject(NSNumber(value: now), forKey: controller) (controller.presentingViewController ?? controller).dismiss(animated: false, completion: completion) return true }');
    expect(flat).toContain('private static let dismissalRequestWindow: TimeInterval = 1.5');
    expect(flat).toContain('private static func abandonedDismissalPass() { let abandoned = attachedHosts().filter { host in guard let owner = hostOwners.object(forKey: host) else { return true } return owner.isRetired } guard !abandoned.isEmpty else { isDismissingAbandoned = false return } abandoned.forEach { dismissFromPresenter($0) } DispatchQueue.main.asyncAfter(deadline: .now() + dismissalTimeout) { abandonedDismissalPass() } }');
    // Only the current presentation claims (a late callback of a replaced one can't
    // take the newer one's slot), and a claimed result stops being pending, so it
    // is never also settled as cancelled.
    // Every presentation gets a new generation, which is what stale callbacks are checked against.
    expect(flat).toContain('func beginPresentation() -> Int { presentationGeneration += 1 hasDeliveredResult = false return presentationGeneration }');
    expect(flat).toContain('private func claimResultDelivery(for generation: Int) -> Bool { guard !hasDeliveredResult, presentationGeneration == generation else { return false } hasDeliveredResult = true pendingCompletion = nil return true }');
    // Within a live bridge (an invalidated one drops its runtime's results), a
    // claimed result always reaches JS, no sooner than 0.3 s after it arrives:
    // directly if a newer start took over before then, otherwise once its host's
    // dismissal is over (UIKit's completion or a timeout found the host detached,
    // or the attempts ran out and the host is left to `retryLeftoverDismissal`;
    // once another bridge took the host over, its next completion or timeout),
    // even if a newer start takes over meanwhile.
    const code = swift.replace(/\/\/[^\n]*/g, '').replace(/\s+/g, ' ');
    const teardown = code.match(/private func tearDownThenResolve\(.*?\n?.*?DispatchQueue\.main\.asyncAfter\(deadline: \.now\(\) \+ 0\.3\) \{(.*?)\} \} private static func findRootViewController/);
    expect(teardown).not.toBeNull();
    expect(teardown![1].trim()).toBe('guard self.presentationGeneration == generation, let host = self.hostingController else { completion(result) return } self.dismissHost(host) { if self.hostingController === host { self.hostingController = nil } completion(result) }');
  });

  it('Android keeps waiting for the recreated host after its Activity is destroyed', () => {
    const kotlin: string = fs.readFileSync(
      path.join(installedRoot, 'android/src/main/java/com/sdkreactnative/SdkReactNativeModule.kt'), 'utf8');
    const listener = kotlin.match(/private fun cancelWhenHostReturnsFirst[\s\S]*?\n {4}\}/);
    expect(listener).not.toBeNull();
    const destroy = listener![0].match(/override fun onHostDestroy\(\) \{([\s\S]*?)\n {12}\}/);
    expect(destroy).not.toBeNull();
    expect(destroy![1]).toContain('hostLeft = true');
    expect(destroy![1]).not.toContain('removeLifecycleEventListener');
  });

  it('Android starts watching the host right before it launches the SDK UI', () => {
    const kotlin: string = fs.readFileSync(
      path.join(installedRoot, 'android/src/main/java/com/sdkreactnative/SdkReactNativeModule.kt'), 'utf8');
    // Line comments dropped before flattening, so a pattern can't skip code as "comment".
    const flat = kotlin.replace(/\/\/[^\n]*/g, '').replace(/\s+/g, ' ');
    // No Activity at call time waits for a host instead of failing at once.
    const launch = flat.match(/private suspend fun awaitReadyAndLaunchUI\(.*?\) \{(.*?) private fun endNativeSession/);
    expect(launch).not.toBeNull();
    expect(launch![1]).not.toContain('activity == null');
    expect(launch![1].trim().startsWith('val TIMEOUT_MS = 30_000L')).toBe(true);
    // Failing before launch also ends the native session (stops its fetch, clears shared state).
    expect(flat).toContain('private fun endNativeSession(outcome: SingleOutcome, message: String) { outcome.resolve( mapVerificationResult( VerificationResult.Failed(error = VerificationError.Unknown(message), session = null) ) ) cancelNativeSessionOf(outcome) }');
    // Only the verification that owns Didit's session ends it; a newer start takes ownership.
    expect(flat).toContain('private fun cancelNativeSessionOf(outcome: SingleOutcome) { if (activeOutcome === outcome) activeOutcome = null if (currentOutcome !== outcome) return currentOutcome = null DiditSdk.cancelVerification() }');
    // Didit's own result releases ownership without ending anything.
    expect(flat.match(/outcome\.resolve\(mapVerificationResult\(result\)\) Handler\(Looper\.getMainLooper\(\)\)\.post \{ releaseNativeSession\(outcome\) \}/g)).toHaveLength(2);
    expect(flat).toContain('private fun releaseNativeSession(outcome: SingleOutcome) { if (activeOutcome === outcome) activeOutcome = null if (currentOutcome === outcome) currentOutcome = null }');
    // Ownership is rechecked once all waits are over, right before launching.
    expect(flat).toContain('} while (reactApplicationContext.lifecycleState != LifecycleState.RESUMED) if (currentOutcome !== outcome) {');
    // Process-wide (in the companion object), so overlapping runtimes see one owner.
    const companion = flat.slice(flat.indexOf('companion object {')).replace(/\/\*\*.*?\*\/ /g, '');
    expect(companion).toMatch(/^companion object \{ private var currentOutcome: Any\? = null private val newestModuleSerial = java\.util\.concurrent\.atomic\.AtomicInteger\(0\) /);
    // Taken on the main thread (inside the Main-dispatched coroutine), like every ownership check.
    expect(flat).toContain('private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)');
    expect(flat.match(/val outcome = SingleOutcome\(promise\) scope\.launch \{ if \(!takeNativeSession\(outcome\)\) return@launch try \{/g)).toHaveLength(2);
    expect(flat.match(/currentOutcome = outcome/g)).toHaveLength(1);
    // A still-owned predecessor's native session ends first, before this start's own SDK start.
    // The JS token reaches Didit's token overload unchanged.
    expect(flat).toContain('override fun startVerification( token: String, config: ReadableMap?, promise: Promise ) {');
    expect(flat).toContain('DiditSdk.startVerification( token = token, configuration = configuration ) { result ->');
    // Only the newest module (a reload creates one) may take Didit's session.
    expect(flat).toContain('private val moduleSerial = newestModuleSerial.incrementAndGet()');
    expect(flat).toContain('private fun takeNativeSession(outcome: SingleOutcome): Boolean { if (moduleSerial != newestModuleSerial.get()) { outcome.resolve( mapVerificationResult( VerificationResult.Failed( error = VerificationError.Unknown("Another verification started."), session = null ) ) ) return false } val previous = currentOutcome if (previous != null && previous !== outcome) { currentOutcome = null (previous as? SingleOutcome)?.resolve( mapVerificationResult( VerificationResult.Failed( error = VerificationError.Unknown("Another verification started."), session = null ) ) ) DiditSdk.cancelVerification() } activeOutcome = outcome currentOutcome = outcome return true }');
    expect(flat.match(/takeNativeSession\(outcome\)\) return@launch try \{ val configuration = parseConfiguration\(config\) DiditSdk\.startVerification\(/g)).toHaveLength(2);
    // Both starts go on to launch the UI once Didit is ready.
    expect(flat.match(/releaseNativeSession\(outcome\) \} \} awaitReadyAndLaunchUI\(outcome\) \} catch \(e: Exception\)/g)).toHaveLength(2);
    // A launch that throws ends the native session too.
    expect(flat.match(/if \(outcome\.claim\(\)\) \{ rejectWithError\(promise, e\) cancelNativeSessionOf\(outcome\) \}/g)).toHaveLength(2);
    // A reloaded runtime's old module stops its work, including its open
    // verification's listener, pending cancel (via claim's cleanup) and native session.
    expect(flat).toContain('override fun invalidate() { scope.cancel() Handler(Looper.getMainLooper()).post { val outcome = activeOutcome ?: return@post activeOutcome = null outcome.claim() cancelNativeSessionOf(outcome) } super.invalidate() }');
    expect(flat).toContain('if (host == null || host.isFinishing || host.isDestroyed) { logDebugError("awaitReadyAndLaunchUI: no Activity to present verification UI") endNativeSession(outcome, "No active Activity available to present verification UI.") return }');
    expect(flat).toContain('endNativeSession(outcome, stateReached.message ?: "SDK entered error state.")');
    expect(flat).toContain('endNativeSession(outcome, "Timed out waiting for verification SDK to become ready.")');
    // Launches only on a host resumed right now, watching it before the launch pauses it.
    expect(flat).toContain('if (stateReached is DiditSdkState.Ready) { do { awaitHostResumed() } while (reactApplicationContext.lifecycleState != LifecycleState.RESUMED) if (currentOutcome !== outcome) { logDebugError("awaitReadyAndLaunchUI: a newer verification owns the SDK") outcome.resolve( mapVerificationResult( VerificationResult.Failed( error = VerificationError.Unknown("Another verification started."), session = null ) ) ) releaseNativeSession(outcome) return } if (moduleSerial != newestModuleSerial.get()) { endNativeSession(outcome, "Another verification started.") return } val host = reactApplicationContext.currentActivity');
    // Readiness is bounded and ends on Ready or Error alike.
    expect(flat).toContain('val TIMEOUT_MS = 30_000L val stateReached = withTimeoutOrNull(TIMEOUT_MS) { DiditSdk.state.first { state -> logDebug("awaitReadyAndLaunchUI: SDK state = ${state::class.simpleName}") state is DiditSdkState.Ready || state is DiditSdkState.Error } }');
    // Only the Activity current at launch, never a stale captured one.
    expect(flat).toContain('val host = reactApplicationContext.currentActivity if (host == null || host.isFinishing || host.isDestroyed) {');
    expect(flat).toContain('private suspend fun awaitReadyAndLaunchUI(outcome: SingleOutcome) {');
    expect(flat).toContain('return } cancelWhenHostReturnsFirst(outcome) logDebug("awaitReadyAndLaunchUI: launching verification UI") DiditSdk.launchVerificationUI(host) return');
    const fn = flat.match(/private fun cancelWhenHostReturnsFirst\(outcome: SingleOutcome\) \{(.*?) private class SingleOutcome/);
    expect(fn).not.toBeNull();
    // Registered before onSettled, which runs at once for an outcome already settled.
    expect(fn![1]).toContain('reactApplicationContext.addLifecycleEventListener(listener) outcome.onSettled { handler.removeCallbacks(cancel) reactApplicationContext.removeLifecycleEventListener(listener) }');
    // The delayed cancel is scheduled only by a host returning without a result,
    // and the listener stays, so leaving again (pause or destroy) withdraws it.
    expect(fn![1]).toMatch(/override fun onHostResume\(\) \{ if \(!hostLeft \|\| reactApplicationContext\.lifecycleState != LifecycleState\.RESUMED\) return logDebug\(.*?\) handler\.removeCallbacks\(cancel\) handler\.postDelayed\(cancel, RESULT_GRACE_MS\) \}/);
    expect(fn![1]).not.toMatch(/onHostResume\(\) \{[^}]*removeLifecycleEventListener/);
    // RN calls onHostResume when a listener joins a resumed host: not a return.
    expect(fn![1]).toContain('private var hostLeft = false');
    expect(fn![1]).toContain('override fun onHostPause() { handler.removeCallbacks(cancel) hostLeft = true }');
    expect(fn![1]).toContain('override fun onHostDestroy() { handler.removeCallbacks(cancel) hostLeft = true }');
  });

  it('Android gives a late result a grace period before settling a resumed host as cancelled', () => {
    const kotlin: string = fs.readFileSync(
      path.join(installedRoot, 'android/src/main/java/com/sdkreactnative/SdkReactNativeModule.kt'), 'utf8');
    const flat = kotlin.replace(/\s+/g, ' ');
    expect(flat).toContain('val cancel = Runnable { cancelNativeSessionOf(outcome) outcome.resolve(mapVerificationResult(VerificationResult.Cancelled(session = null))) }');
    expect(flat).toMatch(/private const val RESULT_GRACE_MS = 2_000L/);
    // The native result fields. Didit's JS wrapper reshapes them (session.sessionId,
    // error.type) before the service reads them; the English errorMessage is never shown.
    expect(flat).toContain('is VerificationResult.Completed -> { map.putString("type", "completed") putSessionData(map, result.session) } is VerificationResult.Cancelled -> { map.putString("type", "cancelled") result.session?.let { putSessionData(map, it) } } is VerificationResult.Failed -> { map.putString("type", "failed") map.putString("errorType", mapErrorType(result.error)) map.putString("errorMessage", result.error.message ?: "An unknown error occurred.") result.session?.let { putSessionData(map, it) } }');
    expect(flat).toContain('private fun putSessionData(map: WritableMap, session: SessionData) { map.putString("sessionId", session.sessionId)');
    // Didit's retry-blocked error reaches JS by name, as on iOS.
    expect(flat).toContain('is VerificationError.RetryBlocked -> "retryBlocked"');
    // So do the other errors the service explains in Spanish.
    expect(flat).toContain('is VerificationError.SessionExpired -> "sessionExpired" is VerificationError.NetworkError -> "networkError" is VerificationError.CameraAccessDenied -> "cameraAccessDenied"');
    // The one settle point: a result that lands first wins, the delayed cancel is then a no-op.
    expect(flat).toContain('fun resolve(value: WritableMap) { if (claim()) promise.resolve(value) }');
    // Settling once also runs the cleanup registered with onSettled (listener, pending cancel).
    expect(flat).toContain('fun claim(): Boolean { if (!settled.compareAndSet(false, true)) return false settledListener?.invoke() settledListener = null return true }');
    expect(flat).toContain('fun onSettled(listener: () -> Unit) { if (settled.get()) listener() else settledListener = listener }');
    // Waiting for a resumed host survives the host's recreation.
    const wait = flat.match(/private suspend fun awaitHostResumed\(\) \{(.*?) private fun parseConfiguration/);
    expect(wait).not.toBeNull();
    expect(wait![1]).toContain('if (reactApplicationContext.lifecycleState == LifecycleState.RESUMED) return');
    expect(wait![1]).toContain('override fun onHostResume() { reactApplicationContext.removeLifecycleEventListener(this) if (continuation.isActive) continuation.resume(Unit) }');
    expect(wait![1]).toContain('reactApplicationContext.addLifecycleEventListener(listener) continuation.invokeOnCancellation { reactApplicationContext.removeLifecycleEventListener(listener) }');
    expect(wait![1]).toContain('override fun onHostDestroy() = Unit');
    expect(wait![1]).not.toContain('continuation.cancel()');
  });
});

// Gradle-level proof that the guard is in the release task graphs (assembleRelease,
// bundleRelease), accepts this app's graph and refuses a bad one:
// scripts/check-didit-guard.sh (slow, so only on request).
const gradleIt = env.DIDIT_GRADLE_GUARD === '1' ? it : it.skip;

describe('Android release guard', () => {
  gradleIt('accepts core and refuses the full variant when Gradle resolves the release classpath (DIDIT_GRADLE_GUARD=1)', () => {
    const out: string = execFileSync('bash', [path.join(APP_ROOT, 'scripts', 'check-didit-guard.sh')], {encoding: 'utf8'});
    expect(out).toContain('OK: the Didit release guard');
  }, 600_000);

  it('is applied by the app build and runs before every release build', () => {
    const appDir = path.join(APP_ROOT, 'android', 'app');
    const build: string = fs.readFileSync(path.join(appDir, 'build.gradle'), 'utf8');
    expect(build).toMatch(/^apply from: file\("didit-guard\.gradle"\)$/m);

    const guard: string = fs.readFileSync(path.join(appDir, 'didit-guard.gradle'), 'utf8');
    expect(guard).toContain('tasks.matching { it.name == "preReleaseBuild" }');
    expect(guard).toContain('configurations.getByName("releaseRuntimeClasspath")');
    // The check itself: walk the resolved release graph, then judge it.
    expect(guard).toContain('visit(resolution.get())');
    expect(guard).toContain('def problem = diditReleaseProblem(didit, diditAndroidPin)');
    expect(guard).toContain('if (problem != null) throw new GradleException("Didit: ${problem}")');
    // Its own self-check covers an accepted release, a downgrade, a prerelease
    // and the wrong variant; Gradle runs it on every configuration.
    for (const kase of ['"didit-sdk-core:4.16.2", "didit-signals:4.16.2"], "4.16.2", true',
      'didit-signals:4.9.0"], "4.9.0", false', 'didit-signals:4.16.2-beta.1"], "4.16.2-beta.1", false',
      'didit-signals:4.15.0"], "4.16.2", false', 'didit-sdk-nfc:4.16.2"], "4.16.2", false']) {
      expect(guard).toContain(kase);
    }
  });
});

describe('iOS bridge patch', () => {
  const declared: string = JSON.parse(fs.readFileSync(path.join(APP_ROOT, 'package.json'), 'utf8')).dependencies[WRAPPER];
  const installedRoot: string = path.join(APP_ROOT, 'node_modules', WRAPPER);
  const patchPath: string = path.join(APP_ROOT, 'patches', `${WRAPPER.replace('/', '+')}+${declared}.patch`);

  it('exists for the declared wrapper version and exports startVerification', () => {
    expect(fs.existsSync(patchPath)).toBe(true);

    const patch: string = fs.readFileSync(patchPath, 'utf8');
    expect(patch).toContain('+RCT_EXPORT_MODULE(SdkReactNative);');
    expect(patch).toMatch(/\+RCT_REMAP_METHOD\(startVerification,/);
    expect(patch).toContain('startVerificationWithToken:token');
  });

  it('is applied to the installed wrapper, which is the declared version', () => {
    const installed = JSON.parse(fs.readFileSync(path.join(installedRoot, 'package.json'), 'utf8')).version;
    expect(installed).toBe(declared);

    const source: string = fs.readFileSync(path.join(installedRoot, 'ios', 'SdkReactNative.mm'), 'utf8');
    expect(source).toContain('RCT_EXPORT_MODULE(SdkReactNative);');
    // Set up on the main thread, where the Swift bridge's creation order is kept.
    expect(source.replace(/\s+/g, ' ')).toContain('+ (BOOL)requiresMainQueueSetup { return YES; }');
    // RN calls invalidate on a runtime reload; it ends the bridge's presentation.
    expect(source.replace(/\s+/g, ' ')).toContain('- (void)invalidate { [_bridge invalidate]; }');
    const header: string = fs.readFileSync(path.join(installedRoot, 'ios', 'SdkReactNative.h'), 'utf8');
    expect(header).toContain('<NativeSdkReactNativeSpec, RCTBridgeModule, RCTInvalidating>');
    // The whole legacy contract diditService relies on: (token, nullable config)
    // forwarded to the Swift bridge, and its result resolving the JS promise.
    const remap = source.match(/RCT_REMAP_METHOD\(startVerification,[\s\S]*?\n\}/);
    expect(remap).not.toBeNull();
    const body = remap![0].replace(/\s+/g, ' ');
    expect(body).toContain('startVerificationLegacy:(NSString *)token config:(NSDictionary * _Nullable)config');
    expect(body).toContain('resolver:(RCTPromiseResolveBlock)resolve rejecter:(RCTPromiseRejectBlock)reject');
    expect(body).toContain('[_bridge startVerificationWithToken:token config:config completion:^(NSDictionary *result) { resolve(result); }];');

    const bridge: string = fs.readFileSync(path.join(installedRoot, 'ios', 'DiditSdkBridge.swift'), 'utf8');
    expect(bridge).toMatch(/func startVerification\(\s*token: String,\s*config: NSDictionary\?,\s*completion:/);
  });

  // Undo the patch on a copy of the installed files: the result must be
  // byte-for-byte the baseline blobs the patch itself records (its `index
  // <baseline>..<patched>` lines, which patch-package takes from a fresh fetch
  // of the package), and the patch must then apply forward with no fuzz. This
  // proves the patch is consistent with its recorded baseline, not that the
  // baseline is npm's: only a clean install (`yarn install`) shows that.
  it('applies cleanly to the pristine package', () => {
    const patch: string = fs.readFileSync(patchPath, 'utf8');
    const files = [...patch.matchAll(/^diff --git a\/(\S+) b\/\S+\nindex ([0-9a-f]+)\.\.([0-9a-f]+)/gm)]
      .map(m => ({rel: m[1], pristine: m[2], patched: m[3]}));
    // Every file we patch: a regeneration that lost one would still apply.
    const wrapper = 'node_modules/@didit-protocol/sdk-react-native';
    expect(files.map(f => f.rel).sort()).toEqual([
      `${wrapper}/android/src/main/java/com/sdkreactnative/SdkReactNativeModule.kt`,
      `${wrapper}/android/src/main/java/com/sdkreactnative/SdkReactNativePackage.kt`,
      `${wrapper}/ios/DiditSdkBridge.swift`,
      `${wrapper}/ios/SdkReactNative.h`,
      `${wrapper}/ios/SdkReactNative.mm`,
    ]);

    const work: string = fs.mkdtempSync(path.join(os.tmpdir(), 'didit-patch-'));
    try {
      const git = (...args: string[]) =>
        execFileSync('git', args, {cwd: work, encoding: 'utf8', env: {...env, GIT_DIR: path.join(work, '.nogit')}}).trim();
      for (const f of files) {
        const dest = path.join(work, f.rel);
        fs.mkdirSync(path.dirname(dest), {recursive: true});
        fs.copyFileSync(path.join(APP_ROOT, f.rel), dest);
        expect(git('hash-object', dest).startsWith(f.patched)).toBe(true);
      }
      git('apply', '--reverse', patchPath);
      for (const f of files) {
        expect(git('hash-object', path.join(work, f.rel)).startsWith(f.pristine)).toBe(true);
      }
      git('apply', '--check', patchPath);
    } finally {
      fs.rmSync(work, {recursive: true, force: true});
    }
  });
});
