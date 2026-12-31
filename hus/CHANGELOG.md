# Changelog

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
