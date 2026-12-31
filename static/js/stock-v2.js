/* Shared helpers for the Magacin v2 screens: AJAX pickers, customer sites
   and serial lookup. The pages themselves stay mostly plain forms. */
(function () {
    function appendQuery(url, query) {
        return url + (url.indexOf('?') === -1 ? '?' : '&') + query;
    }

    function initProductPickers() {
        if (!window.TomSelect) return;
        document.querySelectorAll('select[data-stock-products]').forEach(function (el) {
            if (el.tomselect) return;
            var ts;
            ts = new TomSelect(el, {
                valueField: 'id', labelField: 'name',
                searchField: ['name', 'brand', 'category', 'product_code', 'id', 'search_match'],
                preload: true, maxOptions: 100,
                load: function (query, callback) {
                    var url = appendQuery(el.dataset.stockProductsUrl,
                        'limit=100&trackable=1&q=' + encodeURIComponent(query || ''));
                    var picker = this;
                    fetch(url).then(function (r) { return r.ok ? r.json() : {items: []}; })
                        .then(function (json) {
                            var items = json.items || [];
                            var text = (query || '').trim();
                            Object.keys(picker.options).forEach(function (key) {
                                var option = picker.options[key];
                                if (option.search_match) option.search_match = '';
                            });
                            items.forEach(function (item) {
                                if (!text) return;
                                item.search_match = text;
                                var existing = picker.options[String(item.id)];
                                if (existing) existing.search_match = text;
                            });
                            callback(items);
                        })
                        .catch(function () { callback(); });
                },
                onChange: function (value) {
                    var item = (ts && ts.options[value]) || null;
                    el.dispatchEvent(new CustomEvent('stock:product-change',
                        {detail: item, bubbles: true}));
                },
                render: {
                    option: function (item, escape) {
                        var tag = item.tracking_regime === 'serialized' ? 'serijski br.' :
                                  (item.tracking_regime === 'qty' ? 'količina' : '');
                        var status = item.status === 'privremen' ? ' · privremen' : '';
                        var code = item.product_code ? ' · šifra: ' + escape(item.product_code) : '';
                        return '<div><strong>' + escape(item.name) + '</strong>' +
                            '<div class="device-muted">' + escape(item.brand || '') + ' · ' +
                            escape(item.category || '') + code + (tag ? ' · ' + tag : '') +
                            status + '</div></div>';
                    },
                    item: function (item, escape) { return '<div>' + escape(item.name) + '</div>'; }
                }
            });
            el._stockTom = ts;
        });
    }

    function fillSites(el) {
        var targetId = el.dataset.stockSites;
        if (!targetId) return;
        var target = document.getElementById(targetId);
        if (!target) return;
        var url = el.dataset.stockSitesUrl;
        var value = el.value;
        target.innerHTML = '<option value="">— izaberi lokaciju —</option>';
        if (!value || !url) return;
        fetch(url + '?contact_id=' + encodeURIComponent(value))
            .then(function (r) { return r.ok ? r.json() : {items: []}; })
            .then(function (json) {
                var items = json.items || [];
                if (!items.length) {
                    target.innerHTML = '<option value="">Nema lokacije — dodaj je u Imeniku</option>';
                    return;
                }
                items.forEach(function (item) {
                    var opt = document.createElement('option');
                    opt.value = item.id;
                    opt.textContent = (item.label || '') +
                        (item.city ? ' — ' + item.city : '');
                    target.appendChild(opt);
                });
                if (items.length === 1) target.value = items[0].id;
            })
            .catch(function () {});
    }

    function initContactPickers() {
        if (!window.TomSelect) return;
        document.querySelectorAll('select[data-stock-contacts]').forEach(function (el) {
            if (el.tomselect) return;
            var ts = new TomSelect(el, {
                valueField: 'id', labelField: 'display_name',
                searchField: ['display_name', 'search_match'], preload: true,
                maxOptions: 100,
                load: function (query, callback) {
                    var url = el.dataset.stockContactsUrl +
                        '?limit=100&q=' + encodeURIComponent(query || '');
                    var picker = this;
                    fetch(url).then(function (r) { return r.ok ? r.json() : {items: []}; })
                        .then(function (json) {
                            var items = json.items || [];
                            var text = (query || '').trim();
                            Object.keys(picker.options).forEach(function (key) {
                                var option = picker.options[key];
                                if (option.search_match) option.search_match = '';
                            });
                            items.forEach(function (item) {
                                if (!text) return;
                                item.search_match = text;
                                var existing = picker.options[String(item.id)];
                                if (existing) existing.search_match = text;
                            });
                            callback(items);
                        })
                        .catch(function () { callback(); });
                },
                onChange: function () { fillSites(el); }
            });
            el._stockTom = ts;
            if (el.dataset.stockSites) fillSites(el);
        });
    }

    function initSerialLookups() {
        document.querySelectorAll('input[data-stock-serial]').forEach(function (input) {
            var target = document.querySelector(input.dataset.stockSerialTarget || '');
            var url = input.dataset.stockSerialUrl;
            if (!target || !url) return;
            var run = function () {
                var value = (input.value || '').trim();
                if (!value) { target.textContent = ''; return; }
                fetch(url + '?serial=' + encodeURIComponent(value))
                    .then(function (r) { return r.ok ? r.json() : {item: null}; })
                    .then(function (json) {
                        var item = json.item;
                        if (!item) {
                            target.textContent = 'Nije nađen u novom magacinu.';
                            return;
                        }
                        var text = (item.product_name || '') + ' · ' + (item.status || '');
                        if (item.location_name) text += ' · ' + item.location_name;
                        if (item.owner_name) text += ' · vlasnik: ' + item.owner_name;
                        target.textContent = text;
                    })
                    .catch(function () {});
            };
            input.addEventListener('change', run);
            input.addEventListener('blur', run);
        });
    }

    function initRegimeForms() {
        document.querySelectorAll('form[data-stock-regime-form]').forEach(function (form) {
            var productSelect = form.querySelector('select[data-stock-products]');
            if (!productSelect) return;
            var serialBox = form.querySelector('[data-stock-serial-box]');
            var qtyBox = form.querySelector('[data-stock-qty-box]');
            var sourceBox = form.querySelector('[data-stock-qty-source]');
            var serialSelect = form.querySelector('select[data-stock-serial-select]');
            var serialTom = serialSelect ? serialSelect._stockSerialTom : null;
            var qtyInput = form.querySelector('input[name="qty"]');
            var sourceSelect = form.querySelector('select[data-stock-source-select]');
            var qtyAvailable = form.querySelector('[data-stock-qty-available]');
            var qtyLocationsUrl = form.dataset.stockQtyLocationsUrl || '';
            var returnQtyUrl = form.dataset.stockReturnQtyUrl || '';
            var returnQtyAvailable = form.querySelector('[data-stock-return-qty-available]');
            var customerIdInput = form.querySelector('input[name="customer_contact_id"]');
            var customerBox = form.querySelector('[data-stock-qty-customer]');
            var returnTypeBox = form.querySelector('[data-stock-return-type]');
            var customerSelect = customerBox ? customerBox.querySelector('select') : null;
            var serialValuesUrl = serialSelect ? serialSelect.dataset.stockSerialValuesUrl : '';
            function clearSerials() {
                if (!serialTom) return;
                serialTom.clear();
                serialTom.clearOptions();
                serialTom.loadedSearches = {};
            }
            function loadSerials(productId) {
                if (!serialSelect || !serialTom || !serialValuesUrl || !productId) return;
                var url = appendQuery(serialValuesUrl,
                    'product_id=' + encodeURIComponent(productId));
                fetch(url)
                    .then(function (response) { return response.ok ? response.json() : {items: []}; })
                    .then(function (json) {
                        if (productSelect.value !== String(productId)) return;
                        serialTom.clearOptions();
                        serialTom.loadedSearches = {};
                        (json.items || []).forEach(function (item) {
                            serialTom.addOption({
                                value: item.serial_number,
                                text: item.serial_number +
                                    (item.location_name ? ' — ' + item.location_name : '')
                            });
                        });
                        serialTom.refreshOptions(false);
                        serialTom.clear();
                    })
                    .catch(function () {});
            }
            function qtyNumber(value) {
                var n = Number(value);
                return isFinite(n) ? String(n) : '';
            }
            function clearQtyLocations() {
                if (!qtyLocationsUrl || !sourceSelect) return;
                sourceSelect.innerHTML = '';
                if (qtyAvailable) qtyAvailable.textContent = '';
                if (qtyInput) {
                    qtyInput.removeAttribute('max');
                    qtyInput.setCustomValidity('');
                }
            }
            function updateQtyLimit() {
                if (!qtyLocationsUrl || !qtyInput || !sourceSelect) return;
                var option = sourceSelect.selectedOptions[0];
                var available = option && option.dataset.qty
                    ? parseFloat(option.dataset.qty) : 0;
                if (available > 0) {
                    qtyInput.max = String(available);
                } else {
                    qtyInput.removeAttribute('max');
                }
                var value = parseFloat(qtyInput.value);
                if (isFinite(value) && value > available) {
                    qtyInput.setCustomValidity(
                        'Na izabranoj lokaciji ima samo ' + qtyNumber(available) + ' kom.');
                } else {
                    qtyInput.setCustomValidity('');
                }
                if (qtyAvailable) {
                    qtyAvailable.textContent = option && option.value
                        ? 'Dostupno na lokaciji: ' + qtyNumber(available) + ' kom'
                        : '';
                }
            }
            function loadQtyLocations(productId) {
                if (!qtyLocationsUrl || !sourceSelect || !productId) {
                    clearQtyLocations();
                    return;
                }
                clearQtyLocations();
                var url = appendQuery(qtyLocationsUrl,
                    'product_id=' + encodeURIComponent(productId));
                fetch(url)
                    .then(function (response) { return response.ok ? response.json() : {items: []}; })
                    .then(function (json) {
                        if (productSelect.value !== String(productId)) return;
                        sourceSelect.innerHTML = '';
                        var items = json.items || [];
                        if (!items.length) {
                            var none = document.createElement('option');
                            none.value = '';
                            none.textContent = '— nema na stanju —';
                            none.disabled = true;
                            none.selected = true;
                            sourceSelect.appendChild(none);
                        } else {
                            items.forEach(function (item) {
                                var option = document.createElement('option');
                                option.value = item.value;
                                option.textContent = (item.label || 'Lokacija') +
                                    ' (' + qtyNumber(item.qty) + ' kom)';
                                option.dataset.qty = String(item.qty);
                                sourceSelect.appendChild(option);
                            });
                        }
                        updateQtyLimit();
                    })
                    .catch(function () {});
            }
            var returnQtyMax = 0;
            function clearReturnQtyLimit() {
                if (!returnQtyUrl || !qtyInput) return;
                returnQtyMax = 0;
                qtyInput.removeAttribute('max');
                qtyInput.setCustomValidity('');
                if (returnQtyAvailable) returnQtyAvailable.textContent = '';
            }
            function updateReturnQtyLimit() {
                if (!returnQtyUrl || !qtyInput) return;
                if (returnQtyMax > 0) {
                    qtyInput.max = String(returnQtyMax);
                } else {
                    qtyInput.removeAttribute('max');
                }
                var value = parseFloat(qtyInput.value);
                if (isFinite(value) && value > returnQtyMax) {
                    qtyInput.setCustomValidity(
                        'Kod kupca ima samo ' + qtyNumber(returnQtyMax) + ' kom.');
                } else {
                    qtyInput.setCustomValidity('');
                }
                if (returnQtyAvailable) {
                    returnQtyAvailable.textContent =
                        'Kod kupca ima: ' + qtyNumber(returnQtyMax) + ' kom';
                }
            }
            function loadReturnQty(productId) {
                var customerId = customerIdInput ? customerIdInput.value : '';
                if (!returnQtyUrl || !qtyInput || !productId || !customerId) {
                    clearReturnQtyLimit();
                    return;
                }
                clearReturnQtyLimit();
                var url = appendQuery(returnQtyUrl,
                    'product_id=' + encodeURIComponent(productId) +
                    '&customer_id=' + encodeURIComponent(customerId));
                fetch(url)
                    .then(function (response) { return response.ok ? response.json() : {qty: 0}; })
                    .then(function (json) {
                        if (productSelect.value !== String(productId)) return;
                        returnQtyMax = parseFloat(json.qty || 0) || 0;
                        updateReturnQtyLimit();
                    })
                    .catch(function () {});
            }
            function sync(regime) {
                var serialized = regime === 'serialized';
                var qty = regime === 'qty';
                if (serialBox) serialBox.style.display = serialized ? '' : 'none';
                if (qtyBox) qtyBox.style.display = qty ? '' : 'none';
                if (sourceBox) sourceBox.style.display = qty ? '' : 'none';
                if (customerBox) customerBox.style.display = qty ? '' : 'none';
                if (returnTypeBox) returnTypeBox.style.display = serialized ? '' : 'none';
                if (customerSelect) customerSelect.required = qty;
                if (serialSelect) serialSelect.required = serialized;
                if (qtyInput) qtyInput.required = qty;
                if (sourceSelect) sourceSelect.required = qty;
            }
            if (qtyInput && qtyLocationsUrl) {
                qtyInput.addEventListener('input', updateQtyLimit);
            }
            if (sourceSelect && qtyLocationsUrl) {
                sourceSelect.addEventListener('change', updateQtyLimit);
            }
            if (qtyInput && returnQtyUrl) {
                qtyInput.addEventListener('input', updateReturnQtyLimit);
            }
            document.addEventListener('stock:product-change', function (event) {
                if (event.target !== productSelect) return;
                var regime = event.detail ? event.detail.tracking_regime : null;
                if (serialTom) serialTom.clear();
                if (qtyInput) {
                    qtyInput.value = '';
                    qtyInput.setCustomValidity('');
                }
                sync(regime);
                if (regime === 'serialized') {
                    clearQtyLocations();
                    clearReturnQtyLimit();
                    loadSerials(productSelect.value);
                } else if (regime === 'qty') {
                    clearSerials();
                    loadQtyLocations(productSelect.value);
                    loadReturnQty(productSelect.value);
                } else {
                    clearSerials();
                    clearQtyLocations();
                    clearReturnQtyLimit();
                }
            });
            sync(null);
        });
    }

    function initKindSelects() {
        document.querySelectorAll('select[data-stock-kind-select]').forEach(function (kindSelect) {
            var target = document.getElementById(kindSelect.dataset.stockKindTarget);
            if (!target) return;
            function filter() {
                var kind = kindSelect.value;
                var first = null;
                Array.prototype.forEach.call(target.options, function (option) {
                    var allowed = option.dataset.kind === kind;
                    option.hidden = !allowed;
                    option.disabled = !allowed;
                    if (allowed && first === null) first = option;
                });
                var selected = target.selectedOptions[0];
                if (!target.value || (selected && selected.disabled)) {
                    target.value = first ? first.value : '';
                }
            }
            kindSelect.addEventListener('change', filter);
            filter();
        });
    }

    function initSerialSelects() {
        if (!window.TomSelect) return;
        document.querySelectorAll('select[data-stock-serial-select]').forEach(function (el) {
            if (el._stockSerialTom) return;
            var form = el.closest('form');
            var productSelect = form
                ? form.querySelector('select[data-stock-products]') : null;
            el._stockSerialTom = new TomSelect(el, {
                create: false,
                maxOptions: 200,
                placeholder: '— izaberi S/N —',
                allowEmptyOption: true,
                sortField: {field: 'text', direction: 'asc'},
                load: function (query, callback) {
                    var productId = productSelect ? productSelect.value : '';
                    var valuesUrl = el.dataset.stockSerialValuesUrl;
                    if (!productId || !valuesUrl) {
                        callback();
                        return;
                    }
                    var url = appendQuery(valuesUrl,
                        'product_id=' + encodeURIComponent(productId) +
                        '&q=' + encodeURIComponent(query || ''));
                    fetch(url)
                        .then(function (response) {
                            return response.ok ? response.json() : {items: []};
                        })
                        .then(function (json) {
                            if (productSelect && productSelect.value !== productId) {
                                callback();
                                return;
                            }
                            callback((json.items || []).map(function (item) {
                                return {
                                    value: item.serial_number,
                                    text: item.serial_number +
                                        (item.location_name
                                            ? ' — ' + item.location_name : '')
                                };
                            }));
                        })
                        .catch(function () { callback(); });
                }
            });
        });
    }

    function initSimpleSelects() {
        if (!window.TomSelect) return;
        document.querySelectorAll('.searchable-select').forEach(function (el) {
            if (el.tomselect) return;
            new TomSelect(el, {create: false, sortField: {field: 'text', direction: 'asc'}});
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        initProductPickers();
        initContactPickers();
        initSerialLookups();
        initSerialSelects();
        initKindSelects();
        initRegimeForms();
        initSimpleSelects();
    });
})();
