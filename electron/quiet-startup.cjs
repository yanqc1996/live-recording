// Keep automatic macOS activation separate from an explicit user-open action.
function createQuietStartup(quiet) {
  let userOpened = false;
  let blockedRequests = 0;
  let ignoredActivations = 0;
  let unexpectedShows = 0;
  return {
    requestUserOpen() { userOpened = true; },
    shouldIgnoreActivation() {
      if (!quiet || userOpened) return false;
      ignoredActivations++;
      return true;
    },
    protect(window) {
      for (const method of ['show', 'showInactive', 'focus', 'restore']) {
        if (typeof window[method] !== 'function') continue;
        const original = window[method].bind(window);
        window[method] = (...args) => {
          if (quiet && !userOpened) { blockedRequests++; return; }
          return original(...args);
        };
      }
      window.on('show', () => {
        if (quiet && !userOpened) { unexpectedShows++; window.hide(); }
      });
    },
    snapshot() { return { quiet, userOpened, blockedRequests, ignoredActivations, unexpectedShows }; }
  };
}
module.exports = { createQuietStartup };
