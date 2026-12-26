// One JS process, one opportunity. Never replay on a tab switch or a warm resume.
const deadline = Date.now() + 15000;
let closed = false;
let claimed = false;
let interrupt: (() => void) | undefined;

export function cancelFioLaunch() {
  closed = true;
  interrupt?.();
}

export function launchAvailable() {
  return !closed && !claimed && Date.now() < deadline;
}

export function claimLaunch(stop: () => void) {
  if (!launchAvailable()) return false;
  claimed = true;
  interrupt = stop;
  return true;
}

export function releaseLaunch() {
  interrupt = undefined;
}
