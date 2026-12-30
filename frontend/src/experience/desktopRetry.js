// Keep the retry budget tied to attempts that actually start. Hiding the page
// cancels a timer, but returning to it must wait the same delay again.
export function createDesktopRetry({
  delays, setTimer, clearTimer, ready, onRetry, onWaiting, onExhausted, onDeferred,
}) {
  let attempts = 0;
  let pending = false;
  let timer;
  let closed = false;

  function pause() {
    if (timer === undefined) return false;
    clearTimer(timer);
    timer = undefined;
    return true;
  }

  function resume() {
    if (closed || !pending || timer !== undefined) return;
    if (!ready()) {
      onDeferred();
      return;
    }
    timer = setTimer(() => {
      timer = undefined;
      if (closed || !pending) return;
      if (!ready()) {
        onDeferred();
        return;
      }
      pending = false;
      attempts++;
      onRetry();
    }, delays[attempts]);
  }

  function schedule() {
    if (closed || pending) return;
    if (attempts >= delays.length) {
      onExhausted();
      return;
    }
    pending = true;
    onWaiting();
    resume();
  }

  return {
    schedule,
    resume,
    pause,
    hasPending: () => pending,
    reset() {
      pause();
      pending = false;
      attempts = 0;
    },
    close() {
      closed = true;
      pause();
      pending = false;
    },
  };
}

// An access response received in a hidden tab cannot be attached to noVNC.
// Treat its replacement request as a retry, including the final-attempt limit.
export function deferHiddenDesktopResponse(visibility, retry) {
  if (visibility.visible()) return false;
  retry.schedule();
  return true;
}
