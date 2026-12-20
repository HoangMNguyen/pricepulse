// Loaded in <head> without `defer`, before the stylesheets: the stored theme is on <html> before
// the first paint, so a dark-mode visitor never sees a light flash. `js` marks script support
// for the CSS (controls that need it stay hidden without it).
(function () {
  var root = document.documentElement, stored = null;
  try { stored = localStorage.getItem('pp.theme'); } catch (e) { /* private mode */ }
  root.dataset.theme = stored === 'dark' ? 'dark' : 'light';
  root.classList.add('js');
})();
