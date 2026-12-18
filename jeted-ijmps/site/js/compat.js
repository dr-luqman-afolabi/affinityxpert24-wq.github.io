/* Loaded first. Shows a clear message instead of a blank page on browsers too old to run the site. */
(function () {
  var ok = !!(window.Promise && window.fetch && Object.fromEntries && Array.prototype.flatMap && window.TextEncoder && window.localStorage);
  if (ok) return;
  window.JETED_UNSUPPORTED = true;
  document.addEventListener('DOMContentLoaded', function () {
    var m = document.getElementById('main');
    if (m) m.innerHTML = '<h1>Browser not supported</h1><p>This site needs a current version of Chrome, Edge, Firefox or Safari. Please update your browser or try another one.</p>';
  });
})();
