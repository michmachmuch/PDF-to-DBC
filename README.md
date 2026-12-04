# PDF → J1939 DBC

Desktopprogramma (Python + Qt) dat PDF's met J1939-berichttabellen omzet naar
één DBC-bestand. Alles draait lokaal; er wordt niets naar internet gestuurd.

## Installeren en starten

```bash
pip install -r requirements.txt
python main.py                 # grafische versie
python main.py a.pdf b.pdf     # direct PDF's inlezen
```

Zonder GUI (bijvoorbeeld voor batchverwerking):

```bash
python -m pdf_to_dbc.cli a.pdf b.pdf -o j1939.dbc --report meldingen.csv --project mijn.p2d.json
```

## Werkwijze

1. **PDF's toevoegen.** Het programma zoekt per document naar:
   - tabellen met berichtgegevens: Identifier, Rate/Cycletime/Tmin/Tmax, Prio, DP, DLC, PGN,
     Source, Destination, Tx/Rx;
   - tabellen met signalen: Start of Byte/Bit, Length, Unit, Min/Max of Range, Offset,
     Resolution, SPN, State;
   - tekst buiten de tabellen: titels, `PGN 65265`, `Identifier: 0x18FEF100`,
     `Transmission Repetition Rate: 100 ms`, SPN-beschrijvingen
     (`Resolution: 0.125 rpm/bit, 0 offset`, `Data Range: ...`) en de uitleg over de
     byte-telling.

   Kolomkoppen worden in het Engels, Nederlands en Duits herkend, ook als ze verticaal
   staan of over twee regels lopen. Tabellen die op de volgende pagina doorlopen, worden
   aan elkaar gekoppeld.
2. **Byte/bit-telling.** Het programma bepaalt per document of er vanaf 0 (0-7) of vanaf 1
   (1-8) geteld wordt, en controleert dat in deze volgorde:
   1. Tekst in het document, bijvoorbeeld *"Byte numbering starts at 1"* of *"bytes 1 to 8"*.
   2. De data zelf. Byte of bit 0 kan alleen bij 0-telling voorkomen, en 8 alleen bij
      1-telling. Ook de uitlijning van 2- en 4-bit velden telt mee, en of een signaal in de
      byte past.
   3. Niets gevonden: dan wordt **1-8** aangenomen.

   Je kunt de telling per document aanpassen in de documentenlijst; alles wordt dan opnieuw
   berekend. Intern en in de DBC is de telling altijd 0-7, met startbit = byte × 8 + bit
   (Intel/little endian, zoals J1939 voorschrijft).
3. **Aanvullen van ontbrekende waarden:**

   | Ontbreekt  | Wordt                                               |
   |------------|-----------------------------------------------------|
   | Resolutie  | 1                                                   |
   | Offset     | 0                                                   |
   | Min        | offset                                              |
   | Max        | 2^lengte × resolutie + offset                       |
   | Identifier | opgebouwd uit PGN + prioriteit (6) + bron-adres (0xFE) |
   | DLC        | 8                                                   |

   Waardetabellen komen uit statusregels (`Red 0x00`) en uit teksten als `00 = Off; 01 = On`.
4. **Ontbrekende info corrigeren (popup).** De popup toont een tabel met elk signaal en
   bericht waarbij iets ontbreekt of is aangevuld. De kleuren betekenen:
   - **rood:** ontbreekt;
   - **oranje:** standaardwaarde ingevuld;
   - **blauw:** berekend;
   - **groen:** aangepast.

   Bewerken kan op drie manieren:
   - **Per regel:** dubbelklik op een cel.
   - **In bulk:** selecteer regels, kies een kolom en een waarde, en klik op
     *Toepassen op selectie*.
   - **Goedkeuren:** met *Markeer selectie als gecontroleerd* keur je standaardwaarden goed.

   Een lege waarde laat het programma de waarde opnieuw bepalen.
5. **Dubbele SPN's samenvoegen (popup).** Signalen met dezelfde SPN in verschillende
   documenten worden gegroepeerd. Signalen zonder SPN groeperen op zelfde PGN + startbit +
   lengte. Per regel kies je:
   - **Leidend:** deze regel blijft staan en ontvangt de samenvoeging.
   - **Samenvoegen:** gaat op in de leidende regel.
   - **Niet wijzigen:** blijft apart en ongewijzigd.

   Geel gemarkeerde waarden verschillen. Dubbelklik op een waarde om die in het resultaat te
   gebruiken. Standaard wordt alleen samengevoegd binnen hetzelfde bericht (zelfde PGN én
   bron-adres).
6. **Exporteer DBC.** Alle documenten gaan samen in één DBC:
   - een node per bron-adres (`SA_0x27`);
   - de attributen `VFrameFormat = J1939PG`, `GenMsgCycleTime`, `SPN` en `ProtocolType`;
   - lange namen via `SystemSignalLongSymbol`;
   - de omschrijvingen als commentaar.

Met *Project opslaan/openen* (`.p2d.json`) bewaar je correcties en samenvoeg-keuzes.

## Beperkingen

- Gescande PDF's (afbeeldingen zonder tekstlaag) worden niet ondersteund.
- Een signaal dat over meerdere losse posities verspreid is (bijvoorbeeld SPN in DM1:
  `3.1 4.1 5.6`) wordt als fout gemeld en moet handmatig gecorrigeerd worden.
- Berichten met een tweede identifier (zelfde PGN, andere prioriteit) worden één bericht
  in de DBC. De extra identifier staat in het commentaar van het bericht.

## Tests

```bash
pip install pytest reportlab cantools
python -m pytest tests
```

## Windows-versie (.exe)

Bij elke push bouwt GitHub Actions (`.github/workflows/windows-exe.yml`) op Windows één
los bestand `PDF-naar-DBC.exe`. De workflow draait eerst de tests, start daarna de exe met
een zelftest, en publiceert hem bij **Releases** (`windows-build-<nummer>`) en als artifact.
De exe heeft geen Python of installatie nodig.

Zelf bouwen op een Windows-pc:

```bat
pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean pdf-naar-dbc.spec
rem resultaat: dist\PDF-naar-DBC.exe
```

Let op: Windows SmartScreen kan bij de eerste start waarschuwen, omdat de exe niet
digitaal ondertekend is. Kies dan *Meer informatie → Toch uitvoeren*.
