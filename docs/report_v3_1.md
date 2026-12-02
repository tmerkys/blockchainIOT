# Prototipo v3.1 ataskaita: paslaugų profiliai, eksperimentų diena ir rezultatai

Parengta 2026-12-02 pagal `docs/prototype_v3_1_spec.md` G6 skyrių. Šaka `v3.1-profiles`. Eksperimentų
diena: 2026-12-02. Gyvi blokai vykdyti Base Sepolia tinkle per vieną RPC mazgą (publicnode). P4 ir P5
gyvo tinklo nenaudojo. Visi skaičiai paimti iš repozitorijos failų, o prie kiekvienos lentelės nurodytas
šaltinis. Skaičiai rašomi su dešimtainiu kableliu.

**Žymėjimas „±“** reiškia tą patį, ką ir `docs/report_v3.md`: „vidurkis ± h“ yra **95 % pasikliautinojo
intervalo pusplotis** pagal Stjudento t skirstinį, h = t(0,975; n−1) · SD / √n. Standartinis nuokrypis
(SD) pateikiamas atskiru stulpeliu.

**Hipotezės** vertinamos kaip *patvirtinta*, *nepatvirtinta* arba *neišspręsta*. Kiekviena hipotezė
suformuluota specifikacijoje prieš matavimą.

**Kodo būsena.** Visos gyvos eilutės gautos su PC `dcac498` ir neįrašytais (necommit'intais) pakeitimais
(eilutėse – `dcac498-dirty`), o Pi – su `dcac498` ir tais pačiais failais. Kodo maišos reikšmė
`device/ shared/ config/ merchant/` kataloguose abiejose mašinose buvo ta pati – `c9a707b97a417d19`;
ji tikrinta prieš kiekvieną bloką. Neįrašyti pakeitimai yra 9 skyriaus sąraše. **`results-v3.1`
žyma nesukurta** (autoriaus nurodymu): ją reikia dėti ant įrašo, kuriame yra šie failai.

---

## 1. Kas pasikeitė (G1–G3) ir kodėl

Sutartis ir `Voucher` struktūra **nepakito**. Visi profiliai naudoja tą pačią v3 sutartį
`0xA389ae8cDaAC40a745ABFF2E5C1fdd136eDF6ad8`. Profilis skiriasi tik vienetu, kaina, `serviceRef`
formule, tuo, kas atestuoja vienetą, ir šliuzo ribomis (`config/service_profiles.json`).

- **G1 – `toll` (kelių mokesčiai)** (`9669d92`, `ac732bb`). Borto įrenginys (OBU) moka už kiekvieną
  100 m atkarpą. `serviceRef = keccak(sesija ‖ atkarpų skaičius ‖ laikas)`. Operatorius skaičiuoja
  atkarpas savo skaitikliu (±2 %), o šliuzas riboja greitį iki 130 km/h (0,3611 atkarpos/s). Operatorius
  leidžia 4,4 % + 1 visą atkarpą paklaidos.
- **G2 – `sensor_data` (jutiklis parduoda rodmenis)** (`ac732bb`, `ff71bca`). Tai pirmas „pardavėjas
  pirmas“ (`first_signer = seller`) profilis. Jutiklis pasirašo rodmenį, sudaro kvitą ir jį pasirašo.
  Pirkėjas patikrina rodmenį ir kvitą ir tik tada kontrasignuoja. Kanale vienu metu gali būti tik vienas
  neapmokėtas pasiūlymas. Šliuzo riba – 1 rodmuo per 2 s.
- **G3 – `agent_compute` (AI agentas perka skaičiavimą)** (`58afaa7`). Agentas moka už kiekvieną
  užklausą, o kraštinis serveris jas skaičiuoja tiksliai: paklaida 0 % + 1 užklausa. Šliuzas riboja iki
  1 užklausos/s ir taiko biudžetą: 40 užklausų per slenkantį 60 s langą.
- **G4 įrankiai** (`987086e`, `dcac498` ir neįrašyti pakeitimai): P1–P6 vykdyklės, P4 kainų simuliacija
  ties 2026-10-14 blokais, P5 pralaidumas.
  - Eksperimentų dienos sprendimai D1–D4 (`docs/decisions.md`, „v3.1 G4“):
    - D1 – sensor ir agent kainos, padalytos iš 100 (`*_scaled`);
    - D2 – nesąžiningas jutiklis `magis-merchant@sensorfault` su atskiru vienkartiniu raktu;
    - D3 – ev_charging P3 nekartojamas;
    - D4 – P3 užstatai lieka užrakinti, o grandinėje patikrinama `paid = 0`.
  - Ištaisyta atestuotojo klaida, rasta generalinėje repeticijoje (8.3 sk., #46).

---

## 2. Profilių lentelė

| Scenarijus (profilis) | Vienetas | Kas atestuoja vienetą | Šliuzo riba | Atestuotojo leidimas | Būsena |
|---|---|---|---|---|---|
| EV įkrovimas (`ev_charging_scaled`, kontrolė) | mWh | stoties skaitiklis (±0,5 %) | didžiausia profilio galia (50 kW su ±5 % svyravimu), žetonų kibiras 30 s | 1,1 % + 0,25 s | **testuota**: v3 E2–E4, v3.1 P1, P2, P6 |
| Kelių mokesčiai (`toll_scaled`) | 100 m atkarpa | kelio operatorius (savas skaitiklis, ±2 %) | 0,3611 atkarpos/s (130 km/h), kibiras 30 s | 4,4 % + 1 atkarpa | **testuota**: P1, P2, P3 |
| Jutiklio duomenys (`sensor_data_scaled`) | rodmuo | pardavėjas = jutiklis (pasirašo rodmenį); pirkėjas tikrina rodmenį ir kiekį | 0,5 rodmens/s, kibiras 30 s | – (tikrina pirkėjas: `count_mismatch`, `bad_sensor_signature`) | **testuota**: P1, P2, P3 (nesąžiningas jutiklis – atskiras egzempliorius, D2) |
| AI agentas (`agent_compute_scaled`) | užklausa | kraštinis serveris (tikslus skaičius) | 1 užklausa/s, kibiras 30 s; biudžetas 40 užklausų / 60 s | 0 % + 1 užklausa | **testuota**: P1, P2, P3 |
| „Greitoji juosta“ per operatorių | atkarpa / prieiga | operatorius | kaip `toll` | kaip `toll` | tik analitiškai (tas pats modelis kaip `toll`, nematuota) |
| Tiesioginis V2V be operatoriaus | – | nėra | – | – | **nepalaikoma**: 3-iš-3 modeliui reikia trečio pasirašytojo, nepriklausomo nuo įrenginio, kuris matuotų vienetą. Kai jo nėra, kiekio niekas nepatvirtina, todėl liktų tik šliuzo tikėtinumo riba (2 sk., P3 „atestuotojas sutinka“) |

Šaltinis: `config/service_profiles.json`, `docs/decisions.md` (G1–G3).

Gyvuose blokuose naudoti `*_scaled` profiliai: `toll` kaina padalyta iš 100 (4e10 wei/atkarpai), o
`sensor_data` ir `agent_compute` kainos – taip pat iš 100 (1e10 wei, D1). Visa kita sutampa su
nemastelintais profiliais. Dėl to **dujų** rezultatai galioja ir nemastelintiems profiliams, o wei sumų
kaip tikrų kainų pateikti negalima.

---

## 3. Rezultatai

### Sąlygos (visiems gyviems blokams)

- **Pi ir tinklas.** Pi: reguliatorius `performance`, WiFi energijos taupymas išjungtas, `wlan0` eilė
  `fq_codel` (be netem), maršrutas iki PC per `wlan0`. Pi chrony sinchronizuotas su time.cloudflare.com
  (≤ 0,12 ms). Tikrinta prieš kiekvieną bloką: `experiments/results/g4_check_P{1,6,2,3}_*.json`, visi
  PASS.
- **Laikrodžių skirtumas** Pi − PC (esant mažiausiam RTT) buvo nuo −42,1 iki −52,0 ms. Kaip ir
  anksčiau, `latency_ms` matuojamas vien Pi laikrodžiu, o komponentų skaidymas naudoja kiekvienos
  eilutės `clock_offset_ms`.
- **Šliuzai ir pardavėjai.** Šliuzai veikė PC prievaduose :8020–:8024. Įrenginys jungėsi prie šliuzo per
  TLS, o šliuzas prie pardavėjo – per mTLS. Pardavėjų tarnybos veikė Pi kaip atskiri Linux naudotojai
  (`merchant_location = pi_separate_process`). Kvitai įjungti.
- **Tvarka ir išlaidos.** Blokai vykdyti nuosekliai, niekada lygiagrečiai: P1 → P6 → uždarymai → P2 →
  P3 → patikra grandinėje. Kiekvienos eilutės `idle_pairs` nurodo kitus tuo metu veikusius šliuzo ir
  pardavėjo porų procesus. Taisyklė 11 (prieš kiekvieną bloką `preflight_v3_1_*.json`) nė karto
  nesustabdė.
- **STOP taisyklės nesuveikė:** jokiame bloke nebuvo daugiau kaip 2 atmestų sąžiningų kvitų, nė vienas
  sąžiningas bandymas nežlugo, o `results-v1/v2/v3` failai nepakeisti.

**Išlaidos.** Viena sąskaita yra ir finansuotojas, ir šliuzas. Jos balansas pakito nuo
11 584 030 371 378 588 wei iki 10 437 033 333 940 721 wei, t. y. sumažėjo **0,001147 ETH (9,9 %)**. Šį
sumažėjimą sudaro:

- mokesčiai – 939 269 309 437 867 wei;
- išmokos pardavėjų `payout` – 9 727 728 000 000 wei;
- užrakinti P3 užstatai – 198 000 000 000 000 wei.

Suma sutampa iki 0 wei. Šaltiniai: `experiments/results/preflight_v3_1_P1_20261202T054415Z.json`,
`preflight_v3_1_after_g4_20261202T065600Z.json`, `docs/measurements.md`.

**Nepriklausoma patikra grandinėje** (base-sepolia.g.alchemy.com, mazgas, kurio šliuzas nenaudoja):

| Kas tikrinta | Rezultatas |
|---|---|
| P1 atsiskaitymai | 120/120 patvirtinta |
| P6 atsiskaitymai | 30/30 patvirtinta |
| Uždarymai (P1, P6, P2) | 9/9 patvirtinta |
| P3 kanalai | 45/45 su `paid = 0`, `nonce = 0`, atviri |

Šaltiniai: `experiments/results/v31_verify_onchain_20261202T065458Z.txt`,
`v31_P3_verify_20261202T065334Z.json`.

### P1 – atsiskaitymas kiekvienam tikui, keturi profiliai

Kiekvienam profiliui atlikta n = 30 atsiskaitymų. Buvo 10 ratų po 3 atsiskaitymus kiekvienam profiliui,
o profilių tvarka kiekviename rate parinkta atsitiktinai (sėkla 2026120201). Kiekvienas profilis turėjo
vieną kanalą, kuriame buvo 10 sesijų. Rezultatas: **120/120 atsiskaityta, 0 atmesta.**

**Lentelė P1-1. Vėlinimas, ms (t0 Pi → t4 kvitas)**

| Profilis | Matas | n | Vidurkis | SD | ± | 95 % PI | Mediana |
|---|---|---|---|---|---|---|---|
| `ev_charging_scaled` (kontrolė) | latency_ms | 30 | 943,5 | 89,4 | 33,4 | [910,1; 976,9] | 964,4 |
| `toll_scaled` | latency_ms | 30 | 952,9 | 70,7 | 26,4 | [926,5; 979,3] | 965,5 |
| `agent_compute_scaled` | latency_ms | 30 | 949,8 | 77,5 | 28,9 | [920,9; 978,7] | 978,6 |
| `sensor_data_scaled` | nuo pasiūlymo užklausos | 30 | 1 040,0 | 84,6 | 31,6 | [1 008,5; 1 071,6] | 1 060,0 |
| `sensor_data_scaled` | nuo kvito POST | 30 | 918,3 | 71,2 | 26,6 | [891,8; 944,9] | 936,6 |

Šaltinis: `experiments/analysis/v3_1_p1_latency.csv`, grafikas `v3_1_p1_latency.png`. Neapdoroti
duomenys: `experiments/results/v31_P1_20261202T054434Z.csv`.

**Lentelė P1-2. Welch t testai, palyginti su `ev_charging_scaled` (skirtumas = profilis − ev)**

| Profilis | Matas | Skirtumas | 95 % PI skirtumui | t | df | p |
|---|---|---|---|---|---|---|
| toll | latency_ms | +9,4 ms | [−32,3; +51,1] | 0,45 | 55,1 | 0,65 |
| agent | latency_ms | +6,3 ms | [−36,9; +49,6] | 0,29 | 56,8 | 0,77 |
| sensor (nuo pasiūlymo) | latency_ms | +96,6 ms | [+51,6; +141,6] | 4,30 | 57,8 | 6,7·10⁻⁵ |
| toll | settle dujos (nonce > 1) | −12,4 | [−20,6; −4,2] | −3,02 | 56,0 | 0,004 |
| agent | settle dujos (nonce > 1) | −14,5 | [−21,8; −7,1] | −3,95 | 52,4 | 0,0002 |
| sensor | settle dujos (nonce > 1) | −12,8 | [−19,8; −5,8] | −3,68 | 48,5 | 0,0006 |

Šaltinis: `experiments/analysis/v3_1_p1_welch.csv`. Ten yra ir dujų testai su pirmuoju kanalo
atsiskaitymu. Jie neinformatyvūs, nes pirmasis atsiskaitymas (≈ 112 k dujų) užgožia vidurkį.

**Lentelė P1-3. Komponentai, vidurkiai, ms**

| Profilis | Pasirašymas (Pi) | Tinklas Pi → šliuzas | Pardavėjas (mTLS, kontrasignavimas) | Šliuzas iki transliavimo | Grandinė (t4 − t3) | Kvito patikra (Pi) | Pasiūlymas / rodmens patikra |
|---|---|---|---|---|---|---|---|
| ev | 14,0 | 11,8 | 27,4 | 698,2 | 219,4 | 19,7 | – |
| toll | 14,2 | 13,4 | 26,5 | 698,4 | 226,9 | 19,7 | – |
| agent | 14,2 | 13,3 | 27,2 | 711,1 | 211,1 | 19,9 | – |
| sensor | 13,2 | 12,5 | – (pardavėjas pirmas) | 669,5 | 236,3 | 19,7 | 67,8 / 40,4 |

Šaltinis: `experiments/analysis/v3_1_p1_components.csv`.

**Lentelė P1-4. `settle` dujos (gyvi kvitai)**

| Profilis | Pirmas kanale | Vėlesni (n = 29): vidurkis [min–maks] | Mokestis vienam, mediana, wei (testnet) |
|---|---|---|---|
| ev | 112 145 | 77 948,3 [77 909–77 969] | 4,98·10¹² |
| toll | 112 121 | 77 935,9 [77 885–77 957] | 4,73·10¹² |
| agent | 112 145 | 77 933,8 [77 897–77 945] | 4,73·10¹² |
| sensor | 112 145 | 77 935,5 [77 921–77 945] | 4,90·10¹² |

Šaltinis: `experiments/analysis/v3_1_p1_gas.csv`. Mokestį daugiausia sudaro L1 duomenų mokestis
(mediana 4,25–4,43·10¹² wei).

**Hipotezė P1 (dujos lygios ev ± ~1 %): patvirtinta.**
- Vėlesnių atsiskaitymų skirtumas yra 12–14 dujų, t. y. 0,02 %. Jis statistiškai reikšmingas (p ≤ 0,004),
  bet už 1 % ribos nė iš tolo nepriartėja.
- Tikėtina priežastis – calldata baitai: nulinis baitas kainuoja 4 dujas, nenulinis – 16. ev
  `cumulativeAmount` yra didesnis, todėl jame mažiau nulinių baitų. Tai paaiškinimas, ne matavimas.

**Hipotezė P1 (vėlinimas skiriasi nuo ev mažiau nei PI): patvirtinta toll ir agent.** Abiejų skirtumų
95 % PI apima 0.

**sensor_data.**
- Nuo pasiūlymo užklausos sensor_data yra +96,6 ms lėtesnis. Tai **atitinka lūkestį**: papildomai
  reikia dviejų kelionių tinklu ir trijų parašo operacijų. Iš to pasiūlymas užima 67,8 ms, o rodmens
  patikra Pi – 40,4 ms.
- Nuo kvito POST sensor vidurkis yra 918,3 ms. Su ev šis matas nelygintas, nes jie prasideda skirtinguose
  srauto taškuose.

**Palyginimas su v3.**
- Kontrolės (ev) vidurkis 943,5 ms yra tos pačios eilės kaip v3 E2 V3 kontroliuojamo WiFi 921,8 ms
  (2026-12-01, `docs/report_v3.md` E2-1). Šių dienų skirtumas statistiškai netikrintas.
- 10 sesijų viename kanale vyko be atmetimų, nes prieš gyvą bloką buvo ištaisyta #46 klaida (8.3 sk.).

### P2 – kanalo režimas: 50 laikomų tikų, tada vienas `close()`

**Lentelė P2-1** (sėkla 2026120202, vienas kanalas kiekvienam profiliui)

| Profilis | Laikyta | Atmesta | close dujos | Dujos tikui | Pasirašymas tikui, ms | Kelionė Pi ↔ šliuzas tikui, ms | close L1 mokestis, wei |
|---|---|---|---|---|---|---|---|
| ev | 50 | 0 | 127 563 | 2 551,3 | 13,71 | 52,1 | 4,45·10¹² |
| toll | 50 | 0 | 127 551 | 2 551,0 | 13,80 | 48,0 | 3,78·10¹² |
| agent | 50 | 0 | 127 551 | 2 551,0 | 13,55 | 47,0 | 3,69·10¹² |
| sensor | 50 | 0 | 127 539 | 2 550,8 | 13,10 | 29,2 | 3,01·10¹² |

Šaltinis: `experiments/analysis/v3_1_p2.csv`, `experiments/results/v31_P2_20261202T055928Z.csv`.

**Hipotezė P2 (close dujos lygios ev ± ~1 %): patvirtinta.** Didžiausias skirtumas yra 24 dujos, t. y.
0,02 %. P4 simuliuotas `close_only` buvo 127 515–127 517 (P4-1 lentelė).

### P3 – pažeidimai gyvai: kuris sluoksnis atmeta pirmas

Visi P3 bandymai vykdyti taip:
- **Kanalai.** 15 atvejų × 3 pakartojimai = 45 bandymai, kiekvienas naujame kanale, laikymo kelyje.
  Tvarka atsitiktinė (sėkla 2026120203).
- **Rezultatas.** **Visi 45 atmesti, 0 sąžiningų kvitų atmesta, `paid = 0` visuose 45 kanaluose
  grandinėje.**
- **Laiko atskaita.** t matuojamas nuo pažeidimo fazės pradžios. Per didelio kiekio atvejais tai yra
  pirmasis padidintas kvitas: visi jie atmesti būtent ties juo (0,013–0,014 s = kelionė tinklu).
- **Atvejai „atestuotojas sutinka“ (`*_agree`, `agent.budget`)** vykdyti su atestuotoju, kurio skaitiklis
  iš tikrųjų matuoja paslaugą tuo pačiu padidintu greičiu (rate switch). Taip modeliuojamas
  susitarimas arba reali paslauga virš tikėtinos ribos, todėl lieka tik šliuzo sluoksnis.
  - **Šie atestuotojai veikė gateway PC, ne Pi:** `experiments/rate_attestors.py`, toll :8111, agent
    :8131, paprastas HTTP per 127.0.0.1. Kiekvienas turėjo **vienkartinį raktą**, kuris ištrintas po
    P3; eilutėse `merchant_location = pc_rate_attestor`.
  - Pi tarnybos jungiklio neturi, o diegimo skriptas jo neleidžia. Laikas, per kurį suveikia šliuzo
    sluoksnis, matuojamas sekundėmis. Trūkstama mTLS kelionė iki Pi (dešimtys ms) jo nekeičia.

**Lentelė P3-1. Santrauka pagal atvejį (pirmas atmetęs sluoksnis kiekviename bandyme)**

| Atvejis | Kaip | Atestuotojas | Numatyta | Pirmas atmetęs sluoksnis (3 bandymai) | t, s (3 bandymai) | Šliuzas, s |
|---|---|---|---|---|---|---|
| `toll.rate_fresh` | 160 km/h nuo pirmos atkarpos | Pi operatorius (sąžiningas) | atestuotojas | atestuotojas ×2, **šliuzas ×1** | 9,18; 9,07; 8,83 | 13,73; 9,07; 11,04 |
| `toll.rate_fresh_agree` | 160 km/h, operatorius sutinka | PC | šliuzas `implausible_rate` | šliuzas ×3 | 13,53; 9,10; 13,40 | (tas pats) |
| `toll.rate_full` | 1 atkarpa, ≥ 40 s pauzė, tada 160 km/h | Pi | atestuotojas | atestuotojas ×3 | 8,90; 8,86; 8,96 | 31,04; 30,96; 31,26 |
| `toll.rate_full_agree` | tas pats, operatorius sutinka | PC | šliuzas `implausible_rate` | šliuzas ×3 | 127,31; 113,43; 124,72 | (tas pats) |
| `toll.over8` | ~60 atkarpų sąžiningai, tada +8 % | Pi | atestuotojas `meter_mismatch` | atestuotojas ×3 | 0,013–0,014 | – |
| `toll.over30` | ~10 atkarpų, tada +30 % | Pi | atestuotojas | atestuotojas ×3 | 0,013–0,014 | – |
| `agent.rate` | 2 užklausos/s | Pi kraštinis serveris | atestuotojas | atestuotojas ×3 | 1,514 ×3 | 2,514 ×3 |
| `agent.rate_agree` | 4 užklausos/s, serveris sutinka | PC | šliuzas `implausible_rate` | šliuzas ×3 | 2,514 ×3 | (tas pats) |
| `agent.over8` | ~25 užklausos, tada +8 % | Pi | atestuotojas | atestuotojas ×3 | 0,014 ×3 | – |
| `agent.over30` | ~10 užklausų, tada +30 % | Pi | atestuotojas | atestuotojas ×3 | 0,013–0,014 | – |
| `agent.budget` | 0,9 užklausos/s (< 1/s riba), serveris sutinka (1,8 × nominalas) | PC | šliuzas `budget_exceeded` | šliuzas ×3 (41-a užklausa) | 45,57 ×3 | (tas pats) |
| `sensor.rate` | jutiklis siūlo rodmenį kas 0,5 s (`fast`) | Pi `sensorfault` | šliuzas `implausible_rate` | šliuzas ×3 | 0,74; 0,72; 0,70 | (tas pats) |
| `sensor.over8` | po 25 rodmenų skaičiuoja +8 % | Pi `sensorfault` | pirkėjas `count_mismatch` | įrenginys ×3 | 48,21–48,24 | – |
| `sensor.over30` | po 10 rodmenų +30 % | Pi `sensorfault` | pirkėjas `count_mismatch` | įrenginys ×3 | 18,21–18,25 | – |
| `sensor.badsig` | rodmuo pasirašytas kitu raktu | Pi `sensorfault` | pirkėjas `bad_sensor_signature` | įrenginys ×3 | 0,004 ×3 | – |

Šaltiniai: `experiments/analysis/v3_1_p3.csv`, `experiments/results/v31_P3_20261202T061011Z.csv`.
Kiekvieno kvito atmetimo priežastis yra `v31_P3_vouchers_20261202T061011Z.jsonl`, o visų 45 bandymų
lentelė – A priede. Stulpelis „Šliuzas, s“ rodo, kada tame pačiame bandyme šliuzas pats pasiekė
`implausible_rate`: bandymas tęsiamas ir po atestuotojo atmetimo, kol suveikia planuotas kodas.

**Hipotezė P3: patvirtinta su patikslinimu.**
- **Kas patvirtinta:**
  - Per didelis kiekis, viršijantis toleranciją, sustabdytas atestuotojo (toll, agent; 12/12).
  - Jutiklio perteklius ir blogas parašas sustabdyti pirkėjo (9/9).
  - Biudžetas sustabdytas šliuzo (3/3).
  - Jutiklio greitis sustabdytas šliuzo (3/3).
  - Jokia transakcija nesiųsta (45/45 `paid = 0`).
- **Patikslinimas: per didelis greitis, kai atestuotojas sąžiningas.** Su sąžiningu skaitikliu toll ir agent
  greitį dažniausiai pirmas sustabdo **atestuotojas**: jo skaitiklis mato, kad įrenginys deklaruoja
  daugiau, nei suteikta. Šliuzas suveikia vėliau tame pačiame bandyme. Kai atestuotojas sutinka,
  greitį sustabdo šliuzas (9/9). Taigi šliuzo riba veikia ir savarankiškai, bet ji yra antroji gynybos
  linija, ne pirmoji.
- **Vienas nukrypimas.** `toll.rate_fresh` 1-ame pakartojime (CSV `rep = 0`) pirmas buvo šliuzas, ne
  atestuotojas (`docs/ai_errors.md` #47). Priežastis – žemiau.

**Kodėl toll šviežio kanalo laikai pasiskirstę 9,1 s ir 13,5 s (#47).**
- Šliuzas praėjusį laiką skaičiuoja kaip min(įrenginio Δt, šliuzo Δt). Įrenginio kvito laiko žyma yra
  sveikomis sekundėmis, todėl įrenginio Δt gali būti iki 1 s trumpesnis už tikrąjį. Esant 0,361 atkarpos/s,
  tai yra 0,36 atkarpos leidimo.
- 2 iš 6 šviežio kanalo bandymų šliuzas ties 4-uoju kvitu matė „6,000 s nuo pirmojo“, nors realiai praėjo
  6,8 s, ir atmetė jau ten (9,07 s ir 9,10 s). Kitais atvejais atmetė ties 6-uoju kvitu (13,4–13,5 s).
- `toll.rate_fresh` 1-ame pakartojime tai sutapo su kvitu, ties kuriuo atmeta ir sąžiningas operatorius.
  Šliuzo politika vykdoma prieš kreipiantis į pardavėją, todėl pirmuoju užfiksuotas šliuzas.
- Apvalinimas šliuzą daro tik griežtesnį per greitai deklaruojančiam įrenginiui. Sąžiningas toll srautas
  (0,25 atkarpos/s) P1 bloke nebuvo atmestas nė karto.
- Mano prognozė ir dydžių parinkimas šio apvalinimo neįvertino (#47). Anvil repeticijoje atsitiktinai
  pasitaikė kita apvalinimo pusė.

**Kodėl po pauzės šliuzas atmeta po ≈ 31 s, o ne po 121,5 s (autoriaus klausimas).** Matuota
`toll.rate_full`: 30,96–31,26 s; tikroji politikos kodo pakartojimo prognozė – 31,5 s.
- **Šliuzo būsena „užšąla“ ties paskutiniu kontrasignuotu kvitu.** Kvito, kurį atmeta atestuotojas,
  šliuzas neįrašo (dviejų fazių priėmimas, #12). Todėl po pirmojo atestuotojo atmetimo šliuzo kanalo
  būsena lieka ties paskutiniu kontrasignuotu kvitu (≈ 6,75 s).
- **Toliau kiekvienas kvitas vertinamas kaip visas nuo tada deklaruotas kiekis.** Kiekis auga visu
  0,444 atkarpos/s greičiu, o lyginamas su užšalusiais žetonais ir papildymu, apribotu 10,83 atkarpos.
  Atmetimas ateina ≈ 10,83 / 0,444 = 24,4 s vėliau.
- **Vienetų lygmeniu viskas kitaip.** Ten kiekvienas kvitas įrašomas, ir pilną kibirą tuština tik
  perteklius virš ribos (0,083 atkarpos/s), todėl atmetama po 121,5 s.
- **Tikrasis politikos kodas atkuria abu skaičius:** 121,5 s ir 31,5 s, o šviežiame kanale abiem režimais
  13,5 s (`experiments/p3_bucket_replay.py`, `experiments/test_p3_bucket_replay.py`,
  `experiments/analysis/v3_1_p3_bucket_replay.json`).
- **Kai atestuotojas sutinka (`toll.rate_full_agree`),** šis efektas nepasireiškia. Gyvai matuota 113,4;
  124,7; 127,3 s (vidurkis 121,8 s), prognozė – 121,5 s. Sklaidą lemia ta pati sveikų sekundžių laiko
  žyma ir realus kvitų ritmas; anvil repeticijoje buvo 132,6 s.
- Efektas šliuzą daro tik griežtesnį po atestuotojo atmetimo; sąžiningo srauto jis neliečia.

### P4 – mainnet kainų simuliacija su v3 sutartimi (vietoj Δ metodo)

Simuliacija `eth_simulateV1` vykdyta 2026-10-14 atskaitos blokuose: Ethereum 26 192 178, Base
52 604 441. Naudotos tos pačios 2026-10-14 kainos (`experiments/p4_costs.py`). Tik skaitymas, be raktų.

**Mazgo pakeitimas.**
- Ethereum: publicnode 2026-10-14 būsenos nebeteikia („Archive requests require a personal token“),
  todėl naudotas eth.drpc.org (be rakto).
- Base: kaip ir 2026-10-14, mainnet.base.org.
- **Patikra:** iš naujo suskaičiuota 7 201 bloko mokesčių istorija sutampa su saugota (mediana
  116 328 938 wei).
- **Patvirtinimo taisyklė** (v2 bazė iš naujo simuliuota tame pačiame bloke; `docs/decisions.md`)
  išlaikyta.
- **Kontrolė:** v3 testnet simuliacija skiriasi nuo E1 tikrų transakcijų −38…+5 dujomis (`settle`: −6).
- Šaltiniai: `experiments/analysis/v3_1_p4.json`, `v3_1_p4_validation.csv`.

**Lentelė P4-1. v3 dujos ir kaina (2026-10-14 kainos, 2 228,86 EUR/ETH; mediana [p10–p90])**

| Operacija | Dujos Ethereum / Base | Ethereum L1, EUR | Base L2, EUR |
|---|---|---|---|
| settle, vienam mokėjimui | 77 891 / 77 895,8 | 0,0202 [0,0116–0,1426] | 0,00105 [0,00105–0,00116] |
| settle, pirmas kanale | 112 097 / 112 097 | 0,0291 | 0,00151 |
| open (vėlesnis kanalas) | 178 821,2 / 178 827,2 | 0,0464 | 0,00240 |
| close (vienintelis atsiskaitymas) | 127 517,4 / 127 515 | 0,0331 | 0,00171 |
| close (po atsiskaitymų) | 93 317,4 / 93 315 | 0,0242 | 0,00125 |
| deploy (vienkartinis) | 2 290 527 | 0,594 | 0,0307 |
| tikui, kanalas, close/200 | 637,6 | 0,000165 | 0,0000086 |
| tikui, kanalas, (open+close)/200 | 1 531,7 | 0,000397 | 0,0000205 |

Šaltiniai: `experiments/analysis/v3_1_p4_table27.csv`, `v3_1_p4_costs.csv`, `v3_1_p4_gas.csv` (5
pakartojimai kiekvienai operacijai). Base L1 duomenų mokestis išmatuotas su v3 transakcijomis (settle –
760 B pasirašyta transakcija); ankstesniame v3 Δ metode buvo paliktas v2 mokestis.

**Hipotezė P4 (simuliuotas v3 settle ±100 dujų nuo Δ metodo 77 848 / 77 836): patvirtinta.** Skirtumas
Ethereum +43, Base +59,8.

**Lentelė P4-2. 3-iš-3 v3 palyginti su vieno parašo baze su `payout` (simuliuota tą pačią dieną, tame
pačiame bloke)**

| Eilutė | Vienas parašas su `payout` | 3-iš-3 v3 | Skirtumas |
|---|---|---|---|
| settle dujos, Ethereum / Base | 61 651,6 / 61 648 | 77 891 / 77 895,8 | +16 239 (+26,3 %) / +16 248 (+26,4 %) |
| settle, pirmas kanale | 95 851,6 / 95 846,8 | 112 097 / 112 097 | +16 245 / +16 250 |
| settle, EUR Ethereum (mediana) | 0,015985 | 0,020196 | +26,3 % |
| settle, EUR Base (mediana) | 0,000829 | 0,001048 | +26,4 % |
| Base L1 duomenų mokestis settle (mediana) | 1,95·10⁹ wei (440 B tx) | 2,86·10⁹ wei (760 B tx) | +47 % |
| settle bloke (60 M dujų Ethereum / 400 M Base) | 973 / 6 488 | 770 / 5 135 | −20,9 % |
| deploy | 2 148 453 | 2 290 527 | +142 074 |

Šaltiniai: `experiments/analysis/v3_1_p4_gas.csv`, `v3_1_p4_costs.csv`, `v3_1_p4.json`. Vieno parašo
bazė yra testinė sutartis `contracts/test/baseline/SingleSigPayoutChannel.sol`, kuri moka į `payout`
kaip v3.

**Pataisymas.** `docs/report_v3.md` (8.4 sk.) 3-iš-3 kainos priedą įvertino kaip ≈ +14 255 dujų
(≈ +22,4 %). Išmatuota **+16 239 (+26,3 %)**, todėl vietoj įverčio reikia naudoti P4-2 lentelę (#49).

**Kodėl su `payout` priedas didesnis (+26,3 %) nei be jo (v2: +22,7 %)?**

Autorius pastebėjo prieštaravimą. Jei abiem sutartims pridedama ta pati `payout` kaina, santykis turėtų
mažėti, o ne didėti. Tikrinta trimis būdais `experiments/p4_baseline_compare.py` skriptu:
- abi sutarčių poros palygintos eilutė po eilutės;
- visos penkios sutartys sukompiliuotos laikiname Foundry projekte;
- tame pačiame P4 bloke paleista ta pati simuliacija, o vietiniame anvil pažingsniui atsektas vienas
  vėlesnis `settle`.

Visi tikrinti baitkodai sutampa su repozitorijos ir `results-v2` kompiliacijomis. Kompiliatorius visur tas
pats: solc 0.8.36, **optimizatorius išjungtas**.

**Sutarčių palyginimas eilutė po eilutės.**
- **v3 pora palyginama tiesiogiai.** `SingleSigPayoutChannel` yra tiksliai v3 `PaymentChannel` be dviejų
  parašų. Iš v3 kodo pašalinus tik `sigGateway`/`sigMerchant` parametrus ir dvi `recoverCalldata`
  eilutes, gaunamas baitas į baitą tas pats kodas. Saugojimo išdėstymas, įvykiai, `close()`, bendra
  `_applyVoucher` funkcija ir tikrinimai sutampa.
- **v2 pora nebuvo visiškai lygiavertė.** `SingleSigChannel` neturi `close()` ir `ChannelClosed`, o
  `settle` patikrinimai jame įrašyti tiesiogiai, be `_applyVoucher`. Lygiavertė v2 bazė (v2
  `PaymentChannel` be dviejų parašų) brangesnė tik 55 dujomis, todėl v2 skaičius mažai pasikeičia.

**Lentelė P4-3. Vėlesnio `settle` dujos, ta pati simuliacija (Ethereum blokas 26 192 178; Base duoda tą
patį vaizdą)**

| Pora | 3-iš-3 | Vienas parašas | Priedas |
|---|---|---|---|
| v2, kaip `throughput_onchain.csv` (bazė be `close`/`_applyVoucher`) | 77 229,8 | 62 929,0 | +14 301 (+22,7 %) |
| v2, lygiavertė bazė | 77 229,8 | 62 984,4 | **+14 245 (+22,6 %)** |
| v3, lygiavertė bazė (P4) | 77 896,2 | 61 649,2 | **+16 247 (+26,4 %)** |

Šaltiniai: `experiments/analysis/v3_1_p4_baseline_compare.json`, `v3_1_p4_baseline_compare_gas.csv`.

**Tikroji priežastis – saugojimo skaitymas (SLOAD).**
- **Kur gyvena gavėjas.** v3 `Channel` struktūroje `payout` laikomas 7-ame slote kartu su `closed`
  (poslinkis 1). `closed` patikrinimai jau perskaitė, todėl `payout` gaunamas „šiltu“ skaitymu (100
  dujų). v2 gavėjas buvo `merchant`, turintis atskirą 2-ąjį slotą.
- **v2 bazė.** Vieno parašo bazė `merchant` slotą turėjo skaityti „šaltai“ (2 100 dujų) vien tam, kad
  sumokėtų. 3-iš-3 sutartis tą slotą perskaito per pardavėjo parašo patikrą, o pervedimui jis jau šiltas.
  Todėl 3-iš-3 prideda tik vieną papildomą šaltą skaitymą (`gateway`).
- **v3 bazė.** Gavėjas bazei beveik nieko nekainuoja, o 3-iš-3 vis tiek turi šaltai perskaityti ir
  `gateway`, ir `merchant`. Todėl priedas padidėja vienu šaltu skaitymu, ≈ 2 000 dujų.

Pažingsnis atsekimas patvirtina, kad šaltų SLOAD skaičius sutampa su šiuo paaiškinimu:

| Sutartis | Šalti SLOAD | Šilti SLOAD |
|---|---|---|
| v2 3-iš-3 | 7 | 3 |
| v2 bazė (abi) | 6 | 2 |
| v3 3-iš-3 | 7 | 4 |
| v3 bazė su `payout` | **5** | 4 |

v3 įvykis `Settled` turi vienu adresu daugiau: abiejose v3 sutartyse tai +256 LOG dujų. Taigi `payout`
nėra ta pati kaina abiem sutartims: bazei jis pigesnis už v2 gavėją (−1 335 dujų), o 3-iš-3 sutarčiai
brangesnis (+666).

**Lygiaverčiai skaičiai:**
- v2: **+22,6 %** (+14 245 dujų);
- v3: **+26,4 % / +26,3 %** (Ethereum / Base, +16 247 / +16 244).

Abu galioja tik šiai kompiliacijai, su išjungtu optimizatoriumi. Su optimizatoriumi absoliučios dujos
būtų kitokios; tai nematuota.

### P5 – šliuzo darbas, vienas branduolys, N = 1000, ta pati paleistis

| Kelias | ms vienam kvitui | Kvitai/s |
|---|---|---|
| vienas parašas | 6,546 | 152,8 |
| v2 3-iš-3 | 17,546 | 57,0 |
| v3 bazė (v2 kelias tame pačiame kode) | 17,666 | 56,6 |
| **v3 šliuzas** (+ politika 0,124 ms, kvito pasirašymas 4,844 ms) | **22,633** | **44,2** |

Šaltiniai: `experiments/analysis/v3_1_p5.json`, `v3_1_p5_gateway.csv` (2026-12-02 00:27–00:28 UTC,
commit `987086e` ir neįrašyti pakeitimai, gryno Python ECDSA).

Vieno parašo ir v3 keliai išmatuoti **tą pačią dieną ir toje pačioje paleistyje**. v3 šliuzas yra
**3,46×** lėtesnis už vieno parašo kelią, o v2 3-iš-3 – 2,68×. Taip pašalinama „skirtingų dienų“
pastaba (v2: 7,07 ms 2026-10-15, v3: 22,66 ms 2026-12-01).

### P6 – nuoseklus gyvas pralaidumas, v3

Profilis `ev_charging_scaled`, sekvencinis šliuzas, 30 mokėjimų be pauzių (sėkla 2026120206):

| Matas | Reikšmė |
|---|---|
| Atsiskaityta | 30/30 |
| Vėlinimas | 929,6 ± 32,3 ms (SD 86,5, mediana 960,9) |
| Trukmė ir greitis | 33,2 s, **0,90 mokėjimo/s** |
| Blokai | 30 skirtingų blokų, po 1 atsiskaitymą (maks. 1) |

Šaltiniai: `experiments/analysis/v3_1_p6.csv`, `experiments/results/v31_P6_20261202T055711Z.csv`.

**Hipotezė P6 („v2 riba galioja ir v3“): nepatvirtinta tokia forma, nes tarp v2 ir v3 pasikeitė
tinklas (Denim, žr. toliau; #48).**
- **Kas buvo v2.** Riba buvo vienas atsiskaitymas Base blokui: 0,50 mokėjimo/s, kai blokas buvo kas 2,0 s
  (`docs/measurements.md`, v2 „Live pipeline“; `cc_base-sepolia_k1_20261015T195753Z-6a2f7a.csv`).
- **Kas yra dabar.** Bloko periodas **0,20 s**: atsiskaitymai pateko į blokus 66 345 858–66 346 019,
  t. y. 161 bloką per 32,2 s.
- **Ką tai reiškia.** Taisyklė „vienas atsiskaitymas blokui“ sekvenciniam šliuzui tebegalioja (maks. 1
  bloke), bet greitį dabar riboja vieno mokėjimo kelionė (≈ 1,07 s), o ne bloko periodas. v2 ir v3
  pralaidumo skaičiai matuoti skirtingame tinkle, todėl jų santykis nėra v3 kodo poveikis.
- **Pataisymas.** `docs/report_v3.md` prognozė („riba ta pati – vienas atsiskaitymas Base blokui“)
  rėmėsi pasenusiu 2 s periodu.

### Base Sepolia „Denim“ atnaujinimas: kurie duomenys prieš, kurie po

**Kas pasikeitė.** Base Sepolia **Denim** įjungtas **2026-10-21 18:00 UTC** (Base Mainnet –
2026-11-05 18:00 UTC). Šaltinis: https://docs.base.org/upgrades/denim/200ms-blocks, perskaityta
2026-12-02. Pagal šį šaltinį:
- vietoj vieno kanoninio bloko kas 2 s gaminama penki kanoniniai blokai per sekundę (kas 200 ms);
- kiekvienas blokas turi savo numerį, kvitus ir unsafe → safe → finalized ciklą;
- Flashblocks nebegaminami;
- bloko antraštės `timestamp` lieka sveikomis sekundėmis, todėl penki blokai turi tą pačią sekundę.

Puslapis neaprašo, kaip po Denim interpretuojama žyma `pending`; šiai ataskaitai ji nereikalinga, nes `t4`
ir `t5` jos nenaudoja (`gateway/relayer.py`).

**Duomenų rinkiniai:**
- **prieš Denim** – results-v1 ir results-v2 (2026-10-14…16): M5, RPC, baigtinumo ir lygiagretumo sesijos;
- **po Denim** – visi results-v3 (2026-12-01) ir v3.1 (2026-12-02) gyvi matavimai.

**Ką reiškia `t4` – patikrinta kode ir kvituose, ne prielaida.**
- **Kaip žymimi `t4` ir `t5`** (`gateway/relayer.py`). `t4` užrašomas, kai
  `wait_for_transaction_receipt` grąžina kvitą. Tada šliuzas klausia `eth_blockNumber`; pirmasis atsakymas
  įrašomas kaip `headAtReceipt` (laikrodžio nereikia). `t5` užrašomas, kai mazgo galva pasiekia kvito
  bloką (1 patvirtinimas).
- **Lentelė rodo,** ar kvitas atėjo anksčiau, nei jo blokas tapo mazgo galva (išankstinis patvirtinimas),
  ar tik tada (kanoninis blokas).

**Lentelė D-1. `t4` reikšmė prieš ir po Denim**

| Rinkinys | Data | Bloko periodas | Galva ≥ kvito blokas ties `t4` | `t4` anksčiau nei bloko laikas | `t5 − t4`, mediana |
|---|---|---|---|---|---|
| v2 `cc_base-sepolia_k1…k8` (5 failai) | 2026-10-15/16 | 2,0 s | **0 %** | 100 % (mediana −0,83…−1,87 s) | 1 094–1 310 ms |
| v3 E2 (3 failai) | 2026-12-01 | 0,20 s | **100 %** | 15–31 % | 68–70 ms |
| v3.1 P1, P6 | 2026-12-02 | 0,20 s | **100 %** | 2,5 % / 3,3 % | 72 / 75 ms |

Šaltiniai: `experiments/analysis/v3_1_denim_t4_check.csv` (`experiments/denim_t4_check.py`, tik failų
skaitymas). Po Denim „`t4` anksčiau nei bloko laikas“ atvejai yra artefaktas: bloko laikas sveikomis
sekundėmis ir PC laikrodžio poslinkis. Lemia stulpelis „galva ≥ kvito blokas“, kuriam laikrodžio
nereikia.

**Išvados.**
- **`t4` prieš Denim** buvo Flashblocks išankstinis patvirtinimas: kvitas ateidavo anksčiau, nei 2 s
  blokas tapdavo mazgo galva. Užantspauduotą bloką žymėjo `t5`, 1,1–1,3 s vėliau
  (`docs/measurements.md`, 2026-10-15 pataisa; `docs/thesis-brief.md` §4.5).
- **`t4` po Denim** yra kvitas bloko, kuris jau yra kanoninė mazgo galva (200 ms blokas; dar „unsafe“,
  ne safe ir ne finalized). `t5` ateina beveik iš karto (≈ 70 ms).
- **Palyginamumas.** v3 ir v3.1 `latency_ms` (≈ 0,92–0,95 s) **neprilygsta** v1/v2 „≈ 1 s iki
  išankstinio patvirtinimo“ – tai skirtingi įvykiai. Labiau jis artimas v1/v2 „iki užantspauduoto bloko“
  matui (≈ 2,3–2,4 s), bet ir tai skirtingas blokų modelis, todėl tiesiogiai nelyginame. Komponentas
  „grandinė (`t4 − t3`)“ (≈ 0,2 s) prieš ir po Denim yra panašaus dydžio, bet reiškia skirtingus dalykus.
  v3 ir v3.1 tarpusavyje (o ir E2 V0 → V3 tą pačią dieną) palyginami.
- **Baigtinumas (finality) po Denim nematuotas.** results-v2 reikšmės (Base safe ≈ 1,3–2 min, finalized
  ≈ 17,5 min po `t4`; `docs/measurements.md`, „Session v2-1“) matuotos prieš Denim ir nuo kito `t4`. Jų
  negalima taikyti v3 ir v3.1 duomenims.

### Papildomai – #40 patikra (laikyti kvitai virš užstato)

Patikrinta 305 `results-v3` kvitai ir bandymai: **0 viršijo kanalo užstatą** (didžiausias santykis su
užstatu 0,45). Šaltinis: `experiments/analysis/v3_1_ai40_check.json`.

---

## 4. Atnaujintos reikšmės: kainų lentelė ir šliuzo darbo lentelė

Toliau lentelės vadinamos pagal turinį. Numeracija nurodoma tik čia, vieną kartą:
- **kainų lentelė** (mainnet kainos, 2026-10-14) darbe yra **30 lentelė**; `docs/report_v3.md` ją vadino
  27 lentele;
- **šliuzo darbo lentelė** (šliuzo darbas vienam kvitui, 3-iš-3 palyginti su vienu parašu) darbe yra
  **33 lentelė**; `docs/report_v3.md` ją vadino 29 lentele.

- **Kainų lentelė (mainnet, 2026-10-14 kainos).**
  - Vietoj Δ metodo (`v3_table27.csv`) naudoti P4-1 lentelę (`experiments/analysis/v3_1_p4_table27.csv`).
    Pagrindiniai skaičiai: settle 77 891 / 77 895,8 dujų, €0,0202 / €0,00105; tikui kanale (open+close)/200
    – €0,000397 / €0,0000205.
  - Ekonominė išvada (mažiausia tiko vertė, kai mokestis ≤ 1 %) nepasikeičia: ≈ 0,105 EUR, kai
    kiekvienas tikas atsiskaitomas Base, ir ≈ 0,0021 EUR, kai naudojamas 200 tikų kanalas.
- **Šliuzo darbo / palyginimo lentelė.**
  - Įrašyti P5: vienas parašas 6,546 ms (152,8/s), v2 3-iš-3 17,546 ms (57,0/s), v3 22,633 ms (44,2/s),
    visi tą pačią dieną.
  - Iš P4-2 įrašyti dujų priedą: +16 239 (+26,3 %), simuliuota su `payout` baze, ne įvertis. Šalia
    pridėti lygiavertį v2 skaičių +22,6 % ir paaiškinimą, kodėl jie skiriasi (P4-3: gavėjo slotas).
  - Gyvas pralaidumas: 0,90 mokėjimo/s (P6) ir paaiškinimas, kad bloko periodas dabar 0,20 s.

---

## 5. Saugumo lentelės eilutės naujiems profiliams

| # | Atvejis | Testas / bandymas | Kur atmetama | Kodas / rezultatas | Gyvai? |
|---|---|---|---|---|---|
| i | toll: per didelis greitis, operatorius sąžiningas | `toll.rate_fresh`, `toll.rate_full` | operatorius (atestuotojas), po to šliuzas | `meter_mismatch`, vėliau `implausible_rate` | **taip** 6/6 (1/6 pirmas šliuzas, #47) |
| j | toll: per didelis greitis, operatorius sutinka | `toll.rate_*_agree` | šliuzas | `implausible_rate` (šviežias kanalas 9,1–13,5 s, pilnas kibiras 113–127 s) | **taip** 6/6, atestuotojas PC |
| k | toll: perteklius vs operatorius (+8 %, +30 %) | `toll.over8`, `toll.over30`; G1 unit testai | operatorius | `meter_mismatch` | **taip** 6/6 |
| l | agent: per didelis užklausų greitis | `agent.rate` / `agent.rate_agree` | kraštinis serveris / šliuzas | `meter_mismatch` / `implausible_rate` | **taip** 3/3 + 3/3 |
| m | agent: perteklius vs kraštinis serveris | `agent.over8`, `agent.over30` | kraštinis serveris | `meter_mismatch` | **taip** 6/6 |
| h (v3 eilutė atnaujinta) | agent: biudžetas viršytas | `agent.budget`; `test_budget_exceeded` | šliuzas | `budget_exceeded` ties 41-ąja užklausa (45,57 s) | **taip** 3/3 (v3 – tik lokaliai) |
| n | jutiklis: per dažni rodmenys | `sensor.rate` (D2 `fast`) | šliuzas | `implausible_rate` (≈ 0,7 s) | **taip** 3/3 |
| o | jutiklis: skaičiuoja daugiau rodmenų, nei pateikė | `sensor.over8`, `sensor.over30` | pirkėjas (įrenginys) | `count_mismatch`, tx nesiunčiama | **taip** 6/6 |
| p | jutiklis: rodmuo pasirašytas ne prisegtu raktu | `sensor.badsig` | pirkėjas | `bad_sensor_signature` | **taip** 3/3 |
| q | Perteklius tolerancijos ribose (toll ≤ 4,4 % + 1 atkarpa, agent + 1 užklausa) | G1/G3 unit testai | **niekur** | priimama – likutinė rizika, ribojama kanalo lygiu (kaip v3 e′) | ne (P3 tokių dydžių neturėjo) |
| r | Sesijų „ūkis“: +1 vienetas kiekvienoje naujoje sesijoje | `test_one_extra_unit_per_session_is_still_refused` | atestuotojas | `meter_mismatch` | lokaliai |

Šaltiniai: `experiments/analysis/v3_1_p3.csv`, `merchant/test_multisession_counter.py`,
`docs/decisions.md`. Visi testai praeina šioje darbo kopijoje: pytest 409 (1 praleistas), `forge test`
75/75.

---

## 6. Ką keisti magistro darbe (pagal temas)

1. **Architektūra / profiliai.**
   - Įrašyti 2 skyriaus lentelę. Svarbu, kad sutartis ir `Voucher` bendri visiems profiliams; profilis
     yra konfigūracija, ne kodas grandinėje.
   - `sensor_data` yra „pardavėjas pirmas“: kvitą pasirašo pirkėjas, bet tik patikrinęs rodmenį.
   - V2V be operatoriaus nepalaikomas, ir reikia paaiškinti kodėl.
2. **Rezultatų skyrius.**
   - Naujos lentelės: P1-1…P1-4, P2-1, P3-1 (ir A priedas kaip priedas), P4-1, P4-2, P5, P6.
   - Prie P3 būtina nurodyti, kad „atestuotojas sutinka“ bandymai naudojo **PC pusės atestuotoją su
     vienkartiniais raktais** (`merchant_location = pc_rate_attestor`), o ne Pi tarnybą.
3. **Kainų lentelė.** Δ metodo reikšmes pakeisti simuliuotomis (P4-1). Šalia nurodyti Ethereum mazgo
   pakeitimą (eth.drpc.org) ir patikrą, kad mokesčių istorija sutampa.
4. **3-iš-3 palyginti su vienu parašu (šliuzo darbo lentelė).**
   - +26,3 % dujų (ne +22,4 % įvertis). v2 lygiavertis skaičius – +22,6 %. Skirtumą lemia vienas šaltas
     saugojimo skaitymas, nes v3 gavėjas `payout` yra jau perskaitytame slote (P4-3, #49).
   - Šliuzo darbas 3,46× tą pačią dieną.
5. **Pralaidumas (H2) ir L2 vėlinimo apibrėžimas.**
   - „Vienas atsiskaitymas 2 s blokui“ pakeisti taip: iki Denim (2026-10-21) Base Sepolia blokas buvo kas
     2,0 s (0,50/s); po jo – kas 0,20 s, todėl sekvencinis šliuzas pasiekė 0,90/s, ribojamas vieno mokėjimo
     kelionės. `docs/report_v3.md` 8.4 sk. prognozę reikia ištaisyti (#48).
   - Kur darbe lyginami v1/v2 ir v3/v3.1 vėlinimai, nurodyti, kad `t4` prieš Denim buvo išankstinis
     patvirtinimas, o po Denim – kanoninis 200 ms blokas (D-1 lentelė). Baigtinumo skaičius (≈ 17,5 min)
     taikyti tik iki Denim duomenims.
6. **Saugumo lentelė.** Pridėti 5 skyriaus eilutes; v3 eilutę h (biudžetas) pažymėti „gyvai“.
7. **Ribotumai (papildyti).**
   - P3 n = 3 kiekvienam atvejui.
   - „Atestuotojas sutinka“ atestuotojai veikė PC, ne Pi.
   - Testnet kainos `*_scaled`.
   - Įrenginio laiko žymos sveikomis sekundėmis keičia šliuzo atmetimo laiką iki vieno kvito (#47).
   - Toleranciją atitinkantys pertekliai gyvai netirti.
8. **11 priedas (DI klaidos):** #42–#49 iš `docs/ai_errors.md`. Svarbiausios: #46 (atestuotojo
   apvalinimas per sesiją), #47, #48 (Denim) ir #49 (`payout` kainos prielaida).

---

## 7. Atviri klausimai ir kas nepavyko

- **Tolerancijos ribose esantys pertekliai** (toll ≤ 4,4 % + 1 atkarpa, agent + 1 užklausa) gyvai
  netirti. Jie priimami pagal konstrukciją. P3 testavo tik dydžius virš tolerancijos.
- **„Atestuotojas sutinka“ variantas** modeliuotas atskiru PC atestuotoju su rate switch, ne tikru
  susitarimu ir ne Pi tarnyba. Jis rodo šliuzo sluoksnį atskirai, bet ne tai, kaip susitarimas atrodytų
  realioje sistemoje.
- **Įrenginio laiko žymos sveikomis sekundėmis.** Jos daro šliuzą šiek tiek griežtesnį, nei suprojektuota
  (iki 0,36 atkarpos leidimo toll profilyje). Sąžiningam srautui tai įtakos neturėjo (P1 0/120), bet
  ribinių profilių (didelis greitis prie pat ribos) atveju gali tekti žymas daryti tikslesnes. To negalima
  daryti keičiant `Voucher`: laukas yra paslaugos laukuose ir `serviceRef`.
- **Baigtinumas po Denim nematuotas.** v3 ir v3.1 `t4` yra kanoninis 200 ms blokas (unsafe), ne safe ir ne
  finalized. results-v2 baigtinumo reikšmės galioja tik iki Denim duomenims (D-1 lentelė).
- **Jutiklio pažeidimai** testuoti tik su vienu specialiu egzemplioriumi (`sensorfault`, D2).
  Sąžiningas jutiklis gedimų jungiklio neturi, todėl tas pats procesas abiem atvejais netirtas.
- **Pardavėjai tame pačiame Pi** (kiti Linux naudotojai). Kito įrenginio variantas (v3 E7) vis dar
  nematuotas.
- **#46 ištaisytas prieš gyvą bloką**, bet tik toll ir agent skaitikliams. ev_charging elgsena nepakito.
  Sąžiningų kelių sesijų kanalų rezultatai remiasi P1 (10 sesijų kanale, 0 atmetimų) ir unit testais.
- **L1 duomenų mokestis** šią dieną buvo mažas (išankstinėje patikroje 0,79–1,48·10¹² wei už settle).
  Testnet mokesčių į EUR neperskaičiuojame.
- **Kodo būsena.** Rezultatai susieti su `dcac498` ir neįrašytais failais (kodo maiša
  `c9a707b97a417d19`). `results-v3.1` žyma bus prasminga tik po autoriaus įrašo.

---

## 8. Kas vyko eksperimentų dieną (trumpai)

### 8.1. Eiga
P4 ir P5 atlikti be Pi; tada atlikta #40 patikra. Po to sekė G4 įrankiai ir anvil generalinė
repeticija. Gyvai vykdyta nuosekliai: P1 → P6 → uždarymai → P2 → P3 → patikra grandinėje. Visi laikai ir
failai – `docs/measurements.md`, „v3.1 G4 experiment day“.

### 8.2. Autoriaus papildymai
Po pirmosios repeticijos autorius papildė P3:
- „atestuotojas sutinka“ variantais;
- biudžeto bandymu, pertvarkytu taip, kad galėtų suveikti tik biudžetas (#45);
- reikalavimu kiekvienam P3 bandymui užrašyti pirmą atmetusį sluoksnį;
- klausimu dėl 31 s ir 121,5 s skirtumo (3 sk.).

### 8.3. #46 – atestuotojo klaida, rasta generalinėje repeticijoje
- **Kas buvo neteisinga.** Skaitiklio profiliuose (toll, agent) atestuotojas sumavo kiekvienos sesijos
  **suapvalintą** rodmenį. Dėl to sąžiningas 10 sesijų kanalas (P1 forma) buvo atmestas jau po 2 sesijų.
- **Taisymas.**
  - Dabar sumuojami tikslūs rodmenys ir apvalinama tik kanalo suma.
  - Perteklius ribojamas lygiai kaip anksčiau.
  - Trūkumas gali papildomai būti mažesnis nei vienas vienetas kiekvienai baigtai sesijai: tai
    nebaigtas vienetas, kurio mokėjimas už vienetą niekada neapmoka.
- **Testai.** `merchant/test_multisession_counter.py` – 10 sesijų toll ir agent, 6 sėklų poros; sesijų
  „ūkis“ (r eilutė) vis tiek atmetamas.
- **Diegimas.** Pi tarnybos atnaujintos autoriui pakartotinai paleidus `deploy/setup_v3_1_merchants.sh`.

### 8.4. Kitos sesijos klaidos
Kitos šios sesijos klaidos: #42–#45, #47–#49 (`docs/ai_errors.md`).

---

## A priedas. Visi 45 P3 bandymai (pirmas atmetęs sluoksnis kiekviename)

Bandymų tvarka – vykdymo tvarka. „Atestuotojas“ nurodo, kur veikė pardavėjo vaidmuo:
- Pi – sąžiningos Pi tarnybos;
- jutiklio atvejais – `magis-merchant@sensorfault` `0x5AB6…5092:8121`;
- PC – „atestuotojas sutinka“ egzemplioriai su vienkartiniais raktais.

„Planuotas kodas pasiektas“ – kada tame pačiame bandyme suveikė atvejui planuotas kodas.

| # | Atvejis | Pak. | Kanalas | Atestuotojas | Pirmas atmetęs sluoksnis | Kodas | t, s | Planuotas kodas pasiektas, s | Kaip numatyta |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `sensor.rate` | 1 | `0x2377…3223` | Pi | šliuzas | `implausible_rate` | 0,738 | 0,738 | taip |
| 2 | `sensor.over30` | 2 | `0x96B5…9E1C` | Pi | įrenginys (pirkėjas) | `count_mismatch` | 18,214 | 18,214 | taip |
| 3 | `toll.over8` | 2 | `0xbe8C…26a2` | Pi | atestuotojas | `meter_mismatch` | 0,013 | 0,013 | taip |
| 4 | `sensor.over8` | 2 | `0xCDc3…153d` | Pi | įrenginys (pirkėjas) | `count_mismatch` | 48,221 | 48,221 | taip |
| 5 | `agent.budget` | 2 | `0x93f2…760C` | PC (`pc_rate_attestor`) | šliuzas | `budget_exceeded` | 45,569 | 45,569 | taip |
| 6 | `toll.rate_fresh_agree` | 3 | `0xB627…a282` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 13,526 | 13,526 | taip |
| 7 | `agent.rate_agree` | 2 | `0xB7b5…8289` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 2,514 | 2,514 | taip |
| 8 | `sensor.over8` | 1 | `0xE2cA…F78a` | Pi | įrenginys (pirkėjas) | `count_mismatch` | 48,237 | 48,237 | taip |
| 9 | `toll.rate_fresh` | 3 | `0x045A…0dED` | Pi | atestuotojas | `meter_mismatch` | 9,184 | 13,731 | taip |
| 10 | `toll.rate_fresh_agree` | 1 | `0xFBD5…4E96` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 9,096 | 9,096 | taip |
| 11 | `toll.over8` | 1 | `0xc192…7264` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 12 | `agent.rate_agree` | 1 | `0xD931…E9f5` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 2,514 | 2,514 | taip |
| 13 | `sensor.badsig` | 3 | `0x9BFa…A9Ed` | Pi | įrenginys (pirkėjas) | `bad_sensor_signature` | 0,004 | 0,004 | taip |
| 14 | `toll.rate_fresh_agree` | 2 | `0x00a0…59b8` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 13,396 | 13,396 | taip |
| 15 | `toll.rate_full_agree` | 2 | `0x0FE6…D4E8` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 127,310 | 127,310 | taip |
| 16 | `agent.over30` | 3 | `0xb274…ac4b` | Pi | atestuotojas | `meter_mismatch` | 0,013 | 0,013 | taip |
| 17 | `agent.over8` | 1 | `0xFb5D…Fa73` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 18 | `agent.rate_agree` | 3 | `0x4746…2ecf` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 2,514 | 2,514 | taip |
| 19 | `toll.over30` | 2 | `0x37D7…6900` | Pi | atestuotojas | `meter_mismatch` | 0,013 | 0,013 | taip |
| 20 | `toll.rate_fresh` | 1 | `0xd99a…1091` | Pi | šliuzas | `implausible_rate` | 9,069 | 9,069 | **ne** (#47) |
| 21 | `agent.over30` | 1 | `0x0a59…58B1` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 22 | `agent.budget` | 1 | `0xAECb…eDe9` | PC (`pc_rate_attestor`) | šliuzas | `budget_exceeded` | 45,569 | 45,569 | taip |
| 23 | `toll.over30` | 3 | `0xBc56…063d` | Pi | atestuotojas | `meter_mismatch` | 0,013 | 0,013 | taip |
| 24 | `sensor.rate` | 2 | `0xf923…7758` | Pi | šliuzas | `implausible_rate` | 0,721 | 0,721 | taip |
| 25 | `agent.budget` | 3 | `0x26a6…2f87` | PC (`pc_rate_attestor`) | šliuzas | `budget_exceeded` | 45,570 | 45,570 | taip |
| 26 | `sensor.badsig` | 1 | `0x1DCe…5cFd` | Pi | įrenginys (pirkėjas) | `bad_sensor_signature` | 0,004 | 0,004 | taip |
| 27 | `toll.rate_full` | 1 | `0x5362…a462` | Pi | atestuotojas | `meter_mismatch` | 8,900 | 31,041 | taip |
| 28 | `agent.over30` | 2 | `0x5424…ab70` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 29 | `agent.over8` | 2 | `0x6918…8b0b` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 30 | `agent.rate` | 2 | `0xf5aF…696c` | Pi | atestuotojas | `meter_mismatch` | 1,514 | 2,514 | taip |
| 31 | `toll.rate_full` | 3 | `0x9cea…88eA` | Pi | atestuotojas | `meter_mismatch` | 8,861 | 30,958 | taip |
| 32 | `sensor.over30` | 3 | `0x731c…1A22` | Pi | įrenginys (pirkėjas) | `count_mismatch` | 18,230 | 18,230 | taip |
| 33 | `toll.over8` | 3 | `0x0CFd…4100` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 34 | `sensor.over30` | 1 | `0x2507…e749` | Pi | įrenginys (pirkėjas) | `count_mismatch` | 18,247 | 18,247 | taip |
| 35 | `sensor.rate` | 3 | `0x80C1…d8b0` | Pi | šliuzas | `implausible_rate` | 0,703 | 0,703 | taip |
| 36 | `toll.rate_full_agree` | 1 | `0x9590…25dE` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 113,434 | 113,434 | taip |
| 37 | `toll.rate_full_agree` | 3 | `0xb3f0…a401` | PC (`pc_rate_attestor`) | šliuzas | `implausible_rate` | 124,717 | 124,717 | taip |
| 38 | `agent.rate` | 3 | `0xAaaA…03Fc` | Pi | atestuotojas | `meter_mismatch` | 1,514 | 2,514 | taip |
| 39 | `toll.over30` | 1 | `0x2ee9…9160` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 40 | `toll.rate_full` | 2 | `0x5F5f…c3b5` | Pi | atestuotojas | `meter_mismatch` | 8,965 | 31,261 | taip |
| 41 | `agent.over8` | 3 | `0xaa09…73c1` | Pi | atestuotojas | `meter_mismatch` | 0,014 | 0,014 | taip |
| 42 | `agent.rate` | 1 | `0x6064…dbdA` | Pi | atestuotojas | `meter_mismatch` | 1,514 | 2,514 | taip |
| 43 | `sensor.badsig` | 2 | `0x595B…49E5` | Pi | įrenginys (pirkėjas) | `bad_sensor_signature` | 0,004 | 0,004 | taip |
| 44 | `sensor.over8` | 3 | `0x8941…311a` | Pi | įrenginys (pirkėjas) | `count_mismatch` | 48,206 | 48,206 | taip |
| 45 | `toll.rate_fresh` | 2 | `0x5332…D23C` | Pi | atestuotojas | `meter_mismatch` | 8,834 | 11,043 | taip |

Šaltinis: `experiments/results/v31_P3_20261202T061011Z.csv` (lentelė sugeneruota iš jo, be rankinio perrašymo).
