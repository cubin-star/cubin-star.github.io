# OVER SCORE ? v?b?r mezi v?ce vyhovuj?c?mi z?pasy jedn? sout??e

Plat? pro **PFO** (`pfo/generate_tips.py`), **UFO** (`generate_tips1.py`, p?eb?r? pravidla PFO),
**PHO** (`pho/generate_tips.py`) a **Komb?k / ACCA** (`acca-hot.mjs`, sm??en? mobiln? `hot.json`).
Implementace: `over_score.py` (Python) a aritmeticky shodn? `over-score.mjs` (JavaScript);
shodu obou jazyk? hl?daj? spole?n? testovac? vektory `over_score_vectors.json`.

Nic jin?ho se nem?n?: ?eb???ky g?lovosti sout??? a jejich po?ad?, kurzov? p?sma
(PFO/UFO/PHO 1.70?2.00, Komb?k 1.85?2.60), min. 3 r?zn? bookmake?i, max. 1 z?pas ze sout??e,
po?ty tip?, vylou?en? zem?/sout??e/z?pasy, vz?jemn? vylou?en? PFO ? UFO, max. 2 z?pasy
z jedn? zem? u Komb?ku, deduplikace, skupiny, ?asov? okna, workflow ani JSON kontrakty.
OVER SCORE se do ??dn?ho v?stupn?ho JSON nezapisuje (jen do logu).

## 1. Princip

?eb???ek sout??? se proch?z? beze zm?ny. Pro ka?dou sout?? se nejd??v uplatn? **v?echny**
st?vaj?c? podm?nky (v?etn? kurzu a u Komb?ku i str??c? deduplikace a limitu zem?). Pak:

| Po?et vyhovuj?c?ch z?pas? v sout??i | Akce |
|---|---|
| 0 | pokra?uje se dal?? sout??? |
| 1 | z?pas se vybere hned, **??dn?** dodate?n? API po?adavky |
| 2 a v?ce | OVER SCORE pro v?echny vyhovuj?c? kandid?ty, vybere se nejvy??? |

Neexistuje minim?ln? OVER SCORE ani minim?ln? g?lovost sout??e ? sk?re slou?? v?hradn?
k porovn?n? kandid?t? **uvnit?** jedn? sout??e. Stejn? se chov? sout?? s g?lovost? 85 % i 35 %.

P?i shod? sk?re (porovn?v? se sk?re zaokrouhlen? na 6 desetinn?ch m?st) rozhoduje:
1. vy??? **nezaokrouhlen?** medi?n kurzu,
2. d??v?j?? v?kop,
3. ni??? ID z?pasu (fixture ID / game ID).

## 2. Definice ?Over? a historick?ch dat

| | Fotbal (PFO, UFO, Komb?k) | Hokej (PHO, Komb?k) |
|---|---|---|
| Over | ? 3 g?ly za 90 min (Over 2.5) | ? 6 g?l? v REG60 (Over 5.5) |
| Sk?re | `score.fulltime` (bez prodlou?en? a penalt) | sou?et 1.?3. t?etiny (`periods.first..third`); bez t?etin jen stav `FT` (skon?ilo v 60 min) |
| Dokon?en? stavy | FT, AET, PEN | FT, AOT, AP |
| k (pr?h Poissona) | 3 | 6 |

Do historie vstupuj? jen **validn? dokon?en? ligov? z?pasy stejn? sout??e (league ID)**
s v?kopem **p?ed okam?ikem v?b?ru**. Vy?azeny jsou odlo?en?/zru?en?/kontumovan? a jin?
nedohran? z?pasy (PST, CANC, ABD, AWD, WO, NS ?), play-off a vy?azovac? kola
(`play-off`, `liguilla`, `final`, `knockout`, `qualif`) a z?znamy bez platn?ch ID ?i sk?re.

* Aktu?ln? sez?na **S** = sez?na kandid?ta (`league.season` z API).
* P?edchoz? sez?na **S?1** t??e sout??e se st?hne jen tehdy, kdy? S ned?v? n?kter?mu
  kandid?tovi 5 z?pas? pro metriky ?posledn?ch 5? (M1, M2).
* Sez?nn? metriky M3 a M4 pou??vaj? pouze sez?nu S.
* H2H = vz?jemn? z?pasy dvojice v t??e sout??i (libovoln? sez?na), posledn?ch max. 5.

## 3. Metriky a v?hy

N = 5, ka?d? metrika je v rozsahu 0?100 bod?, oba t?my maj? stejnou v?hu (aritmetick? pr?m?r).

| | V?ha | Metrika |
|---|---|---|
| M1 | 30 % | Over dom?c?ho v posledn?ch 5 ligov?ch z?pasech **doma** a hosta v posledn?ch 5 **venku** |
| M2 | 25 % | g?lov? forma: pr?m?r g?l? (vst?elen? + inkasovan?) v posledn?ch 5 ligov?ch z?pasech ka?d?ho t?mu (doma i venku) |
| M3 | 20 % | pod?l Over obou t?m? v aktu?ln? sez?n? sout??e |
| M4 | 15 % | pr?m?r vst?elen?ch + inkasovan?ch g?l? obou t?m? v aktu?ln? sez?n? sout??e |
| M5 | 10 % | pod?l Over v posledn?ch max. 5 vz?jemn?ch ligov?ch z?pasech (H2H) |

### Vzorce

```
p0          = over / played                  (historick? pod?l Over sout??e ze st?vaj?c?ho ?eb???ku)
T(?)        = P(Poisson(?) ? k) = 1 ? ?_{i=0}^{k?1} e^{??} ?^i / i!       k = 3 fotbal, 6 hokej
?0          = T??(p0)                         (p?len? intervalu ?0, 50?, 100 krok?)

rate(o, n)  = (o + max(0, N ? n) ? p0) / max(n, N)      o = po?et Over, n = po?et z?pas?
goals(g, n) = (g + max(0, N ? n) ? ?0) / max(n, N)      g = sou?et g?l? obou stran

M1 = 100 ? ( rate(dom?c? doma, posl. 5) + rate(host venku, posl. 5) ) / 2
M2 = 100 ? T( ( goals(dom?c? posl. 5) + goals(host posl. 5) ) / 2 )
M3 = 100 ? ( rate(dom?c? sez?na S) + rate(host sez?na S) ) / 2
M4 = 100 ? T( ( goals(dom?c? sez?na S) + goals(host sez?na S) ) / 2 )
M5 = 100 ? rate(H2H, posl. max. 5)

OVER SCORE = 0.30?M1 + 0.25?M2 + 0.20?M3 + 0.15?M4 + 0.10?M5          ? ?0, 100?
```

### Normalizace pr?m?ru g?l? (M2, M4) ? fotbal vs. hokej

Pr?m?r g?l? nen? p??mo v rozsahu 0?100 a fotbal (~2,5?3 g?ly) m? jin? m???tko ne? hokej
(~5,5?6 g?l? REG60). Line?rn? ?k?la s pevn?m stropem by byla libovoln? a pro ka?d? sport jin?.
Proto se pr?m?r ? p?ev?d? **Poissonovou pravd?podobnost? Overu**: `100 ? P(X ? k)`, X ~ Poisson(?),
s k = 3 pro Over 2.5 a k = 6 pro Over 5.5. V?sledek je:

* p?irozen? omezen? na 0?100 a monot?nn? (v?ce g?l? = vy??? sk?re),
* ve **stejn?ch jednotk?ch** jako ostatn? metriky (?pravd?podobnost Overu v %?),
* automaticky citliv? v okol? s?zkov? hranice dan?ho sportu (nejstrm?j?? kolem k).

| Fotbal ? | 2,0 | 2,5 | 3,0 | 3,5 | 4,0 |
|---|---|---|---|---|---|
| 100?T(?), k=3 | 32,33 | 45,62 | 57,68 | 67,92 | 76,19 |

| Hokej ? (REG60) | 4,5 | 5,0 | 5,5 | 6,0 | 6,5 | 7,0 |
|---|---|---|---|---|---|---|
| 100?T(?), k=6 | 29,71 | 38,40 | 47,11 | 55,43 | 63,10 | 69,93 |

## 4. Chyb?j?c? data (neutr?ln? hodnocen?)

Chyb?j?c? H2H ani kr?tk? historie **nikdy nevy?ad?** jinak vyhovuj?c? z?pas. Ka?d? chyb?j?c?
pozorov?n? do vzorku N = 5 se dopln? **neutr?ln? hodnotou sout??e**: p0 u pod?l? Over
a ?0 = T??(p0) u pr?m?r? g?l? (?0 je pr?v? ten pr?m?r, p?i kter?m Poisson d?v? p0, tak?e
`100?T(?0) = 100?p0`). T?m bez jak?koli historie m? tedy ve v?ech metrik?ch p?esn? `100?p0`
(= pr?m?rn? t?m sv? sout??e) a celkov? sk?re `100?p0`.

* V?ichni kandid?ti jedn? sout??e maj? stejn? p0, tak?e dopln?n? nikoho nezv?hodn? ani
  neznev?hodn?; skute?n? data postupn? p?ev??? (p?i n ? 5 se neutr?ln? hodnota nepou?ije).
* Stejn? mechanismus plat? pro chyb?j?c? `league.season` nebo ID t?m? ? kandid?t je neutr?ln?.

| p0 | 0,35 | 0,50 | 0,55 | 0,60 | 0,85 |
|---|---|---|---|---|---|
| ?0 fotbal (k=3) | 2,09863 | 2,67406 | 2,88260 | 3,10538 | 4,72305 |
| ?0 hokej (k=6) | 4,80576 | 5,67016 | 5,97316 | 6,29192 | 8,49465 |

### Nedostupn? data ? technick? chyba

| Situace | V?znam | V?sledek |
|---|---|---|
| API vr?t? `response: []` | data skute?n? neexistuj? | neutr?ln? dopln?n? |
| HTTP/s??ov? chyba, `errors` v t?le, limit po?adavk?, `response` nen? pole | **technick? chyba** | v?jimka ? nikdy se nezam?n? za nulovou g?lovost |

Technick? chyba se zpracuje st?vaj?c?m zp?sobem ka?d?ho gener?toru: PFO v?b?r nezve?ejn?
(z `tips.json` jen odstran? zah?jen? z?pasy) a skon?? k?dem 1; UFO a PHO soubor nezm?n?
a skon?? k?dem 1; Komb?k vyhod? chybu a st?vaj?c? `catch` ve `fetch-matches.mjs` zap??e `hot.json = []`.

## 5. Uk?zkov? v?po?et (fotbal, p0 = 0,60, ?0 = 3,10538)

| Vzorek | n | Over | G?ly | rate | goals |
|---|---|---|---|---|---|
| dom?c? doma (posl. 5) | 5 | 3 | 12 | 0,60 | ? |
| host venku (posl. 5) | 4 | 3 | 15 | (3 + 0,6)/5 = 0,72 | ? |
| dom?c? posl. 5 | 5 | ? | 13 | ? | 2,6000 |
| host posl. 5 | 5 | ? | 19 | ? | 3,8000 |
| dom?c? sez?na S | 5 | 3 | 13 | 0,60 | 2,6000 |
| host sez?na S | 3 | 2 | 10 | (2 + 2?0,6)/5 = 0,64 | (10 + 2?3,10538)/5 = 3,2422 |
| H2H | 2 | 1 | 4 | (1 + 3?0,6)/5 = 0,56 | ? |

```
M1 = 100 ? (0,60 + 0,72)/2           = 66,0000
M2 = 100 ? T((2,6 + 3,8)/2 = 3,2)    = 62,0096
M3 = 100 ? (0,60 + 0,64)/2           = 62,0000
M4 = 100 ? T((2,6 + 3,2422)/2)       = 55,8897
M5 = 100 ? 0,56                      = 56,0000
OVER SCORE = 0,30?66 + 0,25?62,0096 + 0,20?62 + 0,15?55,8897 + 0,10?56 = 61,6859
```

Hokejov? uk?zka (p0 = 0,55, k = 6) ve vektorech d?v? 46,7116.

## 6. API a cache

| Gener?tor | Historie sout??e | H2H | Limit |
|---|---|---|---|
| PFO, UFO | `fixtures?league=&season=` | `fixtures/headtohead?h2h=A-B` | st?vaj?c? `Api.MAX_REQUESTS = 500` + rate limiter |
| PHO | `games?league=&season=` | `games/h2h?h2h=A-B` | st?vaj?c? `MAX_REQUESTS = 500` + rate limiter |
| Komb?k | stejn? cesty p?es `createScorer` | stejn? | st?vaj?c? limiter + `overScoreMaxRequests = 200` na sport a b?h |

* Dodate?n? po?adavky jen pro sout??e s ? 2 vyhovuj?c?mi kandid?ty a jen dokud je pot?eba
  dopl?ovat tipy (v?b?r kon?? po dosa?en? po?tu tip?).
* Cache v r?mci jednoho b?hu: sez?na sout??e (league, season) a H2H dvojice (nez?visle na po?ad?
  t?m?) se stahuje nejv??e jednou; jedna sta?en? sez?na obslou?? v?echny kandid?ty sout??e.
* H2H se nestahuje, pokud S ? S?1 ji? obsahuje ? 5 vz?jemn?ch z?pas?.
* ??dn? datab?ze ani perzistentn? stav.

Odhad dodate?n?ch po?adavk? na jednu hodnocenou sout??: 1 (sez?na S) + 0?1 (S?1)
+ 1 H2H na ka?d?ho kandid?ta (pokud nen? pokryt lok?ln?) ? 3?5.

| Gener?tor | Max. hodnocen?ch sout??? za b?h | Typicky nav?c | Nejhor?? p??pad |
|---|---|---|---|
| PFO | 2 | 0?10 | omezeno `MAX_REQUESTS` |
| UFO | 3 | 0?15 | omezeno `MAX_REQUESTS` |
| PHO | 2 | 0?10 | omezeno `MAX_REQUESTS` |
| Komb?k | 6 | 0?30 | 200 na sport |

(Sout??e s 0 nebo 1 vyhovuj?c?m z?pasem nestoj? nic nav?c.)
