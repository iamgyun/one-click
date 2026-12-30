// A background tab must not open (or retake) the single VM desktop. Keep one
// deferred attempt and resume it only when the participant returns to the tab.
export function createDesktopVisibility({
  connect, clearRetry, isBusy = () => false, page = document, browser = window,
}) {
  let closed = false;
  let pageHidden = false;
  let waiting = false;

  function visible() {
    return !pageHidden && page.visibilityState !== 'hidden';
  }

  function run() {
    if (closed) return;
    if (!visible() || isBusy()) {
      waiting = true;
      return;
    }
    waiting = false;
    connect();
  }

  function defer() {
    if (closed) return;
    waiting = true;
    clearRetry();
  }

  function update() {
    if (closed) return;
    if (!visible()) {
      if (clearRetry()) waiting = true;
    } else if (waiting) {
      run();
    }
  }

  function onPageHide() {
    pageHidden = true;
    update();
  }

  function onPageShow() {
    pageHidden = false;
    update();
  }

  page.addEventListener('visibilitychange', update);
  browser.addEventListener('pagehide', onPageHide);
  browser.addEventListener('pageshow', onPageShow);

  return {
    visible,
    run,
    defer,
    resumeDeferred() {
      if (waiting) run();
    },
    clearDeferred() { waiting = false; },
    close() {
      if (closed) return;
      closed = true;
      page.removeEventListener('visibilitychange', update);
      browser.removeEventListener('pagehide', onPageHide);
      browser.removeEventListener('pageshow', onPageShow);
    },
  };
}
