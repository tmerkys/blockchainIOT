# Prototipo v3 ataskaita: saugumo pakeitimai, eksperimentai ir rezultatai

Parengta 2026-12-01 pagal `docs/prototype_v3_spec.md` E skyrių. Šaka `v3-security`; matavimų diena –
2026-12-01, Base Sepolia, vienas RPC mazgas (publicnode). Visi skaičiai paimti iš repozitorijos failų;
prie kiekvienos lentelės nurodytas šaltinis. Skaičiai rašomi su dešimtainiu kableliu.

**Žymėjimas „±“.** Visose šios ataskaitos lentelėse ir visose ankstesnėse santraukose
(`docs/measurements.md`, `docs/thesis-brief.md`) „vidurkis ± h“ reiškia **95 % pasikliautinojo
intervalo pusplotį** pagal Stjudento t skirstinį: h = t(0,975; n−1) · SD / √n. Tai **ne** standartinis
nuokrypis; SD pateikiamas atskiru stulpeliu. Patikrinta: V0 (kontroliuojamas WiFi) 932,3 ± 38,9 ms
atitinka SD = 104,2 ms, n = 30 (`experiments/analysis/v3_e2_latency.csv`).

---

## 1. Kas pasikeitė ir kodėl

**F1 – atskiras išmokos adresas `payout`** (`430f034`, `0ad7f39`). v2 lėšos keliavo į pirkėjo
pasirašymo rakto (merchant) adresą, todėl pavogtas raktas reiškė ir pavogtas lėšas. v3 kanale yra
nekeičiamas laukas `payout`; `settle()` ir `close()` moka tik jam. Kad finansuotojas negalėtų įrašyti
savo adreso, `open()` tikrina pardavėjo EIP-712 sutikimą `OpenTerms(device, gateway, merchant, payout,
deadline)`; grandinė ir sutarties adresas įeina per EIP-712 domeną. Sutikimas turi galiojimo terminą
(`deadline`), kad pardavėjas galėtų atsisakyti seno, pvz. kompromituoto, `payout`. Funkcijos, kuri
keistų `payout`, nėra.

**F2 – paslaugos profilis ir tikėtinumo patikra šliuze** (`05f5722`, `748c171`). v2 šliuzas tikrino tik
parašus, o kWh buvo matomi tik `serviceRef` maiše. v3 įrenginys siunčia ir atvirus paslaugos laukus.
Šliuzas perskaičiuoja `serviceRef`, tikrina sumą (vienetai × kaina) ir greitį pagal profilį
(`config/service_profiles.json`). Greitis ribojamas žetonų kibiru: ne daugiau kaip 30 s didžiausios
galios energijos, papildoma pagal min(įrenginio Δt, šliuzo Δt). Atmetimas = HTTP 422 su priežasties
kodu, transakcija nesiunčiama.

**F3 – pardavėjas kaip atskira tarnyba su savo skaitikliu** (`c117521`, `8520965`). Pardavėjo raktas
išimtas iš įrenginio programos ir jo `.env`. Pardavėjo tarnyba (FastAPI) veikia kaip atskiras Linux
naudotojas `merchant`, raktas laikomas `/etc/magis-merchant` (700). Tarnyba turi nepriklausomą
skaitiklio modelį (±0,5 %) ir kontrasignuoja tik tada, kai kanalo suma sutampa su jos matavimu:
leidžiama 1,1 % paklaida plius 0,25 s laiko leidimas. Srautas: Pi → šliuzas → pardavėjas → grandinė.
Kitas pakeitimas: lyginamos **kanalo** sumos, ne sesijų (#15 klaida, žr. 8.7 sk.).

**F4 – TLS visose jungtyse** (`b8130df`). Nuosava CA, tik TLS 1.3, prisegta CA be sistemos saugyklos,
ilgalaikis (keep-alive) ryšys, be atsarginio HTTP. Šliuzas → pardavėjas naudoja abipusį TLS (mTLS).
Rankinis paspaudimas (handshake) atliekamas prieš pirmą kvitą, todėl kvito kelyje jo nėra.

**F5 – pasirašytas šliuzo atsakymas** (`f182841`). Šliuzas grąžina EIP-712
`SettlementReceipt(channel, nonce, cumulativeAmount, txHash, chainId)` su savo parašu. Įrenginys
tikrina, kad pasirašė **jo `.env` prisegtas** šliuzo adresas ir kad laukai sutampa su išsiųstu kvitu.
Nepriklausomas patikrinimas per kitą RPC mazgą – `scripts/verify_onchain.py`.

**F6 – nauji profiliai (`toll`, `sensor_data`, `agent_compute`) – neįgyvendinta.** Laiko neliko; spec.
F skyriaus prioritetuose F6 yra paskutinė. Dėl to nėra ir E6 (žr. 9 sk.).

---

## 2. Raktų ir vaidmenų išdėstymas: v2 ir v3

| Raktas | v2: kur laikomas | v3: kur laikomas | Kas juo pasirašo | Ką gali užpuolikas, pavogęs raktą (v3) |
|---|---|---|---|---|
| Įrenginio | Pi raktų saugykla (sugeneruotas Pi) | tas pats | įrenginio agentas: kvitai | Pasirašyti kvitus. Be pardavėjo kontrasignavimo ir šliuzo parašo jų atsiskaityti negali; per dideli kiekiai atmetami (F2, F3), išskyrus likutinę paklaidą (4 sk.). |
| Pardavėjo (merchant) | **Pi `~/magis/.env`, ta pati programa kaip įrenginio** | Pi, atskira tarnyba, naudotojas `merchant`, `/etc/magis-merchant` (700); įrenginio naudotojas jo neperskaito | pardavėjo tarnyba: kontrasignavimas, `OpenTerms` sutikimas | Kontrasignuoti ir duoti sutikimą. Lėšos vis tiek eina tik į `payout`. Sutikimas su nauju `payout` galioja tik kanalams, kuriuos finansuoja pats užpuolikas (`test_stolenMerchantKeyOnlyOpensChannelsTheThiefFunds`). |
| Šliuzo | PC `.env` | PC `.env` (v3: NTFS ACL tik autoriaus paskyrai) | šliuzas: kvitų kontrasignavimas, kvitų atsakymai (F5), dujų mokėjimas | Vienas lėšų perkelti negali (3-iš-3). Gali suklastoti „atsiskaityta“ atsakymą; tai aptinka tik `verify_onchain.py`. |
| Finansuotojo | PC `.env` (laboratorijoje tas pats raktas kaip šliuzo) | tas pats | kanalų atidarymas, grąžinimų gavėjas | Prarandamas neįnešto likučio valdymas; atidaryto kanalo lėšų į kitą adresą nukreipti negali (`payout` reikia pardavėjo sutikimo). |
| `payout` piniginė | – (v2 nebuvo) | sistemoje nėra (šaltoji piniginė, `0x2474…61d5`) | niekas sistemoje | – |
| TLS raktai | – | šliuzo serverio raktas PC; pardavėjo serverio raktas Pi; šliuzo kliento sertifikatas (mTLS) PC | TLS rankiniai paspaudimai | Įsiterpti į tą jungtį (MITM). Kvitų suklastoti negali (EIP-712 parašai). |

Šaltiniai: `docs/decisions.md` (F1, F3, F4, F5), `docs/measurements.md` (dūmų testai v3-S2 ir v3-S3:
diegimo patikra).

---

## 3. E1–E7 rezultatai

### E1 – `payout` dujų kaina

| Iškvietimas | v2 (tikra, Base Sepolia) | v3 (tikra, Base Sepolia) | Δ | Δ % | v3 Foundry |
|---|---|---|---|---|---|
| deploy | 2 037 870 | 2 290 527 | +252 657 | +12,4 % | – |
| open (pirmas) | 167 067 | 195 968 | +28 901 | +17,3 % | 195 920 |
| open (vėlesnis) | 149 967 | 178 868 | +28 901 | +19,3 % | 178 820 |
| **settle** | **77 290** | **77 909** | **+619** | **+0,80 %** | 77 945 |
| close_only | 143 590 | 127 515 | −16 075 | −11,2 % | 127 551 |

Šaltiniai: `experiments/results/e1_base-sepolia_20261130T173514Z-300acc.csv` (v3 tx);
`experiments/costs.py` `MEASURED_BY_VERSION["v2"]` (v2 tx); `contracts/snapshots/PaymentChannel.json`
(Foundry); santrauka `docs/measurements.md`, „Session v3-E1“.

`settle` pabrango 0,80 %, nes `payout` dalijasi saugyklos lizdu su `closed`. `open` brangsta dėl sutikimo
patikros ir naujo lizdo, `close` pinga. **Hipotezė „settle +~3 %“ nepatvirtinta:** padidėjimas yra
mažesnis, +0,80 %. Kaina eurais – 7 skyriuje.

### E2 – vėlinimo abliacija (V0 → V3)

Sąlygos: V0 = v2 kodas (`results-v2`); V1 = + atskiras pardavėjas; V2 = + TLS/mTLS; V3 = + pasirašytas
atsakymas (pilnas v3); V3cc = V3, bet įrenginys su `coincurve` (C biblioteka). Visi variantai vykdyti
pakaitomis, atsitiktine tvarka, n = 30 kiekvienam. Kontroliuojamas WiFi: energijos taupymas išjungtas,
reguliatorius `performance`. Numatytasis WiFi: energijos taupymas įjungtas, reguliatorius irgi
`performance`. 210/210 atsiskaitymų patvirtinti nepriklausomu mazgu. `latency_ms` = t0 (Pi) → t4
(kvitas), matuojama Pi laikrodžiu.

**Lentelė E2-1. Bendras vėlinimas, ms**

| WiFi | Variantas | Metrika | n | Vidurkis | SD | ± (95 % PI pusplotis) | 95 % PI | Mediana |
|---|---|---|---|---|---|---|---|---|
| kontrol. | V0 | latency_ms | 30 | 932,3 | 104,2 | 38,9 | [893,4; 971,2] | 951,7 |
| kontrol. | V1 | latency_ms | 30 | 919,0 | 88,7 | 33,1 | [885,9; 952,1] | 946,7 |
| kontrol. | V2 | latency_ms | 30 | 925,9 | 95,4 | 35,6 | [890,3; 961,5] | 943,1 |
| kontrol. | V3 | latency_ms | 30 | 921,8 | 92,7 | 34,6 | [887,1; 956,4] | 953,1 |
| kontrol. | V3 | + t_receipt_verify_ms | 30 | 941,4 | 92,7 | 34,6 | [906,7; 976,0] | 973,1 |
| kontrol. | V3cc | latency_ms | 30 | 917,4 | 126,1 | 47,1 | [870,3; 964,4] | 917,3 |
| kontrol. | V3cc | + t_receipt_verify_ms | 30 | 919,3 | 126,1 | 47,1 | [872,2; 966,4] | 919,3 |
| numat. | V0 | latency_ms | 30 | 915,4 | 127,6 | 47,6 | [867,7; 963,0] | 935,4 |
| numat. | V3 | latency_ms | 30 | 931,8 | 88,2 | 32,9 | [898,9; 964,7] | 947,3 |
| numat. | V3 | + t_receipt_verify_ms | 30 | 951,5 | 88,1 | 32,9 | [918,6; 984,4] | 966,8 |

Šaltinis: `experiments/analysis/v3_e2_latency.csv`. Neapdoroti duomenys:
`experiments/results/e2_controlled_V0-V1-V2-V3_20261201T145001Z-737839.csv`,
`e2_default_V0-V3_20261201T145926Z-474d3f.csv`, `e2_controlled_V3cc_20261201T150422Z-2d6d05.csv`.

**Lentelė E2-2. Welch t testai, latency_ms (skirtumas = b − a), ms**

| WiFi | a → b | Skirtumas | 95 % PI skirtumui | t | df | p |
|---|---|---|---|---|---|---|
| kontrol. | V0 → V1 | −13,3 | [−63,3; +36,8] | −0,53 | 56,6 | 0,60 |
| kontrol. | V1 → V2 | +6,9 | [−40,7; +54,5] | 0,29 | 57,7 | 0,77 |
| kontrol. | V2 → V3 | −4,1 | [−52,7; +44,5] | −0,17 | 58,0 | 0,87 |
| kontrol. | V0 → V3 | −10,5 | [−61,5; +40,5] | −0,41 | 57,2 | 0,68 |
| numat. | V0 → V3 | +16,4 | [−40,4; +73,3] | 0,58 | 51,6 | 0,56 |
| kontrol. | V3 → V3cc | −4,4 | [−61,7; +52,9] | −0,15 | 53,3 | 0,88 |
| kontrol. | V3 → V3cc (+ verify) | −22,1 | [−79,4; +35,2] | −0,77 | 53,3 | 0,44 |
| V0: kontrol. → numat. | – | −16,9 | [−77,2; +43,4] | −0,56 | 55,8 | 0,58 |
| V3: kontrol. → numat. | – | +10,0 | [−36,7; +56,8] | 0,43 | 57,9 | 0,67 |

Šaltinis: `experiments/analysis/v3_e2_welch.csv` (ten ir komponentų testai).

**Lentelė E2-2b. v3 prieaugis pagal komponentus, palyginti su V0 (95 % PI, Welch–Satterthwaite), ms**

| WiFi | Dydis | Įvertis | 95 % PI |
|---|---|---|---|
| kontrol. | latency_ms viduje: `merchant_ms`(V3) − `cpu_countersign_ms`(V0) | **+12,2** | [+10,5; +13,9] |
| kontrol. | + šliuzo kvito pasirašymas (po t4; E3) | +17,3 | [+15,6; +19,0] |
| kontrol. | + kvito patikra įrenginyje (kol įrenginys „žino“) | +36,9 | [+35,2; +38,6] |
| kontrol. | *palyginimui: end-to-end Welch, latency_ms(V3) − latency_ms(V0)* | *−10,5* | *[−61,5; +40,5]* |
| numat. | latency_ms viduje | **+11,0** | [+10,6; +11,4] |
| numat. | + kvito pasirašymas + patikra | +35,7 | [+35,3; +36,2] |
| numat. | *end-to-end Welch* | *+16,4* | *[−40,4; +73,3]* |

Šaltinis: `experiments/analysis/v3_e2_overhead.csv`. Šliuzas kvitą pasirašo gavęs transakcijos kvitą,
t. y. po t4. `latency_ms` atima šliuzo laiką t4…t6, todėl kvito pasirašymas į `latency_ms` **neįeina**.
Jis įeina tik į laiką, kol įrenginys sužino rezultatą. Komponentų įvertis yra ≈ 30 kartų tikslesnis
už end-to-end palyginimą ir patenka į jo intervalą. Jis rodo, kad v3 prideda ≈ +12 ms į `latency_ms` ir
≈ +37 ms iki patvirtinimo įrenginyje (gryno Python ECDSA). Spec. prognozė „+20–40 ms“ atitinka
pastarąjį dydį. Prielaida: kiti keliai (RPC, grandinė) tarp variantų nesiskiria; tai rodo E2-3.

**Lentelė E2-3. Komponentai, vidurkis ± 95 % PI pusplotis, ms (n = 30, jei nenurodyta kitaip)**

| Komponentas | V0 | V1 | V2 | V3 | V3cc | V0 numat. | V3 numat. |
|---|---|---|---|---|---|---|---|
| Įrenginio pasirašymas (`signing_ms`) | 13,71 ± 0,19 | 13,85 ± 0,20 | 13,86 ± 0,23 | 13,75 ± 0,21 | **2,63 ± 0,21** | 13,97 ± 0,24 | 13,96 ± 0,24 |
| Tinklas, abi kryptys (`network_ms`) | 13,53 ± 2,58 | 12,43 ± 1,95 | 12,46 ± 2,02 | 14,81 ± 2,51 | 11,43 ± 1,33 | 12,53 ± 2,50 | 12,11 ± 2,71 |
| Šliuzas → pardavėjas (`merchant_ms`) | – | 26,55 ± 2,42 | 28,19 ± 3,57 | 25,35 ± 1,69 | 24,39 ± 0,65 | – | 24,23 ± 0,40 |
| Pardavėjo kontrasignavimas įrenginyje (v2, CPU) | 13,14 ± 0,06 | – | – | – | – | 13,25 ± 0,07 | – |
| TLS rankinis paspaudimas (tik pirma užklausa; n = 6 / 10) | – | – | 10,39 ± 0,42 | 9,84 ± 0,94 | 10,40 ± 0,32 | – | 10,14 ± 0,58 |
| Šliuzas iki transliacijos (t3 − t2) | 685,8 ± 18,7 | 709,9 ± 22,9 | 707,3 ± 20,9 | 701,7 ± 23,1 | 697,3 ± 35,5 | 686,7 ± 27,2 | 693,3 ± 15,9 |
| Grandinė (t4 − t3) | 206,0 ± 31,4 | 182,7 ± 32,8 | 192,2 ± 32,2 | 191,4 ± 32,7 | 205,9 ± 27,5 | 188,8 ± 32,9 | 212,4 ± 28,6 |
| Kvito patikra įrenginyje (`t_receipt_verify_ms`) | – | – | – | 19,61 ± 0,14 | **1,95 ± 0,04** | – | 19,67 ± 0,13 |
| Šliuzo kvito pasirašymas | E2 eilutėse neįrašomas | – | – | E3: 5,09 ± 0,06 (n = 200); E5: 4,84 | – | – | – |

Šaltiniai: `experiments/analysis/v3_e2_components.csv`; šliuzo pasirašymas –
`experiments/analysis/v3_e3_components.csv` ir `experiments/analysis/throughput_v3.json`.
Komponentai skaičiuojami kiekvienas vienu laikrodžiu, todėl laikrodžių poslinkis į juos neįeina.
`network_ms` = įrenginio ciklo laikas − šliuzo (t6 − t2). Tai liekana, todėl gali būti šiek tiek
neigiama (min. −3,7 ms). `signing_ms` – monotoninis t1 − t0. Ankstesnėje `measurements.md` lentelėje
naudotas sieninio laikrodžio skirtumas, kuris v3 variantams ≈ 0,3 ms didesnis (`docs/ai_errors.md` #26).

**V3 + coincurve palyginti su V3 (kontroliuojamas WiFi):** pasirašymas −11,12 ms [−11,41; −10,83],
p = 4·10⁻⁶⁰; kvito patikra −17,66 ms [−17,80; −17,51], p = 1·10⁻⁵⁷. Bendras vėlinimas nepakito
statistiškai reikšmingai (−4,4 ms, p = 0,88). Tinklo komponentas skyrėsi −3,4 ms (p = 0,019); tai
vienas iš daugelio komponentų testų, todėl laikoma atsitiktinumu.

**Interpretacija.** Variantų skirtumai daug mažesni už pasikliautinuosius intervalus. Vėlinimą lemia
šliuzo darbas iki transliacijos (≈ 0,7 s; daugiausia RPC) ir grandinė (≈ 0,2 s). **Hipotezė „pilnas v3
prideda +20–40 ms“ nei patvirtinta, nei atmesta:** V0 → V3 skirtumo 95 % PI [−61,5; +40,5] ms apima ir
0, ir +20–40 ms. Su n = 30 ir SD ≈ 90–100 ms tokio dydžio efektas neišskiriamas. Komponentų lygmeniu v3
prideda pardavėjo kelionę (≈ 25 ms šliuzo kelyje) ir šliuzo kvito pasirašymą (≈ 5 ms), bet atima v2
kontrasignavimą įrenginyje (13,1 ms). Kvito patikra (19,6 ms) atliekama po t4, todėl ji įeina tik į
„+ t_receipt_verify_ms“. **Hipotezė „TLS su keep-alive < 1 ms vienam kvitui, rankinis paspaudimas tik
pirmai užklausai“ patvirtinta tiek, kiek leidžia skiriamoji geba:** V1 → V2 tinklo skirtumas +0,03 ms
[−2,72; +2,77]; rankinis paspaudimas (≈ 10 ms) vyksta prieš pirmą kvitą, atskirame bandomajame
prisijungime.

### E2 papildomai – numatytojo WiFi patikra ir pirmojo kvito klaidingi atmetimai

**Lentelė E2-4. Tinklo komponento (`network_ms`) pasiskirstymas, ms**

| WiFi | Variantas | Imtis | n | Mediana | p90 | Maks. | Šuoliai > 100 ms |
|---|---|---|---|---|---|---|---|
| kontrol. (taupymas `disable`) | V0 | visi | 30 | 12,4 | 22,8 | 30,7 | 0 |
| kontrol. | V3 | visi | 30 | 13,7 | 24,1 | 26,2 | 0 |
| numat. (taupymas `enable`) | V0 | visi | 30 | 12,6 | 22,7 | 24,9 | 0 |
| numat. | V3 | visi | 30 | 12,8 | 20,4 | 26,7 | 0 |
| numat. | V0 | pirmi kvitai | 10 | 13,8 | 19,5 | 22,6 | 0 |
| numat. | V3 | pirmi kvitai | 10 | 7,8 | 12,0 | 20,2 | 0 |
| *results-v1, numat. (2026-10-14)* | *v1* | *visi* | *30* | *17,8* | *437,1* | *518,4* | *11* |

Šaltiniai: `experiments/analysis/v3_e2_network.csv`. Paskutinė eilutė apskaičiuota iš
`experiments/results/m5_base-sepolia_wifi_20261014T150030Z-880a87.csv`; jo vidurkis 145,7 ms yra
`experiments/analysis/summary.csv`.

**Lentelė E2-5. Klaidingi `meter_mismatch` atmetimai sąžiningiems kvitams**

| WiFi | Variantai su pardavėjo skaitikliu | Pirmas sesijos kvitas | 95 % viršutinė riba (vienpusė, Clopper–Pearson) | Vėlesni kvitai | 95 % viršutinė riba |
|---|---|---|---|---|---|
| kontrol. | V1, V2, V3, V3cc (kiekvienas) | 0/6 | 39,3 % | 0/24 | 11,7 % |
| kontrol. | V1+V2+V3+V3cc kartu | 0/24 | 11,7 % | 0/96 | 3,1 % |
| numat. | V3 | **0/10** | **25,9 %** | 0/20 | 13,9 % |

Šaltinis: `experiments/analysis/v3_e2_first_voucher.csv` (ten ir dvipusės 95 % ribos). V0 neįtrauktas:
jame nėra pardavėjo skaitiklio, todėl jo 0/n nieko nerodo.

**Ar pirmojo kvito testas buvo veikiamas šuolių? Ne.** Visose 60 numatytojo WiFi eilučių nebuvo nė
vieno tinklo šuolio > 100 ms (maks. 26,7 ms). Dešimties V3 pirmųjų kvitų maksimumas – 20,2 ms. Todėl
0/10 rodo tik tai, kad be šuolių klaidingų atmetimų nebuvo (≤ 25,9 % su 95 % tikimybe). **Šis
rezultatas nepatvirtina, kad 0,25 s laiko leidimas atlaiko 187–518 ms pabudimo šuolius**, kurie buvo
matyti results-v1 numatytojoje konfigūracijoje (11/30 > 100 ms). Galimos priežastys, kodėl šuolių
nebuvo; jos netikrintos:
(1) results-v1 „numatytoji“ konfigūracija turėjo ir `ondemand` reguliatorių, o šiandien buvo
`performance`;
(2) įrenginys prieš pirmą kvitą kviečia `GET /channel`, kuris pažadina radiją;
(3) kitos maršrutizatoriaus ar ryšio sąlygos.
Pirmąją priežastį patikrino papildoma sesija (žemiau).

**Lentelė E2-6. Tikrai numatytoji Pi konfigūracija: energijos taupymas įjungtas IR `ondemand`
reguliatorius (V3, n = 30, partijos po 3, naujas kanalas, 2026-12-01 20:57–21:00 UTC)**

| Dydis | Kontrol. V3 | Tikrai numat. V3 | Skirtumas (Welch, 95 % PI) | p |
|---|---|---|---|---|
| latency_ms | 921,8 ± 34,6 | 950,0 ± 43,6 (mediana 942,4, maks. 1 338,8) | +28,3 [−26,3; +82,8] | 0,30 |
| latency_ms + kvito patikra | 941,4 ± 34,6 | 982,2 ± 45,9 | – | – |
| Įrenginio pasirašymas, ms | 13,75 ± 0,21 | **18,77 ± 3,58** (maks. 39,0) | +5,0 [+1,4; +8,6] | 0,008 |
| Kvito patikra įrenginyje, ms | 19,60 ± 0,14 | **32,20 ± 6,33** (maks. 58,5) | +12,6 [+6,3; +18,9] | 0,0003 |
| network_ms: mediana / p90 / maks. | 13,7 / 24,1 / 26,2 | 14,3 / 17,5 / 21,3 | −1,1 [−3,9; +1,6] (vidurkiai) | 0,42 |
| Šuoliai > 100 ms (visi / pirmi kvitai) | 0/30 / 0/6 | **0/30 / 0/10** | – | – |
| Klaidingi `meter_mismatch`: pirmi / vėlesni | 0/6 / 0/24 | **0/10** (95 % riba 25,9 %) / 0/20 (13,9 %) | – | – |

Šaltiniai: `experiments/results/e2_truedefault_V3_20261201T205743Z-658765.csv` (stulpelyje `wifi_setting`
įrašyta `default`; visose 30 eilučių `wifiPowersave = enable`, `cpuGovernor = ondemand`; `ondemand` yra
numatytasis po Pi persikrovimo 20:50:57 UTC, 6 min. prieš sesiją);
`experiments/analysis/v3_e2_latency.csv`, `v3_e2_components.csv`, `v3_e2_network.csv`,
`v3_e2_first_voucher.csv`, `v3_e2_welch.csv` (eilutės `truedefault`).

**Interpretacija.** `ondemand` reguliatorius atkuria results-v1 CPU efektą: pasirašymas lėtėja ir
išsibarsto, kaip results-v1 numatytojoje sesijoje (30,8 ms). Tinklo šuolių vis tiek nėra. Todėl
results-v1 11/30 šuolių **nepaaiškinami vien energijos taupymu ir reguliatoriumi**. Lieka
netikrintos priežastys: `GET /channel` pažadina radiją prieš pirmą kvitą; kitos maršrutizatoriaus ar
5 GHz ryšio sąlygos; tos dienos aplinka. Pirmo kvito testas ir šioje sesijoje šuolių nepatyrė, todėl
0/10 vėl rodo tik ≤ 25,9 % be šuolių. Laikrodis: Pi − PC +580 ms (PC laikrodis vėl nutolo nuo NTP).
`latency_ms` ir komponentai matuojami vienu laikrodžiu, todėl tai jų neveikia.

**Lentelė E2-7. Dirbtinis pirmos užklausos vėlinimas (`tc netem` Pi `wlan0` išeinančiam srautui, tik
pirmam sesijos kvitui; V3, laikymo kelias, 3 kvitai po 2 s; kiekvienas bandymas – atskiras kanalas,
kurio pardavėjas po paleidimo iš naujo dar nematė; 2026-12-01 21:31–21:42 UTC)**

| Vėlinimas | Atmesta (`meter_mismatch`) | Tiksli 95 % PI | Pirmo kvito ciklo laikas, mediana |
|---|---|---|---|
| 0 ms | 0/10 | 0–31 % | 91 ms |
| 100 ms | 0/10 | 0–31 % | 352 ms |
| 200 ms | 0/10 | 0–31 % | 651 ms |
| 225 ms | 0/3 | 0–71 % | 721 ms |
| 250 ms | 0/3 | 0–71 % | 764 ms |
| 275 ms | 1/3 | 1–91 % | 808 ms |
| 300 ms | **8/10** | 44–97 % | 866 ms |
| 500 ms | **10/10** | 69–100 % | 1 265 ms |

Šaltiniai: `experiments/results/e2_delay_fresh_20261201T213145Z.csv`, `e2_delay_fresh_20261201T214007Z.csv`;
santrauka `experiments/analysis/v3_e2_delay.csv`; atmetimų skaičiai `v3_e2_delay_refusals.csv`.

**Interpretacija.**
- **Riba ≈ 0,3 s.** Atmetimai prasideda ties 275 ms (1/3), o nuo 300 ms dažniausi (8/10). Tai atitinka
  dizainą: antram kvitui leidimas yra 3,66 Wh + 1,1 % sesijos energijos ≈ 4,37 Wh. Didžiausiu leistinu
  greičiu (14,66 Wh/s) tai ≈ 0,30 s. Atmetimų metu trūkumas buvo 4 475–4 624 mWh, o leista 4 364–4 372.
  Arti ribos baigtį lemia matuoklių ±0,5 % paklaida.
- **Atmetama visada ANTRAS kvitas.** Pirmasis sutampa, nes pardavėjas pradeda langą vienu tiku prieš
  gautą užklausą. Todėl E2 metrika „pirmo kvito atmetimai“ (`run == 1`) šio efekto **negalėjo
  pagauti**. Teisinga metrika – sesijos lygmens atmetimai. E2 išvada vis tiek galioja: E2 nebuvo
  atmetimų nė viename kvite (E2-5, E2-6).
- **Svarbi tik vėlinimo kryptis Pi → šliuzas → pardavėjas** (įrenginio išsiuntimas ar šliuzo darbas prieš
  pardavėjo užklausą, kaip #16). Atsakymo kelio vėlinimas lango neperkelia. results-v1 šuoliai buvo
  atsakymo kelyje (šliuzas → Pi; prieigos taškas buferizavo atsakymą snaudžiančiam radijui), o šiandieniniai
  ping šuoliai siekė 106–177 ms. Todėl energijos taupymo šuoliai, kokie išmatuoti, mažai tikėtina sukeltų
  klaidingus atmetimus. Juos sukeltų ≥ 0,3 s įrenginio išsiuntimo ar šliuzo vėlavimas sesijos pradžioje.

**Lentelė E2-8. Tas pats 300 ms vėlinimas 10 sesijų iš eilės VIENAME („pasenusiame“) kanale**

| Sesijos | Rezultatas | Trūkumas / leidimas (mWh) |
|---|---|---|
| 1–6 | priimta (visi 3 kvitai) | – |
| 7–10 | atmesta antru kvitu | 28 770–29 395 / 27 220–28 131 |

Šaltiniai: `experiments/results/e2_delay_aged_20261201T214148Z.csv`, `experiments/analysis/v3_e2_delay_aged.csv`.
Kanalas `0x6AEf…4E97`; pardavėjo kanalo suma ≈ 2,1 kWh.

Pasenusiame kanale leidimas didesnis (1,1 % kanalo sumos), todėl pirmos 6 sesijos praėjo. Tačiau
kiekviena priimta vėluojanti sesija palieka ≈ 4,5 Wh trūkumo kanalo sumoje (tai #15 dizainas: lyginamos
kanalo sumos). Tuo tarpu trumpa 3 kvitų sesija leidimą padidina tik ≈ 0,3 Wh. Po 6 sesijų sukauptas
sąžiningas trūkumas viršijo leidimą, ir kanalas ėmė atmesti sąžiningus kvitus. Atmestas kvitas
neįrašomas, todėl trūkumas lieka, o leidimas auga tik ≈ 0,3 Wh per sesiją. Tikrame įkrovime sesijos
trunka minutes ir leidimas auga daug greičiau, tačiau dizainas **neatleidžia** laiko klaidų – jos kaupiasi.

### E3 – kanalo režimas, 200 tikų

| | v3 (laikymo kelias: TLS, pardavėjas, kvitai) | v2 bazė (kvitai lieka įrenginyje) |
|---|---|---|
| Pasirašymas, ms | 13,66 ± 0,03 (n = 200) | 13,6 vienam tikui |
| Ciklo laikas įrenginys → šliuzas, ms | 49,31 ± 0,57 (mediana 48,50, maks. 94,04) | – (tinklo nėra) |
| Šliuzas → pardavėjas, ms | 24,04 ± 0,16 | – |
| Šliuzo kvito pasirašymas, ms | 5,09 ± 0,06 | – |
| Kvito patikra įrenginyje, ms | 19,77 ± 0,05 | – |
| Atmesta | 0/200 | – |
| `close()` dujos / visas mokestis, wei | 127 563 / 1 402 613 148 889 | 168 626 / 1 443 593 857 903 |
| Dujos vienam tikui (palyginti su 200 × settle) | 637,8 (117,6× mažiau) | 843,1 (89,0× mažiau) |

Šaltiniai: `experiments/analysis/v3_e3_components.csv`; `experiments/results/e3_v3_20261201T143539Z.csv`,
`.log`; `experiments/results/e3_v2_20261201T144256Z.log`; santrauka `docs/measurements.md`.

Įrenginio laikas vienam tikui išauga nuo ≈ 13,6 ms iki ≈ 82,7 ms. Tai vidurkių suma: 13,66 + 49,31 +
19,77. Tai ≈ 6 kartus daugiau, bet vis tiek ≪ 2 s tiko. **Hipotezė „didelis santykinis pokytis,
absoliutus – dešimtys ms ≪ 2 s“ patvirtinta.** Iš ≈ 69 ms prieaugio ≈ 24 ms (≈ 35 %) tenka pardavėjo
kelionei ir ≈ 20 ms (≈ 29 %) – gryno Python kvito patikrai.

### E4 – saugumo atakos (per didelio kiekio deklaravimas)

**Lentelė E4-1. Lokalus tyrimas (anvil, simuliuotas laikrodis, 2 s tikai, naujas kanalas kiekvienam
bandymui, 5 pakartojimai; visi 5 sutapo)**

| Dydis | Anksti (3-ias kvitas, ≈ 83 Wh) | Vėlai (50-as kvitas, ≈ 1,4 kWh) |
|---|---|---|
| +0,5 % | priimta | priimta |
| +1 % | priimta | priimta |
| +2 % | priimta | pardavėjas |
| +5 % | priimta | pardavėjas |
| +8 % | pardavėjas | šliuzas |
| +15 % | pardavėjas | šliuzas |
| +30 % | šliuzas | šliuzas |
| +100 % | šliuzas | šliuzas |

Šaltinis: `experiments/results/e4_local_20261201T141819Z.csv`.

**Lentelė E4-2. Gyvas tyrimas, naujas kanalas KIEKVIENAM bandymui (Base Sepolia, Pi, laikymo kelias,
3 pakartojimai, atsitiktinė tvarka)**

| Dydis | Anksti (3-ias kvitas, ≈ 43 Wh) | Vėlai (50-as kvitas, ≈ 0,41 kWh) |
|---|---|---|
| +2 % | priimta ×3 | priimta ×2, pardavėjas ×1 |
| +8 % | priimta ×3 | šliuzas ×2, pardavėjas ×1 |
| +30 % | pardavėjas ×3 | šliuzas ×3 |

Šaltiniai: `experiments/results/e4_livefresh_20261201T153047Z.csv`, santrauka
`experiments/analysis/v3_e4_live_fresh.csv`; kanalai ir jų atidarymo tx –
`experiments/results/e4_fresh_channels.json`. Po bandymų visų 18 kanalų `paid = 0` ir `nonce = 0`
grandinėje: jokia transakcija nesiųsta.

Gyvi kvitai siųsti kas 0,5 s, todėl „anksti“ ir „vėlai“ atitinka mažesnę energiją nei lokaliai.
Dėl to +8 % anksti (≈ 3,4 Wh) telpa į pardavėjo ≈ 4,1 Wh leidimą ir yra priimamas, nors lokaliai
(83 Wh) atmetamas. +2 % vėlai yra ties riba: atmesta, kai skirtumas +8 543 mWh, o leidžiama ±8 194.
+8 % vėlai atmeta abu sluoksniai; kuris atsako pirmas, priklauso nuo kelių procentų kibiro atsargos.
Gyvai atmetimo sluoksniai sutampa su lokaliais, kai energijos taškas tas pats. Lokalaus tyrimo
dėsningumas („mažas perteklius telpa į leidimą, vidutinį sustabdo pardavėjas, didelį – šliuzas“)
patvirtintas.

**Lentelė E4-3. Pirmasis gyvas tyrimas – PRIKLAUSO NUO TVARKOS, palyginti langelių negalima
(`docs/ai_errors.md` #23)**

| Dydis | Anksti | Vėlai |
|---|---|---|
| +2 % | priimta ×3 | priimta ×3 |
| +8 % | priimta ×3 | priimta ×1, pardavėjas ×2 |
| +30 % | pardavėjas ×3 | pardavėjas ×3 |

Šaltinis: `experiments/results/e4_live_20261201T151211Z.csv`. Visi 18 bandymų vyko viename „pasenusiame“
kanale (≈ 6,8 kWh po E2), didėjančia tvarka. Pardavėjas lygina kanalo sumas, todėl priimti pertekliai
kaupėsi ir naudojo bendrą ≈ 78–97 k mWh leidimą. Šis tyrimas rodo tik, kad pasenusiame kanale suminis
priimtas perteklius ribojamas kanalo lygio leidimu. Šliuzas nieko neatmetė, nes pasenusio kanalo
kibiras buvo pilnas.

### E5 – šliuzo pralaidumas (vienas branduolys, N = 1000, be grandinės)

| Žingsnis | ms vienam kvitui |
|---|---|
| įrenginio parašo patikra | 6,007 |
| politika (F2) | 0,117 |
| pardavėjo parašo patikra | 5,979 |
| šliuzo kontrasignavimas | 4,851 |
| kodavimas | 0,866 |
| kvito pasirašymas (F5) | 4,840 |
| **bazė (v2 kelias)** | **17,704 (56 kvitai/s)** |
| **šliuzas v3** | **22,661 (44 kvitai/s)** |
| (pardavėjo kontrasignavimo CPU, vykdoma Pi) | 4,970 |

Šaltiniai: `experiments/analysis/throughput_v3.json`, `throughput_gateway_v3.csv`. v2 rezultatas
(`throughput_gateway.csv`, 2026-10-15): 19,00 ms, 53 kvitai/s.

v3 prideda +4,96 ms vienam kvitui (+28 %): 56 → 44 kvitai/s, −21,9 %. **Hipotezė „≈ +5 ms, ≈ −20 %
kvitų/s“ patvirtinta.** Pardavėjo kelionė (≈ 24 ms tinklu) yra laukimas, ne šliuzo CPU, todėl į šį
skaičių neįeina. Praktinė riba lieka RPC: ≈ 0,7 s šliuzo kelyje, E2-3.

### E6 – profiliai: neatlikta

F6 neįgyvendinta, todėl `toll`, `sensor_data` ir `agent_compute` sesijų Base Sepolia tinkle nėra.
Hipotezė „visų profilių dujos sutampa su `ev_charging`“ netikrinta. Analitiškai: sutartis ir `Voucher`
struktūra profiliams nekinta, todėl `settle` dujos turėtų skirtis tik calldata baitais. Tai prognozė,
ne rezultatas.

### E7 – pardavėjas kitame įrenginyje: neatlikta

Antro įrenginio (ne šliuzo PC) nebuvo. Visuose matavimuose `merchant_location = pi_separate_process`.

---

## 4. Atnaujinta saugumo lentelė (kaip 28 lentelė)

| # | Atvejis | Testas / bandymas | Kur atmetama | Priežastis / rezultatas | Gyvai? |
|---|---|---|---|---|---|
| a | Pavogtas Pi su įrenginio ir pardavėjo raktais pasirašo kvitą visam užstatui | `test_stolenPiCannotRedirectFunds` (`contracts/test/Payout.t.sol`) | sutartis | lėšos patenka tik į `payout`; užpuolikas negauna nieko. v3 pardavėjo rakto Pi įrenginio programoje nėra (F3) | lokaliai; diegimo patikra v3-S2 |
| b | Bandymas pakeisti `payout` | `test_noFunctionCanChangePayout`, `test_setterCallReverts`, `test_funderCannotSubstituteItsOwnPayout`, `test_consentSignedByNonMerchantReverts`, `test_expiredConsentReverts`, `test_consentForAnotherDeploymentReverts`, `test_consentFromAnotherChainReverts` | sutartis | keitimo funkcijos nėra; `open()` be galiojančio pardavėjo sutikimo revertuoja | lokaliai |
| c | Neįtikėtinas kiekis | `test_implausible_rate`, `test_forged_far_apart_timestamps_are_rejected` (`gateway/test_policy.py`); E4 | šliuzas | `implausible_rate` (HTTP 422, tx nesiunčiama) | **taip**: v3-S1 (30 min. energija); E4-2 (+30 % vėlai 3/3, +8 % vėlai 2/3) |
| d | `serviceRef` neatitinka laukų | `test_serviceRef_mismatch` (šliuzas), `test_serviceRef_must_match_the_fields` (pardavėjas) | šliuzas (ir pardavėjas) | `serviceRef_mismatch` | lokaliai |
| e | Skaitiklio neatitikimas (per didelis, bet fiziškai įmanomas kiekis) | `test_device_over_reporting_is_refused_meter_mismatch`, `test_merchant_meter_mismatch_reaches_the_device_and_sends_nothing`; E4 | pardavėjas | `meter_mismatch` | **taip**: v3-S2 (+8 %), v3-S3 (+10 Wh), E4-2 (+30 % anksti 3/3) |
| e′ | Perteklius paklaidos ribose (≤ 1,1 % + ≈ 3,66 Wh) | E4-1, E4-2 | **niekur** | priimama – dokumentuota likutinė rizika, ribojama kanalo lygiu (#15) | **taip**: +2 % ir +8 % anksti priimti |
| f | Suklastotas šliuzo atsakymas | `test_forged_response_signed_by_another_key_is_detected`, `test_response_for_a_different_nonce_is_detected` (`gateway/test_receipt.py`) | įrenginys | parašas ne prisegto šliuzo arba laukai nesutampa → tikas „nepatvirtintas“ | lokaliai |
| g | HTTP užklausa į TLS prievadą / neteisingas sertifikatas | `test_plain_http_to_the_tls_port_is_rejected`, `test_client_pinned_to_another_ca_cannot_connect`, `test_tls12_clients_are_refused`, `test_mtls_server_refuses_a_client_without_a_certificate`, `test_device_transport_with_a_wrong_ca_fails_instead_of_falling_back` (`shared/test_tls.py`) | TLS sluoksnis (šliuzas / pardavėjas / įrenginys) | ryšys neužmezgamas, atsarginio HTTP nėra | **taip**: v3-S3 diegimo patikra (HTTP, TLS 1.2, kita CA, be kliento sertifikato – atmesta) |
| h | Agento biudžetas viršytas | `test_budget_exceeded` (`gateway/test_policy.py`), `test_budget_code_reaches_the_api` | šliuzas | `budget_exceeded` | **ne**: tik mechanizmas; `agent_compute` profilis neįgyvendintas (F6) |

Visi testai praeina tame pačiame HEAD: `forge test` 75/75, pytest 278 (`docs/measurements.md`, „Report
step“). v2 saugumo atvejai (tik šliuzo parašas, suklastotas įrenginio parašas, pakartojimas,
nemonotoninė suma, pasibaigęs terminas, kitas kanalas, kitas chainId) lieka galioti: senieji testai
nepakeisti ir praeina.

---

## 5. Grėsmių modelis: ką sprendžia ir ko ne

| Priemonė | Ką sprendžia | Ko nesprendžia |
|---|---|---|
| TLS 1.3 + prisegta CA, mTLS iki pardavėjo | Trečioji šalis tinkle nemato ir negali pakeisti srauto; nėra atsarginio HTTP | Kompromituoto galinio taško (šliuzo ar pardavėjo) |
| Pasirašytas šliuzo atsakymas (F5) | Trečioji šalis negali suklastoti „atsiskaityta“ | Meluojančio šliuzo, kuris turi raktą. Tai aptinka tik `scripts/verify_onchain.py` per kitą RPC mazgą (210/210 E2 eilučių patvirtinta) |
| `payout` + sutikimas (F1) | Pavogtas pardavėjo ar įrenginio raktas negali nukreipti lėšų; finansuotojas negali įrašyti savo adreso | Lėšos, sumokėtos `payout` už per didelį kiekį, prarandamos finansuotojui (žr. žemiau) |
| Tikėtinumo patikra (F2) | Kiekis virš fizinės galios ribos; `serviceRef`/sumos neatitikimas | Kiekio „oraklo“ problemos tikėtinumo ribose; susitarusio šliuzo |
| Pardavėjo skaitiklis (F3) | Įrenginio perteklius, viršijantis 1,1 % + 0,25 s; kanalo lygio riba | Nesąžiningo pardavėjo: jis yra gavėjas ir pasirašytų perteklių. Sąžiningo pardavėjo atveju lieka perteklius leidimo ribose (E4 e′) |
| **Nesprendžiama** | | Relay atakos (perduotas kvitas); meluojantis šliuzas (išskyrus `verify_onchain`); orakulas tikėtinumo ribose; **raktai fiziškai tame pačiame Pi**: pardavėjas yra kitas Linux naudotojas tame pačiame įrenginyje, todėl root teisių turintis užpuolikas pasiektų abu raktus (lėšas vis tiek gautų tik `payout`) |

Šaltinis: `docs/decisions.md` (F3 „Honest-merchant assumption“, F5 „Limitation“).

---

## 6. Profilių suderinamumas

| Scenarijus | Vienetas | Kas patvirtina vienetą | Būsena |
|---|---|---|---|
| EV įkrovimas (`ev_charging`, `ev_charging_scaled`) | kWh (mWh) | pardavėjo skaitiklis (stotis) | **testuota**: E2–E4, Base Sepolia |
| Kelių mokesčiai (`toll`) | kelio atkarpa | operatorius (pvz., atkarpos jutikliai) | tik analitiškai (F6 neįgyvendinta) |
| Jutiklio duomenų pardavimas (`sensor_data`) | rodmuo | pardavėjas = jutiklis, `first_signer = seller` | tik analitiškai |
| AI agentas perka skaičiavimą (`agent_compute`) | užklausa | serveris; biudžetas per `max_amount_per_window` | tik analitiškai (biudžeto mechanizmas testuotas lokaliai, E4 h) |
| „Greitoji juosta“ per operatorių | atkarpa / prieiga | operatorius | tik analitiškai |
| Tiesioginis V2V be operatoriaus | – | nėra nepriklausomo matuotojo | **ne**: modelis reikalauja trečio, nuo įrenginio nepriklausomo pasirašytojo |

---

## 7. Ekonominis gyvybingumas: mažiausia tiko vertė, kai mokestis ≤ 1 %

Kainos ir ETH/EUR kursas – užfiksuoti 2026-10-14 medianos duomenys (2 228,86 EUR/ETH). v3 dujos = tos
lentelės dujos + E1 tikrų transakcijų Δ. Base L1 duomenų mokestis paliktas v2: `settle` calldata v3
nepakito, o `open` v3 yra ilgesnis, todėl jo L1 mokestis šiek tiek nuvertintas (≈ 0,15 % `open` kainos).

| Grandinė | Schema | Dujos vienam tikui v2 / v3 | Mokestis vienam tikui v3, EUR | **Min. tiko vertė v3, EUR** | (v2, EUR) |
|---|---|---|---|---|---|
| Base L2 | settle kiekvienam tikui | 77 217 / 77 836 | 0,00104709 | **0,105** | 0,104 |
| Base L2 | kanalas, 200 tikų, close/200 | 717,9 / 637,5 | 0,00000856 | **0,00086** | 0,00096 |
| Base L2 | kanalas, 200 tikų, (open+close)/200 | 1 467,7 / 1 531,9 | 0,0000205 | **0,0021** | 0,0020 |
| Ethereum L1 | settle kiekvienam tikui | 77 229 / 77 848 | 0,0202 | **2,02** | 2,00 |
| Ethereum L1 | kanalas, close/200 | 717,8 / 637,5 | 0,000165 | **0,0165** | 0,0186 |
| Ethereum L1 | kanalas, (open+close)/200 | 1 467,7 / 1 531,8 | 0,000397 | **0,040** | 0,038 |

Šaltiniai: `experiments/analysis/v3_economics.csv` (`experiments/analyze_v3.py`), kainos
`experiments/analysis/costs_2026-10-14.csv/.json`, Δ – E1. Metodo patikra: v2 eilutės sutampa su
publikuota 2026-10-14 lentele (€0,0010388 už settle, €9,63·10⁻⁶ už tiką prie close/200).

v3 kainą beveik nepakeitė. Kanalo režime pigesnis `close` net sumažina kainą, kai `open` jau padengtas;
skaičiuojant su `open` v3 yra ≈ 4 % brangesnis. Lemiamas veiksnys tebėra schema: tiko vertė turi būti
≥ 0,105 EUR, kai kiekvienas tikas atsiskaitomas L2, ir ≥ 0,002 EUR, kai naudojamas 200 tikų kanalas.

---

## 8. Ką keisti magistro darbe

Pastaba: repozitorijoje nėra paties darbo teksto, todėl lentelių numeracija paimta iš užduoties ir
specifikacijos. 27 lentelė – kainos mainnet tinkluose, 28 – privalomi piktnaudžiavimo atvejai,
29 – 3-iš-3 ir vieno parašo kanalo palyginimas (autoriaus patikslinimas, 2026-12-01).

### 8.1. 3.2 skyrius (architektūra)
- Vaidmenys: įrenginys, šliuzas, pardavėjas (**atskira tarnyba su savo skaitikliu**), finansuotojas ir
  **`payout`** (šaltoji piniginė, sistemoje rakto nėra).
- Srautas: Pi → šliuzas (TLS 1.3) → pardavėjas (mTLS, skaitiklio patikra, kontrasignavimas) → grandinė →
  pasirašytas atsakymas → įrenginio patikra.
- `open()` su pardavėjo `OpenTerms` sutikimu ir galiojimo terminu; `payout` nekeičiamas.
- Šliuzo politika: profilis, `serviceRef` perskaičiavimas, žetonų kibiras (30 s).

### 8.2. 3.x skyrius (aparatinė įranga)
- Pardavėjo tarnyba veikia **tame pačiame Raspberry Pi**, bet kaip atskiras Linux naudotojas
  `merchant`, su raktu `/etc/magis-merchant` (700) ir mTLS prievadu :8100
  (`merchant_location = pi_separate_process`). Kito įrenginio variantas (E7) nematuotas.
- Šliuzo PC: Windows; raktai `.env` faile su NTFS ACL, apribotu autoriaus paskyrai.

### 8.3. 4.x skyrius – naujos lentelės
- E1 (3 sk.) – dujos v2 ir v3.
- E2-1 … E2-5 – vėlinimas, Welch testai, komponentai, numatytasis WiFi, klaidingi atmetimai. **Būtina
  pažymėti, kad visi pasirašymai ir patikros yra gryno Python ECDSA**, o V3cc – jautrumo rezultatas.
- E3 – kanalo režimas.
- E5 – šliuzo pralaidumas.
- 7 sk. – ekonominis gyvybingumas su v3 dujomis.

### 8.4. 4.7 skyrius ir 27–29 lentelės

**27 lentelė (kainos mainnet tinkluose, 2026-10-14 kainos) – v3 reikšmės.** Dujos = v2 lentelės dujos +
v3 Δ: E1 tikros transakcijos `settle`, `open`, `close_only` ir `deploy`; Foundry snapshot `settle` pirmam
kanale (+668), nes E1 pirmasis `settle` mokėjo naujai `payout` sąskaitai, o tai kitas scenarijus.
L1 duomenų mokestis paliktas v2. `deploy` ir `open` v3 calldata ilgesnė, todėl jų Base kaina
nežymiai nuvertinta; `settle` ir `close` calldata nepakito.

| Operacija | Dujos v2 → v3 | Ethereum L1, mediana [p10–p90] | Base L2, mediana [p10–p90] |
|---|---|---|---|
| settle, vienam mokėjimui | 77 229 / 77 217 → 77 848 / 77 836 | €0,0202 [0,0116–0,1426] | €0,00105 [0,00105–0,00116] |
| settle, pirmas kanale | 111 441 / 111 417 → 112 109 / 112 085 | €0,0291 | €0,00151 |
| open (vėlesnis kanalas) | 149 967 → 178 868 | €0,0464 | €0,00239 |
| close (vienintelis atsiskaitymas) | 143 566 / 143 578 → 127 491 / 127 503 | €0,0331 | €0,00171 |
| deploy (vienkartinis) | 2 037 870 → 2 290 527 | €0,594 | €0,0307 |
| tikui, kanalas, close/200 | 717,8 → 637,5 | €0,000165 | €0,0000086 |
| tikui, kanalas, (open+close)/200 | 1 467,7 → 1 531,8 | €0,000397 | €0,0000205 |

Šaltiniai: `experiments/analysis/v3_table27.csv`, `v3_economics.csv` (`experiments/analyze_v3.py`). Kur
pateikta dviem skaičiais, pirmas yra Ethereum, antras Base. **Reikia naujo matavimo**, jei norima
tikslių, ne Δ metodu gautų v3 reikšmių: `experiments/costs.py` su v3 sutartimi (`eth_simulateV1` ant
mainnet būsenos, tik skaitymas; kainos tos pačios datos arba nauja data).

**28 lentelė (privalomi piktnaudžiavimo atvejai).** v2 eilutės lieka; visi seni testai praeina. Pakeisti
reikia du dalykus:
(1) atvejyje „tik šliuzo parašas“ ir pavogto rakto atvejuose nurodyti, kad v3 lėšos bet kuriuo atveju
eina tik į `payout`;
(2) pridėti naujas eilutes a–h ir e′ iš 4 skyriaus. Atvejai c, e ir e′ patikrinti ir gyvai (E4-2,
dūmų testai), g – gyvai diegimo patikra, h – tik lokaliai.
E4-1 ir E4-2 dedamos kaip naujos lentelės šalia. E4-3 jei rodoma, tai tik su pažyma „priklauso nuo
tvarkos“.

**29 lentelė (3-iš-3 palyginti su vieno parašo kanalu `SingleSigChannel`) – v3 reikšmės.**

| Eilutė | Vienas parašas (v2 sąsaja, nepakito) | 3-iš-3 v2 (lentelėje dabar) | **3-iš-3 v3** | v3 skirtumas nuo vieno parašo | Šaltinis / būsena |
|---|---|---|---|---|---|
| settle() dujos (Ethereum / Base mainnet) | 62 929 / 62 925 | 77 233 / 77 229 | **77 852 / 77 848** | +14 923 (+23,7 %) | v2 + E1 Δ (+619); **reikia naujo `eth_simulateV1`** |
| calldata | 324 B | 644 B | **644 B** | +320 B | `settle` ABI v2 ir v3 identiška (patikrinta artefaktuose) – nauja matuoti nereikia |
| Base L1 duomenų mokestis (2026-10-14) | 1,95e9 wei | 2,92e9 wei | **2,92e9 wei** | +50 % | tas pats calldata → ta pati reikšmė tą dieną |
| EUR, Ethereum mainnet | €0,016316 | €0,020025 | **€0,02018** | +23,7 % | `v3_table27.csv` (Δ metodas) |
| EUR, Base mainnet | €0,000846 | €0,001039 | **€0,00105** | +23,8 % | `v3_table27.csv` (Δ metodas) |
| settle() bloke (60M / 400M dujų) | 953 / 6 356 | 776 / 5 179 | **770 / 5 138** | −19,2 % | apskaičiuota iš dujų eilutės |
| Šliuzo darbas kvitui (vienas branduolys) | 7,07 ms (141/s), 2026-10-15 | 19,00 ms (53/s), 2026-10-15 | **22,66 ms (44/s)**, 2026-12-01; tos dienos v2 kelias 17,70 ms (56/s) | ≈ 3,2× (skirtingos dienos) | E5 `throughput_v3.json`; **vieno parašo kelią reikia pakartoti tą pačią dieną** |

Pastabos:
- Vieno parašo bazė turi v2 sąsają be `payout`. Sąžiningam v3 palyginimui ji irgi turėtų mokėti į
  `payout` (≈ +668 dujų). Tada 3-iš-3 kaina būtų ≈ +14 255 (≈ +22,4 %), ne +14 923; tai įvertis.
- Šliuzo darbas v3 apima politiką (0,12 ms) ir kvito pasirašymą (4,84 ms). Vieno parašo kelias jų neturi.
- Gyvas H2 pralaidumas (0,50 atsiskaitymo/s) v3 nekartotas. Sekvencinis šliuzas lieka tas pats,
  todėl riba ta pati – vienas atsiskaitymas Base blokui. Tai prognozė, ne matavimas.

### 8.5. Ribotumai (papildyti)
- Pardavėjas tame pačiame Pi (kitas naudotojas) – root kompromitacija pasiekia abu raktus.
- Sąžiningo pardavėjo prielaida: skaitiklis saugo finansuotoją tik nuo įrenginio, ne nuo pardavėjo.
- Likutinis perteklius paklaidos ribose (E4 e′), ribojamas kanalo lygiu, ne kvito.
- Sesijos tame pačiame kanale turi būti bent vieno tiko atstumu (`docs/decisions.md`, „Experiment day
  design“).
- Meluojančio šliuzo aptikimas tik per nepriklausomą RPC (`verify_onchain.py`).
- E2 imtis (n = 30) neišskiria +20–40 ms efekto: PI plotis ≈ ±50 ms.
- Nė viena numatytojo WiFi sesija neturėjo šuolių, įskaitant tikrai numatytąją su `ondemand` (E2-6).
  Dirbtinis vėlinimas (E2-7) rodo, kad klaidingi atmetimai prasideda ties ≈ 0,3 s įrenginio → šliuzo
  vėlavimo pirmai užklausai. Pasenusiame kanale tokie vėlavimai kaupiasi (E2-8).
- Su `ondemand` reguliatoriumi įrenginio kriptografija lėtesnė: pasirašymas 18,8 ms, patikra
  32,2 ms (maks. 58,5). Kontroliuojami skaičiai yra apatinė riba.
- Gryno Python ECDSA visose grandyse; su C biblioteka pasirašymas 13,75 → 2,63 ms, patikra
  19,61 → 1,95 ms.
- PC laikrodis matavimo metu slinkosi link NTP (Pi − PC +164,6 → +95,8 ms pagrindiniame bloke).
  `latency_ms` ir komponentai matuojami vienu laikrodžiu, todėl įtakos neturi.
- Pi ≠ mikrovaldiklis (energijos ir CPU skaičiai nėra perkeliami į MCU).
- F6/E6 (kiti profiliai) ir E7 (kitas įrenginys) neatlikti.

### 8.6. 4 priedas (pataisa)
Dabartinis teiginys, kad pardavėjo privatusis raktas laikomas įrenginio `.env` faile (`~/magis/.env`),
**galioja tik v2**. Siūloma formuluotė: *„v2 prototipe pardavėjo raktas buvo įrenginio `.env` faile ir
kontrasignavimas vyko įrenginio programoje. v3 prototipe įrenginio `.env` pardavėjo rakto neturi;
įrenginio agentas atsisako paleisti, jei randa `MERCHANT_PRIVATE_KEY`. Raktas laikomas pardavėjo
tarnybos kataloge `/etc/magis-merchant` (teisės 700, savininkas `merchant`), kurio įrenginio naudotojas
negali perskaityti. Lėšos mokamos į atskirą `payout` adresą.“* Šaltiniai: `docs/decisions.md` F3,
`docs/measurements.md` v3-S2. **Eksperimento išimtis (atskleisti):** V0 matavimui sugeneruotas
vienkartinis „legacy merchant“ raktas `0xe603…4E84` yra Pi `~/magis-v2/.env` faile (naudotas tik v2
sutartyje). Jis **ištrintas 2026-12-01** su autoriaus leidimu. Griežta paieška abiejuose Pi
kataloguose nieko neranda (`docs/measurements.md`, „Follow-up“).

### 8.7. 11 priedas (DI klaidos) – iš `docs/ai_errors.md`

| # | Data | Šaltinis | Klaida | Kaip pastebėta | Poveikis / pataisa |
|---|---|---|---|---|---|
| 0 | iki v3 | ankstesnis DI scenarijus | Išspausdino pardavėjo privatųjį raktą terminale | autorius | v3 spec. 4 taisyklė; skriptai raktų neišveda |
| 1 | 11-30 | specifikacija F0 | Settle dujos priskirtos grandinėms (77 217 Base / 77 229 Ethereum), nors tai skirtingų paleidimų reikšmės | F0 patikra | nereikšminga; E1 naudoja Foundry bazę |
| 2 | 11-30 | specifikacija F3 | Nurodytas neegzistuojantis `merchant/signer.py` | F0 patikra | `merchant/` sukurtas iš naujo |
| 3 | 11-30 | Claude Code, F0 | Dujų bazės testas su kitu scenarijumi (+2 512 / +25 000 dujų) | palyginus su `costs.py` | testas perrašytas; neteisingas skaičius neįrašytas |
| 4 | 11-30 | Claude Code, F1 | Komanda laukė stdin ir pakibo 120 s | laiko limitas | poveikio nėra |
| 5 | 11-30 | Claude Code, F1 dizainas | `OpenTerms` be galiojimo termino (praleista `payout` rotacija) | autoriaus peržiūra | pridėtas terminas, +481 dujos `open` |
| 6 | 11-30 | Claude Code, E1 skriptas | Klaidos pranešimas atspausdino `PAYOUT_ADDRESS` reikšmę – privatųjį raktą | autoriaus paleidimas | `shared/envcheck.env_address`; raktas laikomas atskleistu, `payout` pakeistas |
| 7 | 11-30 | Claude Code, F2 testai | Du neteisingi testų lūkesčiai (kontrolinė suma, apvalinimas) | pirmas paleidimas | pataisyti lūkesčiai |
| 8 | 11-30 | Claude Code, F2 pasiūlymas | Sesijos limitas pagal įrenginio laiką (apeinamas) | autoriaus peržiūra | kanalo limitas su min(įrenginio, šliuzo) Δt |
| 9 | 12-01 | Claude Code, F2 | Kaupiamasis limitas leido nenaudoto laiko „atsargą“ | autoriaus prašymas | žetonų kibiras, 30 s |
| 10 | 12-01 | Claude Code, v3-S1 | Kaina įvertinta su senu L1 mokesčiu (~3,6× per maža) | tikri kvitai | skaityti dabartinį L1 mokestį |
| 11 | 12-01 | Claude Code, F3 | Laikrodžio patikra prieš pakartotinio pateikimo atpažinimą (kiekvienas close būtų atmestas) | testas | tvarka pakeista |
| 12 | 12-01 | Claude Code, F3 | Šliuzas įrašydavo kvitą prieš pardavėjo atsakymą | anvil E2E | dviejų fazių įrašymas |
| 13 | 12-01 | Claude Code, F3 | Per didelis laiko leidimas (~30 % pirmo kvito perteklius) | testas | `merchant_timing_allowance_s` = 0,25 s |
| 14 | 12-01 | Claude Code, F3 testai | Du neteisingi lūkesčiai | pirmas paleidimas | testai pataisyti |
| 15 | 12-01 | Claude Code, F3 | Susitarimo likutis kaupėsi per sesijas (4,32 kWh prieš 40 Wh ribą) | autoriaus klausimas, testas | kanalo lygio palyginimas |
| 16 | 12-01 | Claude Code, F2/F3 | Pirmo kvito RPC vėlino pardavėjo langą → klaidingas `meter_mismatch` | Pi dūmų testas | `GET /channel` iš anksto užpildo `paid` |
| 17 | 12-01 | Claude Code, diegimo dok. | `MERCHANT_URL` tik komentare | nepriklausoma patikra | pridėta komanda ir patikra |
| 18 | 12-01 | Claude Code, F4 E2E | Perteklius dydžio kaip leidimas, siųstas ne laikymo keliu | paleidimo išvestis | perskaičiuota, tik anvil |
| 19 | 12-01 | Claude Code, F4 | Nepasiekiamas kodas po `return` | skaitant | pašalinta |
| 20 | 12-01 | Claude Code, F4 | „mode 600“ neveikia Windows; raktai skaitomi visiems | `Get-Acl` | `icacls` pataisa dokumentuota |
| 21 | 12-01 | ankstesnis (M2) kodas | `load_env` ignoravo aplinkos kintamuosius | dūmų testas v3-S3 | pataisyta, regresijos testas |
| 22 | 12-01 | Claude Code, #21 pataisa | Kintamieji tik aplinkoje buvo prarandami (V1/V2 abliacija būtų klaidinga) | E2 bandomasis paleidimas | pilnas aplinkos vaizdas; rasta iki matavimų |
| 23 | 12-01 | Claude Code, E4 gyvas | 18 bandymų viename pasenusiame kanale – rezultatai priklauso nuo tvarkos | skaitant CSV | pažymėta; pakartota su nauju kanalu kiekvienam bandymui (E4-2) |
| 24 | 12-01 | Claude Code, `verify_onchain.py` | Tik v3 ABI – V0 eilutėse lūžo | pirmas paleidimas | v2 ABI senai sutarčiai; 120/120 ir 60/60 patvirtinta |
| 25 | 12-01 | Claude Code, matavimų diena | Šliuzai paleisti ne venv Python; laikrodžio zondo sintaksės klaida | būsenos patikra | perleista; niekas nematuota |
| 26 | 12-01 | Claude Code, E2 santrauka | Stulpelis „sign“ = sieninio laikrodžio skirtumas, ne `signing_ms` (v3 +0,3 ms) | perskaičiuojant | ataskaitoje `signing_ms` |
| 27 | 12-01 | Claude Code, E2 santrauka | „0/10 kiekvienam variantui“ įtraukė V0 be skaitiklio ir nutylėjo, kad šuolių nebuvo | autoriaus 3 žingsnis | E2-4, E2-5 su pažyma |
| 28 | 12-01 | Claude Code, `e4_live_fresh.py` | Operatorių pirmumo klaida mokesčio skaičiavime | skaitant prieš paleidimą | perrašyta prieš paleidimą |
| 29 | 12-01 | Claude Code, `e4_live_fresh.py` | „±“ priežasties tekste sugadintas koduotės (Windows kodų lentelė) | tikrinant CSV | atstatyta tiksliu atvirkštiniu keitimu, sutikrinta su Pi originalais; skaičiai nepaveikti |
| 30 | 12-01 | M0 diegimas (iki v3); spec. F7 ir README | `contracts/lib` – vėlesnės šakų kopijos, ne žymos v1.16.2 / v5.7.0 | F7: palyginta su žymų klonais | rezultatams įtakos nėra: su žymomis baitkodas identiškas įdiegtam; scenarijus prisega žymą ir commit |
| 31 | 12-01 | Claude Code, tikrai numatytoji E2 sesija | Kaina įvertinta ≈ 1e14 wei pagal kanalo atidarymo L1 mokestį; settle L1 mokestis buvo ≈ 15× didesnis už rytinį, sesija kainavo ≈ 7,1e14 wei (≈ 7× įverčio) | kvitai CSV | biudžeto ribose (71 %); reikia tikrinti GasPriceOracle prieš paleidimą ir pridėti išlaidų ribą `e2_run.py` |
| 32 | 12-01 | Claude Code, tikrai numatytosios sesijos žurnalas | `ondemand` priskirtas autoriaus komandai, nepatikrinus priežasties; iš tikrųjų Pi buvo persikrovęs | autoriaus išvestis, `uptime -s` | duomenys nepaveikti; žurnalas pataisytas |
| 33 | 12-01 | Claude Code, vėlinimo bandymo paruošimas | `sudo -n -l /usr/sbin/tc` palaikytas NOPASSWD įrodymu, nors jį leido ir slaptažodžio taisyklė | pirmas tikras `tc` iškvietimas paprašė slaptažodžio | niekas nepritaikyta; autorius pridėjo taisyklę, patikrinta tikru iškvietimu |

---

## 9. Atviri klausimai ir kas nepavyko

1. **F6 / E6 / E7 neatlikti** (kiti profiliai, pardavėjas kitame įrenginyje). F7 atlikta:
   `scripts/setup_contracts_lib.sh`, `scripts/verify_build.py`, README ir `docs/replication.md`;
   `results-v3` žyma dar nesukurta. Patikra parodė, kad M0 metu įdiegtos bibliotekos nėra tikslios
   žymų versijos (#30). Su žymų versijomis sukompiliuotas baitkodas identiškas įdiegtam v3.
2. **E2 per maža imtis spec. hipotezei (+20–40 ms):** PI pusplotis ≈ 33–48 ms. Norint išskirti 20 ms,
   reikėtų kelis kartus daugiau pakartojimų viename variante arba suporuoto dizaino.
3. **Numatytasis WiFi nesukėlė šuolių, net su `ondemand` (E2-6).** Pirmo kvito klaidingų atmetimų
   rizika esant 187–518 ms šuoliams lieka neišmatuota. Kitas žingsnis: dirbtinai sukelti vėlinimą
   pirmai užklausai (pvz., `tc netem` Pi sąsajoje) arba ilgesnės pauzės be `GET /channel` prieš kvitą.

   **Tiesioginis ping testas, results-v1 metodu (2026-12-01 21:11–21:13 UTC, be ETH).** PC → Pi `wlan0`,
   vienas ping kas 3 s, po 10 kiekvienam nustatymui.

   | Energijos taupymas | 10 ping, ms | > 100 ms |
   |---|---|---|
   | įjungtas | 177, 6, 109, 58, 5, 106, 6, 110, 5, 113 | 5/10 |
   | išjungtas | 7, 7, 7, 6, 6, 6, 6, 8, 7, 7 | 0/10 |
   | *results-v1 (2026-10-14), įjungtas* | *16, 7, 5, 6, 5, 447, 507, 505, 7, 479* | *4/10* |
   | *results-v1, išjungtas* | *5, 6, 6, 5, 7, 7, 5, 6, 6, 5* | *0/10* |

   Šaltiniai: `experiments/results/ping_wifi_20261201T211117Z.csv`; v1 – `docs/measurements.md`,
   „M5 controlled config“.

   **Ar v1 šuoliai atsikartoja? Iš dalies.**
   - Radijo „snaudimas“ atsikartoja: panaši lėtų atsakymų dalis (5/10, v1 – 4/10), o išjungus taupymą
     šuolių nėra. Tai dar kartą patvirtina v1 priskyrimą energijos taupymui.
   - Tačiau šiandien šuoliai ≈ 3–4 kartus mažesni: 106–177 ms vietoje 447–507 ms.
   - Mokėjimo kelyje šiandien šuolių nebuvo nė vieno: 0 iš 90 eilučių su įjungtu taupymu (E2-4, E2-6).
     Net 106 ms vėlinimas `network_ms` stulpelyje būtų matomas kaip > 100 ms.

   Pi programinė įranga nuo 2026-09-20 nekeista (branduolys, programinė aparatinė įranga,
   NetworkManager, wpasupplicant), taigi ir tarp v1 ir šiandien. 5 GHz ryšio profilis tas pats.
   Skirtumas greičiausiai yra prieigos taško pusėje (beacon/DTIM nustatymai, programinė aparatinė
   įranga) arba radijo aplinkoje. Tai **nenustatyta**.

   Kodėl ping testas šuolius rodo, o mokėjimo kelias ne, irgi nenustatyta. Ping pradeda PC, todėl
   prieigos taškas turi buferizuoti paketą snaudžiančiam radijui. Mokėjimą pradeda Pi, ir jo radijas
   siuntimo metu budi. Tačiau v1 mokėjimo kelyje šuoliai buvo (11/30) su tuo pačiu srauto modeliu,
   todėl šis paaiškinimas vienas nepakankamas.

   **Išvada darbui:**
   - v1 šuolių dydis priklauso nuo aplinkos ir nėra pastovi Pi savybė.
   - Pirmo kvito klaidingų atmetimų rizika šuolių metu lieka neišmatuota.
   - Patikimiausias būdas ją išmatuoti – kontroliuojamas vėlinimo įterpimas (`tc netem`), o ne
     priklausymas nuo maršrutizatoriaus elgsenos.

   **Išmatuota vėliau (E2-7, E2-8):** su `tc netem` riba yra ≈ 0,3 s įrenginio → šliuzo vėlinimo pirmai
   sesijos užklausai (0/10 ties 200 ms, 8/10 ties 300 ms). Atmetimas visada būna antras kvitas.
   Atsakymo kelio šuoliai (kaip v1) lango neperkelia. Rizika – sukaupti trūkumai pasenusiame kanale.
4. **Šliuzo kvito pasirašymas E2 eilutėse neįrašomas** (yra E3 ir E5 skaičiai). Jei reikia E2
   komponento, `run_batch` turi įrašyti `receiptSignMs`.
5. **V0 šliuzo antraštė** rodė v3 sutarties adresą (results-v2 kodas spausdina `.env` failo reikšmę –
   tos pačios rūšies klaida kaip #21). Visos 60 V0 transakcijų patikrintos grandinėje: adresatas v2
   sutartis `0xb746…4bF9`. Duomenims įtakos nėra.
6. **Likę daiktai po dienos (autoriaus sprendimui):**
   (a) vienkartinis V0 „legacy merchant“ raktas ištrintas 2026-12-01 (8.6 sk.). `sed -i` saugiai
   neperrašo senų SD kortelės blokų; raktas buvo skirtas tik testiniam tinklui.
   (b) 18 E4 kanalų po 5·10¹² wei užstato lieka užrakinti (iš viso 9·10¹³ wei). Juos galima grąžinti su
   `close()`.
   (c) Ethereum Sepolia E1 kontrolės ir nauja EUR lentelė su v3 tikru mainnet modeliavimu
   (`experiments/costs.py`) nepadaryta; 7 sk. naudoja 2026-10-14 kainas su E1 Δ.
7. **29 lentelė:** settle() dujoms ir vieno parašo šliuzo darbui reikia naujo matavimo (8.4 sk.).
8. Pirmasis E4 gyvas tyrimas (E4-3) paliktas kaip yra, su pažyma; švarus pakartojimas – E4-2.
9. **Pardavėjo būsena laikoma tik atmintyje** (`docs/decisions.md`, „Merchant state is in memory
   only“). Kanalų sumos, sesijų langai, baigtų sesijų sąrašas ir paskutiniai parašai yra Python
   žodyne. Persikrovus Pi 2026-12-01 20:50:57 UTC, pardavėjas „pamiršo“ visus kanalus. Pasekmės:
   - atsistato kryžminių sesijų susitarimo riba (#15): kiekvienas paleidimas iš naujo vėl leidžia
     ≈ 3,66 Wh + 1,1 %;
   - pasenusio kanalo leidimas sumažėja iki naujo kanalo dydžio, todėl sąžiningas laiko triukšmas
     tampa labiau atmestinas;
   - pamirštami sesijų identifikatoriai ir pakartotinių pateikimų parašai.
   Sprendimas (neįgyvendintas): saugoti būseną SQLite duomenų bazėje pardavėjo kataloge, įrašant
   ją kartu su kiekvienu kontrasignavimu. Atkurti būsenos vien iš grandinės (`paid`) nepakanka, nes
   laikymo kelio kvitai grandinės nepasiekia.
10. **Laiko klaidos kanale kaupiasi** (E2-8). Kanalo lygio palyginimas (#15) neatleidžia sąžiningo
    sesijos pradžios vėlavimo. Kartojant ≥ 0,3 s vėlavimą trumpose sesijose, sąžiningas kanalas po kelių
    sesijų ima atmesti kvitus ir atsigauna lėtai. Galimi sprendimai (pasiūlymai, netestuoti):
    - pardavėjas inkaruoja langą pagal įrenginio t0, apribotą pardavėjo laikrodžiu ± leistinu nuokrypiu;
    - atskirti laiko leidimą nuo kanalo sumos;
    - leidimą skaičiuoti nuo ilgesnio lango.
    Kiekvienas jų turi būti suderintas su #15 susitarimo riba.
