# Magacin — model, UI/UX i dogovorene odluke

Datum: 2026-12-30 (poslednje ažuriranje posle UI/UX pregleda)
Status: dogovorene odluke pre implementacije; finalne UI sitnice mogu da se menjaju kad UI postoji.
Napomena: odluke koje su kasnije promenjene tokom implementacije su navedene u odeljku 11; tamo navedeno ima prednost nad ranijim opisom.
Izvori: ovaj chat (30.12.2026) i raniji chatovi **Magacin i UI FIX 1** (10–11.12.2026) i **Magacin2** (14–15.12.2026).

Legenda:

- **Dogovoreno** — potvrđeno u razgovoru.
- **Predlog** — predlog, nije obavezan deo prve verzije.
- **Za kasnije** — nije za sada.

---

## 1. Kontekst

- U **Magacin i UI FIX 1** je magacin u decembru zamenio Excel: tabela uređaja sa statusima, lokacijama, kupcem, plaćanjem, datumima, serijskim brojem i istorijom; ukinut je stari Komercijala/orders modul i stare stranice.
- U **Magacin2** je dogovoren novi model: fizička lokacija × kome je × plaćanje, zaduženja, privremeni artikli, pretraga/red za privremene artikle, pogledi menadžera i magacionera.
- Product deo iz Magacin2 je 15.12. urađen: status `aktivan / privremen / neaktivan`, red čekanja privremenih, spajanje, `replaced_by`.
- Ovaj chat (30.12.2026) je dodatno zaključio logiku i UI/UX. Najvažnije izmene u odnosu na ranije su u sledećem odeljku.

## 2. Bitne izmene u odnosu na ranije odluke

1. **Kupac i plaćanje ne idu na uređaj/S/N pre isporuke** — vode se na zaduženju. S/N se vezuje za kupca tek pri isporuci.
2. **Uvodi se porudžbina/tura (naša nabavka)** — zaseban zapis za naručenu količinu, primljeno i očekivani datum; dve ture istog proizvoda su dva zapisa.
3. **Tabovi:** Menadžer / Magacioner / Servis (nije više jedan ekran sa filterom).
4. **Isporučeno-neplaćeno ostaje aktivno**; arhiva je isporučeno-plaćeno + rashodovano.
5. **Količinski proizvodi dobijaju lokaciju** i mogu imati zaduženje; nemaju S/N.
6. **Svi sa pristupom vide sve tabove**; ispravke mogu svi; privremene artikle rešava ko ima pristup Cenovniku.
7. **Magacioner može ad-hoc interno da prebaci robu** (na Kombi/vozilo ili zaposlenog) bez zaduženja i bez potražnje; ako se kasnije ispostavi da je za kupca, prenos se radi sa te lokacije na kupca uz plaćeno/neplaćeno.
8. **Zaposleni i spoljni saradnici su vrsta lokacije** — vidi se stanje kod njih (bolje za odgovornost od vozila).
9. **Trajni povrat od kupca** je odvojen od servisa: magacioner može da vrati robu za stalno u naše stanje bez navođenja razloga; to je samo kretanje/stanje, bez knjiženja.

## 3. Terminologija

| Pojam | Značenje |
|---|---|
| **Stanje** | Fizička roba: proizvod + količina ili S/N + lokacija (magacin / vozilo / zaposleni / kupac). |
| **Lokacija** | Magacin, vozilo ili zaposleni/spoljni saradnik; odnosno lokacija kupca. |
| **Zaduženje** | Obaveza za kupca: proizvod + količina + kupac + plaćanje. Ne veže se za S/N do isporuke i nije uslov za fizički izlaz. |
| **Porudžbina / tura** | Naša nabavka: proizvod + naručena količina + primljeno + očekivani datum. |
| **U dolasku** | Zbir naručenih a još nestiglih tura za proizvod; nije vezan za konkretno zaduženje. |
| **Zauzeto / zaduženo** | Zbir otvorenih zaduženja; serijski broj nije bitan do isporuke. |
| **Na servisu (kod nas)** | Lokacija = naš magacin, vlasnik = kupac, oznaka servisa. |
| **Trajni povrat** | Povraćaj robe od kupca koji nije servis; kupac se skida, roba postaje naše stanje. |
| **Arhiva** | Isporučeno + plaćeno, i rashodovano. |

Za lager deo nema kupca ni plaćanja i ne vezuje se za S/N; u UI se prikazuje kao slobodna količina. Kada se dodeli kupcu, postaje zaduženje.

## 4. Model i pravila

### 4.1 Stanje i lokacija

- **Dogovoreno:** lokacija se vodi i za serijske i za količinske proizvode — 5 magacina + oko 10 vozila + zaposleni i spoljni saradnici (stanje kod njih).
- Magacin/vozilo/zaposleni se bira pri ulazu/prenosu; pri isporuci se bira lokacija kupca.
- Šifarnik magacina se uređuje u **Admin → Magacini** (samo admin); deaktiviran magacin se ne nudi za novi ulaz, a uređaji u njemu zadržavaju lokaciju.
- Zaposleni i spoljni saradnici kao lokacija koriste postojeći šifarnik i vide se kao zasebno stanje (npr. „kod servisera“).
- Roba na vozilu/kod zaposlenog/spoljnog saradnika je u istom magacionerskom prikazu „U magacinu“, sa lokacijom — nema posebne grupe.
- Stanje kod zaposlenog/spoljnog saradnika i kupca vidi se u njegovoj kartici u Imeniku kao stavka Magacina.
- Uređaj može biti fizički kod nas a već kupčev (plaćen, čeka isporuku) ili na servisu. Takav komad **nije slobodan**.
- **Dogovoreno:** magacioner ne treba da vidi kome je niti da li je plaćeno, ali mora da vidi da je komad zauzet / na servisu, da ne bi podelio pogrešan komad.
- Za serijske proizvode zaduženje nije vezano za konkretan S/N. Ako ima 10 identičnih a 9 je zaduženo, magacioner može da izda bilo kojih 9.
- Za menadžera se po proizvodu prikazuje: **Na stanju / Zaduženo / U dolasku** („Slobodno“ u detalju). Ako je na stanju 0, zaduženo 1 i u dolasku 1, UI treba jasno da pokaže da se čeka dolazak (sa datumom), a ne da je greška. Ako nema u dolasku → „Nedostaje” / „Treba poručiti”.

### 4.2 Zaduženje, kupac i plaćanje

- **Dogovoreno:** kupac i plaćanje se vode na zaduženju, ne na uređaju/S/N, do isporuke.
- Plaćanje prati obavezu, ne komad. Kod zamene A→B: A-ova uplata ostaje na A-ovom zaduženju, a B dobija svoje; fizički komad se veže tek na isporuci.
- **Dogovoreno (ranije):** zamena „daj B-u, naruči novi za A“ je jedan potez; A ostaje u obavezi i ulazi u „Treba poručiti“, a fizički komad se dodeljuje B-u. Plaćanje se ne prenosi na B.
- Statusi plaćanja: **Neplaćeno / Pozajmica / Kapara / Plaćeno**. Pozajmica je ljubičasta i ponaša se kao Neplaćeno.
- Ako nema kupca, nema ni plaćanja (N/A).
- Kupac je obavezan za statuse kod kupca (isporuka, test, pozajmica, servis). Za naručeno / u magacinu može bez kupca.
- Kupac je uvek iz Imenika (bez slobodnog teksta). Lokacija kupca se uvek bira pri isporuci/izdavanju; ako je nema, dodaje se inline. Ne postoji podrazumevana lokacija po kupcu.
- **Arhiva:** isporučeno + plaćeno, i rashodovano.
- **Aktivno:** isporučeno + neplaćeno i isporučeno + kapara ostaju aktivni dok se ne naplate. Ako se plaćen isporučen uređaj naknadno ispravi u neplaćen, vraća se u aktivnu tabelu.
- Iznos kapare/ostatak se ne vodi u magacinu; to je kasnije za predračune/evente. U magacinu ostaje samo status.
- Za istorijske isporučene uređaje plaćanje je **plaćeno** po defaultu; izuzeci se rešavaju ručno.

### 4.3 Porudžbina / tura

- **Dogovoreno:** „naručeno” je stanje zaduženja/porudžbine, a ne red uređaja bez S/N.
- **Dogovoreno:** porudžbina/tura je zaseban zapis: proizvod, naručena količina, primljeno, očekivani datum.
- Dve ture istog proizvoda su dva zapisa (npr. 5 pa 10). Delimična isporuka se vidi po turi: npr. 2/5 primljeno, 3 još čeka.
- **Dogovoreno:** zaduženje je na nivou proizvoda, ne vezuje se za konkretnu turu. Ture ostaju zasebni zapisi, a „u dolasku“ je zbir svih tura za proizvod. Npr. od 7 naručenih, 2 mogu biti zadužena kupcu, 5 je lager — ali bez veze sa konkretnom turom.
- Nema dobavljača, cene ni dokumenata — administracija to vodi u drugom programu. Ne vraća se stari PO modul.
- **Dogovoreno:** „Treba poručiti” je lista nedostataka (zaduženja koja nisu pokrivena stanjem ni dolaskom).
- **Dogovoreno:** poručeno može biti i za lager bez kupca.

### 4.4 Serijski broj (S/N)

- **Dogovoreno:** za „Treba naručiti”/„Naručeno” nema polja S/N; ne unosi se unapred. Pojavljuje se tek pri prijemu u magacin.
- **Dogovoreno:** S/N je obavezan u trenutku prijema; nema opcije „nema ga još”.
- S/N je slobodan tekst; čuva se onako kako je unet (uz dozvoljenu internu oznaku kao `/1`).
- S/N je globalno jedinstven; za poređenje se normalizuje: ignorišu se razmaci, tačke, crtice, donje crte, kose crte i slični separatori, case-insensitive. Cifre i slova se ne ignorišu.
- Cilj je da `UHSD52-252-2552-5` i `UHSD5225225525` budu isti broj. **Ne koristi se fuzzy edit-distance** — često je razlika samo jedan broj, a to je drugi uređaj.
- Ako je broj oštećen/nedostaje, dozvoljen je izuzetak sa napomenom (menadžer/admin).
- Interna oznaka kao `SN123/1` je dozvoljena kao ručna naznaka; original ostaje sa `/`, a pri normalizaciji se briše separator ali cifra `1` ostaje — pa se interno obeležen S/N razlikuje od osnovnog.
- Ako isti S/N postoji pod drugim proizvodom/kupcem → upozorenje, ne tiho spajanje.
- Na isporuci se S/N vezuje za zaduženje/kupca.

### 4.5 Količinski proizvodi

- **Dogovoreno:** količinski proizvodi (deo, dodatna oprema, ulja i sl.) dobijaju lokaciju; nemaju S/N.
- **Dogovoreno:** mogu imati zaduženje (kupac + količina + plaćanje) i porudžbinu/turu.
- Primer: 5 filtera = 4 u Magacinu 1 + 1 u kolima.
- Delimična isporuka se vidi na turi; npr. naručeno 5, stiglo 2 → 2/5.
- Režim praćenja je izveden iz `item_type`: proizvod → serijski, deo/dodatna oprema → količinski, usluga/softver → ne prati se. Ne uvodi se posebno polje za režim.
- **Dogovoreno:** promena `item_type` (serijski ↔ količinski) na artiklu koji već ima uređaje/stanje mora biti blokirana ili eksplicitna migracija.

### 4.6 Servis

- **Dogovoreno:** servis je odvojen u poseban **Servis tab**.
- U njemu je samo tabela **Kod nas na servisu** — lokacija = naš magacin, vlasnik = kupac, oznaka „Na servisu (kod nas)”, sa datumom i vremenom ulaska.
- Uređaj se šalje na servis kroz **Povrat od kupca** (opcija „Servis”); Servis tab više ne prikazuje listu uređaja svih kupaca.
- Posle servisa: „Vrati kod kupca” vraća lokaciju kupcu; vlasnik ostaje kupac. Akcija traži potvrdu.
- Servis se ne meša u „Aktivni” prodajni deo i ne utiče na plaćanje.
- **Dogovoreno:** i „na servisu (kod nas)” treba jasno da piše, ne samo da se vidi lokacija.

### 4.7 Istorijski uređaji

- **Dogovoreno:** za uređaje prodati pre sistema, datum uvođenja u sistem se koristi kao datum, uz napomenu „postojeće stanje”; ne izmišlja se stari datum.
- **Dogovoreno:** plaćanje je „plaćeno” po defaultu; izuzeci ručno.
- **Dogovoreno:** uvoz starih ide pojedinačno kroz brzi unos / „Uvezi postojeći”; početno stanje se radi manuelno, nema masovnog uvoza.
- Ako je uređaj kod kupca i dolazi na servis, evidentira se kao kod kupca, pa kao servis (po potrebi u jednom potezu). Ako proizvod nije u katalogu — privremeni artikal.
- Ako je uređaj kod nas (u magacinu) — ulaz sa lokacijom i S/N.

### 4.8 Ispravke, istorija, brisanje

- **Dogovoreno:** svi sa pristupom Magacinu smeju da isprave; sve izmene se prate.
- Za „čudne” ispravke (npr. menjanje statusa unazad) traži se napomena pre snimanja kao opravdanje.
- Ispravka koja dira stanje upisuje **storno/korektivno kretanje**; ništa se ne briše iz istorije.
- **Dogovoreno:** stanje ne sme da padne ispod nule. Nezadovoljena potreba (zaduženje/manjak) je odvojen zapis i prikazuje se kao potražnja.
- Storno/ispravka ne sme da odvede stanje u minus; ako je uređaj već dalje korišćen, upozorenje + napomena.
- **Dogovoreno:** hard delete se ne radi za prave zapise; dev test podaci se brišu i prave novi.
- Sve izmene idu u audit/istoriju; `created_*` kolone se ne dodaju za proizvode — ko/kad se vidi iz audita.

### 4.9 Ad-hoc interni prenos (bez zaduženja)

- **Dogovoreno:** magacioner može da prebaci robu na internu lokaciju (Kombi/vozilo ili zaposleni-serviser) bez zaduženja i bez potražnje. To je ad-hoc interno — npr. rezervni deo za servis.
- **Dogovoreno:** kod internog prenosa roba ostaje naša; menja se samo lokacija (magacin → vozilo/zaposleni). Ukupno stanje se ne smanjuje dok se ne prebaci kupcu.
- **Dogovoreno:** ako se kasnije ispostavi da je roba data kupcu, radi se prenos sa te lokacije na kupca; tada se izabere da li je plaćeno ili ne. Zaduženje ne mora postojati.
- **Dogovoreno:** zaposleni je bolja „lokacija“ od vozila za odgovornost — vidi se stanje kod zaposlenog i zna se koga pitati; može i vozilo.
- **Dogovoreno:** kupac mora biti u Imeniku; ako ga nema, mora ga dodati neko sa pristupom Kontaktima (magacioner bez tog pristupa ne može).
- **Dogovoreno:** poseban ekran „Nepovezano izdato“ nije potreban — roba na vozilu/zaposlenom je u magacin tabu, a roba kod zaposlenog/spoljnog saradnika/kupca u kartici u Imeniku. Ako se izlaz ipak poveže sa zaduženjem, veza je 1:1.

### 4.10 Trajni povrat od kupca (nije servis)

- **Dogovoreno:** magacioner može da vrati robu od kupca **trajno** u naš magacin; to nije servis i ne mora da navede razlog (npr. pogrešna roba, loša roba, kupac se predomislio).
- **Dogovoreno:** za serijske se bira S/N, za količinske količina; kupac/vlasnik se skida, lokacija = magacin, roba postaje naše stanje.
- **Dogovoreno:** servis i trajni povrat su dve različite stvari: servis → kupac ostaje vlasnik, u Servis tabu; trajni povrat → roba se vraća u naše stanje.
- **Dogovoreno:** povrat je samo stanje — nema novog dokumenta/entiteta ni knjiženja; upisuje se samo kretanje/istorija (kao i za svaki drugi ulaz/izlaz). Finansije se vode u drugom programu. Kao da je roba data na test i vraćena.
- **Dogovoreno:** povrati se rade isključivo u Magacinu; kartica kupca u Imeniku je samo pregled (nema „Vrati nama“ / „Na servis“ / „Vrati količinu“).
- **Dogovoreno:** posle povrata nova isporuka je zasebna radnja; plaćanje može ručno da se označi kao plaćeno.
- **Predlog:** ako je roba loša, menadžer kasnije može da je rashoduje.
- **Predlog:** shortcut „Vrati i zameni“ — vrati stari komad i odmah isporuči drugi kupcu, sa ručnim plaćeno/neplaćeno; ako nije potreban, ostaju dve odvojene akcije.

## 5. Tabovi i UI/UX

### 5.1 Opšte

- **Dogovoreno:** za sada **svi sa pristupom Magacinu vide sve tabove** — nema role-gatinga.
- Tabovi: **Menadžer**, **Magacioner**, **Servis**.
- Isti podaci i isti servisi; tabovi menjaju pogled, kolone i akcije.
- Ista osoba može da menja i u menadžerskom i u magacinskom delu (svi imaju ispravke).
- Nema skenera ni specijalnih telefonskih tokova; UI treba da radi i na telefonu i na računaru.
- Pretraga: naziv, šifra, brend/kategorija, serijski, kupac — server-side; precizni deo je SQL, a fuzzy fallback može skenirati kandidatski katalog kada nema preciznog pogotka.
- Deep link iz uređaja/kontakta treba da otvori pravi tab/filter.

### 5.2 Menadžer tab

- Pregled po proizvodu: **Na stanju / Zaduženo / U dolasku** („Slobodno“ u detalju).
- **Dogovoreno za „U dolasku“:** po proizvodu se prikazuje zbir svih tura, ne vezuje se za zaduženja; klik otvara listu tura (naručeno, primljeno, očekivani datum).
- Zaduženja sa kupcem, plaćanjem, očekivanim datumom.
- Porudžbine/ture: naručeno, primljeno, očekivani datum; delimične isporuke (2/5).
- Lista „Treba poručiti” za nepokrivene potrebe.
- Na tabu može biti brojač (badge) za privremene artikle.
- Kod proizvoda: odvojene tabele zaduženja i stanja (predlog iz Magacin2).
- Nema forme za ulaz/izlaz; to je magacionerski deo.
- „Aktivni” uključuje isporučeno-neplaćeno; arhiva je isporučeno-plaćeno + rashodovano.
- **Dogovoreno:** stanje kod kupca/zaposlenog/spoljnog saradnika vidi se u kartici u Imeniku kao stavka Magacina.

### 5.3 Magacioner tab

- Početna strana je pametan **Ulaz/Izlaz**.
- Lista fizičke robe: proizvod, S/N ili količina, lokacija; bez kupca, plaćanja, datuma porudžbine i statusa „naručeno”.
- Može da vidi i uređaje kod kupca radi povratka na servis ili trajnog povratka, bez plaćanja. Za njih akcija „Vrati na servis” / „Vrati trajno”.
- Roba na vozilu/kod zaposlenog/spoljnog saradnika je u istom prikazu „U magacinu”, sa lokacijom.
- Roba kod kupca i zauzeta roba su u tabeli vidljive (ikona/oznaka), ali bez kupca i plaćanja.
- Pri ulazu:
  - izbor: **„Novo na stanje”** / **„Povratak od kupca (servis)”** / **„Povratak od kupca (trajno)”**;
  - proizvod + lokacija + količina ili S/N;
  - ako postoji S/N, ponudi povezivanje sa postojećim uređajem/narudžbom;
  - S/N je slobodan tekst; duplikat se traži normalizovano (ignorišu se separatori; vidi 4.4);
  - ako proizvoda nema u katalogu → privremeni artikal;
  - bez dobavljača, cene i dokumenta; bez plaćanja.
- Pri izlazu: bira se destinacija — kupac, vozilo ili zaposleni — i komad/količina; plaćanje i porudžbina nisu u magacionerskom delu.
- **Dogovoreno:** menadžer može pripremiti „spremno za isporuku” (zaduženje), ali to nije uslov — magacioner može prebaciti robu i ad-hoc na vozilo/zaposlenog, bez zaduženja (vidi 4.9).
- Za zaduženu robu: magacioner vidi „zauzeto”/„zaduženo” (broj), ne imena.
- Bez skenera; duplo klikanje onemogućiti; server validacija; poruka posle snimanja.

### 5.4 Servis tab

- Vidi odeljak 4.6.
- Tabela „Kod nas na servisu” (servis se pokreće kroz Povrat od kupca).

### 5.5 Obavezna polja

- **Dogovoreno:** koristi se postojeći globalni sistem iz ostale aplikacije — pilula pored naziva obaveznog polja je crvena dok je prazno, siva kad je popunjeno.
- U magacinu proći kroz sva obavezna polja i uskladiti ona gde marker fali (npr. Status i Plaćanje u „Novom uređaju” kao primer).

### 5.6 Dogovoren raspored (da ne bude overwhelming)

- **Menadžer:** pretraga + lista proizvoda sa tri broja (`Na stanju / Zaduženo / U dolasku`). Klik na proizvod otvara detalj sa tabovima `Stanje`, `Zaduženja`, `Porudžbine`. „Treba poručiti“ je čip/lista iz istog taba — ne deset sekcija na jednoj strani.
- **Magacioner:** dva pod-taba: `Ulaz/Izlaz` i `Stanje`. `Stanje` je jedna tabela svih lokacija (magacini, vozila, zaposleni/spoljni saradnici) sa proizvodom, S/N, lokacijom, količinom, zaduženim i stanjem; filteri proizvod/S/N/brend/kategorija/lokacija, paginacija i print.
- **Servis:** samo tabela `Kod nas`; akcija `Vrati kod kupca`. Uređaj na servis ide kroz `Povrat od kupca`.
- **Popis:** nije planiran za sada — imamo live stanje.
- **Na servisu:** nije u prodajnom „Na stanju“; prikazuje se u Servis tabu.
- **Minimum:** ne prikazivati u novom UI; polje ostaje u bazi bez uticaja.

## 6. Artikli — privremeni, neaktivni, spajanje

- **Dogovoreno:** statusi: aktivan / privremen / neaktivan. „Spojen” nije status nego tehnički marker; spojen red se sakriva iz pretrage i birača, stari naziv ostaje alias.
- Privremeni artikal može da nastane iz magacina (brzi ulaz, servis) i bez pristupa Cenovniku. Magacioner bez Cenovnika može da ga napravi.
- Privremene artikle rešavaju **svi sa pristupom Cenovniku** (dogovoreno u ovom chatu).
- Red čekanja je u `/pricing/`; prikazuje starost, zalihe/lokacije, serijske, predloge.
- Akcije: spoji sa postojećim, „ovo je pravi artikal”, neaktivan, „nije isto”.
- Pre snimanja/provere: **pretraga prvo ponudi postojeći temp**; upozorenje na sličan artikal.
- Nema grupnog/bulk rešavanja za sada — one-time situacije, UI jednostavan.
- Za „staru verziju proizvoda koji već imamo”: ili spoji sa postojećim (stari naziv alias), ili ostavi kao zaseban/neaktivan artikal i veži `replaced_by` na novi model.
- Privremen i neaktivan se ne nude u ponudama i na sajtu; neaktivan ostaje vidljiv gde je u upotrebi (stanje, kupci, istorija).
- `replaced_by` i `deactivated_at` (+ napomena) postoje za artikle; `created_at/by/via` se ne dodaju (audit).
- Minimum / automatsko naručivanje: ranije odlučeno da se ne uvodi; u kodu još postoji indikator minimuma za količinske (ostatak starog modela).

## 7. Dozvole i pristup

- **Dogovoreno:** svi sa pristupom Magacinu vide sve tabove; ispravke mogu svi.
- Privremeni artikli: pravi ih ko ima Magacin; rešava ih ko ima Cenovnik.
- U UI-ju ne prikazivati akciju koju korisnik nema (npr. spajanje/aktiviranje temp artikla bez Cenovnika).
- Dodavanje kupca (kad ga nema u Imeniku) zahteva pristup Kontaktima.
- **Za kasnije:** da li se uloge/prava vezuju za tabove (sada svi vide sve).
- Magacini i korisnici imaju rename-safe ID-jeve; preimenovanje ne lomi istoriju.

## 8. Tehnički / tranzicija

- **Glavna baza/Dev:** u glavnoj bazi nema magacinskih podataka, pa migracija magacina nije potrebna. Dev test podaci se brišu i prave novi.
- **Spajanje kontakata:** mora da preusmeri uređaje, zaduženja, servis i kretanja na novi kontakt; bez siročića.
- **Magacini:** rename/deaktivacija ne sme da pokida uređaje; uređaji ostaju vezani za ID.
- **Zaposleni i spoljni saradnici kao lokacija:** koriste postojeći šifarnik; stanje kod njih mora biti vidljivo kao lokacija.
- **SQLite + dve osobe:** kratke transakcije, unique index na normalizovanom S/N, serverska zaštita od duplog unosa, pretraga/paginacija sa fuzzy fallbackom koji se aktivira kada nema preciznog pogotka.
- **Bez minusa stanja:** storno/ispravka ne sme da napravi minus; manjak je odvojen zapis (potražnja).
- **Akcije po dozvolama:** skloniti/onemogućiti akciju koju korisnik nema (npr. rešavanje temp artikla bez Cenovnika).

## 9. Stanje koda (30.12.2026)

- **Novi model je implementiran na grani `magacin-v2`**: fizičko stanje (S/N po jedinici + količina po internoj lokaciji), zaduženja za kupca (količina/plaćanje, bez S/N i bez ture), porudžbine/ture sa delimičnim prijemom i istorija kretanja.
- Menadžer pretraga je usklađena sa Cenovnikom: auto-pretraga posle 3 znaka, fuzzy tolerancija i kaskadni filteri (brend, kategorija, vrsta stavke, „Treba poručiti“, „Naručeno“) — bez usluga, softvera i arhiviranih proizvoda. TEMP više nije filter, već dugme ka `/pricing/products/temporary`.
- Tabovi su u kodu: **Menadžer** (`/warehouse/`), **Magacioner** (`/warehouse/worker/`) i **Servis** (`/warehouse/service/`). Svi sa pristupom Magacinu vide sve tabove.
- „U magacinu“ obuhvata magacine, vozila, zaposlene i spoljne saradnike; roba kod kupca se vidi u kartici kontakta u Imeniku i kroz Povrat od kupca.
- U Imeniku postoji kartica **Magacin** kao pregled: stanje kod kupca/zaposlenog, zaduženja i servis; akcije povrata su uklonjene iz Imenika i rade se u Magacinu.
- „Uvezi postojeći“ radi pojedinačno za stare uređaje (isporučeno, plaćeno po defaultu, datum uvođenja = danas, napomena „Postojeće stanje“).
- Spajanje kontakata i proizvoda preusmerava nove magacinske reference; Admin → Magacini ima vrstu lokacije (magacin/vozilo) i broj komada/količine.
- Stare Magacin UI rute i šabloni su uklonjeni. Stare tabele/servisi (`equipment`, `stock_movements`, `reservations`, `equipment_shortfalls`, `warehouse_service`, `device_service`) još postoje kao legacy/audit sloj i van su novog UI-ja; njihovo potpuno uklanjanje je odvojen korak.
- Detalji implementacije, testova i deploya: [MAGACIN-IMPLEMENTACIJA.md](MAGACIN-IMPLEMENTACIJA.md).
- Prethodna verzija ovog odeljka opisivala je stari model pre implementacije; zadržana je u istoriji git-a (`f3f20c2`).

## 10. Nema otvorenih odluka za osnovni model

- Za sada su sve odluke iz chata ugrađene; nema pitanja koja blokiraju početak implementacije.
- **Za kasnije:** uloge/prava vezane za tabove (sada svi vide sve); predračuni/eventi nose iznos i vezu na više uređaja, magacin ostaje samo status plaćanja.
- **Terminologija:** u chatu se „zaduženje“ koristilo i za naručeno za lager; u ovom dokumentu je razdvojeno na **zaduženje za kupca** i **slobodnu količinu u dolasku (lager)**. Ako u praksi treba drugačije ime, to je kozmetika.


## 11. Izmene posle implementacije (31.12.2026)

Ove odluke su donete kasnije i zamenjuju ranije opisane detalje gde se razlikuju:

- **Plaćanje:** dodat status **Pozajmica** (ljubičasta), ponaša se kao Neplaćeno i ulazi u neplaćene isporuke.
- **Menadžer:** privremeni artikli se više ne filtriraju; dugme **Privremeni (N)** vodi u `/pricing/products/temporary`. Dodat je filter **Naručeno**. Broj neplaćenih je na tabu „Isporučeno neplaćeno (N)”.
- **Menadžer / Isporučeno neplaćeno:** uređaji i količinski proizvodi su u jednoj tabeli; kolona **Isporučeno** (datum), sortiranje po datumu (najnovije prvo), filteri plaćanja kao višekratni checkbox dugmići.
- **Magacioner / Stanje:** jedna tabela sa kolonom **Tip**, uključenim S/N, lokacijom, količinom, zaduženim i stanjem; live pretraga proizvoda/S/N, filteri brend/kategorija/lokacija, paginacija, spinner i deblja linija između proizvoda.
- **Isporuka i premeštanje:** za količinske proizvode biraju se samo izvorne lokacije sa zalihom, sa količinom u nazivu; količina je ograničena stanjem lokacije. Za premeštanje je i dalje odvojen izbor vrste ciljne lokacije.
- **Povrat od kupca:** kupac prvo, pa proizvod; serijski bira **Servis** / **Trajno**; količinski povrat je trajan i ograničen količinom koju kupac drži.
- **Servis:** više nema liste „Kod kupca — može na servis”; ostaje samo „Kod nas na servisu”, sa datumom i vremenom ulaska i potvrdom pri vraćanju kupcu.
- **Imenik:** Magacin kartica je read-only pregled; svi povrati idu kroz Magacin.
- **Print:** sve Magacin print forme generišu PDF na klik, ne čuvaju se, imaju datum/vreme generisanja na vrhu i A4 landscape; print dugmad su levo ispod filtera.
- **Fuzzy pretraga:** proizvodi se pretražuju i po brendu, kategoriji i sličnim nazivima, sa tolerancijom tipfelera i formatiranja; kontakti su takođe fuzzy. S/N se ne poredi fuzzy, samo normalizovano.
- **Brzi unos:** brend/kategorija su uklonjeni; vrsta stavke je N/A / Proizvod (SN) / Deo (količina) / Dodatna oprema (količina) i obavezna je; šifra je opciona i nije serijski broj; dok se kuca prikazuju postojeći artikli, a duplirana šifra/naziv blokiraju snimanje; snimanje traži potvrdu.
- **Uvezi postojeći:** žuto dugme sa potvrdom je na dnu Povrata, Isporuke i Premeštanja; više nije u polju proizvoda na „Novo na stanje”/„Uvezi postojeći”. Privremeni artikal je na dnu tih formi kao žuto dugme.
- **S/N prijem:** serijski brojevi se unose u pojedinačna polja (jedno po komadu), broj polja prati količinu.
- **Količinski povrat:** automatski se raspoređuje kroz više zaduženja (najstarije prvo); za svako zaduženje se upisuje odvojeno kretanje.
- **Paginacija:** Stanje, Servis, Menadžer lista i Isporučeno neplaćeno su SQL-paginirani; S/N select dopunjava opcije pretragom sa servera, a kartice proizvoda i kontakata nemaju skriveni limit od 500 redova.
