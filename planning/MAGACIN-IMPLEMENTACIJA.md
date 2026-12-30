# Magacin v2 — implementacija (30.12.2026)

Grana: `magacin-v2` (od `main`). `main` i `Dev` nisu dirani.

## Završeno

### Model i servis
- Nove tabele: `stock_units`, `stock_balances`, `stock_obligations`, `stock_orders`, `stock_ledger`; `warehouses.kind` (`warehouse` / `vehicle`).
- `qp_crm/services/stock_service.py`: fizičko stanje po internim lokacijama, zaduženja za kupca (količina/plaćanje), porudžbine/ture sa delimičnim prijemom, servis, trajni povrat, normalizovan S/N, istorija kretanja, bez negativnog stanja.
- Nove rute pod `/warehouse/`:
  - `/warehouse/` — Menadžer (proizvodi, zaduženja, porudžbine, neplaćeno, treba poručiti);
  - Menadžer pretraga radi kao Cenovnik: live pretraga posle 3 znaka (naziv/alias/šifra/ID), brend → kategorija kaskada, filteri vrste stavke (bez usluga i softvera), TEMP, „Treba poručiti“, bez arhiviranih proizvoda, uz paginaciju.
  - `/warehouse/worker/` — Magacioner (ulaz, prijem ture, isporuka, povrat, premeštanje, postojeće stanje);
  - `/warehouse/service/` — Servis (kod kupca, kod nas, vraćanje na servis / kupcu / trajno).
- Tabovi su vidljivi svima sa pristupom Magacinu; nema role-gatinga po tabu.

### Imenik / legacy / katalog
- Kontakt detalj ima karticu **Magacin**: uređaji i količine kod kupca, servis kod nas, zaduženja, roba kod zaposlenog/spoljnog saradnika.
- Na kartici kupca: **Vrati nama** i **Na servis** za uređaje i **Vrati količinu** za količinske stavke; sve ide kroz istu istoriju kretanja.
- „Uvezi postojeći“ (pojedinačno, bez masovnog uvoza): uređaj se odmah evidentira kao isporučen kupcu, plaćeno po defaultu, datum uvođenja danas, napomena „Postojeće stanje“.
- Spajanje kontakata preusmerava vlasništvo, lokacije kupca/zaposlenog, zaduženja, zalihe i istoriju na preostali kontakt; brisanje je blokirano dok postoje veze.
- Cenovnik: red privremenih artikala i spajanje proizvoda sada čitaju/preusmeravaju i nove magacinske tabele; zalihe na istoj lokaciji se sabiraju pri spajanju.
- Admin → Magacini: vrsta lokacije (magacin/vozilo), broj uređaja i količinska zaliha po lokaciji; stare lokacije se preimenuju bez lomljenja novih ID veza.

### Čišćenje
- Uklonjene stare Magacin UI rute i šabloni (`/warehouse/` tabela uređaja, ulaz/izlaz, detalj uređaja, nedostaci) i stari navigation.
- Stare tabele/servisi (`equipment`, `stock_movements`, `reservations`, `equipment_shortfalls`, `warehouse_service`, `device_service`) ostaju u kodu kao legacy/audit sloj; novi UI ih ne koristi.

## Testovi
- `venv/bin/python -m pytest tests/ -q`: **923 passed, 3 skipped**.
- Novi testovi: `tests/warehouse_v2/` (servis, rute, Imenik, legacy uvoz, spajanje kontakta/proizvoda).

## Deploy
- Lokalno: `docker compose build app && docker compose up -d app`.
- Dev URL: http://192.168.1.34:5000/ (kontejner `qp-crm`, port 5000).
- Smoke: `/warehouse/` zahteva prijavu (302 → `/login`), `/login` je 200; unutar finalnog kontejnera `/warehouse/`, `/warehouse/worker/`, `/warehouse/service/` i `/warehouse/worker/import/existing` vraćaju 200; ruta `/warehouse/service/quantity/return` je registrovana.

## Preostalo / napomene
1. Legacy tabele i servisi još nisu uklonjeni iz šeme/koda; to je odvojen korak nakon provere da nema podataka u njima. Novi UI ih ne koristi.
2. Shortcut „Vrati i zameni“ nije implementiran (bio je predlog).
3. Količinski povrat sa Worker strane (bez kartice kupca) ne umanjuje automatski zaduženje; povrat iz kartice kupca umanjuje tačno izabrano zaduženje. Za sada je to namerno jednostavnije; može se doraditi ako treba.
4. Role-gating po tabovima nije rađen (dogovor: svi vide sve tabove).
