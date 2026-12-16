(function () {
    "use strict";

    function visibleTextLength(value) {
        return Array.from(value || "").length;
    }

    function initDescriptionRows(config) {
        const tbody = document.getElementById(config.rowsId);
        const template = document.getElementById(config.templateId);
        if (!tbody || !template) return;
        const counter = document.getElementById(config.counterId);
        const rowHasData = function (row) {
            return Array.from(row.querySelectorAll('input[type="text"]'))
                .some(function (input) { return input.value.trim() !== ""; });
        };
        const addPlaceholder = function () {
            const fragment = template.content.cloneNode(true);
            const row = fragment.querySelector("tr.description-row");
            if (row) row.classList.add("is-placeholder");
            tbody.appendChild(fragment);
        };
        const ensurePlaceholder = function () {
            const rows = Array.from(tbody.querySelectorAll("tr.description-row"));
            const last = rows[rows.length - 1];
            if (!last) {
                addPlaceholder();
                return;
            }
            if (last.classList.contains("is-placeholder") && rowHasData(last)) {
                last.classList.remove("is-placeholder");
            }
            if (!last.classList.contains("is-placeholder")) {
                addPlaceholder();
            }
        };
        const updateRowCounter = function () {
            let dataRows = 0;
            Array.from(tbody.querySelectorAll("tr.description-row")).forEach(function (row) {
                if (!row.classList.contains("is-placeholder") && rowHasData(row)) {
                    dataRows += 1;
                }
                Array.from(row.querySelectorAll(".description-char-counter")).forEach(function (el) {
                    const cell = el.closest(".description-cell");
                    const input = cell ? cell.querySelector('input[type="text"]') : null;
                    const limit = parseInt(el.dataset.limit || "0", 10);
                    const count = visibleTextLength(input ? input.value : "");
                    el.textContent = limit > 0 ? `${count}/${limit}` : String(count);
                    const overRecommended = limit > 0 && count > limit;
                    el.classList.toggle("is-over-recommended", overRecommended);
                    if (input) {
                        input.classList.toggle("is-over-recommended", overRecommended);
                    }
                });
            });
            const block = tbody.closest(".description-block");
            const blockHead = block
                ? block.querySelector(".description-block-head")
                : null;
            const overRecommended = dataRows > config.recommendedRows;
            const overMax = dataRows > config.maxRows;
            if (counter) {
                counter.textContent = `${config.rowLabel}: ${dataRows} / ${config.recommendedRows} (maks. ${config.maxRows})`;
                counter.classList.toggle("is-over-recommended", overRecommended);
                counter.classList.toggle("is-over-max", overMax);
            }
            if (block) {
                block.classList.toggle("is-over-recommended", overRecommended);
                block.classList.toggle("is-over-max", overMax);
            }
            if (blockHead) {
                blockHead.classList.toggle("is-over-recommended", overRecommended);
                blockHead.classList.toggle("is-over-max", overMax);
            }
        };
        tbody.addEventListener("input", function (event) {
            const row = event.target.closest("tr.description-row");
            if (!row) return;
            if (row.classList.contains("is-placeholder") && rowHasData(row)) {
                row.classList.remove("is-placeholder");
                addPlaceholder();
            }
            updateRowCounter();
        });
        tbody.addEventListener("click", function (event) {
            const btn = event.target.closest("[data-row-action]");
            if (!btn) return;
            const row = btn.closest("tr.description-row");
            if (!row || row.classList.contains("is-placeholder")) return;
            const action = btn.dataset.rowAction;
            if (action === "delete") {
                row.remove();
                ensurePlaceholder();
            } else if (action === "up") {
                const prev = row.previousElementSibling;
                if (prev && !prev.classList.contains("is-placeholder")) {
                    tbody.insertBefore(row, prev);
                }
            } else if (action === "down") {
                const next = row.nextElementSibling;
                if (next && !next.classList.contains("is-placeholder")) {
                    tbody.insertBefore(next, row);
                }
            }
            updateRowCounter();
        });
        ensurePlaceholder();
        updateRowCounter();
    }

    window.initDescriptionRows = initDescriptionRows;
})();
