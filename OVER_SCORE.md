# OVER SCORE – výběr zápasu uvnitř soutěže s minimální hranicí

Platí pro **PFO** (`pfo/generate_tips.py`), **UFO** (`generate_tips1.py`, přebírá pravidla PFO),
**PHO** (`pho/generate_tips.py`) a **Kombík / ACCA** (`acca-hot.mjs`, smíšený mobilní `hot.json`).
Implementace: `over_score.py` (Python) a aritmeticky shodný `over-score.mjs` (JavaScript);
shodu obou jazyků hlídají společné testovací vektory `over_score_vectors.json`
(`compute`, `poisson_over`, `neutral_goals`, `threshold`).

Nic jiného se nemění: žebříčky gólovosti soutěží a jejich pořadí, kurzová pásma
(PFO/UFO/PHO 1.70–2.00, Kombík 1.85–2.60), min. 3 různí bookmakeři, max. 1 zápas ze soutěže,
počty tipů (PFO 2, UFO 3, PHO 2, Kombík 6), vyloučené země/soutěže/zápasy, vzájemné vyloučení
PFO × UFO, max. 2 zápasy z jedné země u Kombíku, deduplikace, skupiny, časová okna, workflow
ani JSON kontrakty. OVER SCORE se do žádného výstupního JSON nezapisuje (jen do logu).

## 1. Princip

Žebříček soutěží se prochází beze změny. Pro každou soutěž se nejdřív uplatní **všechny**
stávající podmínky (včetně kurzu a u Kombíku i strážce deduplikace a limitu země). Pak:

| Počet vyhovujících zápasů v soutěži | Akce |
|---|---|
| 0 | bez stahování historie, pokračuje se další soutěží |
| 1 | OVER SCORE kandidáta; splní-li hranici, vybere se, jinak se **celá soutěž přeskočí** |
| 2 a více | OVER SCORE všech kandidátů; nejvyšší se vybere jen tehdy, když splní hranici, jinak se **celá soutěž přeskočí** |

Po přeskočení soutěže se pokračuje další soutěží žebříčku, dokud není naplněn počet tipů
nebo nejsou vyčerpány možnosti. Při nedostatku zápasů se **nic neuvolňuje** – hranice se nikdy
nesnižuje a každá aplikace se chová stejně jako dosud při nedostatku vyhovujících zápasů.

### Minimální hranice

```
OVER_SCORE_MIN_MARGIN = 4.0            (absolutní procentní body, ne relativní +4 %)
gólovost soutěže  g   = 100 · over / played      (nezaokrouhleně, ze stávajícího žebříčku)
požadované minimum    = g + 4.0
zápas vyhovuje        ⇔ OVER SCORE ≥ g + 4.0     (inkluzivně, nezaokrouhlené hodnoty)
```

| Gólovost soutěže | Minimum | Příklad |
|---|---|---|
| 70 % | 74 | 74.0 PASS, 73.99 SKIP |
| 60 % | 64 | 64.0 PASS, 63.999 SKIP, 63.9999995 SKIP |
| 55 % | 59 | 59.0 PASS |
| 35 % | 39 | 39.0 PASS, 38.9999 SKIP |
| 97 % | 101 | nelze splnit (minimum se neořezává na 100) |

Porovnání `score + 1e-9 ≥ minimum` má toleranci jen pro chybu plovoucí čárky (např. při 58/100
dá součet vah pro skóre 62 hodnotu 61.99999999999999). Ostrá rozlišení na úrovni 1e-7 zůstávají
zachována (63.9999995 < 64 → SKIP).

Výběr uvnitř soutěže: nejvyšší OVER SCORE (porovnává se skóre zaokrouhlené na 6 desetinných
míst); při shodě rozhoduje
1. vyšší **nezaokrouhlený** medián kurzu,
2. dřívější výkop,
3. nižší ID zápasu (fixture ID / game ID).

Hranice se pak ověří na **nezaokrouhleném** skóre takto vybraného kandidáta.

Hodnoty z produkčního auditu 26. 12. 2026 (součást vektorů `threshold`):

| Zápas | Soutěž | Minimum | OVER SCORE | Výsledek |
|---|---|---|---|---|
| City Club – Abahani | 33/47 = 70.21 % | 74.21 | 81.19 | PASS |
| Hyde – Ashton | 157/240 = 65.42 % | 69.42 | 60.47 | SKIP |
| St Johnstone – Aberdeen | 67/105 = 63.81 % | 67.81 | 63.80 | SKIP |
| RAAL – Beveren | 80/126 = 63.49 % | 67.49 | 61.18 | SKIP |
| Portsmouth – Watford | 141/252 = 55.95 % | 59.95 | 48.62 | SKIP |

## 2. Definice „Over“ a historických dat

| | Fotbal (PFO, UFO, Kombík) | Hokej (PHO, Kombík) |
|---|---|---|
| Over | ≥ 3 góly za 90 min (Over 2.5) | ≥ 6 gólů v REG60 (Over 5.5) |
| Skóre | `score.fulltime` (bez prodloužení a penalt) | součet 1.–3. třetiny (`periods.first..third`); bez třetin jen stav `FT` (skončilo v 60 min) |
| Dokončené stavy | FT, AET, PEN | FT, AOT, AP |
| k (práh Poissona) | 3 | 6 |

Hokej používá REG60 ve **všech pěti** metrikách (M1–M5): prodloužení ani nájezdy se nepočítají.

Do historie vstupují jen **validní dokončené ligové zápasy stejné soutěže (league ID)**
s výkopem **před okamžikem výběru**. Vyřazeny jsou odložené/zrušené/kontumované a jiné
nedohrané zápasy (PST, CANC, ABD, AWD, WO, NS …), play-off a vyřazovací kola
(`play-off`, `liguilla`, `final`, `knockout`, `qualif`) a záznamy bez platných ID či skóre.

* Aktuální sezóna **S** = sezóna kandidáta (`league.season` z API).
* Předchozí sezóna **S−1** téže soutěže se stáhne jen tehdy, když S nedává některému
  kandidátovi 5 zápasů pro metriky „posledních 5“ (M1, M2).
* Sezónní metriky M3 a M4 používají pouze sezónu S.
* H2H = vzájemné zápasy dvojice v téže soutěži (libovolná sezóna), posledních max. 5.

## 3. Metriky a váhy

N = 5, každá metrika je v rozsahu 0–100 bodů, oba týmy mají stejnou váhu (aritmetický průměr).

| | Váha | Metrika |
|---|---|---|
| M1 | 30 % | Over domácího v posledních 5 ligových zápasech **doma** a hosta v posledních 5 **venku** |
| M2 | 25 % | gólová forma: průměr gólů (vstřelené + inkasované) v posledních 5 ligových zápasech každého týmu (doma i venku) |
| M3 | 20 % | podíl Over obou týmů v aktuální sezóně soutěže |
| M4 | 15 % | průměr vstřelených + inkasovaných gólů obou týmů v aktuální sezóně soutěže |
| M5 | 10 % | podíl Over v posledních max. 5 vzájemných ligových zápasech (H2H) |

### Vzorce

```
p0          = over / played                  (historický podíl Over soutěže ze stávajícího žebříčku)
T(λ)        = P(Poisson(λ) ≥ k) = 1 − Σ_{i=0}^{k−1} e^{−λ} λ^i / i!       k = 3 fotbal, 6 hokej
λ0          = T⁻¹(p0)                         (půlení intervalu ⟨0, 50⟩, 100 kroků)

rate(o, n)  = (o + max(0, N − n) · p0) / max(n, N)      o = počet Over, n = počet zápasů
goals(g, n) = (g + max(0, N − n) · λ0) / max(n, N)      g = součet gólů obou stran

M1 = 100 · ( rate(domácí doma, posl. 5) + rate(host venku, posl. 5) ) / 2
M2 = 100 · T( ( goals(domácí posl. 5) + goals(host posl. 5) ) / 2 )
M3 = 100 · ( rate(domácí sezóna S) + rate(host sezóna S) ) / 2
M4 = 100 · T( ( goals(domácí sezóna S) + goals(host sezóna S) ) / 2 )
M5 = 100 · rate(H2H, posl. max. 5)

OVER SCORE = 0.30·M1 + 0.25·M2 + 0.20·M3 + 0.15·M4 + 0.10·M5          ∈ ⟨0, 100⟩
```

### Normalizace průměru gólů (M2, M4) – fotbal vs. hokej

Průměr gólů není přímo v rozsahu 0–100 a fotbal (~2,5–3 góly) má jiné měřítko než hokej
(~5,5–6 gólů REG60). Lineární škála s pevným stropem by byla libovolná a pro každý sport jiná.
Proto se průměr λ převádí **Poissonovou pravděpodobností Overu**: `100 · P(X ≥ k)`, X ~ Poisson(λ),
s k = 3 pro Over 2.5 a k = 6 pro Over 5.5. Výsledek je:

* přirozeně omezený na 0–100 a monotónní (více gólů = vyšší skóre),
* ve **stejných jednotkách** jako ostatní metriky („pravděpodobnost Overu v %“),
* automaticky citlivý v okolí sázkové hranice daného sportu (nejstrmější kolem k).

| Fotbal λ | 2,0 | 2,5 | 3,0 | 3,5 | 4,0 |
|---|---|---|---|---|---|
| 100·T(λ), k=3 | 32,33 | 45,62 | 57,68 | 67,92 | 76,19 |

| Hokej λ (REG60) | 4,5 | 5,0 | 5,5 | 6,0 | 6,5 | 7,0 |
|---|---|---|---|---|---|---|
| 100·T(λ), k=6 | 29,71 | 38,40 | 47,11 | 55,43 | 63,10 | 69,93 |

## 4. Chybějící data (neutrální hodnocení)

Chybějící H2H ani krátká historie zápas **nevyřazují** přímo. Každé chybějící pozorování do
vzorku N = 5 se doplní **neutrální hodnotou soutěže**: p0 u podílů Over a λ0 = T⁻¹(p0)
u průměrů gólů (λ0 je právě ten průměr, při kterém Poisson dává p0, takže `100·T(λ0) = 100·p0`).
Tým bez jakékoli historie má tedy ve všech metrikách přesně `100·p0` (= průměrný tým své soutěže)
a celkové skóre `100·p0`.

* Všichni kandidáti jedné soutěže mají stejné p0, takže doplnění nikoho nezvýhodní ani
  neznevýhodní; skutečná data postupně převáží (při n ≥ 5 se neutrální hodnota nepoužije).
* Stejný mechanismus platí pro chybějící `league.season` nebo ID týmů – kandidát je neutrální
  (bez API požadavků).
* **Důsledek hranice:** neutrální kandidát má skóre přesně rovné gólovosti soutěže, a proto
  hranici gólovost + 4.0 **nikdy nesplní**. Vybrat lze jen zápas, jehož skutečná historie
  je nadprůměrná alespoň o 4 body; soutěž bez historie se vždy přeskočí.

| p0 | 0,35 | 0,50 | 0,55 | 0,60 | 0,85 |
|---|---|---|---|---|---|
| λ0 fotbal (k=3) | 2,09863 | 2,67406 | 2,88260 | 3,10538 | 4,72305 |
| λ0 hokej (k=6) | 4,80576 | 5,67016 | 5,97316 | 6,29192 | 8,49465 |

### Nedostupná data × technická chyba

| Situace | Význam | Výsledek |
|---|---|---|
| API vrátí `response: []` | data skutečně neexistují | neutrální doplnění |
| HTTP/síťová chyba, `errors` v těle, limit požadavků, `response` není pole | **technická chyba** | výjimka – nikdy se nezaměňuje za nulovou gólovost ani za SKIP |

Technická chyba se zpracuje stávajícím způsobem každého generátoru: PFO výběr nezveřejní
(z `tips.json` jen odstraní zahájené zápasy) a skončí kódem 1; UFO a PHO soubor nezmění
a skončí kódem 1; Kombík vyhodí chybu a stávající `catch` ve `fetch-matches.mjs` zapíše `hot.json = []`.

## 5. Ukázkový výpočet (fotbal, p0 = 0,60, λ0 = 3,10538)

| Vzorek | n | Over | Góly | rate | goals |
|---|---|---|---|---|---|
| domácí doma (posl. 5) | 5 | 3 | 12 | 0,60 | – |
| host venku (posl. 5) | 4 | 3 | 15 | (3 + 0,6)/5 = 0,72 | – |
| domácí posl. 5 | 5 | – | 13 | – | 2,6000 |
| host posl. 5 | 5 | – | 19 | – | 3,8000 |
| domácí sezóna S | 5 | 3 | 13 | 0,60 | 2,6000 |
| host sezóna S | 3 | 2 | 10 | (2 + 2·0,6)/5 = 0,64 | (10 + 2·3,10538)/5 = 3,2422 |
| H2H | 2 | 1 | 4 | (1 + 3·0,6)/5 = 0,56 | – |

```
M1 = 100 · (0,60 + 0,72)/2           = 66,0000
M2 = 100 · T((2,6 + 3,8)/2 = 3,2)    = 62,0096
M3 = 100 · (0,60 + 0,64)/2           = 62,0000
M4 = 100 · T((2,6 + 3,2422)/2)       = 55,8897
M5 = 100 · 0,56                      = 56,0000
OVER SCORE = 0,30·66 + 0,25·62,0096 + 0,20·62 + 0,15·55,8897 + 0,10·56 = 61,6859
minimum    = 60 + 4,0 = 64,0  →  61,6859 < 64  →  SKIP (soutěž se přeskočí, je-li to nejlepší kandidát)
```

Hokejová ukázka (p0 = 0,55, k = 6) ve vektorech dává 46,7116 (minimum 59 → SKIP).

## 6. API a cache

| Generátor | Historie soutěže | H2H | Limit (beze změny) |
|---|---|---|---|
| PFO, UFO | `fixtures?league=&season=` | `fixtures/headtohead?h2h=A-B` | `Api.MAX_REQUESTS = 500` na běh + rate limiter |
| PHO | `games?league=&season=` | `games/h2h?h2h=A-B` | `MAX_REQUESTS = 500` na běh + rate limiter |
| Kombík | stejné cesty přes `createScorer` | stejné | limiter + `overScoreMaxRequests = 500` na sport a běh (fotbal 500, hokej 500) |

* Historie se stahuje pro každou soutěž s **≥ 1** vyhovujícím kandidátem (nově i pro jediného
  kandidáta) a jen dokud je potřeba doplňovat tipy (výběr končí po dosažení počtu tipů).
* Pro soutěže s 0 vyhovujícími kandidáty, pro kandidáty vyřazené stávajícími podmínkami
  (kurz, bookmakeři, deduplikace, limit země …) ani pro kandidáty bez ID týmů se nic nestahuje.
* Cache v rámci jednoho běhu: sezóna soutěže (league, season) a H2H dvojice (nezávisle na pořadí
  týmů) se stahuje nejvýše jednou; jedna stažená sezóna obslouží všechny kandidáty soutěže.
* H2H se nestahuje, pokud S ∪ S−1 již obsahuje ≥ 5 vzájemných zápasů.
* Žádná databáze ani perzistentní stav.

Dodatečné požadavky na jednu hodnocenou soutěž: 1 (sezóna S) + 0–1 (S−1) + 1 H2H na každého
kandidáta ⇒ 2–3 u jediného kandidáta, 3–5 u dvou kandidátů.

Hranice zvyšuje počet hodnocených soutěží (přeskočené soutěže spotřebují požadavky a výběr
pokračuje dál). V auditu 26. 12. 2026 splnil hranici 1 z 5 hodnocených nejlepších kandidátů.

| Generátor | Tipů | Realisticky hodnocených soutěží | Realisticky navíc | Nejhorší případ |
|---|---|---|---|---|
| PFO | 2 | 4–10 | ~10–35 | celý žebříček se soutěžemi s vyhovujícím kurzem; strop `MAX_REQUESTS = 500` (vč. kurzů) |
| UFO | 3 | 6–15 | ~15–50 | dtto, strop 500 |
| PHO | 2 | 2–8 | ~5–25 | dtto, strop 500 (hokejových soutěží je málo) |
| Kombík | 6 | 10–30 | ~30–100 | 500 na sport a běh (fotbal i hokej) |

Při dosažení stropu jde o technickou chybu (viz kap. 4) – nikdy o tichý částečný výběr.

## 7. Produkční log

Pro každou hodnocenou soutěž:

```
    OVER SCORE | Země / Soutěž | golovost souteze 70.2128 % | pozadovane min. OVER SCORE 74.2128 (golovost + 4.0 b.) | vyhovujicich kandidatu 2
      Domácí - Hosté | median 1.85 | M1 doma/venku … | M2 forma … | M3 Over sezony … | M4 goly sezony … | M5 H2H … | OVER SCORE 81.1900 | rozdil vs golovost +10.9772 b. | PASS | VYBRAN
      …                                                                                                                         | SKIP | nevybran
    -> vybran nejvyssi OVER SCORE (2 vyhovujicich): Domácí - Hosté | 81.1900 >= 74.2128
    -> SOUTEZ PRESKOCENA: nejvyssi OVER SCORE 63.8000 (…) < pozadovane 67.8095 (golovost 63.8095 % + 4.0 b.), pokracuje se dalsi soutezi
```

Na konci běhu (i při technické chybě):

```
OVER SCORE souhrn: hodnocenych soutezi N | hodnocenych kandidatu N (PASS n, SKIP n) | preskocenych soutezi N | vybranych zapasu N | dodatecnych API pozadavku na OVER SCORE N
```

Počet dodatečných požadavků = HTTP pokusy na historii a H2H včetně opakování (Kombík navíc
„(fotbal X, hokej Y)“). Ve výpisu vybraných tipů se u PFO/UFO/PHO doplní
`| OVER SCORE x.xx >= min. y.yy (PASS)`. Produkční JSON se nemění.
