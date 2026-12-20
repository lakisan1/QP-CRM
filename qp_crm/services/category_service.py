"""Category taxonomy helpers (2026-12-20).

Categories are product types used only for classification, filtering and
search.  They no longer carry pricing coefficients; pricing defaults live on
the brand and in each product's price history.
"""


def list_names(cur):
    """All known category names, sorted.

    The union with products.category keeps legacy/API-created categories
    selectable even if they were never explicitly added to the taxonomy
    table (the same safety the old filter query provided).
    """
    cur.execute("""
        SELECT name FROM categories
        UNION
        SELECT DISTINCT category FROM products
        WHERE category IS NOT NULL AND category != ''
        ORDER BY 1;
    """)
    return [row[0] for row in cur.fetchall()]


def ensure(cur, name):
    """Make sure a category name exists in the taxonomy table."""
    name = (name or "").strip()
    if not name:
        return None
    cur.execute(
        "INSERT OR IGNORE INTO categories (name) VALUES (?);", (name,))
    return name
