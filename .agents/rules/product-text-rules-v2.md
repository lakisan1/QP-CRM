# Pravila za tekst proizvoda — QP-CRM (v2, 2026-09-28)

**Namena:** pravila koja agent primenjuje kad piše ili prepravlja opise proizvoda u QP-CRM.
**Zamenjuje:** pravila-tekst-proizvoda.md sekcije 2, 3 i 5 (URL u opisu, limit 1000).
**Izvor odluke:** Lazar, 2026-09-28 (chat) — limit 2000, URL u polja, bez "O proizvođaču", OBIM ISPORUKE u opis.

---

## 1. Limite dužine

| Tip | Vrednost |
|---|---|
| **Maksimum** | **2000 znakova** (nikad preko) |
| Cilj | kratko, koncizno, informativno — skrati kad izvor dozvoljava |
| Složena oprema | sve ključne karakteristike, bez proze |

## 2. Struktura opisa (standardni format)

```text
**Tip uređaja HOFMANN MODEL**
PROIZVODJAC: HOFMANN Snap-on, Italija

* **IME KARAKTERISTIKE** – jedno rečenica objašnjenje.
* **IME KARAKTERISTIKE** – jedno rečenica objašnjenje.

**TEHNIČKE SPECIFIKACIJE:**          <- tabela samo za prave label:value parove
| Parametar | Specifikacija |
|---|---|
| Nosivost | 5.000 kg |

**OBIM ISPORUKE:**                   <- uvek kad izvor ima to polje
* stavka
* stavka
```

- Prvi red: **bold** — tip uređaja + model.
- Drugi red: `PROIZVODJAC:` (proizvođač, država).
- Karakteristike kao bullet lista sa **boldovanim nazivom** feature-a.
- Tabela samo za merljive `label: value` parove iz izvora; nikad izmišljena.
- `**OBIM ISPORUKE:**` sekcija — obavezna kad izvor ima `included_items`.

## 3. Stil pisanja

- **Kratko, koncizno, informativno.** Jedna rečenica po karakteristiki.
- Bez marketinškog fluffa ("revolucionarno", "vrhunsko") — samo šta uređaj radi.
- Bez izmišljenih specifikacija — sve iz izvora.
- Bez emoji-ja, CTA ("pozovite nas"), zaliha/dostupnosti.
- Latinica, tehnički ton.

## 4. URL polja — NIKAD u opisu

URL ne ide u tekst opisa. Ide u polja proizvoda:

| Polje | Sadržaj |
|---|---|
| `website_url` | stranica proizvoda na autoservisnaoprema.com (ili proizvođačeva ako shop stranica ne postoji) |
| `manufacturer_url` | stranica proizvođača (samo kad se razlikuje od website_url) |

U opisu ne postoji `URL:` red ni bilo koji drugi link.

## 5. Šta NIKAD ne ide u opis

- ❌ **Cena** (bilo kakva — cena živi u `prices` tabeli)
- ❌ **"O proizvođaču" sekcija**
- ❌ **URL / bilo koji link**
- ❌ Stanje zaliha / dostupnost
- ❌ "Kontaktirajte nas" / CTA
- ❌ Emoji, marketing fluff
- ❌ Izmišljene specifikacije

## 6. Brend i kategorija

- Brend: postojeći CRM brend po fuzzy poklapanju (case-insensitive, normalizacija crtica/tačaka); pre kreiranja novog obavezno proveri varijante.
- Kategorija: CRM koristi nazive Hofmann familija (`Geodyna`, `Geoliner`, `Monty`); nove kategorije sa default vrednostima (import 10/7/20%, marža 40%, transport 50€).

## 7. Checklist pre snimanja

- [ ] Prvi red bold: tip + model
- [ ] `PROIZVODJAC:` red prisutan
- [ ] Karakteristike bullet-lista sa boldovanim nazivima
- [ ] Tabela samo za prave label:value parove
- [ ] `**OBIM ISPORUKE:**` uključen ako izvor ima to polje
- [ ] Bez cene, bez "O proizvođaču", bez URL-a u tekstu
- [ ] URL upisan u `website_url` / `manufacturer_url` polja
- [ ] ≤ 2000 znakova
- [ ] Markdown renderuje ispravno (bulleti sa razmakom posle `-`/`*`, bold zatvoren)
