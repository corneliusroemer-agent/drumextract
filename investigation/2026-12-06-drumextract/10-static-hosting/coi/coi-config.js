// Classic script; load it right before coi-serviceworker.js:
//   <script src="coi-config.js"></script><script src="coi-serviceworker.js"></script>
// ?nocoi       never register the isolation service worker, unregister an installed one (single-threaded WASM)
// ?coep=corp   use COEP require-corp instead of credentialless (testing; Safari ends up there anyway)
(() => {
  const q = new URLSearchParams(location.search);
  const cfg = {
    quiet: !q.has("coilog"),
    // Upstream reloads on "updatefound", i.e. before the new worker is active; in Chromium the
    // reloaded page is then often not controlled and stays non-isolated with no further reload
    // (measured here, and upstream issue #31). Wait until a worker is active for this scope.
    doReload: () => navigator.serviceWorker.ready.then(() => location.reload()),
  };
  if (q.has("nocoi")) {
    cfg.shouldRegister = () => false;
    cfg.shouldDeregister = () => true;
  }
  if (q.get("coep") === "corp") cfg.coepCredentialless = () => false;
  window.coi = cfg;
})();
