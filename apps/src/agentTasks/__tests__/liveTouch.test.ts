import { FINGER_AS_MOUSE } from '../liveTouch';

// The script runs in the vendor's page: here, in the least of a page it needs.
function page() {
  const on: Record<string, (event: any) => void> = {};
  const sent: string[] = [];
  const canvas = { tagName: 'CANVAS', dispatchEvent: (e: any) => sent.push(`${e.type} ${e.clientX},${e.clientY} ${e.buttons}`) };
  const head: any[] = [];
  const document = { querySelector: () => null, createElement: () => ({}), head: { appendChild: (n: any) => head.push(n) },
    addEventListener: (type: string, run: any) => { on[type] = run; } };
  class MouseEvent { constructor(public type: string, init: any) { Object.assign(this, init); } }
  // eslint-disable-next-line no-new-func
  const run = () => new Function('window', 'document', 'MouseEvent', FINGER_AS_MOUSE)(window, document, MouseEvent);
  const window: any = {};
  run();
  const touch = (type: string, id: number, x: number, y: number, target: any = canvas) => {
    const preventDefault = jest.fn();
    on[type]({ composedPath: () => [target], preventDefault,
      changedTouches: [{ identifier: id, clientX: x, clientY: y, screenX: x, screenY: y }] });
    return preventDefault;
  };
  return { sent, touch, head, run, on };
}

it('one finger drags as the mouse does: pressed, moved, let go where it ended', () => {
  const { sent, touch, head } = page();
  expect(touch('touchstart', 1, 10, 20)).toHaveBeenCalled();   // or the tap would arrive twice
  touch('touchmove', 1, 30, 25);
  touch('touchend', 1, 50, 30);
  expect(sent).toEqual(['mousemove 10,20 0', 'mousedown 10,20 1', 'mousemove 30,25 1', 'mouseup 50,30 0']);
  expect(head[0].content).toContain('width=device-width');
});

it('a second finger neither moves nor drops what the first one holds', () => {
  const { sent, touch } = page();
  touch('touchstart', 1, 10, 20);
  touch('touchstart', 2, 90, 90);
  touch('touchmove', 2, 95, 95);
  touch('touchend', 2, 95, 95);
  expect(sent).toHaveLength(2);
  touch('touchcancel', 1, 12, 22);
  expect(sent[2]).toBe('mouseup 12,22 0');
});

it('a finger whose lifting never arrived does not hold the screen for good', () => {
  const { sent, on } = page();
  const canvas = { tagName: 'CANVAS', dispatchEvent: (e: any) => sent.push(e.type) };
  const start = (id: number, touches: number[]) => on.touchstart({ composedPath: () => [canvas], preventDefault: jest.fn(),
    touches: touches.map((identifier) => ({ identifier })),
    changedTouches: [{ identifier: id, clientX: 1, clientY: 1, screenX: 1, screenY: 1 }] });
  start(1, [1]);
  start(2, [1, 2]);   // the first is still down: the second is not the mouse
  expect(sent).toEqual(['mousemove', 'mousedown']);
  start(3, [3]);      // the first is gone without a touchend
  expect(sent).toEqual(['mousemove', 'mousedown', 'mousemove', 'mousedown']);
});

it('the bar above the screen keeps its own taps, and the script is installed once', () => {
  const { sent, touch, run, on } = page();
  expect(touch('touchstart', 1, 5, 5, { tagName: 'BUTTON' })).not.toHaveBeenCalled();
  expect(sent).toEqual([]);
  const before = on.touchstart;
  run();
  expect(on.touchstart).toBe(before);
});
