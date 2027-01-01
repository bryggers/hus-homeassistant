# Hus

Hus shows your home as a floor plan. A room glows while its lights are on, whatever stands open is drawn open, and below is what needs doing, with the button for it. This app runs Hus together with its own PostgreSQL database.

## Getting started

1. Install the app, turn on **Show in sidebar**, and start it.
2. Open **Hus** in the sidebar. You are signed in with your Home Assistant account, and Hus already knows your rooms and devices. Whoever opens it first gets the first account.
3. If something is missing, assign the device to an area in Home Assistant, and the area to a floor. Hus notices this by itself.
4. On the first page, **Erste Schritte** lists what else there is to do. Go through the doors before you rely on Hus saying that everything is closed: search for **Türen durchgehen** in **Einstellungen**. [What counts as closed](https://github.com/bryggers/hus/blob/main/docs/installation.md#damit-alles-zu-stimmt) (in German) also explains why a contact with an empty battery can go unnoticed.

Names, hidden devices, and which door belongs to which cover are set room by room: open **Einstellungen** and pick the room.

To use Hus in automations and with Assist, also set up the integration:

1. Restart Home Assistant once. The app has copied the integration into your configuration folder, and Home Assistant finds it with the next start.
2. Go to **Settings > Devices & services**. **Hus** is listed as discovered, and you only have to confirm it.

The discovered integration starts with read access. Open **Einstellungen › Technik › Freigaben** in Hus to allow routines, covers, security events, passkey changes or names for this connection. The app itself uses the Supervisor connection. The return connection modes are for separate Hus servers such as Docker.

If you manage the integration with the Marketplace, turn off `install_integration` before that.

An update of the app can bring a new version of the integration. Restart Home Assistant once afterward. Until then it keeps using the old one. The log of the app says whether the integration was replaced.

### Reinstalling the app

If you want to keep your household and its entities, restore the Hus app from a Home Assistant backup before confirming discovery. This replaces the data in the new installation. Give the old entry a moment to reconnect.

A fresh installation has its own identity. If the old entry is still under **Settings > Devices & services > Hus**, confirming the new installation adds a second one. To keep the new household, check which entry responds when you switch a light. The old one may ask you to sign in again or show unavailable entities. Update automations, scripts, and dashboards to use the new entities before you delete the old entry from its menu. Two entries can also belong to separate households.

## Routines

A script in Home Assistant can stop halfway without anyone noticing. As a routine, Hus looks at the real states afterwards and says what did not work, for example that the garage door is still open. It does so no matter who started the script.

Create one under **Einstellungen > Abläufe**: choose the script or scene, and add what should be true afterwards.

If the script has to do with a lock, a gate, or an alarm panel, the routine asks for Face ID. Then Home Assistant has no button for it, and automations cannot start it. If it only locks up, turn off **Nur mit Face ID** (only with Face ID, or what your device calls it) there.

## Locks and garage doors

Hus closes and locks with a tap. To unlock a door or open the garage, it asks for Face ID, Touch ID, or another passkey, and the same goes for scenes and groups that contain a lock, a gate, or an alarm panel. Browsers only offer passkeys over HTTPS, and apps such as the one for Home Assistant often do not offer them at all. In that case, open Hus directly, see below.

Hus does not know what a script or a switch does, at most the name gives it away. If one of them opens a door, make sure that **Nur mit Face ID** is on for it: open **Einstellungen** and pick its room.

If you do not want Hus to open anything, turn it off under **Einstellungen > Technik**.

Everything else that can open a door in Home Assistant still does so without Hus.

## Direct access

Without an open port, Hus is only reachable through Home Assistant. You need direct access for

- unlocking and opening with Face ID,
- the app on the home screen of an iPhone or iPad,
- notifications, for example when the washing machine is done,
- invitation links for people without a Home Assistant account.

1. Under **Configuration > Network**, turn on **Show disabled ports** and assign a host port to `3000/tcp`.
2. Put a reverse proxy with HTTPS in front of it that sends `X-Forwarded-For`. That tells Hus who is guessing passwords. Without it, one stranger could lock out everyone.
3. Under **Options**, turn on **Show unused optional configuration options**, enter the public address as **Public address** (`origin`), and restart the app.
4. In Hus, still in the sidebar, set a password under **Einstellungen > Konto**. With it, you sign in at the public address. It is the same account in both places.

For `origin`, only the scheme (`http` or `https`), host, and port count. Anything after them is ignored, so you can paste the address from your browser. The address of the sidebar does not work, because it belongs to Home Assistant. The app ignores an address it cannot use, and says so in the log.

A passkey belongs to the address at which you created it. The page in the sidebar keeps working.

Hus controls your home. Do not make it available on the open internet, a VPN is enough.

### Wall tablet

Set up direct access as described above. Use a separate browser on the tablet where nobody else is signed in. Anyone at the screen can use the account.

1. On your phone, open **Einstellungen > Bildschirme > Bildschirm verbinden** with the role **Alles**.
2. On the tablet, open the address shown on your phone. It ends in `/anmelden/bildschirm`. Leave the page open.
3. Enter the eight digits on your phone within five minutes, name the screen and confirm. The tablet opens the wall view at `/wand`. Keep using the same browser.

Choose a view and night hours for each screen under **Einstellungen > Bildschirme**. A new screen only shows information. In **Lichtplan** and **Wohnzimmer**, you can allow anyone at the screen to operate specific lights and blinds. Choose separately who appears under **Unterwegs**.

If the tablet loses its session, remove its account under **Einstellungen > Personen** and pair it again. To use a password instead, turn on **Einstellungen > Technik > Mit Passwort** and choose **Bildschirm an der Wand** under **Einstellungen > Personen**. The invitation works once and expires after seven days.

### Notifications

Hus sends one when the dishwasher, the washing machine, or the dryer is done, and when a door or window opens while nobody is at home. You add a machine under **Einstellungen > Konto > Maschine hinzufügen**. Hus goes by a plug that measures its power, or by what the machine itself tells Home Assistant. For doors and windows, Home Assistant has to know where the persons are.

Everyone turns them on for each of their devices, at the public address under **Einstellungen > Konto**. An iPhone or iPad only offers that in the app on the home screen. The keys for it are created on the first start, there is nothing to set up.

### OpenID Connect

If you sign in with Authentik, Keycloak, or another provider elsewhere, Hus can do that too. Once `origin` is set, enter the provider under **Einstellungen > Technik > Über einen Anbieter**. Hus shows the redirect address to register there, and asks the provider before it saves anything.

## Options

Home Assistant hides options without a value until you turn on **Show unused optional configuration options**.

| Option | Default | |
|---|---|---|
| `household_name` | | Stands behind Hus in Home Assistant, such as **Hus (Beach house)**, and in the entity IDs if you set up the integration afterwards. You only need it for more than one Hus |
| `ha_ingress_registration` | `all` | `all`: everyone with a Home Assistant account who may control something there. `invited`: only the first person, everyone else has to be let in under **Einstellungen > Personen** |
| `ha_ingress_role` | `everything` | What new people may do. `child`: lights, covers, and scenes |
| `app_pictures` | `false` | Shows the pictures of the apps on an Apple TV in the remote. Hus gets them from Apple (`itunes.apple.com`, `apps.apple.com`, `mzstatic.com`), keeps them, and looks for new ones once a month, or every day for an app that has none. Apple learns which apps it is about, and the country you have set in Home Assistant. Without this, the remote shows their names. The pictures belong to the publishers of the apps |
| `origin` | | Public address for direct access, for example `https://hus.example.com` |
| `vapid_subject` | | Contact for Apple, Google, and Mozilla, who deliver the notifications: an email address or an https address. Without it, they get `https://github.com/bryggers/hus` |
| `victoriametrics_url` | | Address of your VictoriaMetrics, if Home Assistant writes to it with the InfluxDB integration. If it asks for a password: `http://name:password@192.168.1.20:8428`, with special characters in it encoded, such as `#` as `%23` and `/` as `%2F`. Power curves and earlier runs of the washing machine then come from there. Without it, Hus reads them from Home Assistant, which keeps ten days |
| `install_integration` | `true` | Copies the integration to `/config/custom_components/hus` if it is missing or older |
| `log_level` | `info` | |

Some things have no option on purpose:

- **Home Assistant:** The connection comes from the Supervisor.
- **Time zone:** It is the one of Home Assistant. If you change it there, restart the app.
- **OpenID Connect and passwords:** You find both in Hus under **Einstellungen > Technik**.
- **What Hus may switch:** You find this there as well. You can turn off opening, the heating, cameras and switches, and the TV, for everybody. Lights, covers, and scenes always work, and so do closing and locking.

These need [Hus on a server of your own](https://github.com/bryggers/hus/blob/main/docs/installation.md) (in German):

- Only looking, with nothing to switch at all.
- A screen on the wall (`/wand`) that signs in by itself.
- Care from [Pleje](https://github.com/bryggers/pleje) for only one group of your OpenID provider. Here, every adult sees it.
- Certificates from an authority of your own, for example at your OpenID provider.
- Sending metrics to another server. Prometheus can read the numbers here as well: at the public address under `/metrics`, with a key from **Einstellungen > Technik**.

If you changed something in `/config/custom_components/hus`, back it up and turn off `install_integration` before you start the app. It replaces an older version of the integration, including your changes. A folder it cannot identify stays as it is.

## Backup

Leave Hus running and select **Hus** under apps when you create a backup in Home Assistant. The running app writes a consistent copy of its database. When you restore the backup, Hus loads that copy on the next start and keeps the original database until it has started once more.

If Hus was stopped, the backup contains the database files but no dump. Start the app after restoring it. Hus recognizes the restore because Home Assistant leaves one of two marker files out of the backup. Older backups made while Hus was stopped have neither marker. **Restoring one of those can bring back signed-out devices, cancelled invitations, and password reset links.** Use a backup made while Hus was running if you have one.

After a restore from a running app or a stopped app with the marker, everybody signs in again at the public address. Open invitations and password reset links no longer work. The sidebar works as before. People, passwords, passkeys, and keys are those from the backup again. Remove anyone you have removed since. If a device was lost, reset its owner's passkeys again under **Einstellungen > Personen**. That also ends its notifications.

Before you [move Hus to Docker](https://github.com/bryggers/hus/blob/main/docs/installation.md#von-der-app-in-home-assistant-nach-docker) (in German), download the decrypted backup. Open the file ending in `_hus.tar.gz` inside it and check for `data/backup/hus.dump`. If it is missing, make a new backup with Hus running and selected. From Docker into the app, only rooms, names, and routines go along, as a file under **Einstellungen > Technik**.

## Troubleshooting

- **A room or device is missing:** Hus shows areas with at least one device it can use. Open **Einstellungen** and pick the room, switches and scripts are hidden there at first.
- **The integration is not discovered:** Restart Home Assistant once after the first start of the app. The log of the app says whether the integration was copied. If the log says that discovery failed, restart the app as well.
- **Someone sees "Noch kein Zugang":** Let the person in under **Einstellungen > Personen**. People who may only watch in Home Assistant cannot use Hus.
- **Hus says that Face ID does not work ("Hier geht kein ..."):** Open Hus directly over HTTPS.
- **The device with your passkey is gone:** Somebody else resets it under **Einstellungen > Personen**. If you are on your own, invite yourself a second account from the sidebar, and do it with that one.
- **The app does not start after a power failure:** On a slow SD card, its database can need several minutes to recover. The app waits up to ten.
- **The app does not start after a restore:** The log says "The backup could not be loaded". Restore another backup of the app.

Hus itself is in German.
