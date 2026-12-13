/* App-wide sticky header offset (user request 2026-12-13).
 *
 * The shared banner <nav> is sticky. Elements that stick below it (device
 * table header, offer add bar) need its current height: it wraps on narrow
 * screens, so the value is measured instead of guessed.
 */
(function () {
    function sync() {
        var nav = document.querySelector('nav');
        var height = nav ? nav.getBoundingClientRect().height : 0;
        // The header sticks 8px from the top, so elements below it must
        // start after the gap + the header height.
        document.documentElement.style.setProperty('--app-header-offset', (height + 8) + 'px');
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', sync);
    } else {
        sync();
    }
    window.addEventListener('resize', sync);
    window.addEventListener('load', sync);
})();
