# shared/utils.py

def format_amount(value):
    """Format number as 12.312,00 (European style)."""
    if value is None:
        value = 0
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    # 12,312.00
    s = f"{v:,.2f}"
    # convert to 12.312,00
    s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return s

def format_date(date_str, fmt):
    """
    Format YYYY-MM-DD string into user preference.
    fmt can be 'YYYY-MM-DD', 'DD/MM/YYYY', 'MM/DD/YYYY', 'DD.MM.YYYY'
    """
    if not date_str:
        return ""
    try:
        # Expected input is YYYY-MM-DD
        y, m, d = date_str.split('-')
        if fmt == 'DD/MM/YYYY':
            return f"{d}/{m}/{y}"
        elif fmt == 'MM/DD/YYYY':
            return f"{m}/{d}/{y}"
        elif fmt == 'DD.MM.YYYY':
            return f"{d}.{m}.{y}"
        else:
            return date_str # default to YYYY-MM-DD
    except:
        return date_str

# SIMPLE i18n MANAGER
TRANSLATIONS = {
    'sr': {
        'Customer': 'Kupac',
        'OFFER No.': 'PONUDA br.',
        'Date': 'Datum',
        'Offer Items': 'Stavke ponude',
        'No.': 'R.b.',
        'Image': 'Slika',
        'Description': 'Opis',
        'Qty': 'Kol.',
        'Unit Price': 'Jed. cena',
        'Disc %': 'Popust %',
        'Total': 'Ukupno',
        'SUBTOTAL': 'MEĐUZBIR',
        'DISCOUNT': 'POPUST',
        'VAT': 'PDV',
        'AMOUNT DUE': 'UKUPNO ZA UPLATU',
        'NOTE': 'NAPOMENA',
        'PAYMENT TERMS': 'USLOVI PLAĆANJA',
        'DELIVERY TERMS': 'USLOVI ISPORUKE',
        'OFFER VALIDITY': 'VAŽNOST PONUDE',
        'days': 'dana',
        'THE OFFER IS VALID WITHOUT STAMP AND SIGNATURE': 'PONUDA JE VAŽEĆA BEZ PEČATA I POTPISA',
        'Product': 'Proizvod',
        'Products': 'Proizvodi',
        'Add Product': 'Dodaj proizvod',
        'Brand': 'Brend',
        'Brands': 'Brendovi',
        'Website link': 'Link ka sajtu',
        'Manufacturer link': 'Link ka proizvođaču',
        'Product ID / code': 'Šifra proizvoda',
        'Product code': 'Šifra proizvoda',
        'Code': 'Šifra',
        'Item type': 'Vrsta stavke',
        'Physical product': 'Fizički proizvod',
        'Service': 'Usluga',
        'Software': 'Softver',
        'Part': 'Deo',
        'Additional equipment': 'Dodatna oprema',
        'Required — what this catalog row is: product, service, software, part or additional equipment.':
            'Obavezno — šta je ova stavka u katalogu: proizvod, usluga, softver, deo ili dodatna oprema.',
        'Required — existing products are all physical products.': 'Obavezno — svi postojeći proizvodi su fizički proizvodi.',
        'Website': 'Sajt',
        'Manufacturer': 'Proizvođač',
        'Optional — shown only on product pages, never in offers.': 'Opciono — prikazuje se samo na stranici proizvoda, nikada u ponudama.',
        'Category': 'Kategorija',
        'Categories': 'Kategorije',
        'Search': 'Pretraga',
        'Clear': 'Očisti',
        'all': 'sve',
        'Actions': 'Akcije',
        'Edit Product': 'Izmeni proizvod',
        'Delete': 'Obriši',
        'Price History': 'Istorija cena',
        'Current Price': 'Trenutna cena',
        'Discount Price': 'Akcijska cena',
        'Settings': 'Podešavanja',
        'Product List': 'Spisak proizvoda',
        'Category List': 'Spisak kategorija',
        'Quick Update': 'Brzo Ažuriranje',
        'Offers': 'Ponude',
        'Logout': 'Odjavi se',
        'View Landing Page': 'Početna strana',
        'Home': 'Početna strana',
        'PDF Templates': 'PDF Šabloni',
        'Rounding Rules': 'Pravila zaokruživanja',
        'Address': 'Adresa',
        'Phone': 'Telefon',
        'Tel': 'Tel',
        'products': 'proizvoda',
        'offers': 'ponuda',
        'PriceList': 'Cenovnik',
        'Search brands': 'Pretraži brendove',
        'Search by name': 'Pretraga po imenu',
        'Search by name / ID / code': 'Pretraga po imenu / ID / šifri proizvoda',
        'Search categories': 'Pretraži kategorije',
        'Search contracts': 'Pretraga ugovora',
        'Search offers': 'Pretraga ponuda',
        '+ Add Row': '+ Dodaj red',
        'A product with this name already exists.': 'Proizvod sa ovim imenom već postoji.',
        'Add / Edit Category': 'Dodaj / izmeni kategoriju',
        'Edit Category': 'Izmeni kategoriju',
        'Add. Costs': 'Dodatni tr.',
        'Additional Costs': 'Dodatni troškovi',
        'Administrative Cost (€)': 'Administrativni trošak (€)',
        'All': 'Svi',
        'All brands': 'Svi brendovi',
        'All categories': 'Sve kategorije',
        'Annual Interest Rate (%)': 'Godišnja kamata (%)',
        'Another product with this name already exists.': 'Drugi proizvod sa ovim imenom već postoji.',
        'App theme': 'Tema aplikacije',
        'Back to Sale': 'Nazad na prodaju',
        'Brand Filter:': 'Filter Brend:',
        'Calculated Price': 'Izračunata cena',
        'Calculated Price after Discount:': 'Izračunata cena sa popustom:',
        'Calculated Price:': 'Izračunata cena:',
        'Cancel': 'Otkaži',
        'Category Filter:': 'Filter Kategorija:',
        'Category Name': 'Naziv kategorije',
        'Click to mark as signed': 'Klikni da označiš kao potpisan',
        'Click to mark as unsigned': 'Klikni da poništiš potpis',
        'Client': 'Klijent',
        'Clients': 'Klijenti',
        'Compare two different sets of items or discounts side by side.': 'Poredite dva različita seta artikala ili popusta side-by-side.',
        'Connection error.': 'Greška pri povezivanju.',
        'Contract Number': 'Broj Ugovora',
        'Contracts': 'Ugovori',
        'Cost to Us': 'Cena ka nama',
        'Costs': 'Troškovi',
        'Currency:': 'Valuta:',
        'Dark': 'Tamna (Dark)',
        'Data is not saved to the database.': 'Podaci se ne čuvaju u bazi podataka.',
        'Date format': 'Format datuma',
        'Default Number of Months': 'Podrazumevani broj meseci',
        'Delete Contract': 'Brisanje ugovora',
        'Discount': 'Popust',
        'Discount %': 'Popust %',
        'Discounted Price': 'Cena sa popustom',
        'Directory': 'Imenik',
        'Down Payment / Advance (%)': 'Učešće / Avans (%)',
        'Duplicate this product?': 'Duplirati ovaj proizvod?',
        'Equipment Model': 'Model Opreme',
        'Error downloading image from URL: ': 'Greška pri preuzimanju slike sa URL-a: ',
        'Error fetching exchange rates.': 'Greška pri preuzimanju kurseva.',
        'Error processing image: ': 'Greška pri obradi slike: ',
        'Error:': 'Greška:',
        'Final Price': 'Konačna cena',
        'Final Price (rounded)': 'Konacna cena (lepa okrugla)',
        'Final Price and Profit': 'Konačna cena i zarada',
        'From date:': 'Od datuma:',
        'Guarantee Rate – annual (%)': 'Stopa garancije – god. (%)',
        'Image (JPG, PNG, WEBP):': 'Slika (JPG,PNG,WEBP):',
        'Image must be JPG, PNG or WEBP (.jpg, .jpeg, .png or .webp).': 'Slika mora biti JPG, PNG ili WEBP (.jpg, .jpeg, .png, ili .webp).',
        'Insurance Rate – annual (%)': 'Stopa osiguranja – god. (%)',
        'Light': 'Svetla (Light)',
        'Line Total': 'Red zbir',
        'Log in': 'Prijavi se',
        'Login': 'Prijava',
        'Margin %': 'Zarada %',
        'Monthly Gross Installment (€)': 'Mesečna rata bruto (€)',
        'Monthly Net Installment (€)': 'Mesečna rata neto (€)',
        'New Contract': 'Novi Ugovor',
        'Next »': 'Sledeća »',
        'No brands defined yet. Go to Brands first.': 'Nema definisanih brendova. Idite prvo na "Brendovi".',
        'No categories defined yet. Go to Category Defaults first.': 'Nema definisanih kategorija. Idite prvo na "Podrazumevane vrednosti kategorija".',
        'No contracts.': 'Nema ugovora.',
        'Not signed': 'Nije potpisan',
        'Edit': 'Izmeni',
        'Offer Comparison': 'Poređenje ponuda',
        'Offer Comparison Tool': 'Alat za poređenje ponuda',
        'One login for all modules': 'Jedinstvena prijava za sve module',
        'Password': 'Lozinka',
        'Price (€)': 'Cena (€)',
        'Price per Unit': 'Cena kom',
        'Product Name': 'Naziv proizvoda',
        'Profit (Discounted Price)': 'Profit (Cena sa popustom)',
        'Profit (Final Price)': 'Profit (Konačna cena)',
        'Purchase Price': 'Nabavna cena',
        'Without purchase price': 'Bez nabavne cene',
        'Quick Price Update': 'Brzo Ažuriranje Cena',
        'Bulk purchase price update': 'Masovna izmena nabavne cene',
        'Review bulk purchase price update': 'Pregled masovne izmene nabavne cene',
        'Applies to every product matching the filters above, not only the current page. It changes the purchase price; the selling price is recalculated with the existing margins and rounding.':
            'Primenjuje se na sve proizvode koji odgovaraju filterima iznad, ne samo na prikazanu stranu. Menja nabavnu cenu; prodajna cena se preračunava sa postojećim maržama i zaokruživanjem.',
        'Select a brand or category in the filters above to use the bulk update.':
            'Izaberite brend ili kategoriju u filterima iznad da biste koristili masovnu izmenu.',
        'Select at least one brand or category.': 'Izaberite najmanje jedan brend ili kategoriju.',
        'Review changes': 'Pregledaj izmene',
        'Confirm update': 'Potvrdi izmenu',
        'Updated products': 'Ažurirani proizvodi',
        'Change': 'Promena',
        'Back': 'Nazad',
        'Affected products': 'Obuhvaćeni proizvodi',
        'Skipped products': 'Preskočeni proizvodi',
        'Selling price': 'Prodajna cena',
        'Enter a percentage.': 'Unesite procenat.',
        'The percentage must be a number.': 'Procenat mora biti broj.',
        'The percentage must be a finite number.': 'Procenat mora biti konačan broj.',
        'The percentage must not be zero.': 'Procenat ne sme biti nula.',
        'The percentage must be between -100 and 10000.': 'Procenat mora biti između -100 i 10000.',
        'No products match these filters.': 'Nijedan proizvod ne odgovara ovim filterima.',
        'No matching products have a valid purchase price to adjust.':
            'Nijedan od odgovarajućih proizvoda nema važeću nabavnu cenu za izmenu.',
        'These products have no valid purchase price and will be skipped.':
            'Ovi proizvodi nemaju važeću nabavnu cenu i biće preskočeni.',
        'These products will be skipped:':
            'Ovi proizvodi će biti preskočeni:',
        'would be sold below cost': 'prodaja ispod troška',
        'no valid purchase price': 'nema važeću nabavnu cenu',
        'Import % applies to the purchase price plus additional costs.':
            'Uvoz % se računa na nabavnu cenu + dodaci.',
        'Margin is calculated on the base total (purchase + import + extras); domestic transport is charged on top, and the remaining costs are deducted from profit.':
            'Zarada se računa na osnovnu cenu (nabavna + uvoz + dodaci); domaći transport se dodaje na cenu, a ostali troškovi se odbijaju od zarade.',
        'Percent change of the purchase price': 'Procenat promene nabavne cene',
        'Percent change of the purchase price (e.g. -7 or +7)':
            'Procenat promene nabavne cene (npr. -7 ili +7)',
        'RSD/USD price (EUR converter)': 'Cena RSD/USD (Konvertor u EUR)',
        'Rent': 'Zakup',
        'Rent Contracts': 'Ugovori – Zakup',
        'Rent Contracts Overview': 'Pregled Ugovora o Zakupu',
        'Rent Templates': 'Rent Šabloni',
        'Rent – Default Financial Parameters': 'Zakup – Podrazumevani finansijski parametri',
        'Reset search': 'Reset pretrage',
        'Residual Value (%)': 'Ostatak vrednosti (%)',
        'Save': 'Sačuvaj',
        'Interface size': 'Veličina interfejsa',
        'Works like browser zoom (Ctrl +), but stays remembered for your account on every page and after logout.':
            'Radi kao zum u brauzeru (Ctrl +), ali ostaje zapamćeno za tvoj nalog — na svakoj strani i posle odjave.',
        'Reset to 100%': 'Vrati na 100%',
        'The scale is saved to your user account, so other people on this machine keep their own.':
            'Veličina se pamti na tvom korisničkom nalogu, pa drugi ljudi na istom računaru zadržavaju svoju.',
        'Theme is remembered on this device; interface size is remembered on your account.':
            'Tema se pamti na ovom uređaju; veličina interfejsa se pamti na tvom nalogu.',
        'Save Changes': 'Sačuvaj izmene',
        'Save Price': 'Sačuvaj cenu',
        'Save Rent Parameters': 'Sačuvaj Rent Parametre',
        'Save and Add New Price': 'Sačuvaj i dodaj novu cenu',
        'Save and Add Price': 'Sačuvaj i dodaj cenu',
        'Search (number / client):': 'Pretraga (broj / klijent):',
        'Search brands...': 'Pretraži brendove...',
        'Search by name:': 'Pretraga po imenu:',
        'Search by name / ID / code:': 'Pretraga po imenu / ID / šifri proizvoda:',
        'Search categories...': 'Pretraži kategorije...',
        'Settings are stored only on this device (cookies) and do not affect other devices.': 'Podešavanja se čuvaju samo na ovom uređaju (cookies). Ne utiču na druge uređaje.',
        'Signature status:': 'Status potpisa:',
        'Signed': 'Potpisan',
        'Sync Website': 'Sync Sajt',
        'These values load automatically when a new rent contract is created.': 'Ove vrednosti se automatski učitavaju pri kreiranju novog ugovora o zakupu.',
        'They can be edited per individual contract.': 'Mogu se izmeniti pojedinačno po ugovoru.',
        'To date:': 'Do datuma:',
        'Too many failed login attempts. Try again in {} min.': 'Previše neuspelih pokušaja. Pokušajte ponovo za {} min.',
        'Too many failed login attempts. This IP address is temporarily blocked for 15 minutes.': 'Previše neuspelih pokušaja. Ova IP adresa je privremeno blokirana na 15 minuta.',
        'Total Cost': 'Ukupno koštanje',
        'URL does not point to a JPG, PNG or WEBP image.': 'URL ne vodi do JPG, PNG ili WEBP slike.',
        'Unsigned': 'Nepotpisani',
        'Username': 'Korisničko ime',
        'VAT %': 'PDV %',
        'VAT (%)': 'PDV (%)',
        'With Disc.': 'Sa pop.',
        'Wrong username or password': 'Pogrešno korisničko ime ili lozinka',
        'Wrong username or password. 1 attempt remaining before temporary login block.': 'Pogrešno korisničko ime ili lozinka. Još 1 pokušaj pre privremene blokade prijave.',
        'Wrong username or password. {} attempts remaining before temporary login block.': 'Pogrešno korisničko ime ili lozinka. Još {} pokušaja pre privremene blokade prijave.',
        'Yes, delete': 'Da, obriši',
        'choose a brand': 'izaberite brend',
        'choose a category': 'izaberite kategoriju',
        'contracts': 'ugovora',
        'optional — leave empty to use the calculated price': 'optional, ako se ostavi prazno koristi Izracunatu cenu',
        'Sale': 'Prodaja'
    },
    'en': {
        # Defaults are mostly English in the code
    }
}

from qp_crm.shared.db import get_db

def get_current_language():
    """Fetch the current language from global_settings."""
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT value FROM global_settings WHERE key = 'language';")
        row = cur.fetchone()
        conn.close()
        return row["value"] if row else "en"
    except Exception:
        return "en"

def translate(text, lang='en'):
    if lang == 'en':
        return text
    return TRANSLATIONS.get(lang, {}).get(text, text)

# Shorthand for templates
def _(text, lang='en'):
    return translate(text, lang)

import requests

def get_nbs_rate(currency="eur"):
    """
    Get today's middle rate for a currency from Kurs API (uses NBS data).
    Returns float or None on error.
    """
    url = f"https://kurs.resenje.org/api/v1/currencies/{currency.lower()}/rates/today"
    try:
        resp = requests.get(url, timeout=5)
        resp.raise_for_status()
        data = resp.json()
        rate = data.get("exchange_middle")
        if rate is None:
            return None
        return float(rate)
    except Exception as e:
        print(f"Error fetching {currency} rate:", e)
        return None
