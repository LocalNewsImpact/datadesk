/* The review nav's "(nn)", asked for after the page has drawn: one count
 * can take seconds against production (review/nav_counts.py). For the
 * bar's dataset and dates and this person's datasets. The endpoint comes
 * from the script tag, so the URL is the server's, not a copy here. */
(function () {
  "use strict";
  var spans = document.querySelectorAll("[data-queue-count]");
  var me = document.currentScript;
  var url = me && me.dataset.countsUrl;
  if (!spans.length || !url || !window.fetch) return;
  window
    .fetch(url, { credentials: "same-origin" })
    .then(function (response) {
      return response.ok ? response.json() : {};
    })
    .then(function (counts) {
      spans.forEach(function (span) {
        var n = counts[span.dataset.queueCount];
        if (n === null || n === undefined) return;
        span.textContent = "(" + n + ")";
        span.hidden = false;
      });
    })
    .catch(function () {});
})();
