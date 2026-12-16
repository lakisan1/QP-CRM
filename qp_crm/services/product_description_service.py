"""Structured product description (user request 2026-12-15).

The old free-text ``products.description`` is split into structured fields:
subtitle, intro, technical specifications (name + specification pairs) and
scope of delivery.  Structured fields are the source of truth; the Markdown
shown to offers, search, the API and the website is generated from them on
every save.  The three optional website-only links live in their own product
columns and never enter the description.

Rows that predate the structured form keep their description untouched and
their ``description_data`` column stays NULL.  Such rows are rendered as
"legacy" in the product form until the user explicitly converts them.
"""

import json
import re


DESCRIPTION_DATA_VERSION = 1

_SPEC_HEADING_RE = re.compile(
    r"^\s*(?:\*{1,2})?\s*(?:TEHNI[ČC]KE\s+"
    r"(?:SPECIFIKACIJE|KARAKTERISTIKE)|KARAKTERISTIKE|SPECIFIKACIJE)"
    r"\s*:?\s*(?:\*{1,2})?\s*$",
    re.IGNORECASE,
)
_SCOPE_HEADING_RE = re.compile(
    r"^\s*(?:\*{1,2})?\s*(?:OBIM\s+ISPORUKE|U\s+KOMPLETU\s+DOLAZI)"
    r"\s*:?\s*(?:\*{1,2})?\s*$",
    re.IGNORECASE,
)
_MANUFACTURER_LINE_RE = re.compile(
    r"^\s*\*{0,2}\s*PROIZVO[ĐD]J?A[ČC]\s*:", re.IGNORECASE)
_TITLE_LINE_RE = re.compile(r"^\s*\*\*[^*]+\*\*\s*$")
_BULLET_RE = re.compile(r"^\s*[-*•]\s+")
_TABLE_SEPARATOR_RE = re.compile(
    r"^\s*\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")
_SPEC_TABLE_HEADERS = {
    "parametar", "parametri", "specifikacija", "specifikacije",
    "naziv", "opis", "karakteristika", "vrednost",
}
_INLINE_ESCAPE_RE = re.compile(r"([\\`*_\[\]])")


def empty_description_data():
    """Return a fresh, fully populated structured-description mapping."""
    return {
        "version": DESCRIPTION_DATA_VERSION,
        "subtitle": "",
        "intro": "",
        "specs": [],
        "scope": [],
    }


def _single_line(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _multiline(value):
    return (
        str(value or "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )


def normalize_description_data(data):
    """Coerce parsed/stored/posted data into the canonical shape."""
    result = empty_description_data()
    if not isinstance(data, dict):
        return result

    result["subtitle"] = _single_line(data.get("subtitle"))
    result["intro"] = _multiline(data.get("intro"))

    raw_specs = data.get("specs") or data.get("specifications") or []
    if isinstance(raw_specs, list):
        for row in raw_specs:
            if isinstance(row, dict):
                name = _single_line(
                    row.get("name")
                    or row.get("parameter")
                    or row.get("param")
                    or ""
                )
                description = _single_line(
                    row.get("description")
                    or row.get("specification")
                    or row.get("value")
                    or ""
                )
            elif isinstance(row, (list, tuple)) and len(row) >= 2:
                name = _single_line(row[0])
                description = _single_line(row[1])
            else:
                continue
            if name or description:
                result["specs"].append({
                    "name": name,
                    "description": description,
                })

    raw_scope = data.get("scope") or data.get("scope_of_delivery") or []
    if isinstance(raw_scope, list):
        for item in raw_scope:
            value = _single_line(item)
            if value:
                result["scope"].append(value)

    return result


def parse_stored_description_data(raw):
    """Return structured data for a stored JSON value, or None for legacy."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        return normalize_description_data(raw)
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return normalize_description_data(data)


def dump_description_data(data):
    return json.dumps(
        normalize_description_data(data),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def api_description_payload(data):
    """Public API shape of the structured description (camel-free, explicit)."""
    structured = normalize_description_data(data)
    return {
        "subtitle": structured["subtitle"],
        "intro": structured["intro"],
        "specifications": [
            {
                "parameter": row["name"],
                "specification": row["description"],
            }
            for row in structured["specs"]
        ],
        "scope_of_delivery": list(structured["scope"]),
    }


def _escape_inline(text):
    return _INLINE_ESCAPE_RE.sub(r"\\\1", _single_line(text))


def _table_cell(text):
    value = _single_line(text)
    value = value.replace("\\", "\\\\")
    return value.replace("|", "\\|")


def build_description(product_name, data):
    """Compose the Markdown stored in ``products.description``.

    The output keeps the classic wording/structure, minus the old
    ``PROIZVOĐAČ:`` line (the brand is its own product field now):

        **Naziv**

        Uvod

        **TEHNIČKE SPECIFIKACIJE:**

        | Parametar | Specifikacija |
        |---|---|

        **OBIM ISPORUKE:**

        * stavka

    Empty sections are omitted.  ``subtitle`` remains part of the structured
    data/API but is intentionally not printed in the generated description:
    the offer already shows the product name above it.  Extra links do not
    enter the description (they are website-only data).
    """
    structured = normalize_description_data(data)
    intro = structured["intro"]
    specs = structured["specs"]
    scope = structured["scope"]

    if not any((intro, specs, scope)):
        return ""

    parts = []
    if product_name and product_name.strip():
        parts.append(f"**{_escape_inline(product_name)}**")
    if intro:
        parts.append(intro)
    if specs:
        lines = [
            "**TEHNIČKE SPECIFIKACIJE:**",
            "",
            "| Parametar | Specifikacija |",
            "|---|---|",
        ]
        for row in specs:
            lines.append(
                f"| {_table_cell(row['name'])} "
                f"| {_table_cell(row['description'])} |"
            )
        parts.append("\n".join(lines))
    if scope:
        lines = ["**OBIM ISPORUKE:**", ""]
        lines.extend(f"* {_single_line(item)}" for item in scope)
        parts.append("\n".join(lines))
    return "\n\n".join(parts).strip()


def _plain_inline_line(line):
    value = str(line or "").strip()
    if value.startswith("**") and value.endswith("**"):
        value = value[2:-2].strip()
    value = re.sub(r"\\([\\`*_{}\[\]()#+\-.!])", r"\1", value)
    return _single_line(value)


def strip_duplicate_title(description, product_name):
    """Drop a leading title line that only repeats the offer item name.

    Used only when rendering offer PDFs: the offer already shows the product
    name above the description, so the generated ``**Product name**`` line
    would otherwise appear twice. The stored description is left untouched.
    """
    text = str(description or "")
    name = _single_line(product_name)
    if not text or not name:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    first_index = None
    for index, line in enumerate(lines):
        if line.strip():
            first_index = index
            break
    if first_index is None:
        return text

    first = _plain_inline_line(lines[first_index])
    first_key = first.casefold()
    name_key = name.casefold()
    is_title = first_key == name_key
    if not is_title:
        for separator in (" — ", " – ", " - "):
            if first_key.startswith(name_key + separator):
                is_title = True
                break
    if not is_title:
        return text

    remaining = lines[first_index + 1:]
    while remaining and not remaining[0].strip():
        remaining.pop(0)
    return "\n".join(remaining).strip()


def _form_values(form, key):
    if hasattr(form, "getlist"):
        return form.getlist(key)
    value = form.get(key)
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def form_has_structured_fields(form):
    """True when the posted form carries the structured description fields."""
    keys = {
        "description_subtitle", "spec_name", "spec_description", "scope_item",
    }
    return any(key in form for key in keys)


def extract_description_form(form):
    """Read structured description values out of a request form."""
    names = _form_values(form, "spec_name")
    descriptions = _form_values(form, "spec_description")
    specs = []
    for index in range(max(len(names), len(descriptions))):
        name = _single_line(names[index] if index < len(names) else "")
        description = _single_line(
            descriptions[index] if index < len(descriptions) else "")
        if name or description:
            specs.append({"name": name, "description": description})

    scope = [
        _single_line(item)
        for item in _form_values(form, "scope_item")
        if _single_line(item)
    ]
    return normalize_description_data({
        "subtitle": form.get("description_subtitle") or "",
        "intro": form.get("description") or "",
        "specs": specs,
        "scope": scope,
    })


def extract_extra_urls(form):
    """Read the three optional website-only links from the product form."""
    return [
        str(form.get(f"extra_url_{index}") or "").strip()
        for index in range(1, 4)
    ]


def _plain_text(value):
    text = str(value or "")
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return _single_line(text)


def _split_table_row(line):
    row = line.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|") and not row.endswith("\\|"):
        row = row[:-1]
    cells = re.split(r"(?<!\\)\|", row)
    cells = [cell.strip().replace("\\|", "|") for cell in cells]
    return cells


def _spec_from_pair(name, description):
    name = _plain_text(name)
    description = _plain_text(description)
    if not name and not description:
        return None
    return {"name": name, "description": description}


def _parse_spec_text(text):
    text = text.strip()
    bold = re.match(
        r"^\*\*(.+?)\*\*\s*(?:[–—-]\s*|:\s*)(.+)$", text
    )
    if bold:
        return _spec_from_pair(bold.group(1), bold.group(2))
    bold_only = re.match(r"^\*\*(.+?)\*\*\s*$", text)
    if bold_only:
        return _spec_from_pair(bold_only.group(1), "")
    paired = re.match(r"^(.+?)\s+[–—-]\s+(.+)$", text)
    if paired and len(_plain_text(paired.group(1))) <= 80:
        return _spec_from_pair(paired.group(1), paired.group(2))
    colon = re.match(r"^([^:]{1,80}):\s*(.+)$", text)
    if colon:
        return _spec_from_pair(colon.group(1), colon.group(2))
    return None


def parse_legacy_description(description, product_name=""):
    """Best-effort conversion of a legacy free-text description.

    Used only by the explicit "Konvertuj" preview.  It is deliberately
    conservative: text that cannot be classified stays in the intro so the
    user can review it before saving.  The old description is never modified
    by this call.
    """
    lines = (
        str(description or "")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .splitlines()
    )
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines:
        first = lines[0].strip()
        if (_TITLE_LINE_RE.match(first)
                or (product_name and first.casefold() == product_name.strip().casefold())):
            lines.pop(0)

    intro_lines = []
    specs = []
    scope = []
    mode = "intro"
    last_spec = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            if mode == "intro":
                intro_lines.append("")
            continue
        if _MANUFACTURER_LINE_RE.match(stripped):
            continue
        if _SPEC_HEADING_RE.match(stripped):
            mode = "specs"
            last_spec = None
            continue
        if _SCOPE_HEADING_RE.match(stripped):
            mode = "scope"
            last_spec = None
            continue
        if stripped.startswith("|"):
            if mode == "intro":
                mode = "specs"
            cells = _split_table_row(stripped)
            if _TABLE_SEPARATOR_RE.match(stripped):
                continue
            if len(cells) >= 2:
                low = {cell.casefold() for cell in cells[:2]}
                if low and low <= _SPEC_TABLE_HEADERS:
                    continue
                spec = _spec_from_pair(cells[0], cells[1])
                if spec:
                    specs.append(spec)
                    last_spec = spec
            continue

        bullet = _BULLET_RE.match(stripped)
        content = None
        if bullet:
            content = stripped[bullet.end():].strip()
        elif (mode in {"specs", "scope"} and len(stripped) > 1
              and stripped[0] in "-*•"):
            content = stripped[1:].strip()
        if content is not None:
            if mode == "scope":
                item = _plain_text(content)
                if item:
                    scope.append(item)
            else:
                if mode == "intro":
                    mode = "specs"
                spec = _parse_spec_text(content)
                if spec is None:
                    spec = {"name": _plain_text(content), "description": ""}
                specs.append(spec)
                last_spec = spec
            continue

        if mode == "intro":
            intro_lines.append(raw_line.rstrip())
        elif mode == "specs":
            spec = _parse_spec_text(stripped)
            if spec:
                specs.append(spec)
                last_spec = spec
            elif last_spec is not None:
                extra = _plain_text(stripped)
                if extra:
                    if last_spec["description"]:
                        last_spec["description"] += " " + extra
                    else:
                        last_spec["description"] = extra
            else:
                intro_lines.append(raw_line.rstrip())
        else:  # scope
            item = _plain_text(stripped)
            if item:
                scope.append(item)

    intro = "\n".join(intro_lines).strip()
    intro = re.sub(r"\n{3,}", "\n\n", intro)
    return normalize_description_data({
        "intro": intro,
        "specs": specs,
        "scope": scope,
    })
