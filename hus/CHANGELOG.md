# Changelog

## 0.28.4

On the floor plan, the waves around a playing HomePod stopped at the edge of its room even without a wall. They now continue into the open room next to it.

- The light of a TV follows the same rule.
- A double tap no longer hits a button in the first sheet you open after loading.

## 0.28.3

At large text sizes, the open and close buttons for doors and gates overlapped and you could hit the wrong one. They now sit below each other with space in between.

- Main buttons stay bold in dark mode and turn grey while waiting.
- ⌘F and Ctrl+F jump to search. A ring shows where you type.
- VoiceOver reads the full names of fields in sheets.

## 0.28.2.1

The bundled integration keeps the three new Assist questions and uses translation fields supported by Home Assistant.

## 0.28.2

Check whether the house is ready to leave. Hus reports tilted windows, open doors and gates, unlocked doors, the longest opening time and missing feedback. Each appliance has a running indicator. Assist can answer three more questions.

New connections start with read access. In Hus, open **Einstellungen › Technik › Freigaben** to allow routines, shutters, security events, passkey changes and names separately. For the connection back to Home Assistant, choose view-only or control access. Existing connections keep their permissions.

## 0.28.1

If you run Hus 0.28.1 or later in Docker, enter its address in Home Assistant and leave the API key blank. Open the link, compare the six-digit number in both apps and approve the connection in Hus. Confirm in Home Assistant within five minutes. An adult must approve the connection in Hus.

## 0.28.0

Pair a tablet or monitor with an eight-digit code under **Einstellungen › Bildschirme › Bildschirm verbinden**. Set up direct access in the app’s `origin` option first.

- Choose a view for the hallway, kitchen, garage, laundry room or living room. There’s also a lighting plan and a night view. Existing kitchen displays keep their current layout.
- Each screen starts in view-only mode. You can allow it to control individual lights and blinds in the lighting plan and living room views.
- Choose who appears under **Unterwegs** and when the screen switches to the night view.

## 0.27.0

Under “Einstellungen › Maschinen”, you can now add, edit and remove household appliances.

- Choose the status sensor, a power meter or both for a washing machine, dryer or dishwasher. If the appliance reports a finish time, Hus uses it in place of its estimate.
- Replace a power meter without losing notification preferences or routine checks.
- Set up an oven, steam oven, coffee machine, garden pump or uninterruptible power supply directly in Hus.

## 0.26.0

Under “Einstellungen › Bildschirme”, you can now set up the wall display.

- Choose sensors for your car’s fuel or battery level, range and optional fuel price.
- Choose the sensor or switch that tells Hus when the bins are out. The reminder then disappears.
- Choose whose photo and location appear while they’re away. You can crop photos and rename places. No one is shown by default.

## 0.25.0

In “Einstellungen › Klingel und Kamera”, you can now set up your doorbell and front door contact, link each camera to its person sensor and choose where parcels are left. You no longer need a configuration file for these settings.

## 0.24.0

- Link a contact sensor to your garage door so Hus can tell when you close it with the remote. If the motor cannot report its position, closing the door still requires a passkey.
- Choose the type of window covering in Hus or switch back to automatic detection. A linked door stays linked.
- The Hus integration adds a finish time sensor for each washing machine, dryer and dishwasher. Use it in dashboards and automations or expose it to Assist and ask “When will the washing machine finish?”

## 0.23.0

- When you open Hus at its own HTTPS address and the server is unreachable, the app shows “Keine Verbindung” and retries automatically. This applies to direct access only.
- Rooms and the floor plan distinguish curtains, Venetian blinds and pleated shades. Drag a curtain sideways to open or close it. Hus keeps it from closing while the linked door is open.
- You can control two TVs in the same room separately. Hus groups entries only if they share a device ID in Home Assistant.

## 0.22.1

- When smoke alarms sound in several rooms, Hus shows “Rauchalarm, Ort unbekannt” on “Jetzt” and on the wall display. “Jetzt” lists the rooms where alarms are sounding. If one detector senses smoke and the others only relay the alarm, Hus shows the room where smoke was detected.
- On “Jetzt”, tap a switch name to see its history, even if the switch has no room. Use the switch on the right to turn it on or off. Children cannot open the history.
- Doors that open outwards stay fully visible at the edges of the floor plan.

## 0.22.0

- Group lights in a room and dim them together or individually. You can also give several lamps a single control.
- Sort rooms on each floor and devices within a group. Pick a device icon or let Hus choose one.
- Set up a wall tablet with its own local password. It can only show the wall view and cannot control devices. When using the Home Assistant sidebar, set the app’s `origin` option so the tablet can open the invitation directly.

## 0.21.0

- During setup, pair each shutter with the door behind it. Hus keeps the shutter up while the door is open.
- Hus warns you after three days without a report from a door or window sensor if Home Assistant provides a timestamp. You can change the interval or turn off the warning for each sensor.
- Hus recognizes common names for gates and door openers in nine more languages. Gates such as “Portail” and “Garageport” stay out of shutter controls and require approval to open.

## 0.20.1

- The first steps list shows which floor to review next. Tap it to open that floor plan.
- If a room has no floor, Hus shows you how to assign one.
- The account form now asks for your name and username without suggesting someone else’s name.

## 0.20.0

First published version of Hus as a Home Assistant app.

- Runs Hus together with its own PostgreSQL 18 database, with a page in the sidebar and automatic sign-in.
- Knows and controls the home through the Supervisor. There is nothing to connect.
- Installs the Hus integration, and Home Assistant discovers the app.
- Takes consistent backups while running, and restores them on the next start.
- Optional direct access on port 3000 for passkeys (Face ID, fingerprint), notifications, and the home screen app.
