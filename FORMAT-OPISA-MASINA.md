# Format opisa mašina — QP-CRM

**Namena:** kako se piše i formatira tekstualni opis uređaja/mašine u QP-CRM (`products.description`).
**Verzija pravila:** v2.1 · 2026-09-29 · odluka: Lazar
**Puni izvor pravila:** `.agents/rules/product-text-rules-v2.md`
**Zamenjuje:** `pravila-tekst-proizvoda.md` §2, §3, §5 (limit 1000 znakova; URL u opisu)

> **v2.1 izmena (2026-09-29):** v2 je davao **prekratke opise** (medijana 152 znaka) jer je
> dozvoljavao opis „samo iz naziva". Sada je obavezan **uvodni pasus** i **razrađeni bulleti**,
> a sadržaj se uzima iz stvarnih izvora (§9). Vidi §6.

---

## 1. Kanonski format

```text
**Tip mašine PROIZVOĐAČ MODEL**
PROIZVODJAC: Proizvođač, Zemlja

Uvodni pasus: 2–5 rečenica koje objašnjavaju šta je mašina, čemu služi i šta je
izdvaja. Ovo je obavezno kad izvor ima tekst — bez pasusa opis izgleda prazno.

* **NAZIV KARAKTERISTIKE** – jedna do dve rečenice objašnjenja, ne samo ime.
* **NAZIV KARAKTERISTIKE** – jedna do dve rečenice objašnjenja.

**TEHNIČKE SPECIFIKACIJE:**
| Parametar | Specifikacija |
|---|---|
| Nosivost | 5.000 kg |

**OBIM ISPORUKE:**
* stavka
* stavka
```

Redosled je obavezan: **naslov → proizvođač → uvod → karakteristike → specifikacije → obim isporuke.**
Sekcije koje izvor ne podržava se **izostavljaju** (ne ostavljaju se prazne) — ali uvodni
pasus i bulleti se **ne izostavljaju** ako izvor ima bilo kakav tekst.

---

## 2. Pravila red po red

### Prva linija — naslov (obavezno bold)
Format: `**Tip mašine PROIZVOĐAČ MODEL**`

- **Tip mašine** je opisna kategorija na srpskom, ne šifra (vidi §3).
- **PROIZVOĐAČ** velikim slovima (HOFMANN, CAR-O-LINER, TEXA).
- **MODEL** onako kako ga proizvođač piše (Geodyna 7340 S, MONTY 3300-26 racing).
- Cela linija je u `**...**` — bez toga se naslov u ponudi renderuje kao običan tekst.
- ⚠️ **Tip se NE duplira.** Ako naziv već sadrži tip („Mašina za montažu i demontažu guma
  HOFMANN MONTY 3300-24 ss"), **ne** dodavati tip ispred — dobije se
  „Mašina za montažu guma Mašina za montažu i demontažu guma HOFMANN MONTY…".
  Tip se dodaje **samo** ako naziv počinje samim modelom („MONTY 3300-24").
  Provera: ako prva 3 tokena naziva sadrže reč iz tipa (`mašina`, `uređaj`, `dizalica`,
  `balansirka`, `sistem`), tip se izostavlja i koristi se naziv kakav jeste.

### Druga linija — proizvođač
`PROIZVODJAC: HOFMANN Snap-on, Italija` — tačno ovaj oblik, bez dijakritike u ključnoj reči
(`PROIZVODJAC`, ne `PROIZVOĐAČ`), jer se tako renderuje u postojećim ponudama.
Ako je poznat samo brend, piše se samo brend (`PROIZVODJAC: HOFMANN`).

### Treći blok — uvodni pasus (obavezan kad izvor ima tekst)
- **2–5 rečenica**, tehnički ton, bez marketinga.
- Objašnjava: šta je mašina, čemu služi, koja tehnologija je u osnovi.
- Ovo je ono što opis čini korisnim — bez njega opis izgleda kao spisak.
- Piše se **iz izvornog teksta** (sajt/katalog/proizvođačka dokumentacija), skraćen i
  preveden ako treba — nikad izmišljen.

### Karakteristike — bullet lista
- Oblik: `* **NAZIV KARAKTERISTIKE** – objašnjenje (1–2 rečenice).`
- Naziv je **bold i velikim slovima**; razdvajač je **en-crta `–`**, ne dvotačka i ne običan `-`.
- **Objašnjenje je obavezno.** `* **Prečnik felne:** 24"` nije karakteristika nego gola
  vrednost — takve vrednosti idu u **tabelu specifikacija**, a bullet nosi smisao.
- Bez marketinških superlativa („revolucionarno", „vrhunsko") — piše se **šta uređaj radi**.
- Ime funkcije koje proizvođač štiti (SMARTSPEED™, EASYMONT™, VODI™) zadržava se kako jeste.
- Cilj: **6–15 bulleta** za složenu mašinu, 3–6 za manji uređaj.

### Tabela specifikacija
- Zaglavlje **`**TEHNIČKE SPECIFIKACIJE:**`** (velikim slovima).
- Tabela je markdown: `| Parametar | Specifikacija |` + `|---|---|`.
- **Samo za prave `label: value` parove iz izvora.** Nikad se ne izmišlja, nikad se ne
  izvode vrednosti računanjem.
- Ovde idu sve merljive vrednosti (prečnici, napajanje, pritisak, dimenzije, težina) —
  **ne** kao bulleti.
- Ako izvor nema merljive parove — tabela se izostavlja.

### Obim isporuke
- Zaglavlje **`**OBIM ISPORUKE:**`** ili **`**U KOMPLETU DOLAZI:**`** (kako izvor kaže).
- Nabrajanje stavki kao bullet lista, jedna stavka po redu, sa kataloškim brojem ako ga izvor daje.

---

## 3. Tip mašine → prva linija

| Kategorija | Tip mašine u naslovu |
|---|---|
| Geodyna | Balansirka za točkove |
| Monty | Mašina za demontažu i montažu guma |
| Geoliner | Uređaj za podešavanje geometrije trapa |
| dizalice | Dizalica |
| adas-sistemi | ADAS sistem za kalibraciju |
| dijagnostika-vozila | Dijagnostički uređaj |
| Skeniranje vozila BL | Uređaj za 3D skeniranje vozila |
| Ispravljanje sasije | Uređaj za ispravljanje karoserije |
| Spot Welder | Spoter za zavarivanje limarije |
| elektrovozila | Oprema za električna vozila |

Primer: `**Uređaj za podešavanje geometrije trapa HOFMANN GEOLINER 770**`

---

## 4. Dužina

| Tip opisa | Ciljna dužina |
|---|---|
| **Mašina / složena oprema** | **800 – 2000 znakova** |
| Manji uređaj, pribor, dodatak | 250 – 800 znakova |
| **Maksimum** | **2000 znakova** — nikad preko |

> ⚠️ **Opis ispod 250 znakova je greška za mašinu**, ne šteta. Ako izvor nema dovoljno
> teksta za 250 znakova, uređaj treba da nosi oznaku `Nema izvor teksta` u koloni
> `Opis izvor` — da se zna da je praznina u podacima, a ne u pisanju.

---

## 5. Šta NIKAD ne ide u opis

| ❌ | Zašto / gde ide umesto toga |
|---|---|
| **Cena** (bilo koja) | živi u `prices` tabeli (`base_price`, `final_price`) |
| **URL / bilo koji link** | u polja `website_url` i `manufacturer_url` |
| **„O proizvođaču" sekcija** | nije opis uređaja; prodaje firmu, ne mašinu |
| Stanje zaliha / dostupnost | vodi se u Magacinu |
| CTA („pozovite nas", „kontaktirajte") | nije tekst proizvoda |
| Emoji i marketinški floskuli | tehnički ton, latinica |
| **Izmišljene specifikacije** | sve mora biti iz izvora |

---

## 6. Kako izgleda dobar opis

### Primer A — mašina, pun format (ovako treba)

```text
**Mašina za demontažu i montažu guma HOFMANN MONTY 3300-26 racing**
PROIZVODJAC: HOFMANN Snap-on, Italija

MONTY 3300-26 racing je mašina za demontažu i montažu guma namenjena servisima koji
rade sa niskoprofilnim, UHP i run-flat gumama. Kombinuje SMARTSPEED™ tehnologiju,
podesive samocentrirajuće čeljusti i ojačanu tilt-tower konstrukciju, uz WDK
sertifikaciju.

* **SMARTSPEED™** – patentirana tehnologija optimizuje obrtni moment na točku i automatski postavlja maksimalnu brzinu rotacije, čime skraćuje vreme montaže.
* **PODESIVE ČELJUSTI** – četiri samocentrirajuće, trostruko podesive čeljusti daju opseg stezanja od 10 do 26 inča i minimiziraju hod cilindra.
* **FLEXION GUARD** – tilt-tower sa ojačanom horizontalnom rukom sprečava savijanje sistema pri radu na run-flat i visokoperformantnim gumama.
* **PREMIUM ODLEPLJIVAČ** – podni odlepljivač sa pedalom za rad bez ruku, širokom podlogom za stabilnost i pet osa za podešavanje lopate.
* **EASYMONT™ 330 PRO** – pneumatski pomoćni alat sa novim stilom stopice olakšava montažu niskoprofilnih guma jednom tehničaru.
* **WDK SERTIFIKACIJA** – mašina nosi odobrenje nemačke asocijacije proizvođača guma (WDK), usklađeno sa njenim smernicama.

**TEHNIČKE SPECIFIKACIJE:**
| Parametar | Specifikacija |
|---|---|
| Maksimalni prečnik točka | 44" (112 cm) |
| Maksimalni prečnik felne | 26" (66 cm) |
| Maksimalna širina felne | 14" (35 cm) |
| Napajanje | 230V 1ph 50-60Hz |
| Potreban pritisak vazduha | 116-174 PSI (8-12 bar) |
| Kapacitet podizanja točka | 154 lbs (70 kg) |

**OBIM ISPORUKE:**
* Mašina MONTY 3300-26 racing
* Easymont™ 330 pro pomoćna ruka
* Komplet Plus dodataka
```

### Primer B — mašina, kraći izvor (i dalje dovoljno)

```text
**Balansirka za točkove HOFMANN GEODYNA 7340 P**
PROIZVODJAC: HOFMANN Snap-on, Italija

GEODYNA 7340 P je balansirka za točkove sa automatskim merenjem i programom za
alu felne. Namenjena je servisima koji balansiraju širok spektar točkova, od
standardnih čeličnih do UHP aluminijumskih.

* **AUTOMATSKO MERENJE** – dimenzije točka se očitavaju automatski, bez ručnog unosa.
* **PROGRAM ZA ALU FELNE** – režim rada prilagođen aluminijumskim felnama sa lepljenim tegovima.
* **SAMOKALIBRACIJA** – mašina se kalibriše sama, bez dodatnog pribora.

**TEHNIČKE SPECIFIKACIJE:**
| Parametar | Specifikacija |
|---|---|
| Maksimalni prečnik točka | 1.100 mm |
| Napajanje | 230V |
```

### ❌ Primer C — kako NE treba (ovo je v2 davao)

```text
**Mašina za montažu guma Mašina za montažu i demontažu guma HOFMANN MONTY 3300-24 ss sa Easymont pro Setom**
PROIZVODJAC: HOFMANN

* **Prečnik felne:** 24”
* **Režim:** Smart Speed
```

Tri greške: (1) tip dupliran u naslovu, (2) nema uvodnog pasusa, (3) bulleti su gole
vrednosti umesto karakteristika sa objašnjenjem — a izvor (sajt) ima ~1.700 znakova teksta.

---

## 7. Checklist pre snimanja

- [ ] Prva linija u `**bold**`, tip **nije dupliran**, sadrži proizvođača + model
- [ ] `PROIZVODJAC:` red prisutan
- [ ] **Uvodni pasus** od 2–5 rečenica (ako izvor ima tekst)
- [ ] Bulleti imaju **objašnjenje**, ne samo golu vrednost; naziv bold, razdvajač `–`
- [ ] Sve merljive vrednosti u tabeli specifikacija, ne u bulletima
- [ ] Tabela samo za prave `label: value` parove iz izvora
- [ ] `**OBIM ISPORUKE:**` uključen ako izvor ima taj podatak
- [ ] **Nema** cene, URL-a, „O proizvođaču", emoji-ja, CTA
- [ ] Dužina u ciljnom opsegu (§4), ≤ 2000 znakova
- [ ] Markdown se renderuje ispravno: razmak posle `*`, bold zatvoren, tabela sa `|---|`

---

## 8. Stanje u bazi (izmereno 2026-09-29)

Od **257** proizvoda, svi imaju opis, ali većina je nastala **pre** v2 pravila:

| Provera protiv v2 | Broj | Ispravno |
|---|---|---|
| Sadrži `URL:` ili link (**zabranjeno**) | **107** | 150 |
| Prva linija je bold (**obavezno**) | 18 | 239 |
| Ima `PROIZVODJAC:` red | 51 | 206 |
| Preko 2000 znakova (**zabranjeno**) | 24 | 233 |
| Ima bullet karakteristike | 106 | — |
| Ima markdown tabelu | 68 | — |

**Dobar primer bogatstva:** Car-O-Liner opisi u CRM (`Ispravljanje sasije`, 50 proizvoda) —
najbogatiji `CDR1 MASTER` ima 3.243 znaka: uvod, 4 razrađena bulleta, `U KOMPLETU DOLAZI`
sa 22 stavke i tabelu sa 5 parametara. **To je referentni nivo za mašine.**

Najduži opis u bazi: `Geoliner 770` (4.724 znaka) — preko limita, treba skratiti.

---

## 9. Odakle dolazi sadržaj (ključno za bogatstvo)

Izmereno 2026-09-29 na kataloškoj tabeli (`tmp-excel/tabela-uredjaja.xlsx`, 2.012 redova):

| Izvor sadržaja | Pokriva | Napomena |
|---|---|---|
| **Sajt autoservisnaoprema.com** (WP REST API) | **471 proizvod**, 5 strana | `https://autoservisnaoprema.com/wp-json/wp/v2/product?per_page=100&page=N` — javno, bez ključa. Tekst je u `excerpt`; `content` je često prazan. Ovo je izvor bogatih opisa (Car-O-Liner, MONTY). |
| Postojeći CRM opisi | 50 redova tabele (tačno poklapanje) | 36 ih ima ≥ 300 znakova → nasleđeno |
| `mh-products-baseline-by-category.xlsx` | 151 red (tačno poklapanje) | samo 15 ima ≥ 300 znakova; medijana 50 znakova |
| Izvorni Excel fajlovi (kalkulacije) | **samo naziv** | nemaju tekst opisa |
| **Bez izvora teksta** | **1.961 red** | za njih se bogat opis **ne može izmisliti** |

### Rezultat obogaćivanja (2026-09-29)
Nad `tmp-excel/tabela-uredjaja.xlsx` (2.012 redova, medijana opisa 152 znaka):

| | Redova |
|---|---|
| Nasleđen bogat opis iz **CRM** | 36 |
| Nasleđen iz **mh-baseline** | 15 |
| **Predlog** opisa sa sajta (u koloni za pregled) | 96 |
| Ostaje bez izvora teksta (označeno) | 1.961 |

Skripte: `tmp-excel/enrich_table.py` (nasleđivanje + fix naslova), `tmp-excel/site_proposals.py`
(predlozi sa sajta). Izlaz: `tmp-excel/tabela-uredjaja-v2.xlsx` — original se ne dira.

### Pravilo
1. **Tačno poklapanje** sa CRM proizvodom → nasledi njegov opis (očisti od URL-a).
2. **Sajt** → povuci `excerpt`/`content`/`acf` za proizvod i sastavi opis po §1.
3. **`mh-baseline`** → koristi ako je opis ≥ 300 znakova.
4. **Nema izvora** → ostaje kratak opis iz naziva, uz `Opis izvor = Nema izvor teksta`.
   **Ne izmišljati.** Bolje priznata praznina nego izmišljena specifikacija.

### ⚠️ Upozorenje o poklapanju
Nazivi u tabeli su razvučeni („Mašina za montažu i demontažu guma HOFMANN MONTY 3300-24 ss
sa Easymont pro Setom"), a na sajtu čisti („MONTY 3300-24 Smart Speed Easymont PRO").
Poklapanje **samo po familiji i prvom broju je opasno** — `MONTY 3300` na taj način „pokupi"
i `3300-24`, i `3300-26 racing`, i `3300-24 ss`, pa se opis pogrešne mašine zalepi na pravu.
**Pogrešan opis je gori od kratkog.** Zato: poklapanje mora uključiti i sufiks modela
(`3300-24`, `3300-26 racing`, `ss`, `Smart Speed`, `Plus`, `GP`), a nesigurna poklapanja
idu u **predlog za pregled**, ne direktno u `Opis`.

---

## 10. Povezani dokumenti

| Dokument | Šta sadrži |
|---|---|
| `.agents/rules/product-text-rules-v2.md` | puna pravila v2 (izvor istine za agenta) |
| `.agents/notes/implemented/process/2026-09-28-description-standard-v2.md` | odluka o standardu |
| `.agents/notes/implemented/process/2026-09-28-no-price-in-device-description.md` | odluka da cena ne ide u opis |
| `.agents/notes/implemented/process/2026-09-28-product-text-rules-audit.md` | starija revizija (protiv v1: limit 1000, URL dozvoljen) |
| `tmp-excel/START-HERE.md` §6 | pravila opisa za izradu kataloške tabele |

> **Napomena o dva formatera.** `qp_crm/pricing/api_v1.py::build_product_description`
> gradi drukčiji oblik (naziv → pasus → `**OBIM ISPORUKE:**` → `**KARAKTERISTIKE:**` tabela,
> bez bulleta i bez `PROIZVODJAC:`). Ovaj dokument opisuje **ručni/kataloški** format.
