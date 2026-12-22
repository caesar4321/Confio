import React from 'react';

type ScreenNavigation = {
  isFocused: () => boolean;
  // Loose: `transitionStart` is the native stack's own event, missing from the generic navigation types.
  addListener: (event: any, callback: (event: any) => void) => () => void;
};

/**
 * For a press that waits on the network before opening something (Didit's
 * screen, a browser page): `const stayed = watchScreen()` at the press, then
 * `if (!stayed()) return` before opening. False once the user left, even if
 * they came back since, so nothing opens over another screen nor unasked after
 * a return. A back swipe counts from its start: one the user cancels also drops
 * the pending press, and they press again.
 */
export function useStayedOnScreen(navigation: ScreenNavigation): () => () => boolean {
  // Counts departures: blurs, closing transitions (during an iOS back swipe the
  // screen is still focused until the animation ends) and unmounts (a screen can
  // be torn down without a blur). A layout effect: its cleanup runs during the
  // unmount commit itself, not later.
  const leftCountRef = React.useRef(0);
  React.useLayoutEffect(() => {
    const left = () => { leftCountRef.current += 1; };
    const offBlur = navigation.addListener('blur', left);
    const offTransition = navigation.addListener('transitionStart', event => { if (event?.data?.closing) left(); });
    return () => {
      offBlur();
      offTransition();
      left();
    };
  }, [navigation]);
  return React.useCallback(() => {
    const leftAtStart = leftCountRef.current;
    return () => navigation.isFocused() && leftCountRef.current === leftAtStart;
  }, [navigation]);
}
