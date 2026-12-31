# Magacin v2 — implementacija (30.12.2026, ažurirano 31.12.2026)

Grana: `magacin-v2` (od `main`). `main` i `Dev` nisu dirani.

## Završeno

### Model i servis
- Nove tabele: `stock_units`, `stock_balances`, `stock_obligations`, `stock_orders`, `stock_ledger`; `warehouses.kind` (`warehouse` / `vehicle`).
- `qp_crm/services/stock_service.py`: fizičko stanje po internim lokacijama, zaduženja za kupca (količina/plaćanje), porudžbine/ture sa delimičnim prijemom, servis, trajni povrat, normalizovan S/N, istorija kretanja, bez negativnog stanja.
- Statusi plaćanja: **Neplaćeno**, **Pozajmica**, **Kapara**, **Plaćeno**. Pozajmica je ljubičasta i ponaša se kao Neplaćeno (ulazi u neplaćene isporuke).
- Statusi zaduženja: `open` / `ordered`; porudžbine/ture ostaju zasebni zapisi sa delimičnim prijemom.
- Servis: uređaj kod kupca → „Kod nas na servisu“ (status `in_service`), vraćanje kupcu; datum/vreme ulaska se čita iz poslednjeg `service_in` kretanja. Servis lista je paginirana po admin podešavanju, a print uzima sve stavke.
- S/N normalizacija briše separatore i case; **ne koristi se edit-distance** za S/N.

### Menadžer (`/warehouse/`)
- Pretraga proizvoda: fuzzy po nazivu, aliasu, šifri, ID-u, brendu i kategoriji; toleriše greške u kucanju, razmake, crtice i dijakritiku.
- Filteri: brend (kaskadno) → kategorija, vrsta stavke, **Treba poručiti**, **Naručeno**; paginacija po admin podešavanju `default_items_per_page`, sa SQL `LIMIT/OFFSET` (fuzzy fallback paginira ID skup u SQL-u).
- **Privremeni** više nije filter checkbox sa brojem: to je dugme u redu „Ostalo“ koje vodi na `/pricing/products/temporary`.
- Glavna lista uključuje aktivne i privremene proizvode, bez usluga, softvera i arhiviranih.
- `/warehouse/manager/unpaid`: uređaji i količinski proizvodi u jednoj tabeli; kolona **Isporučeno** (datum), sortiranje po datumu (najnovije prvo), filteri plaćanja kao višestruki checkbox dugmići (Neplaćeno, Pozajmica, Kapara), PDF štampa. Lista je paginirana u SQL-u, print uzima sve filtrirane redove.
- Detalj proizvoda: zbir, zaduženja, porudžbine/ture, uređaji/zalihe, izmene plaćanja zaduženja i PDF štampa kartice.
- Broj neplaćenih isporuka je na tabu pored „Proizvodi“; duplo dugme u gornjem desnom uglu je uklonjeno.

### Magacioner (`/warehouse/worker/`)
- Početna: grupisane kartice **Ulaz** (Novo na stanje, Uvezi postojeći), **Izlaz** (Isporuka kupcu), **Interni prenos** (Premeštanje), **Povrat od kupca** (Novi povrat).
- „Porudžbine u dolasku“ su sklopljen meni (zatvoren po defaultu), sortiran po očekivanom datumu.
- `/worker/stock`: jedna tabela sa kolonom **Tip** (Uređaj/Količina), proizvodom, S/N, lokacijom, količinom, **Zaduženo** i **Na stanju**; filteri proizvod/S/N/brend/kategorija/lokacija, live pretraga, spinner, deblja linija između proizvoda. Paginacija je prava SQL `LIMIT/OFFSET` (ne učitava ceo skup i ne seče u Pythonu); nema više limita od 5000 uređaja. Pretraga proizvoda je fuzzy; S/N se poredi samo normalizovano (bez fuzzy).
- `/worker/deliver`: za količinski proizvod izvorne lokacije se nude samo gde ima robe, sa količinom u nazivu; količina je ograničena maksimumom lokacije. Za serijski se bira S/N. Kupac → lokacija kupca → napomena. S/N select prvih 200 opcija učitava odmah, a ostale traži sa servera dok se kuca (nema skrivenog limita od 200).
- `/worker/transfer`: isti princip za količinski izvor (samo lokacije sa zalihom, količina + maksimum); cilj ostaje vrsta lokacije + lokacija. Serijski: S/N + cilj.
- `/worker/return`: kupac prvo, pa proizvod; serijski ima radio opcije **Servis** / **Trajno**, količinski povrat je trajan. Kod količinskog povrata prikazuje se „Kod kupca ima: X kom“ i polje je ograničeno tom količinom. Količinski povrat se automatski raspoređuje kroz više zaduženja (najstarije prvo), sa odvojenim kretanjem za svako zaduženje.
- Na dnu `/worker/return`, `/worker/deliver` i `/worker/transfer` je žuto dugme **Uvezi postojeći** sa potvrdom; na `/worker/in/new` i `/worker/import/existing` je na dnu žuto dugme **+ privremeni artikal**.
- `/worker/order/<id>/receive`: serijski brojevi se unose u pojedinačna polja (jedno po komadu), broj polja prati količinu.
- `/worker/in/new` i `/worker/import/existing` ne sadrže više link za „uvezi postojeći“ u polju proizvoda.
- Brzi unos `/warehouse/products/quick`: nema brend/kategoriju; vrsta stavke je N/A ili Proizvod (SN) / Deo (količina) / Dodatna oprema (količina) i obavezna je; šifra je opciona uz placeholder da nije serijski broj; živa fuzzy pretraga po nazivu i šifri prikazuje postojeće artikle; duplirana šifra/naziv blokiraju snimanje; potvrda pri snimanju.
- Pretraga kontakata u Magacinu je fuzzy (telefon, ime, grad, adresa, napomena) i prikazuje do 100 predloga.

### Servis (`/warehouse/service/`)
- Jedina tabela: **Kod nas na servisu** (S/N, proizvod, kupac, lokacija, datum i vreme ulaska).
- Nema više tabele „Kod kupca — može na servis“; servis se pokreće kroz Povrat od kupca.
- „Vrati kod kupca“ traži potvrdu.
- „Povrat od kupca“ je plavo dugme pored „Štampaj PDF“, levo ispod zaglavlja.
- Servisna štampa sadrži istu tabelu, uključujući datum/vreme ulaska.

### Imenik
- Kartica **Magacin** je pregled: uređaji kod kupca, servis kod nas, zaduženja/isporuke i roba kod zaposlenog.
- **Vrati nama**, **Na servis** i **Vrati količinu** su uklonjeni iz Imenika; svi povrati se rade u Magacinu.
- Spajanje kontakata preusmerava vlasništvo, lokacije, zaduženja, zalihe i istoriju; brisanje je blokirano dok postoje veze.

### Print / PDF
- PDF se generiše na klik (WeasyPrint), ne čuva se u QP CRM.
- Print dobijaju: `/worker/stock`, `/warehouse/`, `/manager/unpaid`, `/service/`, kartica proizvoda.
- Sve print forme imaju na vrhu **„Datum i vreme generisanja“** (beogradsko vreme) i A4 landscape tabelu.
- Print poštuje aktivne filtere (proizvod/S/N/brend/kategorija/lokacija/vrsta/Treba poručiti/Naručeno/plaćanje).
- Print dugmad su levo ispod filtera.

### Katalog / quick / uvoz
- „Uvezi postojeći“ je pojedinačni uvoz starog uređaja: isporučen, plaćeno po defaultu, datum uvođenja danas, napomena „Postojeće stanje“.
- Cenovnik: privremeni artikli i spajanje proizvoda čitaju/preusmeravaju nove magacinske tabele; zalihe na istoj lokaciji se sabiraju pri spajanju.
- Admin → Magacini: vrsta lokacije (magacin/vozilo), broj uređaja i količinske zalihe po lokaciji.

### Fuzzy pretraga
- Proizvodi: fuzzy fallback preko naziva, aliasa, šifre, ID-a, brenda i kategorije, u Menadžeru, Stanju, svim product pickerima i quick unosu.
- Kontakti: fuzzy preko `contact_service.list_contacts` (uključujući tipfeler fallback).
- S/N: samo normalizovano poređenje (bez fuzzy), po dogovoru iz UI/UX dokumenta.
- Fuzzy fallback se koristi kada precizna SQL pretraga ne nađe ništa (proizvodi/contacts); pickeri prikazuju do 100 predloga i zadržavaju serverske fuzzy pogotke.

### Dev test podaci
- `scripts/seed_magacin_demo.py` pravi 33 proizvoda sa prefiksom `DEMO MAGACIN`, zalihe, uređaje, zaduženja, porudžbine, servisne i test/pozajmljene uređaje, demo kupce/zaposlene. Skripta briše samo `DEMO MAGACIN` redove pre ponovnog unosa.
- Pre seeda je napravljen backup `app_data/pricing.db.pre-demo-seed.<timestamp>`.

### Čišćenje / legacy
- Stare Magacin UI rute i šabloni su uklonjeni.
- Stare tabele/servisi (`equipment`, `stock_movements`, `reservations`, `equipment_shortfalls`, `warehouse_service`, `device_service`) ostaju kao legacy/audit sloj; `device_service` se još koristi za stare product/contact picker API-je, ali novi model UI koristi `stock_service` i `product_catalog_service`.

## Testovi
- `venv/bin/python -m pytest tests/ -q`: **962 passed, 3 skipped** (31.12.2026).
- Novi testovi: `tests/warehouse_v2/` (servis, rute, Imenik, legacy uvoz, spajanje kontakata/proizvoda, print PDF, fuzzy pretraga, paginacija, quick unos).

## Deploy
- Lokalno: `docker compose build app && docker compose up -d app`.
- Dev URL: http://192.168.1.34:5000/ (kontejner `qp-crm`, port 5000).
- Smoke: `/warehouse/`, `/warehouse/worker/`, `/warehouse/worker/in/new`, `/warehouse/products/quick`, `/warehouse/service/` i print PDF rute vraćaju 200/PDF.

## Preostalo / napomene
1. Legacy tabele i servisi još nisu uklonjeni; to je odvojen korak.
2. Shortcut „Vrati i zameni“ nije implementiran.
3. Role-gating po tabovima nije rađen (svi sa pristupom Magacinu vide sve).
4. Fuzzy pretraga proizvoda/quick predloga skenira katalog u fallback slučaju (kada precizna pretraga nema pogodaka); pri velikom katalogu treba pratiti performanse.
5. Legacy `device_service.list_device_groups` još ima Python paginaciju po grupama, ali ga nijedna aktivna ruta ne koristi; ako se legacy oživi, treba ga prebaciti na SQL.
