/* Live filtering for the product list / quick-update search boxes.
 *
 * User request (2026-12-14): once at least three characters are typed the
 * results should refresh immediately, without waiting for Enter or a blur.
 * The list is fetched as a fragment (partial=1), so the typed input keeps
 * focus and caret position while the result table and pager are replaced.
 *
 * The existing onchange submit is kept as a fallback (and for 1-2 character
 * searches). After a successful live refresh the same value is already
 * applied, so that fallback does not fire again on the next blur.
 */
(function () {
    'use strict';

    var MIN_CHARS = 3;
    var DEBOUNCE_MS = 250;

    function initLiveSearch(input) {
        var form = input.closest('form');
        if (!form) {
            return;
        }
        var resultsSelector = input.getAttribute('data-live-results') || '#live-results';
        var countSelector = input.getAttribute('data-live-count') || '';
        var spinnerSelector = input.getAttribute('data-live-spinner') || '';
        var timer = null;
        var spinnerTimer = null;
        var controller = null;
        var lastQuery = input.value.trim();

        function setLoading(loading) {
            if (!spinnerSelector) return;
            var spinner = document.querySelector(spinnerSelector);
            if (spinner) spinner.hidden = !loading;
        }

        var inlineChange = input.onchange;
        if (typeof inlineChange === 'function') {
            input.onchange = function (event) {
                if (input.value.trim() === lastQuery) {
                    return;
                }
                return inlineChange.call(this, event);
            };
        }

        function formUrl(extra) {
            var url = new URL(form.action || window.location.href, window.location.origin);
            var params = new URLSearchParams(new FormData(form));
            params.set('search', input.value.trim());
            Object.keys(extra || {}).forEach(function (key) {
                params.set(key, extra[key]);
            });
            url.search = params.toString();
            return url;
        }

        function abortPending() {
            if (timer) {
                clearTimeout(timer);
                timer = null;
            }
            if (spinnerTimer) {
                clearTimeout(spinnerTimer);
                spinnerTimer = null;
            }
            if (controller) {
                controller.abort();
                controller = null;
            }
        }

        function schedule() {
            abortPending();
            var value = input.value.trim();
            // Show feedback immediately on typing; short terms do not trigger
            // a request, so their spinner clears after the debounce window.
            setLoading(true);
            if (value.length > 0 && value.length < MIN_CHARS) {
                spinnerTimer = setTimeout(function () {
                    spinnerTimer = null;
                    setLoading(false);
                }, DEBOUNCE_MS);
                return;
            }
            if (value === lastQuery) {
                setLoading(false);
                return;
            }
            timer = setTimeout(fetchResults, DEBOUNCE_MS);
        }

        function fetchResults() {
            timer = null;
            var value = input.value.trim();
            if (value.length > 0 && value.length < MIN_CHARS) {
                setLoading(false);
                return;
            }
            if (value === lastQuery) {
                setLoading(false);
                return;
            }

            var request = new AbortController();
            controller = request;
            var fetchUrl = formUrl({ partial: '1' });
            var historyUrl = formUrl();

            fetch(fetchUrl.toString(), {
                credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                signal: request.signal
            }).then(function (response) {
                if (!response.ok) {
                    throw new Error('HTTP ' + response.status);
                }
                return response.text();
            }).then(function (html) {
                var parsed = new DOMParser().parseFromString(html, 'text/html');
                var fresh = parsed.querySelector(resultsSelector);
                var current = document.querySelector(resultsSelector);
                if (!fresh || !current) {
                    return;
                }

                current.replaceWith(fresh);

                var count = countSelector ? document.querySelector(countSelector) : null;
                if (count && fresh.hasAttribute('data-total-count')) {
                    count.textContent = fresh.getAttribute('data-total-count');
                }

                // The quick-update bulk form sits outside the results fragment;
                // keep its hidden search scope in sync with the live filter.
                document.querySelectorAll('form input[type="hidden"][name="search"]').forEach(function (hidden) {
                    hidden.value = value;
                });

                lastQuery = value;
                window.history.replaceState(null, '', historyUrl.pathname + historyUrl.search + historyUrl.hash);
            }).catch(function (error) {
                if (error && error.name === 'AbortError') {
                    return;
                }
                // A failed live refresh must not lose the page: the existing
                // submit-on-change fallback still works.
                if (window.console && console.error) {
                    console.error('Live search failed:', error);
                }
            }).finally(function () {
                if (controller === request) {
                    controller = null;
                    setLoading(false);
                }
            });
        }

        input.addEventListener('input', schedule);
    }

    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('input[data-live-search="1"]').forEach(initLiveSearch);
    });
})();
