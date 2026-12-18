// The live screen (the vendor's page) listens to a mouse only: a finger's drag never reaches the store's page, and
// a CAPTCHA is often a thing to drag. Run inside that page, this passes one finger on as the mouse. It reads
// nothing and sends nothing anywhere: only the person's own finger moves it.
export const FINGER_AS_MOUSE = `(function () {
  if (window.__confioFinger) { return; }
  window.__confioFinger = true;
  if (!document.querySelector('meta[name=viewport]')) {
    var meta = document.createElement('meta');
    meta.name = 'viewport';
    meta.content = 'width=device-width, initial-scale=1, maximum-scale=1';
    document.head.appendChild(meta);
  }
  var held = null;
  function send(type, touch, buttons) {
    held.target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, composed: true, view: window,
      detail: 1, button: 0, buttons: buttons, clientX: touch.clientX, clientY: touch.clientY,
      screenX: touch.screenX, screenY: touch.screenY }));
  }
  function mine(event) {
    for (var i = 0; i < event.changedTouches.length; i++) {
      if (held && event.changedTouches[i].identifier === held.id) { return event.changedTouches[i]; }
    }
    return null;
  }
  var how = { capture: true, passive: false };
  document.addEventListener('touchstart', function (event) {
    var target = event.composedPath()[0];
    // The store's screen is the canvas; the bar above it is ordinary buttons.
    if (!target || target.tagName !== 'CANVAS') { return; }
    event.preventDefault();   // or the same tap would arrive twice
    // A finger whose lifting never arrived (the screen was redrawn under it) holds nothing any more.
    if (held && event.touches) {
      var still = false;
      for (var i = 0; i < event.touches.length; i++) { still = still || event.touches[i].identifier === held.id; }
      if (!still) { held = null; }
    }
    if (held) { return; }
    var touch = event.changedTouches[0];
    held = { id: touch.identifier, target: target };
    send('mousemove', touch, 0);
    send('mousedown', touch, 1);
  }, how);
  document.addEventListener('touchmove', function (event) {
    if (!held) { return; }
    event.preventDefault();
    var touch = mine(event);
    if (touch) { send('mousemove', touch, 1); }
  }, how);
  function release(event) {
    var touch = mine(event);
    if (!touch) { return; }
    event.preventDefault();
    send('mouseup', touch, 0);
    held = null;
  }
  document.addEventListener('touchend', release, how);
  document.addEventListener('touchcancel', release, how);
})();
true;`;
