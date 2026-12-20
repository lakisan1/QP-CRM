/* Autocomplete suggestions for the pricing brands/categories search boxes.
 *
 * User request 2026-12-21: typing a couple of characters in the search box
 * should show name suggestions; picking one fills the search and opens the
 * matching row in the add/edit form (the same action as the row's Edit
 * button). The existing table filter still runs on every keystroke.
 */
(function () {
    'use strict';

    function normalize(text) {
        return (text || '').normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '')
            .toLowerCase();
    }

    window.attachNameSuggestions = function (input, names, onPick) {
        if (!input || !names) return;

        var MIN_CHARS = 2;
        var MAX_ITEMS = 15;
        var current = [];
        var activeIndex = -1;

        var wrap = document.createElement('div');
        wrap.className = 'name-suggest-wrap';
        input.parentNode.insertBefore(wrap, input);
        wrap.appendChild(input);

        var list = document.createElement('div');
        list.className = 'name-suggest-list';
        list.setAttribute('role', 'listbox');
        list.style.display = 'none';
        wrap.appendChild(list);

        function close() {
            list.style.display = 'none';
            list.innerHTML = '';
            current = [];
            activeIndex = -1;
        }

        function updateActive() {
            Array.prototype.forEach.call(
                list.querySelectorAll('.name-suggest-item'),
                function (item, index) {
                    item.classList.toggle('active', index === activeIndex);
                });
        }

        function pick(name) {
            input.value = name;
            close();
            if (onPick) onPick(name);
        }

        function render() {
            var query = normalize(input.value).trim();
            if (query.length < MIN_CHARS) {
                close();
                return;
            }
            current = names.filter(function (name) {
                return normalize(name).indexOf(query) !== -1;
            }).slice(0, MAX_ITEMS);
            if (!current.length) {
                close();
                return;
            }
            list.innerHTML = '';
            current.forEach(function (name, index) {
                var item = document.createElement('div');
                item.className = 'name-suggest-item';
                item.textContent = name;
                item.setAttribute('role', 'option');
                item.addEventListener('mousedown', function (event) {
                    event.preventDefault();
                    pick(name);
                });
                item.addEventListener('mousemove', function () {
                    activeIndex = index;
                    updateActive();
                });
                list.appendChild(item);
            });
            activeIndex = -1;
            list.style.display = '';
        }

        input.addEventListener('input', render);
        input.addEventListener('keydown', function (event) {
            if (list.style.display === 'none') return;
            if (event.key === 'ArrowDown') {
                event.preventDefault();
                activeIndex = (activeIndex + 1) % current.length;
                updateActive();
            } else if (event.key === 'ArrowUp') {
                event.preventDefault();
                activeIndex = (activeIndex - 1 + current.length) % current.length;
                updateActive();
            } else if (event.key === 'Enter' && activeIndex >= 0) {
                event.preventDefault();
                pick(current[activeIndex]);
            } else if (event.key === 'Escape') {
                close();
            }
        });
        input.addEventListener('blur', function () {
            setTimeout(close, 120);
        });
    };
})();
