"""Contact services (P5-pre): the shared directory (Zajednički imenik).

Business logic for the contacts app; route modules keep HTTP concerns
(services-layer pattern, P2 stage 4). Conventions enforced here:

  * NO deletes: a contact archives (archived flag) -- the directory is
    master data referenced by rent/poslovi/ponude/radni nalozi, so a row
    never disappears (blueprint §4 rule 5).
  * Names resolve at read time: callers store contact ids, views join for
    the display name. Renaming a contact = editing one master row.
  * Roles are rows in contact_roles (fixed CONTACT_ROLES list); a contact
    may hold several roles at once. Role filtering is the AND-able
    `role IN (...)` read below, not a boolean column.
  * KIND is exactly one of CONTACT_KINDS: 'company' (legal entity: PIB/MB/
    account) or 'person' (first/last name, JMBG, job_title). The service
    rejects an empty display_name and normalizes kind/role values so the
    fixed lists stay closed.
  * user_id (employee role -> login account) is an optional link --
    set/cleared through update_contact only, never touched by archive.

The directory is the ONLY party registry (user decision 2026-09-16: the
deals-spine customers tables were removed). Every module -- rent, offers,
future poslovi/radni nalozi -- reads parties from here.
"""
import re
import unicodedata

from qp_crm.shared.db import get_db

from qp_crm.shared.schema import CONTACT_KINDS, CONTACT_ROLES

_VALID_KINDS = frozenset(CONTACT_KINDS)
_VALID_ROLES = frozenset(CONTACT_ROLES)

# Fields every caller may pass; update_contact whitelists on this set so a
# form can never write a column this module does not own.
_CONTACT_FIELDS = (
    "kind", "display_name", "first_name", "last_name", "jmbg", "pib", "mb",
    "account", "billing_address", "city", "postal_code", "country", "email",
    "phone", "job_title", "user_id", "notes",
)


def _utcnow_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _search_norm(s):
    """Python twin of the SQL norm() function (shared/db.py) — used to
    NORMALIZE THE QUERY TERMS before they go into LIKE ? patterns. The
    column side is normalized in SQL by norm(); both sides must fold the
    same way or 'Cacak' would never hit 'Čačak'.
    """
    s = " ".join((s or "").split()).casefold()
    s = "".join(c for c in unicodedata.normalize("NFD", s)
                if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^\w\s@+]", "", s)  # drop punctuation, keep @/+ for email/phone
    s = " ".join(s.split())
    return s.strip(" .,-")


def list_contacts(include_archived=False, search="", roles=None, kind=None,
                  country=None, page=None, per_page=None):
    """Directory rows for lists/pickers, alphabetically.

    roles:   None = all; a sequence filters to contacts holding ANY of the
             given roles (a supplier+client contact matches both).
    kind:    None = all; 'company' | 'person'.
    country: None = all; exact match on contacts.country (dropdown values
             come from the shared countries list, so exact == case-true).
    Search is FUZZY over display_name, first/last, pib, mb, jmbg, email,
    phone, city, billing_address, postal_code, account AND notes (2026-09-24
    user request): diacritics-folded + casefolded both sides, trailing junk
    ('Beograd...', spaces) ignored, punctuation-insensitive for phone/
    account digits. Each whitespace-separated word must hit somewhere
    (AND), so 'toyota zrenjaninski' narrows instead of OR-ing wide.

    page/per_page: when per_page is given, returns
    (rows, total_count) with LIMIT/OFFSET pushed into SQL -- the 2000+
    contact list renders one page at a time (same pagination model as the
    offer list). page is 1-based; out-of-range pages clamp to page 1 via
    the route. Without per_page the all-rows behavior stays intact for
    pickers (_directory_party_choices etc. must NOT paginate).
    """
    conn = get_db()
    cur = conn.cursor()
    sql = "SELECT DISTINCT c.* FROM contacts c"
    count_sql = ("SELECT COUNT(DISTINCT c.id) FROM contacts c")
    clauses, params = [], []
    if roles:
        wanted = [r for r in (roles or []) if r in _VALID_ROLES]
        if wanted:
            placeholders = ",".join("?" for _ in wanted)
            join = (f" JOIN contact_roles cr ON cr.contact_id = c.id "
                    f"AND cr.role IN ({placeholders})")
            sql += join
            count_sql += join
            params += wanted
    if not include_archived:
        clauses.append("c.archived = 0")
    if kind in _VALID_KINDS:
        clauses.append("c.kind = ?")
        params.append(kind)
    if country:
        clauses.append("c.country = ?")
        params.append(country)
    if search:
        terms = [t for t in _search_norm(search).split() if t]
        if terms:
            # one haystack expression per field; each term must hit SOME
            # field (AND across terms). LIKE with ? params only — no user
            # text is ever interpolated into SQL.
            haystacks = [
                "norm(c.display_name)", "norm(c.first_name)",
                "norm(c.last_name)", "norm(c.pib)", "norm(c.mb)",
                "norm(c.jmbg)", "norm(c.email)", "norm(c.phone)",
                "norm(c.city)", "norm(c.billing_address)",
                "norm(c.postal_code)", "norm(c.account)", "norm(c.notes)",
            ]
            term_clauses = []
            for t in terms:
                like = f"%{t}%"
                term_clauses.append("(" + " OR ".join(
                    f"{h} LIKE ?" for h in haystacks) + ")")
                params += [like] * len(haystacks)
            clauses.append("(" + " AND ".join(term_clauses) + ")")
    if clauses:
        where = " WHERE " + " AND ".join(clauses)
        sql += where
        count_sql += where
    sql += " ORDER BY c.display_name COLLATE NOCASE"
    if per_page:
        offset = (max(page or 1, 1) - 1) * per_page
        sql += f" LIMIT {int(per_page)} OFFSET {int(offset)}"
    sql += ";"
    cur.execute(sql, params)
    rows = cur.fetchall()
    if not per_page:
        # picker mode: same typo fallback when the LIKE layer is empty
        # (pickers must find 'Cacck' too) -- fallback returns a plain list.
        if not rows and search:
            conn.close()
            return _typo_fallback(search, include_archived=include_archived,
                                  kind=kind, country=country, roles=roles)
        conn.close()
        return rows
    cur.execute(count_sql, params)
    total = cur.fetchone()[0]
    conn.close()
    if total == 0 and search:
        # LIKE layer empty -> typo fallback (2026-09-24 user request):
        # Damerau-Levenshtein <= 2 per word over the same haystack fields,
        # same filters (archived/kind/country/roles) applied in Python.
        rows = _typo_fallback(search, include_archived=include_archived,
                              kind=kind, country=country, roles=roles)
        total = len(rows)
    return rows, total


# ---------------------------------------------------------------------------
# typo fallback (2026-09-24 user request: 'Cacck' should hit 'Čačak')

def _damerau_levenshtein_within(a, b, max_dist):
    """Damerau-Levenshtein (OSA) distance with an early exit: returns
    max_dist+1 as soon as the distance provably exceeds max_dist. Words
    shorter than 4 chars are never compared (a 1-char difference in a
    3-letter word is half the word — noise, not a typo)."""
    la, lb = len(a), len(b)
    if la < 4 or lb < 4 or abs(la - lb) > max_dist:
        return max_dist + 1
    prev2 = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        best_row = cur[0]
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                v = min(v, prev2[j - 2] + 1)  # transposition ('teh' <-> 'the')
            cur[j] = v
            best_row = min(best_row, v)
        if best_row > max_dist:
            return max_dist + 1
        prev2, prev = prev, cur
    return prev[lb]


_TYPO_FIELDS = ("display_name", "first_name", "last_name", "pib", "mb",
                "jmbg", "email", "phone", "city", "billing_address",
                "postal_code", "account")


def _typo_fallback(search, include_archived=False, kind=None, country=None,
                   roles=None):
    """Whole-table scan matching query words by edit distance <= 2.

    Runs ONLY when the LIKE layer returned zero rows (so the ~100 ms scan
    never taxes normal searches). Same field set as the LIKE haystack
    minus notes (free text is too noisy for edit-distance matching).
    Roles filter applies via roles_of per candidate — candidates are few.
    Returns rows ordered alphabetically (same shape as list_contacts).
    """
    terms = [t for t in _search_norm(search).split() if t]
    if not terms:
        return []
    conn = get_db()
    cur = conn.cursor()
    sql = "SELECT * FROM contacts WHERE archived = ?"
    params: list = [0 if not include_archived else include_archived]
    if kind in _VALID_KINDS:
        sql += " AND kind = ?"
        params.append(kind)
    if country:
        sql += " AND country = ?"
        params.append(country)
    cur.execute(sql + ";", params)
    candidates = cur.fetchall()
    conn.close()

    wanted_roles = {r for r in (roles or []) if r in _VALID_ROLES}
    hits = []
    for row in candidates:
        # every term must fuzzy-hit SOME field of this contact (AND)
        matched_all = True
        for t in terms:
            hit = False
            for field in _TYPO_FIELDS:
                value = row[field]
                if not value:
                    continue
                # numbers/emails: substring-ish tolerance via distance on
                # the whole value; names/cities: word-level
                words = _search_norm(value).split()
                if any(_damerau_levenshtein_within(t, w, 2) <= 2 for w in words):
                    hit = True
                    break
            if not hit:
                matched_all = False
                break
        if not matched_all:
            continue
        if wanted_roles:
            row_roles = set(roles_of(row["id"]))
            if not wanted_roles & row_roles:
                continue
        hits.append(row)
    hits.sort(key=lambda r: r["display_name"].casefold())
    return hits


def get_contact(contact_id):
    """One contact row plus its roles (roles list in row['roles'])."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM contacts WHERE id = ?;", (contact_id,))
    row = cur.fetchone()
    if row is not None:
        cur.execute(
            "SELECT role FROM contact_roles WHERE contact_id = ? ORDER BY role;",
            (contact_id,),
        )
        row = dict(row)
        row["roles"] = [r["role"] for r in cur.fetchall()]
    conn.close()
    return row


def _registry_conflict(conn, pib, mb, exclude_id=None):
    """First conflicting contact for a PIB/MB value, or None (T4, user
    request 2026-10-02: 'pib i mb su jedinstveni — dve musterije ne mogu
    da imaju isti pib ni mb'). Empty/NULL values never conflict. Returns
    (contact_id, display_name, which_field) for the error message.
    """
    cur = conn.cursor()
    for field, value in (("pib", (pib or "").strip()), ("mb", (mb or "").strip())):
        if not value:
            continue
        if exclude_id is not None:
            cur.execute(
                f"SELECT id, display_name FROM contacts WHERE {field} = ? "
                "AND id != ? AND archived = 0 LIMIT 1;",
                (value, exclude_id),
            )
        else:
            cur.execute(
                f"SELECT id, display_name FROM contacts WHERE {field} = ? "
                "AND archived = 0 LIMIT 1;",
                (value,),
            )
        hit = cur.fetchone()
        if hit is not None:
            return hit["id"], hit["display_name"], field.upper()
    return None


def create_contact(display_name, kind="company", roles=(), fields=None):
    """Create a directory entry. Returns (ok, id_or_message).

    display_name is mandatory for both kinds (a person without a name is
    not an entry). roles outside the fixed list are ignored silently --
    same closed-list discipline as set_user_modules.
    """
    display_name = (display_name or "").strip()
    if not display_name:
        return False, "Naziv kontakta je obavezan."
    if kind not in _VALID_KINDS:
        kind = "company"
    fields = fields or {}
    clean_roles = sorted({r for r in (roles or []) if r in _VALID_ROLES})

    conn = get_db()
    cur = conn.cursor()
    # T4 (user request 2026-10-02): PIB/MB su jedinstveni u aktivnom
    # imeniku — odbij unos sa jasnom porukom umesto da nastane duplikat.
    conflict = _registry_conflict(conn, fields.get("pib"), fields.get("mb"))
    if conflict is not None:
        conn.close()
        other_id, other_name, field = conflict
        return False, (f"{field} već postoji u imeniku: "
                       f"{other_name} (kontakt {other_id}). "
                       "Dve musterije ne mogu imati isti PIB/MB.")
    cur.execute(
        """
        INSERT INTO contacts (kind, display_name, first_name, last_name, jmbg,
                              pib, mb, account, billing_address, city,
                              postal_code, country,
                              email, phone, job_title, user_id,
                              notes, created_at, archived)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0);
        """,
        (
            kind,
            display_name,
            (fields.get("first_name") or "").strip(),
            (fields.get("last_name") or "").strip(),
            (fields.get("jmbg") or "").strip(),
            (fields.get("pib") or "").strip(),
            (fields.get("mb") or "").strip(),
            (fields.get("account") or "").strip(),
            (fields.get("billing_address") or "").strip(),
            (fields.get("city") or "").strip(),
            (fields.get("postal_code") or "").strip(),
            (fields.get("country") or "").strip(),
            (fields.get("email") or "").strip(),
            (fields.get("phone") or "").strip(),
            (fields.get("job_title") or "").strip(),
            fields.get("user_id") or None,
            (fields.get("notes") or "").strip(),
            _utcnow_iso(),
        ),
    )
    contact_id = cur.lastrowid
    for role in clean_roles:
        cur.execute(
            "INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?, ?);",
            (contact_id, role),
        )
    conn.commit()
    conn.close()
    return True, contact_id


def update_contact(contact_id, display_name, kind=None, roles=None, fields=None):
    """Edit master data (and replace the role set when roles is not None).

    Rename is safe by design: everything links by id. Returns
    (ok, id_or_message).
    """
    display_name = (display_name or "").strip()
    if not display_name:
        return False, "Naziv kontakta je obavezan."
    fields = fields or {}
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, kind FROM contacts WHERE id = ?;", (contact_id,))
    row = cur.fetchone()
    if row is None:
        conn.close()
        return False, "Kontakt nije pronađen."
    new_kind = kind if kind in _VALID_KINDS else row["kind"]

    # T4 (user request 2026-10-02): PIB/MB jedinstveni — izmena ne sme
    # pokupiti tuđi registarski broj (svoj id se isključuje).
    conflict = _registry_conflict(conn, fields.get("pib"), fields.get("mb"),
                                  exclude_id=contact_id)
    if conflict is not None:
        conn.close()
        other_id, other_name, field = conflict
        return False, (f"{field} već postoji u imeniku: "
                       f"{other_name} (kontakt {other_id}). "
                       "Dve musterije ne mogu imati isti PIB/MB.")

    writable = tuple(_CONTACT_FIELDS)
    assignments, params = ["display_name = ?", "kind = ?"], [display_name, new_kind]
    for field in writable:
        if field in ("kind", "display_name"):
            continue
        value = fields.get(field)
        if field == "user_id":
            value = value or None
        else:
            value = (value or "").strip()
        assignments.append(f"{field} = ?")
        params.append(value)
    params.append(contact_id)
    cur.execute(
        f"UPDATE contacts SET {', '.join(assignments)} WHERE id = ?;", params)

    if roles is not None:
        clean_roles = sorted({r for r in roles if r in _VALID_ROLES})
        cur.execute("DELETE FROM contact_roles WHERE contact_id = ?;", (contact_id,))
        for role in clean_roles:
            cur.execute(
                "INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?, ?);",
                (contact_id, role),
            )
    conn.commit()
    conn.close()
    return True, contact_id


def set_contact_archived(contact_id, archived):
    """Archive (never delete) a contact. Returns (ok, message)."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM contacts WHERE id = ?;", (contact_id,))
    if cur.fetchone() is None:
        conn.close()
        return False, "Kontakt nije pronađen."
    cur.execute("UPDATE contacts SET archived = ? WHERE id = ?;",
                (1 if archived else 0, contact_id))
    conn.commit()
    conn.close()
    return True, "ok"


def roles_of(contact_id):
    """Role names held by one contact (empty list when unknown)."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT role FROM contact_roles WHERE contact_id = ? ORDER BY role;",
        (contact_id,),
    )
    roles = [r["role"] for r in cur.fetchall()]
    conn.close()
    return roles


def contacts_by_role(role, include_archived=False):
    """All contacts holding exactly one role (picker feed).

    Unknown role names return an empty list, keeping the fixed list closed.
    """
    if role not in _VALID_ROLES:
        return []
    return list_contacts(include_archived=include_archived, roles=[role])


# ---------------------------------------------------------------------------
# cross-module lookup feeds (read-only views over the directory)
# ---------------------------------------------------------------------------

def directory_choices(roles=None, include_archived=False):
    """(id, label) feed for shared pickers in rent/ponude/poslovi.

    Label shape: display name + role hint + distinguishing document number
    (PIB for companies, JMBG for persons) so same-named entries stay
    tellable apart in a dropdown.
    """
    rows = list_contacts(include_archived=include_archived, roles=roles)
    choices = []
    for row in rows:
        badge = row["pib"] or row["jmbg"] or ""
        label = row["display_name"] + (f" ({badge})" if badge else "")
        choices.append((row["id"], label))
    return choices


def find_by_user_id(user_id):
    """Directory entry linked to an app login account, or None."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM contacts WHERE user_id = ?;", (user_id,))
    row = cur.fetchone()
    conn.close()
    return row


def set_contact_user_link(contact_id, user_id):
    """Bind (or unbind, user_id None) a directory contact to a login
    account. Returns (ok, message).

    Admin-side helper (Admin -> Users -> 'Kontakt u imeniku'): ONE login
    account maps to AT MOST ONE directory entry -- binding to a contact
    already held by ANOTHER account clears that account's stale link
    first, so the invariant 'no user_id on two contacts' holds without
    manual cleanup. Also clears the mirror link from the previous contact
    when an account is re-pointed.
    """
    conn = get_db()
    cur = conn.cursor()
    if user_id is not None:
        cur.execute("SELECT id FROM users WHERE id = ?;", (user_id,))
        if cur.fetchone() is None:
            conn.close()
            return False, "Nalog nije pronađen."
        # one account -> one contact: free the account from any other contact
        cur.execute("UPDATE contacts SET user_id = NULL WHERE user_id = ? AND id != ?;",
                    (user_id, contact_id))
    # one contact -> one account: free the contact from any other account
    cur.execute("SELECT user_id FROM contacts WHERE id = ?;", (contact_id,))
    row = cur.fetchone()
    if row is None:
        conn.close()
        return False, "Kontakt nije pronađen."
    cur.execute("UPDATE contacts SET user_id = ? WHERE id = ?;",
                (user_id, contact_id))
    conn.commit()
    conn.close()
    return True, "ok"


def user_link_choices():
    """(id, username, linked_contact_id, linked_contact_name) for the
    Admin -> Users dropdown: every active login account plus what it
    currently points to (NULL when unlinked)."""
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT u.id, COALESCE(u.display_name, u.username) AS username,
               c.id AS contact_id, c.display_name AS contact_name
        FROM users u
        LEFT JOIN contacts c ON c.user_id = u.id
        WHERE u.is_active = 1
        ORDER BY u.username;
        """)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


# ---------------------------------------------------------------------------
# contact locations (sites of one contact -- the directory's own children)
# ---------------------------------------------------------------------------

def list_contact_locations(contact_id):
    """All EXTRA site rows of one contact, oldest first.

    The contact's MAIN address (contacts.billing_address + city) is the
    DEFAULT site by user decision (2026-09-24): it is NOT a table row --
    it exists virtually as location id 0 (MAIN_LOCATION_ID). Only EXTRA
    objects (dvorište, drugi magacin, gradilište) live in
    contact_locations, so the 1600+ single-address contacts from the
    musterije import carry zero extra rows. Use location_choices() for
    picker feeds -- it merges the default with the extras.
    """
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM contact_locations WHERE contact_id = ? ORDER BY id;",
        (contact_id,),
    )
    rows = cur.fetchall()
    conn.close()
    return rows


# Virtual location id: "Glavna adresa" of a contact. It is never a
# contact_locations row -- pickers resolve it live from the contacts row,
# so editing the main address updates the default site everywhere.
MAIN_LOCATION_ID = 0


def location_choices(contact_id, include_default=True):
    """Site picker feed for ONE contact: default address + extra sites.

    Returns dicts (2026-09-24 user request: locations carry postal code
    and country):
      {id, label, address, city, postal_code, country}
      * id MAIN_LOCATION_ID (0) = the contact's main billing address,
        present whenever the contact HAS one (and include_default);
      * then every contact_locations row by its real id.
    The label "Glavna adresa" sorts first so pickers default to it.
    """
    contact = get_contact(contact_id)
    if contact is None:
        return []
    choices = []
    main_address = (contact["billing_address"] or "").strip()
    if include_default and main_address:
        choices.append({
            "id": MAIN_LOCATION_ID,
            "label": "Glavna adresa",
            "address": main_address,
            "city": (contact["city"] or "").strip(),
            "postal_code": (contact.get("postal_code") or "").strip()
            if "postal_code" in contact.keys() else "",
            "country": (contact["country"] or "").strip(),
        })
    for row in list_contact_locations(contact_id):
        address = (row["address"] or "").strip()
        label = row["name"] or address or f"Lokacija #{row['id']}"
        choices.append({
            "id": row["id"],
            "label": label,
            "address": address,
            "city": (row["city"] or "").strip(),
            "postal_code": (row["postal_code"] or "").strip(),
            "country": (row["country"] or "").strip(),
        })
    return choices


def resolve_location(contact_id, location_id):
    """Resolve a picked site to its full address dict for snapshot fields.

    location_id MAIN_LOCATION_ID (0/None) resolves the contact's MAIN
    billing address; a real id resolves the contact_locations row (404-
    safe: an unknown id or a site of ANOTHER contact returns None --
    never leak another party's address).

    Returns {address, city, postal_code, country} or None.
    """
    contact = get_contact(contact_id)
    if contact is None:
        return None
    if location_id in (None, "", MAIN_LOCATION_ID):
        return {
            "address": (contact["billing_address"] or "").strip(),
            "city": (contact["city"] or "").strip(),
            "postal_code": (contact.get("postal_code") or "").strip()
            if "postal_code" in contact.keys() else "",
            "country": (contact["country"] or "").strip(),
        }
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT address, city, postal_code, country FROM contact_locations "
        "WHERE id = ? AND contact_id = ?;",
        (location_id, contact_id),
    )
    row = cur.fetchone()
    conn.close()
    if row is None:
        return None
    return {
        "address": (row["address"] or "").strip(),
        "city": (row["city"] or "").strip(),
        "postal_code": (row["postal_code"] or "").strip(),
        "country": (row["country"] or "").strip(),
    }


def create_contact_location(contact_id, name, address="", city="",
                            contact_name="", contact_phone="", notes="",
                            postal_code="", country=""):
    """Add a site to a contact. Returns (ok, id_or_message)."""
    name = (name or "").strip()
    if not name:
        return False, "Naziv lokacije je obavezan."
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM contacts WHERE id = ?;", (contact_id,))
    if cur.fetchone() is None:
        conn.close()
        return False, "Kontakt nije pronađen."
    cur.execute(
        """
        INSERT INTO contact_locations (contact_id, name, address, city,
                                       postal_code, country,
                                       contact_name, contact_phone, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (contact_id, name, (address or "").strip(), (city or "").strip(),
         (postal_code or "").strip(), (country or "").strip(),
         (contact_name or "").strip(), (contact_phone or "").strip(),
         (notes or "").strip()),
    )
    location_id = cur.lastrowid
    conn.commit()
    conn.close()
    return True, location_id


def update_contact_location(location_id, name, address="", city="",
                            contact_name="", contact_phone="", notes="",
                            postal_code="", country=""):
    """Edit one site row. Returns (ok, message)."""
    name = (name or "").strip()
    if not name:
        return False, "Naziv lokacije je obavezan."
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM contact_locations WHERE id = ?;", (location_id,))
    if cur.fetchone() is None:
        conn.close()
        return False, "Lokacija nije pronađena."
    cur.execute(
        """
        UPDATE contact_locations SET name = ?, address = ?, city = ?,
                                     postal_code = ?, country = ?,
                                     contact_name = ?, contact_phone = ?, notes = ?
        WHERE id = ?;
        """,
        (name, (address or "").strip(), (city or "").strip(),
         (postal_code or "").strip(), (country or "").strip(),
         (contact_name or "").strip(), (contact_phone or "").strip(),
         (notes or "").strip(), location_id),
    )
    conn.commit()
    conn.close()
    return True, "ok"


def linked_documents(contact_id):
    """Everything across modules that references one directory entry.

    Read-time joins over the consumers' id links (offers.contact_id,
    rent_contracts.contact_id); issued documents stay frozen snapshots, so
    this list is WHO the party did business with, resolved live.
    """
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT 'offer' AS doc_type, id, offer_number AS doc_number,
               date AS doc_date, client_name AS title_hint, NULL AS url_id
        FROM offers WHERE contact_id = ?
        UNION ALL
        SELECT 'rent_contract' AS doc_type, id, contract_number AS doc_number,
               contract_date AS doc_date, client_name AS title_hint, NULL AS url_id
        FROM rent_contracts WHERE contact_id = ?
        ORDER BY doc_date, doc_type;
        """,
        (contact_id, contact_id),
    )
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    # Klikabilni linkovi (user request 2026-10-02): naziv dokumenta u
    # imeniku vodi pravo na dokument — ponuda na edit stranicu (tamo je
    # i PDF/view), ugovor na edit formu. URL se slaže ovde da template
    # ostane čist; prefiksi su dvostruki (bp prefix + route prefix,
    # npr. /offer/offers/... i /rent/contracts/...).
    for r in rows:
        if r["doc_type"] == "offer":
            r["url"] = f"/offer/offers/{r['id']}/edit"
        elif r["doc_type"] == "rent_contract":
            r["url"] = f"/rent/contracts/edit/{r['id']}"
        else:
            r["url"] = None
    return rows


# ---------------------------------------------------------------------------
# duplicate scanner (T3, user request 2026-10-02): predlozi spajanja ili
# dodavanja adrese kao lokacije + ručno brisanje duplikata
# ---------------------------------------------------------------------------

def find_duplicate_groups():
    """Duplicate suspects across the ACTIVE directory, grouped.

    Sigurni duplikat = isti PIB, ILI isti MB uz sličan naziv (containment
    nakon dijakritičnog folda), ILI isti normalizovan naziv. Sumnjivac =
    isti MB uz nepovezana imena (izvorna greška: dve firme dele registarski
    broj) — NE sme auto-merge, korisnik odlučuje.

    Returns list of dicts:
      {kind: 'pib'|'mb'|'name', confident: bool, contacts: [row dicts]}
    """
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, display_name, pib, mb, city, billing_address, email, phone "
        "FROM contacts WHERE archived = 0 ORDER BY display_name COLLATE NOCASE;"
    )
    rows = cur.fetchall()
    conn.close()

    def fold(s):
        s = " ".join((s or "").split()).casefold()
        s = "".join(c for c in unicodedata.normalize("NFD", s)
                    if unicodedata.category(c) != "Mn")
        return s

    def similar(n1, n2):
        f1, f2 = fold(n1), fold(n2)
        return bool(f1) and bool(f2) and (f1 in f2 or f2 in f1)

    by_pib, by_mb, by_name = {}, {}, {}
    groups = []

    def add_group(kind, confident, a, b):
        pair = tuple(sorted((a["id"], b["id"])))
        for g in groups:
            if tuple(sorted((c["id"] for c in g["contacts"]))) == pair:
                if confident and not g["confident"]:
                    g["confident"] = True
                    g["kind"] = kind
                return
        groups.append({
            "kind": kind,
            "confident": confident,
            "contacts": [dict(a), dict(b)],
        })

    for r in rows:
        if r["pib"] and r["pib"].strip():
            k = r["pib"].strip()
            if k in by_pib:
                add_group("pib", True, by_pib[k], r)
            else:
                by_pib[k] = r
        if r["mb"] and r["mb"].strip():
            k = r["mb"].strip()
            if k in by_mb:
                add_group("mb", similar(by_mb[k]["display_name"], r["display_name"]),
                          by_mb[k], r)
            else:
                by_mb[k] = r
        nk = fold(r["display_name"])
        if nk:
            if nk in by_name:
                add_group("name", True, by_name[nk], r)
            else:
                by_name[nk] = r

    groups.sort(key=lambda g: (not g["confident"], g["kind"]))
    return groups


def merge_contacts(keep_id, drop_id):
    """Merge drop_id INTO keep_id (T3). The drop row is DELETED — user
    explicitly approved deletion of duplicates ('za brisanje duplikata'),
    overriding the no-delete convention for this exact flow only.

    Moves to keep: roles (union), locations (re-parented), document links
    (offers.contact_id / rent_contracts.contact_id), user link when keep
    has none. Snapshot fields on issued documents are NOT touched.
    Returns (ok, message).
    """
    if keep_id == drop_id:
        return False, "Ne može se spojiti kontakt sa samim sobom."
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM contacts WHERE id IN (?, ?);", (keep_id, drop_id))
    found = {r["id"] for r in cur.fetchall()}
    if len(found) != 2:
        conn.close()
        return False, "Jedan od kontakata ne postoji."

    # roles: union into keep
    cur.execute("SELECT role FROM contact_roles WHERE contact_id = ?;", (drop_id,))
    for r in cur.fetchall():
        cur.execute(
            "INSERT OR IGNORE INTO contact_roles (contact_id, role) VALUES (?, ?);",
            (keep_id, r["role"]),
        )
    # locations: re-parent extras to keep (main address lives on the row)
    cur.execute(
        "UPDATE contact_locations SET contact_id = ? WHERE contact_id = ?;",
        (keep_id, drop_id),
    )
    # documents: re-link live consumers
    cur.execute("UPDATE offers SET contact_id = ? WHERE contact_id = ?;",
                (keep_id, drop_id))
    cur.execute("UPDATE rent_contracts SET contact_id = ? WHERE contact_id = ?;",
                (keep_id, drop_id))
    # account link only when target has none (1 account <-> 1 contact)
    cur.execute(
        """
        UPDATE contacts SET user_id =
          COALESCE((SELECT user_id FROM contacts WHERE id = :keep),
                   (SELECT user_id FROM contacts WHERE id = :drop))
        WHERE id = :keep;
        """,
        {"keep": keep_id, "drop": drop_id},
    )
    # merge note on the keeper records where the data came from
    cur.execute("SELECT display_name FROM contacts WHERE id = ?;", (drop_id,))
    dropped_name = cur.fetchone()["display_name"]
    note_line = f"[Spojeno iz: {dropped_name}]"
    cur.execute("SELECT notes FROM contacts WHERE id = ?;", (keep_id,))
    existing_notes = cur.fetchone()["notes"] or ""
    if note_line not in existing_notes:
        new_notes = ((existing_notes + "\n" + note_line).strip()
                     if existing_notes else note_line)
        cur.execute("UPDATE contacts SET notes = ? WHERE id = ?;",
                    (new_notes, keep_id))
    # finally delete the duplicate row itself (+ its roles; locations moved)
    cur.execute("DELETE FROM contact_roles WHERE contact_id = ?;", (drop_id,))
    cur.execute("DELETE FROM contacts WHERE id = ?;", (drop_id,))
    conn.commit()
    conn.close()
    return True, f"Spojeno: {dropped_name} → kontakt {keep_id}."


def delete_duplicate(contact_id):
    """Delete one duplicate row outright. Allowed ONLY when the row has no
    document links — those must be MERGED instead so no document loses its
    party. Returns (ok, message).
    """
    conn = get_db()
    cur = conn.cursor()
    n_offers = cur.execute(
        "SELECT COUNT(*) FROM offers WHERE contact_id = ?", (contact_id,)
    ).fetchone()[0]
    n_rent = cur.execute(
        "SELECT COUNT(*) FROM rent_contracts WHERE contact_id = ?", (contact_id,)
    ).fetchone()[0]
    if n_offers or n_rent:
        conn.close()
        return False, ("Kontakt ima povezane dokumente — koristi SPOJI "
                       "da dokumenti pređu na preostali kontakt.")
    row_ = cur.execute(
        "SELECT display_name FROM contacts WHERE id = ?", (contact_id,)
    ).fetchone()
    if row_ is None:
        conn.close()
        return False, "Kontakt ne postoji."
    name_ = row_["display_name"]
    cur.execute("DELETE FROM contact_roles WHERE contact_id = ?;", (contact_id,))
    cur.execute("DELETE FROM contact_locations WHERE contact_id = ?;", (contact_id,))
    cur.execute("DELETE FROM contacts WHERE id = ?;", (contact_id,))
    conn.commit()
    conn.close()
    return True, f"Obrisan duplikat: {name_}."

def _contact_indexes(cur):
    """PIB / MB / normalized-name indexes over ACTIVE directory contacts.

    Name key is case-folded and whitespace-squeezed so 'Delta Automoto
    d.o.o.' and 'delta  automoto D.O.O.' hit the same entry; unicode
    letters (Greek ΣΥΝΕΡΓΕΙΟ) pass through unchanged.
    """
    cur.execute("SELECT id, display_name, pib, mb FROM contacts WHERE archived = 0;")
    by_pib, by_mb, by_name = {}, {}, {}
    for row in cur.fetchall():
        if row["pib"] and row["pib"].strip():
            by_pib.setdefault(row["pib"].strip(), row["id"])
        if row["mb"] and row["mb"].strip():
            by_mb.setdefault(row["mb"].strip(), row["id"])
        key = " ".join((row["display_name"] or "").split()).casefold()
        if key:
            by_name.setdefault(key, row["id"])
    return by_pib, by_mb, by_name


def link_documents_to_contacts(cur):
    """Backfill offers.contact_id / rent_contracts.contact_id (idempotent).

    Only rows with contact_id IS NULL are considered. Match order per row:

      1. PIB match (the tax id is THE identity for companies) — but ONLY
         when the document's name casefold-matches the contact too OR the
         document has no name; a PIB hit on a DIFFERENT name is a data
         conflict and stays unlinked;
      2. MB match, same guard;
      3. exact normalized name match (PIB/MB absent on the document) —
         covers ΣΥΝΕΡΓΕΙΟ-type rows where no tax id was captured.

    Rows whose PIB/MB disagree with the name-matched contact (HIDRAULIK
    FLEX carrying two different PIBs) are deliberately left unlinked --
    wrong-identity links corrupt the directory's document history; they
    surface as reusable pickers with a NULL link for manual review.

    Snapshot fields are NEVER rewritten; this only sets the id link.
    Returns the number of newly linked rows (offers + rent contracts).
    """
    cur.execute("SELECT id, client_name, client_pib, client_mb FROM offers WHERE contact_id IS NULL;")
    offer_rows = cur.fetchall()
    cur.execute("SELECT id, client_name, client_pib, client_mb FROM rent_contracts WHERE contact_id IS NULL;")
    rent_rows = cur.fetchall()
    if not offer_rows and not rent_rows:
        return 0

    by_pib, by_mb, by_name = _contact_indexes(cur)

    def resolve(client_name, pib, mb):
        name_key = " ".join((client_name or "").split()).casefold()
        pib = (pib or "").strip()
        mb = (mb or "").strip()
        if pib:
            hit = by_pib.get(pib)
            if hit is None:
                return None  # PIB present but unknown -> no guesswork
            hit_name = None
            for key, cid in by_name.items():
                if cid == hit:
                    hit_name = key
                    break
            # PIB hit accepted only when the name agrees (or doc has no name)
            if not name_key or hit_name == name_key:
                return hit
            return None  # PIB belongs to a differently-named party
        if mb:
            hit = by_mb.get(mb)
            if hit is None:
                return None
            hit_name = next((key for key, cid in by_name.items() if cid == hit), None)
            if not name_key or hit_name == name_key:
                return hit
            return None
        return by_name.get(name_key)  # no tax id: exact name only

    linked = 0
    for row in offer_rows:
        cid = resolve(row["client_name"], row["client_pib"], row["client_mb"])
        if cid is not None:
            cur.execute("UPDATE offers SET contact_id = ? WHERE id = ?;", (cid, row["id"]))
            linked += 1
    for row in rent_rows:
        cid = resolve(row["client_name"], row["client_pib"], row["client_mb"])
        if cid is not None:
            cur.execute("UPDATE rent_contracts SET contact_id = ? WHERE id = ?;", (cid, row["id"]))
            linked += 1
    return linked
