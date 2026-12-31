"""Contact services (P5-pre): the shared directory (Zajednički imenik).

Business logic for the contacts app; route modules keep HTTP concerns
(services-layer pattern, P2 stage 4). Conventions enforced here:

  * Contacts archive (archived flag) by default. A hard delete is allowed
    only through the explicit unused-contact flow (no linked documents or
    goods). Extra locations can be deleted only when equipment does not
    reference them.
  * Names resolve at read time: callers store contact ids, views join for
    the display name. Renaming a contact = editing one master row.
  * Roles are rows in contact_roles (fixed CONTACT_ROLES list); a contact
    holds at most ONE role (single-role invariant, 2026-12-30 user request).
    Role filtering is the `role IN (...)` read below, not a boolean column.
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

from qp_crm.shared.schema import CONTACT_KINDS, CONTACT_ROLES, CONTACT_ROLE_LABELS

_VALID_KINDS = frozenset(CONTACT_KINDS)
_VALID_ROLES = frozenset(CONTACT_ROLES)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?;",
        (table,),
    ).fetchone() is not None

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
        offset = (max(page or 1, 1) - 1) * per_page
        rows = rows[offset:offset + per_page]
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
    A contact holds at most ONE role (2026-12-30 user request: a person
    cannot be both a client and an employee).
    """
    display_name = (display_name or "").strip()
    if not display_name:
        return False, "Naziv kontakta je obavezan."
    if kind not in _VALID_KINDS:
        kind = "company"
    fields = fields or {}
    clean_roles = sorted({r for r in (roles or []) if r in _VALID_ROLES})
    if len(clean_roles) > 1:
        return False, "Kontakt može imati samo jednu ulogu."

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
    clean_roles = None
    if roles is not None:
        clean_roles = sorted({r for r in roles if r in _VALID_ROLES})
        if len(clean_roles) > 1:
            conn.close()
            return False, "Kontakt može imati samo jednu ulogu."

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

    if clean_roles is not None:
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

def _directory_choice_label(row):
    badge = row["pib"] or row["jmbg"] or ""
    return row["display_name"] + (f" ({badge})" if badge else "")


def directory_choices(roles=None, include_archived=False,
                      include_contact_id=None):
    """(id, label) feed for shared pickers in rent/ponude/poslovi.

    Label shape: display name + role hint + distinguishing document number
    (PIB for companies, JMBG for persons) so same-named entries stay
    tellable apart in a dropdown. ``include_contact_id`` keeps an already
    linked (possibly non-client / archived) party visible on an old
    document so a role-filtered picker never silently drops it.
    """
    rows = list_contacts(include_archived=include_archived, roles=roles)
    choices = [(row["id"], _directory_choice_label(row)) for row in rows]
    if include_contact_id and all(
            choice_id != include_contact_id for choice_id, _ in choices):
        current = get_contact(include_contact_id)
        if current is not None:
            choices.append((
                current["id"], _directory_choice_label(current)))
    return choices


# Offer "Zaduženi za ponudu" picker roles/labels (2026-12-30 user request).
# A responsible person is an internal directory contact (employee or
# external collaborator), never a company and never an anonymous text.
OFFER_RESPONSIBLE_ROLES = ("employee", "external_collaborator")
OFFER_RESPONSIBLE_ROLE_LABELS = {
    role: CONTACT_ROLE_LABELS[role] for role in OFFER_RESPONSIBLE_ROLES
}


def offer_responsible_choices(include_contact_id=None, recent_first=False):
    """(id, label) feed for the offer's "Zaduženi za ponudu" picker.

    Only active directory PERSONS holding the employee or
    external_collaborator role. ``include_contact_id`` keeps a currently
    assigned (possibly archived) person visible on an old offer so the
    select never silently drops the stored value.
    ``recent_first`` orders people with recent offer history first (the
    handful who handle almost all offers stay at the top of the picker).
    """
    rows = list_contacts(
        roles=list(OFFER_RESPONSIBLE_ROLES), kind="person")
    conn = get_db()
    role_rows = conn.execute(
        "SELECT contact_id, role FROM contact_roles WHERE role IN (?, ?);",
        OFFER_RESPONSIBLE_ROLES,
    ).fetchall()
    usage_rows = []
    if recent_first:
        usage_rows = conn.execute(
            "SELECT responsible_contact_id, COUNT(*) AS uses, "
            "MAX(date) AS last_date FROM offers "
            "WHERE responsible_contact_id IS NOT NULL "
            "AND is_template = 0 "
            "GROUP BY responsible_contact_id;"
        ).fetchall()
    conn.close()
    roles_by = {}
    for role_row in role_rows:
        roles_by.setdefault(role_row["contact_id"], set()).add(
            role_row["role"])

    def _label(row, roles, archived=False):
        parts = [row["display_name"]]
        if row["job_title"]:
            parts.append(row["job_title"])
        role_labels = [
            OFFER_RESPONSIBLE_ROLE_LABELS[role]
            for role in OFFER_RESPONSIBLE_ROLES if role in roles
        ]
        if role_labels:
            parts.append(" / ".join(role_labels))
        label = " · ".join(parts)
        if archived:
            label += " (arhiviran)"
        return label

    choices = [
        (row["id"], _label(row, roles_by.get(row["id"], set())))
        for row in rows
    ]
    if include_contact_id and all(
            choice_id != include_contact_id for choice_id, _ in choices):
        current = get_contact(include_contact_id)
        if current is not None:
            choices.append((
                current["id"],
                _label(current, roles_by.get(current["id"], set()),
                bool(current["archived"])),
            ))
    if recent_first:
        recent_order = sorted(
            usage_rows,
            key=lambda row: (row["last_date"] or "", row["uses"]),
            reverse=True,
        )
        recent_rank = {
            row["responsible_contact_id"]: index
            for index, row in enumerate(recent_order)
        }
        choices.sort(
            key=lambda choice: (
                (0, recent_rank[choice[0]], choice[1].casefold())
                if choice[0] in recent_rank
                else (1, 0, choice[1].casefold())
            )
        )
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


def delete_contact_location(location_id, contact_id=None):
    """Delete one EXTRA location. Refused when equipment still uses it."""
    conn = get_db()
    try:
        if contact_id is None:
            row = conn.execute(
                "SELECT id, name FROM contact_locations WHERE id = ?;",
                (location_id,)).fetchone()
        else:
            row = conn.execute(
                "SELECT id, name FROM contact_locations "
                "WHERE id = ? AND contact_id = ?;",
                (location_id, contact_id)).fetchone()
        if row is None:
            return False, "Lokacija nije pronađena."
        refs = conn.execute(
            "SELECT COUNT(*) FROM equipment WHERE contact_location_id = ?;",
            (location_id,)).fetchone()[0]
        if _table_exists(conn, "stock_units"):
            refs += conn.execute(
                "SELECT COUNT(*) FROM stock_units WHERE contact_location_id = ?;",
                (location_id,)).fetchone()[0]
        if refs:
            return False, (f"Lokacija je povezana sa robom/opremom "
                           f"({refs}) i ne može se obrisati.")
        conn.execute(
            "DELETE FROM contact_locations WHERE id = ?;", (location_id,))
        conn.commit()
        return True, f"Lokacija je obrisana: {row['name'] or location_id}."
    finally:
        conn.close()


_LINKED_DOCUMENTS_SQL = """
        SELECT 'offer' AS doc_type, id, offer_number AS doc_number,
               date AS doc_date, client_name AS title_hint, NULL AS url_id,
               CASE WHEN contact_id = ? THEN 1 ELSE 0 END AS as_client,
               CASE WHEN responsible_contact_id = ? THEN 1 ELSE 0 END AS as_responsible
        FROM offers
        WHERE contact_id = ? OR responsible_contact_id = ?
        UNION ALL
        SELECT 'rent_contract' AS doc_type, id, contract_number AS doc_number,
               contract_date AS doc_date, client_name AS title_hint, NULL AS url_id,
               1 AS as_client, 0 AS as_responsible
        FROM rent_contracts WHERE contact_id = ?
"""


def _linked_documents_page_rows(contact_id, limit=None, offset=0):
    """Raw linked-document rows, optionally LIMIT/OFFSET (for the detail
    page; without limit the API/tests still get the full list)."""
    params = (contact_id, contact_id, contact_id, contact_id, contact_id)
    conn = get_db()
    cur = conn.cursor()
    total = None
    if limit is not None:
        total = cur.execute(
            "SELECT COUNT(*) FROM (" + _LINKED_DOCUMENTS_SQL + ");",
            params,
        ).fetchone()[0]
    sql = _LINKED_DOCUMENTS_SQL + " ORDER BY doc_date, doc_type"
    query_params = params
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        query_params = params + (limit, offset)
    cur.execute(sql, query_params)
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
            labels = []
            if r["as_client"]:
                labels.append("Klijent")
            if r["as_responsible"]:
                labels.append("Zaduženi")
            r["doc_role"] = " · ".join(labels)
        elif r["doc_type"] == "rent_contract":
            r["url"] = f"/rent/contracts/edit/{r['id']}"
            r["doc_role"] = "Klijent"
        else:
            r["url"] = None
            r["doc_role"] = ""
    return rows, total


def linked_documents(contact_id):
    """Everything across modules that references one directory entry.

    Read-time joins over the consumers' id links (offers.contact_id,
    offers.responsible_contact_id, rent_contracts.contact_id); issued
    documents stay frozen snapshots, so this list is WHO the party did
    business with, resolved live.
    """
    rows, _ = _linked_documents_page_rows(contact_id)
    return rows


def linked_documents_page(contact_id, page=1, per_page=25):
    """Paginated linked documents for the contact detail page.

    A directory entry with thousands of offers must not render every row
    in one HTML table (2026-12-30 user request). Returns the page rows plus
    total/page counts; ``linked_documents`` keeps its full-list contract for
    the API.
    """
    page = max(int(page or 1), 1)
    per_page = max(int(per_page or 25), 1)
    rows, total = _linked_documents_page_rows(
        contact_id, limit=per_page, offset=(page - 1) * per_page)
    total_pages = (total + per_page - 1) // per_page if total else 1
    return {
        "documents": rows,
        "total_count": total or 0,
        "page": page,
        "total_pages": total_pages,
    }


# ---------------------------------------------------------------------------
# duplicate scanner (T3, user request 2026-10-02): predlozi spajanja ili
# dodavanja adrese kao lokacije + ručno brisanje duplikata
# ---------------------------------------------------------------------------

_CONTACT_INFO_FIELDS = (
    "first_name", "last_name", "jmbg", "pib", "mb", "account",
    "billing_address", "city", "postal_code", "country", "email",
    "phone", "job_title", "notes",
)


def contact_info_score(row):
    """How complete a contact is; the duplicate merge keeps the richer side."""
    def value(field):
        try:
            return str(row[field] or "").strip()
        except (KeyError, IndexError):
            return ""

    score = sum(1 for field in _CONTACT_INFO_FIELDS if value(field))
    if value("pib"):
        score += 2
    if value("mb"):
        score += 1
    return score


def find_duplicate_groups():
    """Duplicate suspects across the ACTIVE directory, grouped.

    Sigurni duplikat = isti PIB, ILI isti MB uz sličan naziv (containment
    nakon dijakritičnog folda), ILI isti normalizovan naziv. Sumnjivac =
    isti MB uz nepovezana imena (izvorna greška: dve firme dele registarski
    broj) — NE sme auto-merge, korisnik odlučuje.

    Aggressive signals (all shown as suspicious, never auto-merged):
    similar names, the same phone number or the same e-mail address.
    A pair dismissed from the UI is stored in contact_duplicate_ignores and
    stays out of subsequent scans.

    Returns list of dicts:
      {kind: 'pib'|'mb'|'name'|'similar_name'|'phone'|'email',
       confident: bool, contacts: [row dicts]}
    """
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT id, display_name, first_name, last_name, jmbg, pib, mb, "
        "account, city, postal_code, country, billing_address, email, phone, "
        "job_title, notes "
        "FROM contacts WHERE archived = 0 ORDER BY display_name COLLATE NOCASE;"
    )
    rows = [dict(r) for r in cur.fetchall()]
    ignored = {
        tuple(sorted((r["contact_a"], r["contact_b"])))
        for r in cur.execute(
            "SELECT contact_a, contact_b FROM contact_duplicate_ignores;"
        ).fetchall()
    }
    conn.close()

    legal_tokens = {
        "doo", "ad", "sp", "kg", "og", "gmbh", "ltd", "llc", "inc",
        "sro", "srls", "obrt", "pr", "preduzetnik",
    }
    stop_tokens = {"za", "i", "u", "na", "od", "sa", "the", "and", "of"}
    # Broad business/city words must not make two unrelated firms duplicates
    # just because one name contains "auto" or "centar".
    generic_tokens = {
        "auto", "automobil", "automobila", "automobili", "autocentar",
        "centar", "servis", "servisa", "delovi", "delova", "oprema",
        "promet", "prodaja", "prodaju", "proizvodnja", "trgovina",
        "usluge", "usluga", "uvoz", "izvoz", "transport", "motornih",
        "vozila", "vozilo", "drustvo", "preduzece", "firma", "radnja",
        "agencija", "group", "plus", "beograd", "novi", "sad", "nis",
        "kragujevac", "zemun", "vranje", "subotica", "sombor", "pazova",
        "stara", "vrsac", "loznica", "srbija",
        "tehnicki", "tehnicka", "tehnicko", "pregled", "pregleda",
        "odrzavanje", "odrzavanja", "popravka", "popravke", "popravak",
        "trgovinu", "proizvodnju", "privredno", "privredna",
        "ogranicenom", "odgovornoscu", "odgovornost", "delatnost",
        "delatnosti", "registrovano", "sediste",
    }

    def fold(s):
        s = " ".join((s or "").split()).casefold()
        s = "".join(c for c in unicodedata.normalize("NFD", s)
                    if unicodedata.category(c) != "Mn")
        return s

    def name_tokens(s):
        normalized = re.sub(r"(?<=\w)\.(?=\w)", "", fold(s))
        normalized = re.sub(r"[^\w\s]", " ", normalized)
        return [
            token for token in normalized.split()
            if len(token) > 1
            if token not in legal_tokens and token not in stop_tokens
        ]

    def similar_rows(a, b):
        if not a["_fold"] or not b["_fold"]:
            return False
        if a["_fold"] == b["_fold"]:
            return True
        t1, t2 = a["_tokens"], b["_tokens"]
        if not t1 or not t2:
            return False
        if len(t1) > len(t2):
            a, b = b, a
            t1, t2 = t2, t1
        if not a["_specific_enough"]:
            return False
        if a["_token_set"] <= b["_token_set"]:
            return True
        # Handle split/joined spellings (TOYOTA CENTAR vs TOYOTACENTAR) only
        # when the compact names are exactly equal.
        return a["_compact"] == b["_compact"]

    def registry_key(value):
        digits = re.sub(r"\D", "", value or "")
        return digits

    def phone_key(value):
        digits = re.sub(r"\D", "", value or "")
        return digits if len(digits) >= 6 else ""

    def email_key(value):
        return (value or "").strip().casefold()

    for r in rows:
        r["_fold"] = fold(r["display_name"])
        r["_tokens"] = name_tokens(r["display_name"])
        r["_token_set"] = frozenset(r["_tokens"])
        r["_compact"] = "".join(r["_tokens"])
        r["_distinctive_tokens"] = frozenset(
            token for token in r["_tokens"] if token not in generic_tokens)
        r["_specific_enough"] = (
            len(r["_distinctive_tokens"]) >= 2
            or (len(r["_distinctive_tokens"]) == 1
                and len(next(iter(r["_distinctive_tokens"]))) >= 6)
        )

    by_pib, by_mb, by_name, by_compact = {}, {}, {}, {}
    by_phone, by_email, by_token = {}, {}, {}
    groups = []

    def add_group(kind, confident, a, b):
        pair = tuple(sorted((a["id"], b["id"])))
        if pair in ignored:
            return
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
        k = registry_key(r["pib"])
        if k:
            if k in by_pib:
                add_group("pib", True, by_pib[k], r)
            else:
                by_pib[k] = r
        k = registry_key(r["mb"])
        if k:
            if k in by_mb:
                add_group("mb", similar_rows(by_mb[k], r),
                          by_mb[k], r)
            else:
                by_mb[k] = r
        nk = r["_fold"]
        if nk:
            if nk in by_name:
                add_group("name", True, by_name[nk], r)
            else:
                by_name[nk] = r
        compact = r["_compact"]
        if compact and r["_distinctive_tokens"]:
            for previous in by_compact.get(compact, ()):
                if previous["_distinctive_tokens"]:
                    add_group("similar_name", False, previous, r)
        if compact:
            by_compact.setdefault(compact, []).append(r)
        # Compare only candidates sharing a significant name token; this
        # catches legal-form/long-form variants without an O(n^2) scan.
        candidates = {}
        for token in r["_distinctive_tokens"]:
            for candidate in by_token.get(token, ()):
                candidates[candidate["id"]] = candidate
        for candidate in candidates.values():
            if similar_rows(candidate, r):
                add_group("similar_name", False, candidate, r)
        for token in r["_distinctive_tokens"]:
            by_token.setdefault(token, []).append(r)
        phone = phone_key(r["phone"])
        if phone:
            if phone in by_phone:
                add_group("phone", False, by_phone[phone], r)
            else:
                by_phone[phone] = r
        email = email_key(r["email"])
        if email:
            if email in by_email:
                add_group("email", False, by_email[email], r)
            else:
                by_email[email] = r

    groups.sort(key=lambda g: (not g["confident"], g["kind"]))
    # The merge screen keeps the first contact by default, so show the more
    # complete record first. Manual role-swap remains available there.
    for group in groups:
        group["contacts"].sort(
            key=contact_info_score, reverse=True)
    return groups


def ignore_duplicate_pair(contact_a, contact_b):
    """Remember that two active contacts are intentionally NOT duplicates."""
    try:
        a, b = sorted((int(contact_a), int(contact_b)))
    except (TypeError, ValueError):
        return False, "Neispravan par kontakata."
    if a == b:
        return False, "Neispravan par kontakata."
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id FROM contacts WHERE id IN (?, ?);", (a, b)).fetchall()
        if len(rows) != 2:
            return False, "Jedan od kontakata ne postoji."
        conn.execute(
            "INSERT OR IGNORE INTO contact_duplicate_ignores "
            "(contact_a, contact_b, created_at) VALUES (?, ?, ?);",
            (a, b, _utcnow_iso()),
        )
        conn.commit()
        return True, "Par je označen kao nije duplikat."
    finally:
        conn.close()


def clear_ignored_duplicate_pairs():
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM contact_duplicate_ignores;")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def count_ignored_duplicate_pairs():
    conn = get_db()
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM contact_duplicate_ignores;"
        ).fetchone()[0]
    finally:
        conn.close()


def list_ignored_duplicate_pairs():
    conn = get_db()
    try:
        return [dict(row) for row in conn.execute("""
            SELECT i.contact_a, i.contact_b, i.created_at,
                   a.display_name AS a_name, a.pib AS a_pib, a.mb AS a_mb,
                   a.city AS a_city, a.billing_address AS a_address,
                   a.email AS a_email, a.phone AS a_phone,
                   b.display_name AS b_name, b.pib AS b_pib, b.mb AS b_mb,
                   b.city AS b_city, b.billing_address AS b_address,
                   b.email AS b_email, b.phone AS b_phone
            FROM contact_duplicate_ignores i
            JOIN contacts a ON a.id = i.contact_a
            JOIN contacts b ON b.id = i.contact_b
            ORDER BY i.created_at DESC, a.display_name COLLATE NOCASE,
                     b.display_name COLLATE NOCASE;
        """).fetchall()]
    finally:
        conn.close()


def unignore_duplicate_pair(contact_a, contact_b):
    try:
        a, b = sorted((int(contact_a), int(contact_b)))
    except (TypeError, ValueError):
        return False, "Neispravan par kontakata."
    conn = get_db()
    try:
        cur = conn.execute(
            "DELETE FROM contact_duplicate_ignores "
            "WHERE contact_a = ? AND contact_b = ?;", (a, b))
        conn.commit()
        if cur.rowcount:
            return True, "Par je vraćen u skeniranje."
        return False, "Par nije bio ignorisan."
    finally:
        conn.close()


MERGE_FIELDS = (
    ("display_name", "Naziv"),
    ("kind", "Vrsta"),
    ("first_name", "Ime"),
    ("last_name", "Prezime"),
    ("jmbg", "JMBG"),
    ("pib", "PIB"),
    ("mb", "MB"),
    ("account", "Tekući račun"),
    ("email", "Email"),
    ("phone", "Telefon"),
    ("job_title", "Funkcija / kontakt osoba"),
)

ADDRESS_FIELDS = ("billing_address", "city", "postal_code", "country")


def merge_address_plan(keep, drop):
    """Which address is the sensible main one, and can the other be kept?"""
    def address_key(row):
        return tuple(
            (row.get(field) or "").strip() for field in ADDRESS_FIELDS
        )
    keep_key = address_key(keep)
    drop_key = address_key(drop)
    keep_has = any(keep_key)
    drop_has = any(drop_key)
    default_main = "drop" if drop_has and not keep_has else "keep"
    return {
        "keep_has_address": keep_has,
        "drop_has_address": drop_has,
        "addresses_differ": keep_key != drop_key,
        "default_main": default_main,
    }


def merge_field_plan(keep, drop):
    """Conflicts + empty fields that an advanced merge would fill.

    Empty fields are filled from the dropped contact automatically. Only
    fields where BOTH sides have different non-empty values need a user
    decision and are returned as conflicts.
    """
    conflicts = []
    auto_fill = []
    for field, label in MERGE_FIELDS:
        keep_value = keep.get(field) if hasattr(keep, "get") else keep[field]
        drop_value = drop.get(field) if hasattr(drop, "get") else drop[field]
        keep_text = "" if keep_value is None else str(keep_value).strip()
        drop_text = "" if drop_value is None else str(drop_value).strip()
        if not keep_text and drop_text:
            auto_fill.append({
                "field": field, "label": label, "value": drop_text,
            })
        elif keep_text and drop_text and keep_text != drop_text:
            conflicts.append({
                "field": field, "label": label,
                "keep_value": keep_text, "drop_value": drop_text,
            })
    return conflicts, auto_fill


def merge_contacts(keep_id, drop_id, field_choices=None,
                   main_address_choice=None,
                   add_other_address_as_location=False):
    """Merge drop_id INTO keep_id (T3). The drop row is DELETED — user
    explicitly approved deletion of duplicates ('za brisanje duplikata'),
    overriding the no-delete convention for this exact flow only.

    Moves to keep: locations (re-parented), document links
    (offers.contact_id / offers.responsible_contact_id /
    rent_contracts.contact_id), user link when keep has none. Roles stay
    single: keep's role is preserved; drop's role is adopted only when keep
    has none. Snapshot fields on issued documents are NOT touched.
    Returns (ok, message).
    """
    if keep_id == drop_id:
        return False, "Ne može se spojiti kontakt sa samim sobom."
    conn = get_db()
    cur = conn.cursor()
    keep_row = cur.execute(
        "SELECT * FROM contacts WHERE id = ?;", (keep_id,)).fetchone()
    drop_row = cur.execute(
        "SELECT * FROM contacts WHERE id = ?;", (drop_id,)).fetchone()
    if keep_row is None or drop_row is None:
        conn.close()
        return False, "Jedan od kontakata ne postoji."
    keep = dict(keep_row)
    drop = dict(drop_row)

    # Field decisions + filling empty fields from the dropped contact.
    updates = {}
    choices = field_choices or {}
    for field, _label in MERGE_FIELDS:
        keep_value = keep.get(field)
        drop_value = drop.get(field)
        keep_text = "" if keep_value is None else str(keep_value).strip()
        drop_text = "" if drop_value is None else str(drop_value).strip()
        if choices.get(field) == "drop":
            updates[field] = drop_value
        elif field_choices is not None and not keep_text and drop_text:
            updates[field] = drop_value
        elif choices.get(field) == "keep":
            continue
    if updates:
        assignments = ", ".join(f"{field} = ?" for field in updates)
        cur.execute(
            f"UPDATE contacts SET {assignments} WHERE id = ?;",
            list(updates.values()) + [keep_id],
        )

    # Address: pick which side is the main address, and optionally preserve
    # the other side's main address as one extra location.
    address_plan = merge_address_plan(keep, drop)
    chosen_main = (main_address_choice
                   if main_address_choice in ("keep", "drop")
                   else address_plan["default_main"])
    if chosen_main == "drop" and not address_plan["drop_has_address"]:
        chosen_main = "keep"
    elif (chosen_main == "keep" and not address_plan["keep_has_address"]
          and address_plan["drop_has_address"]):
        chosen_main = "drop"
    if chosen_main == "drop":
        address_updates = {
            field: drop.get(field) for field in ADDRESS_FIELDS
        }
        assignments = ", ".join(f"{field} = ?" for field in address_updates)
        cur.execute(
            f"UPDATE contacts SET {assignments} WHERE id = ?;",
            list(address_updates.values()) + [keep_id],
        )
    main_source = drop if chosen_main == "drop" else keep
    other_source = keep if chosen_main == "drop" else drop
    other_address = (other_source.get("billing_address") or "").strip()
    if add_other_address_as_location and other_address:
        def address_key(address, city, postal_code):
            return (
                (address or "").strip().casefold(),
                (city or "").strip().casefold(),
                (postal_code or "").strip().casefold(),
            )
        wanted = address_key(
            other_address, other_source.get("city"),
            other_source.get("postal_code"))
        already = address_key(
            main_source.get("billing_address"), main_source.get("city"),
            main_source.get("postal_code")) == wanted
        if not already:
            for row in cur.execute(
                    "SELECT address, city, postal_code FROM contact_locations "
                    "WHERE contact_id IN (?, ?);",
                    (keep_id, drop_id)).fetchall():
                if address_key(row["address"], row["city"],
                               row["postal_code"]) == wanted:
                    already = True
                    break
        if not already:
            cur.execute(
                "INSERT INTO contact_locations "
                "(contact_id, name, address, city, postal_code, country) "
                "VALUES (?, ?, ?, ?, ?, ?);",
                (keep_id,
                 (other_source.get("display_name") or other_address)[:120],
                 other_address, (other_source.get("city") or "").strip(),
                 (other_source.get("postal_code") or "").strip(),
                 (other_source.get("country") or "").strip()),
            )

    # Roles are single-valued (2026-12-30): keep's role wins; adopt the
    # dropped contact's role only when the keeper has none.
    keep_has_role = cur.execute(
        "SELECT 1 FROM contact_roles WHERE contact_id = ? LIMIT 1;",
        (keep_id,)).fetchone()
    if keep_has_role is None:
        drop_role = cur.execute(
            "SELECT role FROM contact_roles WHERE contact_id = ? ORDER BY role LIMIT 1;",
            (drop_id,)).fetchone()
        if drop_role is not None:
            cur.execute(
                "INSERT OR IGNORE INTO contact_roles (contact_id, role) "
                "VALUES (?, ?);",
                (keep_id, drop_role["role"]),
            )
    # locations: re-parent extras to keep (main address lives on the row)
    cur.execute(
        "UPDATE contact_locations SET contact_id = ? WHERE contact_id = ?;",
        (keep_id, drop_id),
    )
    # documents: re-link live consumers
    cur.execute("UPDATE offers SET contact_id = ? WHERE contact_id = ?;",
                (keep_id, drop_id))
    cur.execute(
        "UPDATE offers SET responsible_contact_id = ? "
        "WHERE responsible_contact_id = ?;",
        (keep_id, drop_id))
    cur.execute("UPDATE rent_contracts SET contact_id = ? WHERE contact_id = ?;",
                (keep_id, drop_id))
    # Warehouse-v2 references: owner, customer/employee location, obligations,
    # quantity balances and movement history. Old equipment/movements are
    # kept in step too while the legacy tables still exist.
    if _table_exists(conn, "stock_units"):
        cur.execute(
            "UPDATE stock_units SET owner_contact_id = ? "
            "WHERE owner_contact_id = ?;", (keep_id, drop_id))
        cur.execute(
            "UPDATE stock_units SET location_id = ? "
            "WHERE location_kind IN ('customer', 'employee') AND location_id = ?;",
            (keep_id, drop_id))
    if _table_exists(conn, "stock_obligations"):
        cur.execute(
            "UPDATE stock_obligations SET customer_contact_id = ? "
            "WHERE customer_contact_id = ?;", (keep_id, drop_id))
    if _table_exists(conn, "stock_ledger"):
        cur.execute(
            "UPDATE stock_ledger SET from_id = ? "
            "WHERE from_kind IN ('customer', 'employee') AND from_id = ?;",
            (keep_id, drop_id))
        cur.execute(
            "UPDATE stock_ledger SET to_id = ? "
            "WHERE to_kind IN ('customer', 'employee') AND to_id = ?;",
            (keep_id, drop_id))
    if _table_exists(conn, "stock_balances"):
        rows = cur.execute(
            "SELECT product_id, location_kind, location_id, qty "
            "FROM stock_balances WHERE location_kind = 'employee' "
            "AND location_id = ?;", (drop_id,),
        ).fetchall()
        for row in rows:
            same = cur.execute(
                "SELECT 1 FROM stock_balances WHERE product_id = ? "
                "AND location_kind = 'employee' AND location_id = ?;",
                (row["product_id"], keep_id),
            ).fetchone()
            if same:
                cur.execute(
                    "UPDATE stock_balances SET qty = qty + ? "
                    "WHERE product_id = ? AND location_kind = 'employee' "
                    "AND location_id = ?;",
                    (row["qty"], row["product_id"], keep_id),
                )
                cur.execute(
                    "DELETE FROM stock_balances WHERE product_id = ? "
                    "AND location_kind = 'employee' AND location_id = ?;",
                    (row["product_id"], drop_id),
                )
            else:
                cur.execute(
                    "UPDATE stock_balances SET location_id = ? "
                    "WHERE product_id = ? AND location_kind = 'employee' "
                    "AND location_id = ?;",
                    (keep_id, row["product_id"], drop_id),
                )
    if _table_exists(conn, "equipment"):
        cur.execute(
            "UPDATE equipment SET customer_contact_id = ? "
            "WHERE customer_contact_id = ?;", (keep_id, drop_id))
        cur.execute(
            "UPDATE equipment SET custodian_contact_id = ? "
            "WHERE custodian_contact_id = ?;", (keep_id, drop_id))
    if _table_exists(conn, "stock_movements"):
        cur.execute(
            "UPDATE stock_movements SET contact_id = ? WHERE contact_id = ?;",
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
    new_notes = existing_notes
    if note_line not in new_notes:
        new_notes = ((new_notes + "\n" + note_line).strip()
                     if new_notes else note_line)
    drop_notes = (drop.get("notes") or "").strip()
    if drop_notes and drop_notes not in new_notes:
        new_notes = ((new_notes + "\n" + drop_notes).strip()
                     if new_notes else drop_notes)
    if new_notes != existing_notes:
        cur.execute("UPDATE contacts SET notes = ? WHERE id = ?;",
                    (new_notes, keep_id))
    # finally delete the duplicate row itself (+ its roles; locations moved)
    cur.execute("DELETE FROM contact_roles WHERE contact_id = ?;", (drop_id,))
    cur.execute("DELETE FROM contacts WHERE id = ?;", (drop_id,))
    conn.commit()
    conn.close()
    return True, f"Spojeno: {dropped_name} → kontakt {keep_id}."


def _contact_delete_blockers(conn, contact_id):
    """Counts of everything outside the contact's own rows that references it."""
    return {
        "offers": conn.execute(
            "SELECT COUNT(*) FROM offers "
            "WHERE contact_id = ? OR responsible_contact_id = ?;",
            (contact_id, contact_id)).fetchone()[0],
        "rent_contracts": conn.execute(
            "SELECT COUNT(*) FROM rent_contracts WHERE contact_id = ?;",
            (contact_id,)).fetchone()[0],
        "equipment": conn.execute(
            "SELECT COUNT(*) FROM equipment "
            "WHERE customer_contact_id = ? OR custodian_contact_id = ? "
            "OR contact_location_id IN "
            "(SELECT id FROM contact_locations WHERE contact_id = ?);",
            (contact_id, contact_id, contact_id)).fetchone()[0],
        "stock_movements": conn.execute(
            "SELECT COUNT(*) FROM stock_movements WHERE contact_id = ?;",
            (contact_id,)).fetchone()[0],
        "rent_clients": conn.execute(
            "SELECT COUNT(*) FROM rent_clients "
            "WHERE migrated_contact_id = ?;", (contact_id,)).fetchone()[0],
        "stock_units": conn.execute(
            "SELECT COUNT(*) FROM stock_units "
            "WHERE owner_contact_id = ? "
            "OR (location_kind IN ('customer', 'employee') AND location_id = ?) "
            "OR contact_location_id IN "
            "(SELECT id FROM contact_locations WHERE contact_id = ?);",
            (contact_id, contact_id, contact_id)).fetchone()[0],
        "stock_obligations": conn.execute(
            "SELECT COUNT(*) FROM stock_obligations "
            "WHERE customer_contact_id = ?;", (contact_id,)).fetchone()[0],
        "stock_balances": conn.execute(
            "SELECT COUNT(*) FROM stock_balances "
            "WHERE location_kind = 'employee' AND location_id = ?;",
            (contact_id,)).fetchone()[0],
        "stock_ledger": conn.execute(
            "SELECT COUNT(*) FROM stock_ledger "
            "WHERE (from_kind IN ('customer', 'employee') AND from_id = ?) "
            "OR (to_kind IN ('customer', 'employee') AND to_id = ?);",
            (contact_id, contact_id)).fetchone()[0],
    }


def contact_delete_blockers(contact_id):
    """Public read model for the detail page's delete availability."""
    conn = get_db()
    try:
        return _contact_delete_blockers(conn, contact_id)
    finally:
        conn.close()


def delete_contact(contact_id):
    """Delete a contact only when nothing outside the contact's own rows
    references it. Owned roles, locations and duplicate-ignore links go
    with the row. Returns (ok, message).
    """
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT display_name FROM contacts WHERE id = ?;",
            (contact_id,)).fetchone()
        if row is None:
            return False, "Kontakt ne postoji."
        blockers = _contact_delete_blockers(conn, contact_id)
        if any(blockers.values()):
            parts = []
            labels = (
                ("offers", "ponuda"),
                ("rent_contracts", "rent ugovora"),
                ("equipment", "roba"),
                ("stock_movements", "kretanja robe"),
                ("rent_clients", "legacy klijenata"),
                ("stock_units", "roba (novi magacin)"),
                ("stock_obligations", "zaduženja"),
                ("stock_balances", "zalihe"),
                ("stock_ledger", "kretanja (novi magacin)"),
            )
            for key, label in labels:
                if blockers[key]:
                    parts.append(f"{label}: {blockers[key]}")
            return False, ("Brisanje nije moguće — kontakt je povezan: "
                           + ", ".join(parts) + ".")
        conn.execute(
            "DELETE FROM contact_duplicate_ignores "
            "WHERE contact_a = ? OR contact_b = ?;",
            (contact_id, contact_id))
        conn.execute(
            "DELETE FROM contact_roles WHERE contact_id = ?;", (contact_id,))
        conn.execute(
            "DELETE FROM contact_locations WHERE contact_id = ?;",
            (contact_id,))
        conn.execute("DELETE FROM contacts WHERE id = ?;", (contact_id,))
        conn.commit()
        return True, f"Kontakt je obrisan: {row['display_name']}."
    finally:
        conn.close()


def delete_duplicate(contact_id):
    """Delete one duplicate row outright. Allowed ONLY when the row has no
    document links — those must be MERGED instead so no document loses its
    party. Returns (ok, message).
    """
    conn = get_db()
    cur = conn.cursor()
    blockers = _contact_delete_blockers(conn, contact_id)
    if any(blockers.values()):
        conn.close()
        return False, ("Kontakt ima povezane dokumente/robu — koristi SPOJI "
                       "da sve pređe na preostali kontakt.")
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
