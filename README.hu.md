# budapest-transit-delays-siri-netex

[English version](README.md)

GTFS- és GTFS Realtime-adatokat alakít át az európai közösségi közlekedési szabványokra:

| Bemenet | Kimenet | Parancs |
|---|---|---|
| statikus GTFS | NeTEx `PublicationDelivery`: üzemeltetők, megállóhelyek, vonalak, megállósorrendek, naptár, menetrend | `siri-netex netex` |
| GTFS Realtime TripUpdates | SIRI Estimated Timetable (ET) | `siri-netex et` |
| GTFS Realtime Alerts | SIRI Situation Exchange (SX) | `siri-netex sx` |

Minden kimenetet a hivatalos XSD-k (SIRI 2.2.1, NeTEx 1.3.2) ellenőriznek, a NeTEx kulcs- és hivatkozási megkötéseit is beleértve. A tesztadatok és a példák budapesti (BKK) adatok, és az eszköz a teljes BKK-adatokon is lefutott (lásd [Futás a teljes BKK-adatokon](#futás-a-teljes-bkk-adatokon)).

A Budapest Transit Delays projekt része, amely a BKK valós idejű adatait gyűjti és a késéseket méri.

## Miért

Az EU MMTIS-rendelete (2017/1926, a 2024/490-es módosítással) a nemzeti hozzáférési pontokon közzétett menetrendi adatokhoz a NeTEx-et, a valós idejű adatokhoz a SIRI-t nevezi meg. Más formátum akkor fogadható el, ha bizonyíthatóan teljesen kompatibilis és átjárható velük, például automatikus konverterrel és validátorral. Sok szolgáltató ehelyett GTFS-t és GTFS Realtime-ot közöl. Az eszköz valós adaton mutatja meg a két világ közötti megfeleltetést: minden döntés le van írva, és minden kimenet át van ellenőrizve a sémákkal.

## Példa

```bash
uv sync
scripts/fetch-schemas.sh            # a hivatalos XSD-k a schemas/ mappába (nincs a repóban)

uv run siri-netex netex tests/data/gtfs-mini -o netex.xml --validate
uv run siri-netex et tests/data/gtfs-mini tests/data/rt/trip_updates.pb -o et.xml --validate
uv run siri-netex sx tests/data/rt/alerts.pb --gtfs tests/data/gtfs-mini -o sx.xml --validate
uv run siri-netex validate netex.xml et.xml sx.xml
```

Generált fájlok: [NeTEx](examples/netex.xml), [SIRI ET](examples/siri-et.xml), [SIRI SX](examples/siri-sx.xml).

A példa SIRI SX-kimenetének egyik eleme: a 47-es és 49-es villamosról szóló riasztás az [angol leírásban](README.md#example) látható.

A bemenet URL is lehet, például `siri-netex et budapest_gtfs.zip "https://go.bkk.hu/api/query/v1/ws/gtfs-rt/full/TripUpdates.pb?key=$BKK_API_KEY"`.

## Megfeleltetés

### NeTEx (statikus GTFS)

Egy `CompositeFrame` öt kerettel:

| GTFS | NeTEx | Megjegyzés |
|---|---|---|
| `agency.txt` | `ResourceFrame` / `Operator` | |
| `stops.txt` | `SiteFrame` / `StopPlace` + `Quay` | A `parent_station`-nel rendelkező megálló a szülő `StopPlace` egy `Quay`-e lesz. A szülő nélküli megálló egyetlen `Quay`-jel rendelkező `StopPlace` lesz: az utca két oldalát név vagy távolság alapján összevonni találgatás volna. A közlekedési mód és a `StopPlaceType` a megállót érintő vonalakból adódik. |
| `routes.txt` | `ServiceFrame` / `Line` | `route_type` (alap és bővített) → `TransportMode`; `route_color` → `Presentation/Colour`. |
| a járatok megállói | `ScheduledStopPoint` + `PassengerStopAssignment` | Járat által érintett megállónként egy pont, a saját `Quay`-éhez rendelve. |
| eltérő megállósorrendek | `ServiceJourneyPattern` | Vonalanként, irányonként és megállósorrendenként egy minta. |
| `calendar.txt` | `ServiceCalendarFrame` / `DayType` + `OperatingPeriod` | A hét napjai → `PropertyOfDay/DaysOfWeek`. |
| `calendar_dates.txt` | dátumhoz kötött `DayTypeAssignment` | Kivett napnál az `isAvailable` értéke `false`. |
| `trips.txt` + `stop_times.txt` | `TimetableFrame` / `ServiceJourney` + `TimetabledPassingTime` | A 24:00 utáni időpontokból napon belüli idő és `DayOffset` lesz. Az első megállónak nincs érkezési, az utolsónak nincs indulási ideje. |

Minden azonosító `BKK:<Típus>:<GTFS-azonosító>` alakú; az előtag a `--codespace` kapcsolóval állítható.

### SIRI ET (TripUpdates)

Minden TripUpdate egy `EstimatedVehicleJourney` lesz, amely a járat összes megállóját felsorolja:

- **Tervezett idők:** a statikus menetrendből, a járat `start_date` napjára. A GTFS az időket „dél mínusz 12 óra”-tól számolja, ami óraátállításkor nem éjfél; az átalakítás a specifikációt követi.
- **Várható idők:** a frissítés `time` mezőjéből. A BKK a `delay` mezőt üresen hagyja, és abszolút időt küld; ha egy adatforrás csak `delay`-t küld, a várható idő a tervezett idő + késés.
- A frissítések `stop_sequence`, ennek hiányában `stop_id` szerint kapcsolódnak a megállókhoz. Frissítés nélküli megállónál csak a tervezett idők szerepelnek.
- Törölt járat vagy kihagyott megálló `Cancellation` elemet kap.
- A `DirectionRef` a `direction_id`, vagy `0`, ha az adatforrásban nincs (az elem kötelező).

### SIRI SX (Alerts)

Minden Alert egy `PtSituationElement` lesz:

| GTFS Realtime | SIRI | Megjegyzés |
|---|---|---|
| entitásazonosító | `SituationNumber` | |
| `active_period` | `ValidityPeriod` | A `Progress` értéke `closed`, ha minden időszak lejárt. |
| `cause` | `AlertCause` | pl. `CONSTRUCTION` → `constructionWork`, `STRIKE` → `industrialAction`. |
| `effect` | `Consequence/Condition` | pl. `NO_SERVICE` → `noService`, `DETOUR` → `diverted`. Az `ACCESSIBILITY_ISSUE`-ra a SIRI-ben nincs érték; `undefinedStatus` lesz, a szöveg mondja meg, mi a gond. |
| `header_text`, `description_text` | `Summary`, `Description` | Nyelvenként egy elem (`xml:lang`). A BKK leírásai HTML-ek; a SIRI-szöveg nem tartalmazhat jelölést, ezért egyszerű szöveggé alakulnak, bekezdésenként egy sorral. |
| `url` | `InfoLinks` | |
| `informed_entity` | `Affects` | Vonal + megálló → `AffectedLine/StopPoints`; csak megálló → `StopPoints`; csak szolgáltató → `Operators`. |

A hivatkozások változatlanul kerülnek a kimenetbe. A `--gtfs` kapcsolóval az átalakítás jelzi azokat a vonalakat és megállókat, amelyeket a statikus menetrend nem ismer, ahelyett hogy elhagyná őket.

## Futás a teljes BKK-adatokon

A teljes BKK statikus GTFS 2026-12-16-i állapota (73 MB-os zip, 543 MB-os `stop_times.txt`) és a 2026-12-01-i valós idejű adatok:

| Parancs | Eredmény | Idő | Memória |
|---|---|---|---|
| `netex --routes 47` | 1 vonal, érvényes | 22 s | 168 MB |
| `netex --routes 47,100E,78,1 --validate` | 4 vonal, 136 megállóhely, 21 megállósorrend, 42 naptípus, 12 050 járat, 214 946 áthaladási idő (ebből 2522 éjfél utáni érkezés, napeltolással); 83 MB, érvényes | 132 s | 843 MB |
| `et --validate` | 4280 járat, érvényes; a régebbi valós idejű adat 962 járata nincs benne az újabb menetrendben, ezeket jelzi | 24 s | 389 MB |
| `sx --gtfs --validate` | érvényes; 16 vonalat és 7 megállót az újabb menetrend nem ismer, ezeket jelzi | 1 s | 51 MB |

A beolvasó a fájlokat folyamatosan olvassa, és csak a kiválasztott járatokat tartja meg, így egy vonalhoz nem kell a teljes menetrend a memóriában. A teljes hálózat egyetlen NeTEx-fájlban nem cél: a fa nem férne el a memóriában.

A teljes adat egy olyan hibát hozott elő, amelyet a lerövidített tesztadat nem mutatott meg: a célállomás-felirattal rendelkező járatoknál egy elem rossz helyre került. Javítva, és egy teszt most lefedi a lerövidített adatból hiányzó mezőket.

## Korlátok

- **Egy fájl, minden keret.** Nincs szétbontás közös és vonalankénti fájlokra, ahogy egyes nemzeti profilok (pl. az északi, az EPIP) előírják. A kimenet az alap NeTEx-sémának felel meg, profilra nincs ellenőrizve.
- **Nincs nyomvonal, díjszabás, átszállás és gyalogos útvonal.** A `shapes.txt`, a díjszabás, a `transfers.txt` és a `pathways.txt` nem alakul át.
- **Időpont nélküli megállók** (üres `arrival_time` és `departure_time`) kimaradnak, nincs interpoláció.
- **SIRI dokumentumként, nem szolgáltatásként.** A kimenet egy `ServiceDelivery`-fájl; nincs kérés–válasz vagy feliratkozásos szerver.
- **Nincs VehiclePositions → SIRI VM.** Nincs megvalósítva.

## Fejlesztés

```bash
uv sync
scripts/fetch-schemas.sh
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
UPDATE_EXAMPLES=1 uv run pytest     # az examples/ újragenerálása, ha a kimenet változik
```

A sématesztek helyben kimaradnak, ha nincs `schemas/` mappa, a CI-ben viszont hibát adnak. A NeTEx-séma betöltése nagyjából 15 másodperc.

## Licenc

MIT, lásd [LICENSE](LICENSE). A tesztadatok és a példák a BKK nyílt adataiból származnak, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). A SIRI- és NeTEx-sémák nincsenek a repóban; a `scripts/fetch-schemas.sh` tölti le őket a [TransmodelEcosystem](https://github.com/TransmodelEcosystem) oldaláról.
