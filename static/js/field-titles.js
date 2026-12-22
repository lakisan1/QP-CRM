/* Required-field titles as red pills (user request 2026-12-11, final shape).
 *
 * The label text itself is the pill: "Brend *" sits in a red chip instead of
 * a separate "obavezno" marker. Optional fields stay plain. Done at runtime
 * so every form in the app gets the same treatment without editing hundreds
 * of labels: only titles of labels that wrap a `required` control (or carry
 * the manual .is-required class used by TomSelect pickers) are wrapped.
 * Filled required fields also get .is-filled so their pill can go neutral;
 * it turns red again only when the control is cleared.
 */
(function () {
    function wrapRequiredTitles() {
        var labels = document.querySelectorAll('label');
        labels.forEach(function (label) {
            var control = label.querySelector(
                'input:not([type="checkbox"]):not([type="radio"]), select, textarea');
            if (!control) return;
            var isRequired = label.classList.contains('is-required') ||
                !!label.querySelector('input[required], select[required], textarea[required]');
            if (!isRequired) return;

            // The title is the first non-empty direct text node (labels are
            // written as "Title *: <control>").
            var node = null;
            for (var i = 0; i < label.childNodes.length; i++) {
                var child = label.childNodes[i];
                if (child.nodeType === Node.TEXT_NODE && child.textContent.trim()) {
                    node = child;
                    break;
                }
            }
            if (!node) return;
            if (label.querySelector('.field-title')) return;

            var title = node.textContent.trim().replace(/\s*:\s*$/, '');
            if (title.charAt(title.length - 1) !== '*') {
                title += ' *';
            }

            var pill = document.createElement('span');
            pill.className = 'field-title';
            pill.textContent = title;

            label.insertBefore(pill, node);
            node.textContent = ': ';
        });
    }

    function syncFilledRequiredTitles() {
        document.querySelectorAll('label').forEach(function (label) {
            var pill = label.querySelector('.field-title');
            if (!pill) return;
            var control = label.querySelector(
                'input:not([type="checkbox"]):not([type="radio"]), select, textarea');
            if (!control) return;
            var value = control.value == null ? '' : String(control.value);
            pill.classList.toggle('is-filled', value.trim() !== '');
        });
    }

    function initFieldTitles() {
        wrapRequiredTitles();
        syncFilledRequiredTitles();
    }

    document.addEventListener('input', syncFilledRequiredTitles, true);
    document.addEventListener('change', syncFilledRequiredTitles, true);

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initFieldTitles);
    } else {
        initFieldTitles();
    }
})();
