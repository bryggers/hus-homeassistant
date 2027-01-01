<p align="center">
  <img src="https://raw.githubusercontent.com/bryggers/hus-homeassistant/main/custom_components/hus/brand/icon.png" width="88" alt="Hus for Home Assistant">
</p>

<h1 align="center">Hus for Home Assistant</h1>

[Hus](https://github.com/bryggers/hus) is a self-hosted app that shows a house as a floor plan and controls it through Home Assistant. This repository brings it to Home Assistant in two parts that work together or on their own:

| | What it does | Needs |
|---|---|---|
| **App** | Runs Hus with its own database inside Home Assistant, with a page in the sidebar | Home Assistant OS or Supervised |
| **Integration** | Tells Home Assistant what Hus alone knows, for automations and Assist | Hus, as the app or on any other server |

Home Assistant knows all the devices itself, so the integration only brings back

- whether everything really is closed. Tilted windows count, doors inside the house do not, and a window that does not report is not taken for a closed one.
- whether a routine such as "going to bed" has worked, or what is stuck.
- when the washing machine, dryer, or dishwasher should finish.
- who has opened something through Hus.

[Deutsche Kurzfassung](#deutsch)

## The app

[![Add Hus to Home Assistant](https://my.home-assistant.io/badges/supervisor_addon.svg)](https://my.home-assistant.io/redirect/supervisor_addon/?addon=5b9ec76c_hus&repository_url=https%3A%2F%2Fgithub.com%2Fbryggers%2Fhus-homeassistant)

Without the button: under **Settings > Apps > App store**, open the menu (⋮), select **Repositories**, and add `https://github.com/bryggers/hus-homeassistant`. Then install **Hus**, turn on **Show in sidebar**, and start it.

Hus reaches the home through the Supervisor, so there is nothing to connect, and everyone is signed in with their Home Assistant account. The app also installs the integration. Restart Home Assistant once, and it is listed as discovered under **Settings > Devices & services**.

Unlocking doors with Face ID, a fingerprint, or another passkey needs direct access over HTTPS, and so do notifications. That, the options, and backups are described in the [documentation of the app](hus/DOCS.md).

## The integration

### What you can do with it

- Get a notification when a routine is stuck, with what did not work.
- Hear about an open window when the last person leaves.
- Lower the covers in the evening without locking anybody out on the terrace.
- Start a routine from an automation, and go on only if it has worked.
- Ask Assist whether everything is closed.
- Give Hus access to Home Assistant without copying a token.

Changes in Hus arrive in Home Assistant right away through a live connection. If that is interrupted, the integration asks Hus every minute instead.

### Requirements

- Home Assistant 2026.12 or newer
- Hus 0.12 or newer. If you run it as an app, skip the rest and only confirm the discovered integration.

<!-- ha-marketplace:exclude-start -->
### Installation

#### With the Marketplace

[![Open this integration in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=bryggers&repository=hus-homeassistant&category=integration)

Or without the button:

1. Go to **Settings > Marketplace** and select **Add from link**.
2. Enter `https://github.com/bryggers/hus-homeassistant` and select **Add**. The Marketplace asks you to connect GitHub first if you haven't done that yet.
3. Open **Hus** in the list and install it.

#### By hand

Copy `custom_components/hus` into the folder `custom_components` of your Home Assistant configuration, and restart Home Assistant.

<!-- ha-marketplace:exclude-end -->
### Setup

Go to **Settings > Devices & services > Add integration**, and select **Hus**. If you run Hus as a Home Assistant app, it is discovered, and you only have to confirm it.

If you already run Hus on your own server, for example in Docker, you can connect without copying a key.

1. Enter the address Home Assistant uses to reach Hus, for example `https://hus.example.net`. Leave **API key** blank.
2. Open the link in Home Assistant. If you use a different address in your browser, open Hus there and enter the six-digit number under **Home Assistant**.
3. Compare the six-digit numbers. If they match, choose the permissions in Hus and select **Erlauben** (allow). The number expires after five minutes. If Hus still needs a connection back to Home Assistant, enable **Rückverbindung erlauben** (allow return connection).
4. Continue in Home Assistant. For a new return connection, choose **View only**, **View and control**, or **Connect later**.

#### What Home Assistant can do in Hus

New connections can read the house overview, machines and routines. In Hus, open **Einstellungen › Technik › Freigaben** to change permissions for a connection. Enabling routines permits starting and retrying unprotected routines. The separate covers permission permits movement by room or for the whole house. Turning off read access disables these actions and stops sharing house data. The integration keeps its connection so that access can be restored.

Access to the activity log, passkey changes and people's names is off by default. Each has its own switch. Hus keeps its local log for 90 days. The settings only affect data sent from now on.

For manual setup, create a **Home Assistant** key under **Einstellungen › Technik › Schlüssel für Programme** and enter it in step 1. Update both Hus and the integration to get individual permissions. Existing paired keys keep access to routines and covers if they could already control them. Use a separate key for unrelated scripts.

#### Access to Home Assistant

For Docker, the return connection creates a dedicated system user named Hus. **View only** allows reading all device states. Hus blocks service calls and uses read APIs for calendar events and weather forecasts. **View and control** grants regular user permissions, including for locks, gates and alarm systems. Hus asks for a passkey for protected actions.

The address must work from the Hus container. To connect later or change the mode, enable **Rückverbindung erlauben** in Hus and open **Settings > Devices & services > Hus > Configure**. Removing that permission leaves an existing connection in place. Disconnect it in Hus under **Technik › Adresse und Token**. Removing the integration removes its system user. The Supervisor connection and manually configured accounts keep their existing permissions.

#### Options

| Option | Default | |
|---|---|---|
| Update interval without live connection | 60 seconds | Only counts while the live connection is down. With it, everything is reloaded every 30 minutes to be safe. |

### Entities

Everything belongs to one device per Hus server.

| Entity | |
|---|---|
| Binary sensor **Something open** | Unknown if nothing is known to be open, but a door or window does not report. The attributes `open`, `tilted`, and `not_reporting` contain names. A door with a lock counts even if its contact is hidden in Hus. If that one does not report, `not_reporting` does not name it. |
| Binary sensor **Locks** | On while something is not locked, or while a door with a lock stands open. Unknown if a lock, or the contact at its door, does not report. With `unlocked` and `not_reporting`. Only there if Hus has a lock. |
| Binary sensor **House ready to leave** | On only when the monitored openings are closed and locks are secure. A known problem means off. Missing feedback alone means unknown. Details include `open`, `tilted`, `unlocked`, `not_reporting` and `lock_door_open`. |
| Binary sensor **House state uncertain** | On when a relevant door, window, gate or lock lacks reliable feedback or the connection is lost. Can be on alongside a known problem. |
| Sensors **Tilted windows**, **Open exterior doors**, **Open gates**, **Unlocked locks** | Counts and names in `openings` or `unlocked`. An incomplete count is unknown. |
| Sensor **Longest opening duration** | Whole minutes since the oldest opening (`unit_of_measurement` is `min`), recalculated every minute. Zero when closed, unknown when the start time is missing. |
| Sensors **Running machines**, **Running routines** | Counts with names in `machines` and `routines` |
| Binary sensor **Running** for each machine | Shows whether the cycle is running even without an end time. |
| Binary sensor **Routine stuck** | With `routines` and `stuck` |
| Sensors **Open doors and windows**, **Lights on**, **Devices not reporting** | Numbers, with the names in `openings`, `lights`, and `devices` |
| A **Finish time** sensor for each washing machine, dryer, and dishwasher | When the current cycle should end |
| A sensor for every routine | `idle`, `running`, `stuck`, or `done` |
| A button for every routine | Starts it. There is none if the routine asks for Face ID, because then only Hus itself can start it. |
| Button **Retry what is stuck** | Only available while something is stuck |
| Events **Activity**, **Routine** | See below |
| Binary sensors **Connection to Home Assistant**, **Live connection** | Diagnostic, disabled by default. The first one is the connection Hus has to Home Assistant. |

Lists of names end after ten.

Add **Finish time** to a dashboard or choose it as the time trigger of an automation. The time can change during the cycle. A trigger at that time is an estimate. To act when the machine stops, use the **Running** sensor changing from on to off.

The time is `unknown` when the machine is idle or has no estimate. In that case, `running` tells you whether a cycle is in progress, or is empty if Hus cannot tell. A rough estimate has `approximate` set to true. The other attributes are `machine_id`, `room`, and `kind` (`waschmaschine`, `trockner`, or `spuelmaschine`). Older Hus servers that do not send `maschinen` have no finish sensors.

The sensor of a routine says in its attributes what is `stuck`, how many points are still `waiting`, when it was started (`started_at`) and by whom (`started_by`), how it went the time before (`last_result`, `last_started_at`, `last_stuck`), and its `routine_id`. A quarter of an hour after its start, or after its last point, a routine is `idle` again. Sensors and buttons come and go with the routines in Hus.

### Events

| Event entity | Event types |
|---|---|
| Activity | `unlocked`, `locked`, `opened`, `closed`, `stopped`, `switched_on`, `switched_off`, `routine_started`, `passkey` |
| Routine | `started`, `stuck`, `finished` |

Activity is what the log in Hus shows: somebody has done something through Hus. A door that is opened with a key does not appear there. For doors and gates, the event waits until the device reports it. `stopped` means a gate. `switched_on` and `switched_off` are about cameras, the guest mode, and whatever is set to **Nur mit Face ID** (only with Face ID), such as a door opener. `routine_started` can also be a scene that contains a lock or a gate. `passkey` means that Face ID was set up, removed, or reset.

All details are attributes of the event entity, with the German names of the Hus API: `text`, `wer` (who), `geraet` (device), and `am` (when), or for a routine `name`, `haengt` (what is stuck), `wer`, and `gestartet_am`. If Hus is told to keep names to itself (**Einstellungen › Technik**), `wer` is empty.

The event bus receives only `id`, `art` or `stand`, `event_type` (`protokoll` or `ablauf`), `entry_id` and `instance_id` in `hus_event`. Use the live event entity for details. Recorder excludes personal names, device lists and event details from entity history. Existing history and data copied by automations are unaffected.

### Actions

| Action | |
|---|---|
| `hus.run_routine` | Start a `routine` by its name or ID. With `wait`, the action takes up to that many seconds (900 at most) and ends as soon as nothing is left to wait for. |
| `hus.retry_routine` | Try again what is stuck in a `routine` |
| `hus.set_covers` | Move all covers to a `position` (100 is open), or only those in some areas (`area_id`). Hus leaves a cover up in front of an open door, which `cover.close_cover` does not. The response names the covers that were left out. |
| `hus.get_status` | Return what is open, not locked, on, or not reporting, along with machines and routines |

With more than one Hus server, also set `entry_id`. If a name is ambiguous, the action fails and lists all matches with their IDs.

The responses contain the fields of the [Hus API](https://github.com/bryggers/hus/blob/main/docs/api.md), which are in German. `hus.run_routine` returns the routine as `ablauf`, whose `stand` is `laeuft` (running), `haengt` (stuck), or `fertig` (done). `hus.set_covers` returns `ausgelassen` (left out, each with a `grund`: `tuer_offen` for an open door, `tuer_stumm` for a door that does not report, `stumm` for a cover that does not report, `nur_ganz` for one that only opens or closes completely) and `hinweis` (a sentence about that, or nothing).

### Assist

These sentences work with the assistant built into Home Assistant, in English and German:

- "What is still on?"
- "Which windows are tilted?"
- "Can I leave the house?"
- "Is everything closed?"
- "Is anything still open?"
- "When will the washing machine finish?" or "When is the dryer in the basement done?"
- "Did *bedtime* work?", with the name of a routine

The answer names everything that is open, tilted, not locked, or not reporting. Assist only says that everything is closed if Hus is sure.

Expose the **Finish time** sensor to Assist under **Settings > Voice assistants > Expose**. You can ask by the name in Hus, too. If several machines match, Assist gives the answer for each one you can read.

Expose **Lights on** and the individual **Running** sensors for the first question, **Tilted windows** for the second and **House ready to leave** for the third. The intents are `HusWhatIsStillOn`, `HusWhichWindowsAreTilted` and `HusCanLeaveHouse`.

For your own sentences there are also the intents `HusIsEverythingClosed`, `HusMachineFinish` (with the slot `machine`), and `HusDidRoutineWork` (with the slot `routine`).

### Examples

Entity IDs depend on your language and on the name of your household in Hus, so adjust them.

Notify when a routine is stuck:

```yaml
triggers:
  - trigger: event.received
    target:
      entity_id: event.hus_routine
    options:
      event_type: stuck
actions:
  - action: notify.notify
    data:
      title: "{{ state_attr('event.hus_routine', 'name') }}"
      message: >
        This did not work:
        {{ state_attr('event.hus_routine', 'haengt') | map(attribute='text') | join(', ') }}
```

Lower the covers at sunset, and say so if one stays up because a door is open:

```yaml
triggers:
  - trigger: sun
    event: sunset
actions:
  - action: hus.set_covers
    data:
      position: 0
    response_variable: covers
  - condition: template
    value_template: "{{ covers.hinweis is not none }}"
  - action: notify.notify
    data:
      message: "{{ covers.hinweis }}"
```

Say what is open when the last person leaves:

```yaml
triggers:
  - trigger: state
    entity_id: zone.home
    to: "0"
conditions:
  - condition: state
    entity_id: binary_sensor.hus_something_open
    state: "on"
actions:
  - action: notify.notify
    data:
      message: >
        Still open:
        {{ state_attr('sensor.hus_open_doors_and_windows', 'openings') | join(', ') }}
```

### Troubleshooting

- **"There is no Hus at this address"**: Something else answers there, such as a login page in front of Hus.
- **"This address redirects"**: Often from http to https. The integration does not follow, because the key would get lost on the way.
- **"Hus did not reach Home Assistant at this address"**: The address has to work from the Hus server, not from your browser. If Hus runs in a container, `localhost` and names ending in `.local` do not work there.
- **"Hus is not connected to Home Assistant"**: Open **Configure**. If the connection is broken, it is offered again. If Hus says that it already has access, somebody has entered that in Hus. Disconnect it there first.
- **Actions unavailable**. Check **Einstellungen › Technik › Freigaben** in Hus. The return connection also needs **View and control** for switching.
- **"Das geht nur in Hus selbst ..."** (only in Hus itself): If it is about a routine that locks up but opens nothing, turn off **Nur mit Face ID** for it under **Einstellungen › Abläufe**.
- **Something open is unknown**: Look at the attribute `not_reporting`. It can be an empty battery, or a gate that only takes commands and never says whether it is closed. If the attribute is empty, it can be the contact at a door with a lock, if somebody has hidden that contact in Hus.
- **Changes arrive late**: Enable the binary sensor **Live connection**. If it is off, a proxy between Home Assistant and Hus may be holding back the event stream (`/api/v1/ereignisse`).

For a bug report, download the diagnostics from the menu of the integration. They contain numbers and versions, but no keys, no addresses, and no names of people, devices, rooms, or routines.

### Known limitations

- Unlocking and opening a gate is not possible through this integration. Hus asks for Face ID for that. The same goes for a scene that contains a lock or a gate, and for whatever is set to **Nur mit Face ID** (only with Face ID, or what your device calls it) in Hus, even behind a routine.
- Routines are created in Hus. If the script behind one has to do with a lock, a gate, or an alarm panel, it is set to **Nur mit Face ID** by itself, because Hus cannot see whether the script opens something. Then it has no button in Home Assistant, and `hus.run_routine` ends in an error message.
- Hus only watches over what it shows. A window that is hidden there does not count.
- What happens while the live connection is interrupted does not appear as an event afterwards.
- Names, hints, and messages come from Hus and are not translated.

### Removal

Delete the entry under **Settings > Devices & services > Hus**. This also deletes the user "Hus" and tells the server to forget Home Assistant, if the integration has connected them. If Hus cannot be reached at that moment, disconnect Home Assistant there by hand. Then remove **Hus** in the Marketplace, or delete the folder `custom_components/hus`, and restart Home Assistant.

## Development

```shell
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
ruff check . && ruff format --check . && mypy
pytest -n auto --cov
```

The tests of the app run its start scripts and need Bash, `jq`, and Node.js for that. Under **Actions**, **Home Assistant OS** installs the published app on a fresh system ([details](.github/haos/README.md)).

## Deutsch

Hus ist eine selbst gehostete App, die ein Haus als Grundriss zeigt und über Home Assistant schaltet. Hier liegen die App für Home Assistant und die Integration, beide mit deutscher Oberfläche. Die Geräte kennt Home Assistant selbst. Die Integration bringt deshalb nur hinein, was allein Hus weiß: ob wirklich alles zu ist, ob ein Ablauf wie „Ins Bett gehen“ geklappt hat und wer über Hus etwas geöffnet hat.

**Als App:** Läuft Home Assistant OS, installierst du Hus über den Knopf oben direkt dort, mit eigener Datenbank und einer Seite in der Seitenleiste. Schalte dort **In Seitenleiste anzeigen** ein und starte die App. Räume und Geräte sind sofort da. Danach Home Assistant einmal neu starten und die entdeckte Integration bestätigen. Aufschließen mit Face ID und Mitteilungen brauchen eine eigene Adresse mit HTTPS, siehe [Anleitung der App](hus/DOCS.md#direct-access).

**Mit eigenem Server:** Unter **Einstellungen > Marketplace** auf **Über Link hinzufügen** tippen, `https://github.com/bryggers/hus-homeassistant` eintragen und **Hus** installieren. Dann unter **Einstellungen > Geräte & Dienste** die Integration **Hus** hinzufügen. Gib die Adresse deines Hus-Servers ein und lass das Schlüsselfeld leer.

Öffne den Link in Home Assistant. Nutzt du im Browser eine andere Adresse, öffne Hus dort und gib unter **Home Assistant** die sechsstellige Zahl ein. Vergleiche die Zahlen. Tippe nur bei gleicher Zahl in Hus auf **Erlauben** und gehe dann in Home Assistant weiter. Die Zahl gilt fünf Minuten.

**Freigaben in Hus**. Neue Zugänge dürfen zunächst nur den Hauszustand lesen. Wähle beim Zahlenvergleich oder später unter **Einstellungen › Technik › Freigaben**, ob Home Assistant Abläufe starten und nachholen oder Rollläden bewegen darf. Sicherheitsereignisse, Passkey-Änderungen und Personennamen schaltest du einzeln ein. Sie sind anfangs aus. Personen- und Gerätedetails bleiben aus der Aufzeichnung der Entitätsattribute heraus. Für die manuelle Einrichtung gibt es unter **Schlüssel für Programme** die Auswahl **Home Assistant**.

**Zugriff von Hus**. Aktiviere **Rückverbindung erlauben**, falls Hus noch keinen Zugang zu Home Assistant hat. Wähle in Home Assistant **Nur anzeigen** für alle Gerätezustände oder **Anzeigen und steuern** für die Rechte eines normalen Benutzers, einschließlich Schlössern und Toren. Unter **Geräte & Dienste › Hus › Konfigurieren** kannst du den Modus des Systemkontos ändern. Entfernst du die Integration, entfernt Home Assistant das Konto.

**Vor dem Verlassen**. „Haus bereit zum Verlassen“ prüft Fenster, Außentüren, Tore und Schlösser. Bei fehlender Rückmeldung bleibt „Hauszustand ungewiss“ an. Ein bekanntes Hindernis ergibt „Nein“, bei ausschließlich fehlenden Informationen bleibt das Ergebnis unbekannt. Die Integration zählt gekippte Fenster, offene Außentüren und Tore, nicht abgeschlossene Schlösser, laufende Maschinen und Abläufe. Sie zeigt die längste Öffnungsdauer in Minuten und pro Maschine „Läuft“ an.

**Benutzen:** „Etwas offen“ ist nur dann aus, wenn sich alle Türen und Fenster melden und zu sind. Jeder Ablauf hat einen Sensor (ruht, läuft, hängt, fertig) und einen Knopf, außer er fragt nach Face ID. Für Automationen gibt es Ereignisse und Aktionen: „Ablauf starten“ kann auf das Ergebnis warten, und „Rollläden fahren“ lässt sie vor offenen Türen oben. Waschmaschine, Trockner und Spülmaschine haben je einen Sensor „Fertig um“. Du kannst ihn im Dashboard anzeigen, als Zeitauslöser verwenden und unter **Einstellungen > Sprachassistenten > Veröffentlichen** für Assist freigeben. Die Zeit kann sich während des Programms ändern. Assist sagt dazu, wenn Hus sie nur grob schätzt. Frag zum Beispiel:

- „Was ist noch an?“
- „Welche Fenster sind gekippt?“
- „Kann ich das Haus verlassen?“
- „Wann ist die Waschmaschine fertig?“
- „Wann ist der Trockner im Keller fertig?“
- „Ist alles zu?“
- „Ist noch etwas offen?“
- „Hat Ins Bett gehen geklappt?“

Aufschließen und das Tor öffnen gehen nur in Hus selbst, mit Face ID.

## License

AGPL-3.0-or-later, see [LICENSE](LICENSE). Parts of the integration come from [pleje-homeassistant](https://github.com/bryggers/pleje-homeassistant) and [styr-homeassistant](https://github.com/sty-re/styr-homeassistant), under the same license.

Hus is not affiliated with Apple or with the Open Home Foundation, the home of Home Assistant. Apple TV, Face ID, and Touch ID are trademarks of Apple Inc.
