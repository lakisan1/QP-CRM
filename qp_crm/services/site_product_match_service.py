"""Aggressive website <-> CRM pair suggestions for Product Sync.

The comparison page used to suggest only exact, case-insensitive name
matches.  That misses normal real-world cases: article numbers embedded in
names (MeClube ``023-1905-000`` vs ``Tankvana metalna Art. 023-1905-000``),
model names with different separators/casing (``EE62CE 6.0T`` vs
``EAE 62C | 6T``), brand spelling variants (``GAT MATIC`` vs
``GATMATIC``) and long site titles that contain the short CRM model
(``Kolica za PointX II`` vs ``POINTX II``).

Suggestions are deliberately generous: the operator can ignore a wrong
candidate, while a missing candidate hides a real duplicate.  Brand is a
compatibility gate when both sides have a brand, so offers stay within the
same manufacturer; the matching inside that gate is intentionally loose.
"""

import difflib
import re
import unicodedata

# Minimum score to offer a pair.  Kept low: wrong suggestions are cheaper
# than silently missing a real duplicate.
MIN_SCORE = 32.0

# At most this many suggestions are kept per CRM product AND per site
# product (the union is returned), so one side cannot starve the other.
LIMIT_PER_SIDE = 5

_WHITESPACE = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
# Catalogue/article codes with at least two separators, e.g. 023-1905-000,
# 906-0404-100, 022-1213-A00.  Two-part ranges like "180-220" are not codes.
_ARTICLE_CODE = re.compile(
    r"\d{2,5}(?:[-/][A-Za-z0-9]{1,8}){2,3}"
)


def _normalize(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold()
    text = _NON_ALNUM.sub(" ", text)
    return _WHITESPACE.sub(" ", text).strip()


def _compact(value):
    return _normalize(value).replace(" ", "")


def _tokens(value):
    normalized = _normalize(value)
    return tuple(normalized.split()) if normalized else ()


def _article_codes(raw):
    return {_compact(match.group(0)) for match in _ARTICLE_CODE.finditer(str(raw or ""))}


def _model_tokens(raw):
    """Model codes such as EE62CE, WEL16000, 6501.

    Mixed letter/digit tokens are the useful ones.  Pure digit tokens are
    only included from four digits on, so generic counts ("3", "100") do
    not match everything.
    """
    found = set()
    for token in _tokens(raw):
        has_alpha = any(ch.isalpha() for ch in token)
        has_digit = any(ch.isdigit() for ch in token)
        if has_alpha and has_digit and len(token) >= 3:
            found.add(token)
        elif token.isdigit() and len(token) >= 4:
            found.add(token)
    return found


def _prepare_keys(names):
    keys = []
    for raw in names:
        if not raw:
            continue
        normalized = _normalize(raw)
        if not normalized:
            continue
        keys.append({
            "raw": raw,
            "norm": normalized,
            "compact": _compact(raw),
            "tokens": frozenset(_tokens(raw)),
            "article_codes": _article_codes(raw),
            "model_tokens": _model_tokens(raw),
        })
    return keys


def _get(row, key, default=None):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


def prepare_crm(row, aliases=()):
    names = [_get(row, "name")] + [a for a in aliases if a]
    product_code = _get(row, "product_code")
    keys = _prepare_keys(names)
    model_tokens = set(_model_tokens(product_code)) if product_code else set()
    for key in keys:
        model_tokens.update(key["model_tokens"])
    brand = _get(row, "brand")
    return {
        "id": _get(row, "id"),
        "name": _get(row, "name"),
        "brand": brand,
        "brand_key": _compact(brand),
        "brand_tokens": frozenset(_tokens(brand)),
        "product_code": product_code,
        "code_key": _compact(product_code),
        "keys": keys,
        "model_tokens": model_tokens,
    }


def prepare_site(row):
    brand = _get(row, "brand_name")
    return {
        "id": _get(row, "id"),
        "name": _get(row, "name"),
        "brand": brand,
        "brand_key": _compact(brand),
        "brand_tokens": frozenset(_tokens(brand)),
        "keys": _prepare_keys([_get(row, "name")]),
    }


def _brand_compatible(crm, site):
    """Both sides have a brand?  Then the brands must be the same one.

    Compact equality covers case/spacing ("GAT MATIC" vs "GATMATIC") and a
    token overlap covers punctuation variants.  A brand missing on either
    side is unknown, not incompatible, so the candidate stays eligible.
    """
    left = crm["brand_key"]
    right = site["brand_key"]
    if not left or not right:
        return True
    if left == right:
        return True
    if len(left) >= 3 and (left in right or right in left):
        return True
    left_tokens = crm["brand_tokens"]
    right_tokens = site["brand_tokens"]
    if left_tokens and right_tokens:
        shared = len(left_tokens & right_tokens)
        if shared / min(len(left_tokens), len(right_tokens)) >= 0.5:
            return True
    return False


def _lcs_ratio(left, right):
    if not left or not right:
        return 0.0
    match = difflib.SequenceMatcher(None, left, right).find_longest_match(
        0, len(left), 0, len(right)
    )
    return match.size / min(len(left), len(right))


def _score_keys(crm, crm_key, site_key):
    left = crm_key["compact"]
    right = site_key["compact"]
    reasons = []

    if crm_key["norm"] == site_key["norm"]:
        score = 220.0
        reasons.append("isti naziv")
    elif left == right:
        score = 190.0
        reasons.append("isti naziv (normalizovan)")
    elif (
        min(len(left), len(right)) >= 4
        and (left in right or right in left)
    ):
        score = 150.0
        reasons.append("naziv sadrži model")
    else:
        similarity = difflib.SequenceMatcher(None, left, right).ratio()
        crm_tokens = crm_key["tokens"]
        site_tokens = site_key["tokens"]
        shared = len(crm_tokens & site_tokens)
        union = len(crm_tokens | site_tokens)
        jaccard = shared / union if union else 0.0
        containment = (
            shared / min(len(crm_tokens), len(site_tokens))
            if crm_tokens and site_tokens else 0.0
        )
        if len(left) <= len(right):
            short_tokens, long_compact = crm_tokens, right
        else:
            short_tokens, long_compact = site_tokens, left
        total = sum(len(token) for token in short_tokens) or 1
        covered = sum(
            len(token) for token in short_tokens
            if len(token) >= 2 and token in long_compact
        )
        token_coverage = covered / total
        longest = _lcs_ratio(left, right)
        score = 100.0 * (
            0.40 * similarity
            + 0.20 * containment
            + 0.10 * jaccard
            + 0.20 * token_coverage
            + 0.10 * longest
        )
        reasons.append(f"sličan naziv ({similarity:.0%})")

    bonus = 0.0
    bonus_reasons = []

    shared_codes = crm_key["article_codes"] & site_key["article_codes"]
    if shared_codes:
        bonus = max(bonus, 100.0)
        bonus_reasons.append("ista šifra")

    code_key = crm["code_key"]
    if len(code_key) >= 3 and code_key in right:
        bonus = max(bonus, 100.0)
        bonus_reasons.append("šifra u nazivu")

    crm_models = crm_key["model_tokens"]
    site_models = site_key["model_tokens"]
    for crm_token in crm_models:
        for site_token in site_models:
            if crm_token == site_token:
                bonus = max(bonus, 70.0)
                bonus_reasons.append("isti model")
            else:
                ratio = difflib.SequenceMatcher(
                    None, crm_token, site_token
                ).ratio()
                if ratio >= 0.82:
                    bonus = max(bonus, 40.0 * ratio)
                    bonus_reasons.append("sličan model")
        if len(crm_token) >= 4 and crm_token in right:
            bonus = max(bonus, 60.0)
            bonus_reasons.append("model u nazivu")
    for site_token in site_models:
        if len(site_token) >= 4 and site_token in left:
            bonus = max(bonus, 60.0)
            bonus_reasons.append("model u nazivu")

    reasons.extend(bonus_reasons)
    return score + bonus, reasons


def score_prepared(crm, site):
    """Best score across the CRM name/aliases against the site name."""
    best_score = 0.0
    best_reasons = []
    for crm_key in crm["keys"]:
        for site_key in site["keys"]:
            score, reasons = _score_keys(crm, crm_key, site_key)
            if score > best_score:
                best_score = score
                best_reasons = reasons
    return best_score, best_reasons


def score_pair(crm_row, site_row, aliases=()):
    """Convenience wrapper for tests/one-off checks on raw rows."""
    if isinstance(site_row, dict) and "keys" in site_row:
        site = site_row
    else:
        site = prepare_site(site_row)
    if isinstance(crm_row, dict) and "keys" in crm_row:
        crm = crm_row
    else:
        crm = prepare_crm(crm_row, aliases=aliases)
    if not _brand_compatible(crm, site):
        return 0.0, ["brend se ne poklapa"]
    return score_prepared(crm, site)


def build_suggestions(crm_rows, site_rows, aliases_by_crm=None,
                      limit_per_side=LIMIT_PER_SIDE, min_score=MIN_SCORE):
    """Return candidate pair dicts between two already-filtered row sets.

    ``crm_rows`` and ``site_rows`` must contain only unlinked products.  The
    result contains the union of the top ``limit_per_side`` candidates for
    each CRM product and for each site product, so a product can have more
    than one suggestion (and a candidate can be offered to several rows).
    Exact name matches are included.
    """
    aliases_by_crm = aliases_by_crm or {}
    crm_prepared = [
        prepare_crm(row, aliases_by_crm.get(_get(row, "id"), ()))
        for row in crm_rows
    ]
    site_prepared = [prepare_site(row) for row in site_rows]

    scored = {}
    for crm in crm_prepared:
        for site in site_prepared:
            if not _brand_compatible(crm, site):
                continue
            score, reasons = score_prepared(crm, site)
            if score >= min_score:
                scored[(crm["id"], site["id"])] = (score, reasons)

    by_crm = {}
    by_site = {}
    for (crm_id, site_id), (score, _reasons) in scored.items():
        by_crm.setdefault(crm_id, []).append((score, site_id))
        by_site.setdefault(site_id, []).append((score, crm_id))

    # An exact (normalized) name match is already an unambiguous answer; do
    # not bury it under fuzzy alternatives on either side.  When no exact
    # match exists, several candidates are kept on purpose.
    exact_pairs = {
        pair for pair, (_score, reasons) in scored.items()
        if any(
            reason in ("isti naziv", "isti naziv (normalizovan)")
            for reason in reasons
        )
    }
    exact_crm_ids = {crm_id for crm_id, _site_id in exact_pairs}
    exact_site_ids = {site_id for _crm_id, site_id in exact_pairs}

    selected = set()
    for crm_id, items in by_crm.items():
        if crm_id in exact_crm_ids:
            items = [
                (score, site_id) for score, site_id in items
                if (crm_id, site_id) in exact_pairs
            ]
        else:
            items = [
                (score, site_id) for score, site_id in items
                if site_id not in exact_site_ids
            ]
        for score, site_id in sorted(
            items, key=lambda item: (-item[0], item[1])
        )[:limit_per_side]:
            selected.add((crm_id, site_id))
    for site_id, items in by_site.items():
        if site_id in exact_site_ids:
            items = [
                (score, crm_id) for score, crm_id in items
                if (crm_id, site_id) in exact_pairs
            ]
        else:
            items = [
                (score, crm_id) for score, crm_id in items
                if crm_id not in exact_crm_ids
            ]
        for score, crm_id in sorted(
            items, key=lambda item: (-item[0], item[1])
        )[:limit_per_side]:
            selected.add((crm_id, site_id))

    suggestions = []
    for crm_id, site_id in selected:
        score, reasons = scored[(crm_id, site_id)]
        suggestions.append({
            "crm_id": crm_id,
            "site_id": site_id,
            "score": round(score, 1),
            "reason": "; ".join(dict.fromkeys(reasons)),
        })
    suggestions.sort(
        key=lambda item: (-item["score"], item["crm_id"], item["site_id"])
    )
    return suggestions
