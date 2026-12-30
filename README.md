# SimBright

Integratie voor Home Assistant die leert hoe je je huis gebruikt, en dat nabootst als er niemand thuis is. Zo lijkt het huis bewoond.

Je kiest zelf welke toestellen meedoen: lampen, rolluiken, tv's, speakers en schakelaars.

## Hoe het leert

- SimBright volgt wanneer de gekozen toestellen aan en uit gaan, met helderheid, stand van het rolluik, volume, bron en zender.
- Bij de installatie leest het de geschiedenis van Home Assistant in. Standaard is dat ongeveer 10 dagen, dus het hoeft meestal niet van nul te beginnen.
- Het onthoudt 8 weken. Recente dagen tellen zwaarder.
- Een maandag wordt vooral op maandagen gebaseerd, een zaterdag op het weekend.
- Per toestel leert het of je de zon volgt of de klok. Een lamp die je bij valavond aansteekt, schuift mee met de zonsondergang.
- Een feest of een andere ongewone dag telt nauwelijks mee. Dagen waarop niemand thuis was en dagen die SimBright zelf nabootste, tellen niet mee.

Elke nagebootste dag is nieuw: vaak een ochtend van de ene dag met de avond van een andere, met kleine verschuivingen in de tijd.

Is er nog niets geleerd, dan maakt SimBright een gewone avond met de gekozen lampen, tussen valavond en het ingestelde uur van slapengaan.

Alles blijft in je eigen Home Assistant.

## Installeren

Getest met Home Assistant 2026.10 en 2026.12.

### Via HACS

[![Openen in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=DaanOlbi&repository=simbright&category=integration)

1. Klik op de knop hierboven. Of voeg in HACS via ⋮ → Aangepaste repositories `https://github.com/DaanOlbi/simbright` toe, type **Integratie**.
2. Kies **Downloaden** en herstart Home Assistant.
3. Instellingen → Apparaten en diensten → Integratie toevoegen → **SimBright**.

### Met de hand

Kopieer de map `custom_components/simbright` naar `config/custom_components/simbright` en herstart Home Assistant. Voeg daarna de integratie toe zoals in stap 3.

## Instellen

1. **Toestellen**: wat meedoet. Later wijzigen kan via het tandwiel.
2. **Bewoners**: zijn zij allemaal weg, dan start de simulatie na de ingestelde tijd (standaard 60 minuten). Komt er iemand thuis, dan stopt ze meteen.
3. **Per tv of speaker**: wat er moet spelen, welke bron of app, het volume en waarmee hij aangezet wordt. Alles mag leeg blijven.

Na thuiskomst blijven de lampen nog 10 minuten branden, zodat je niet in het donker binnenkomt. Daarna gaat uit wat SimBright aanzette, behalve wat je intussen zelf schakelde. Rolluiken blijven staan.

Kies geen schakelaar van een verwarmingstoestel, kooktoestel, pomp of iets anders dat niet zonder toezicht mag werken.

## Entiteiten

| Entiteit | Wat |
|---|---|
| Simulatie | Loopt ze? Ook om zelf te starten en te stoppen |
| Automatisch starten | Uit: enkel zelf starten |
| Status | Leert (minder dan 7 bruikbare dagen), Klaar, of Bootst na. De attributen tonen welke toestellen niet volgden |
| Geleerde dagen | Aantal bruikbare dagen |
| Volgende actie | Wanneer en welk toestel |

Start je de simulatie terwijl je thuis bent, dan gaat binnen 2 minuten uit wat volgens de nagebootste dag niet aan hoort te zijn.

De actie `simbright.preview` (Ontwikkelhulpmiddelen → Acties) toont een voorbeeld van een nagebootste dag zonder iets te schakelen.

## Philips-tv

Wat lukt, hangt af van het systeem op de tv ([integratie Philips TV](https://www.home-assistant.io/integrations/philips_js/)):

| | Android of Google TV | Saphi |
|---|---|---|
| Aanzetten | Ja, als de tv bereikbaar blijft in stand-by | Enkel met Wake on LAN of een infraroodzender |
| Uitzetten, volume | Ja | Ja |
| Zender kiezen | Ja | Ja |
| Zender leren uit je gebruik | Ja | Nee, kies er zelf een |
| App starten | Ja | Nee |

Titan OS staat niet in die tabel van Home Assistant; probeer daar eerst of de tv zich laat toevoegen. Kan Home Assistant de tv niet zelf aanzetten, maak dan een script (Wake on LAN of infrarood) en kies dat bij **Aanzetten via**.

Een eigen filmpje of afspeellijst afspelen kan niet via de integratie Philips TV. Dat gaat wel via Google Cast, als de tv dat heeft: kies dan de Cast-speler van de tv.

## Tests

`pip install -r requirements_test.txt` en `python -m pytest`.
