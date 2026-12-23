# Hus

Hus shows your home as a floor plan. A room glows while its lights are on, whatever stands open is drawn open, and below is what needs doing, with the button for it. This app runs Hus together with its own PostgreSQL database.

## Getting started

1. Install and start the app.
2. Open **Hus** in the sidebar. You are signed in with your Home Assistant account, and Hus already knows your rooms and devices. Whoever opens it first gets the first account.
3. If something is missing, assign the device to an area in Home Assistant, and the area to a floor. Hus notices this by itself.

Names, hidden devices, and which door belongs to which cover are set under **Einstellungen > Räume und Geräte**.

To use Hus in automations and with Assist, also set up the integration:

1. Restart Home Assistant once. The app has copied the integration into your configuration folder, and Home Assistant finds it with the next start.
2. Go to **Settings > Devices & services**. **Hus** is listed as discovered, and you only have to confirm it.

If you manage the integration with the Marketplace, turn off `install_integration` before that.

## Routines

A script in Home Assistant can stop halfway without anyone noticing. As a routine, Hus looks at the real states afterwards and says what did not work, for example that the garage door is still open. It does so no matter who started the script.

Create one under **Einstellungen > Abläufe**: choose the script or scene, and add what should be true afterwards.

## Locks and garage doors

Hus closes and locks with a tap. To unlock a door or open the garage, it asks for Face ID, Touch ID, or another passkey, and the same goes for scenes and groups that contain a lock, a gate, or an alarm panel. Browsers only offer passkeys over HTTPS, and apps such as the one for Home Assistant often do not offer them at all. In that case, open Hus directly, see below.

Hus does not know what a script or a switch does. If one of them opens a door, turn on **Nur mit Face ID** (only with Face ID) for it under **Einstellungen > Räume und Geräte**.

If you do not want Hus to open anything, turn it off under **Einstellungen > Home Assistant**.

Everything else that can open a door in Home Assistant still does so without Hus.

## Direct access

Without an open port, Hus is only reachable through Home Assistant. You need direct access for

- unlocking and opening with Face ID,
- the app on the home screen of an iPhone or iPad,
- invitation links for people without a Home Assistant account.

1. Under **Configuration > Network**, assign a host port to `3000/tcp`.
2. Put a reverse proxy with HTTPS in front of it.
3. Enter the public address as `origin`, and restart the app.
4. In Hus, still in the sidebar, set a password for your account under **Einstellungen**. With it, you sign in at the public address, and there you can also set up OpenID Connect under **Anmeldung**.

A passkey belongs to the address at which you created it. The page in the sidebar keeps working.

Hus controls your home. Do not make it available on the open internet, a VPN is enough.

## Options

| Option | Default | |
|---|---|---|
| `household_name` | | Shown in Home Assistant |
| `ha_ingress_registration` | `all` | `all`: everyone with a Home Assistant account who may control something there. `invited`: only the first person, everyone else has to be let in under **Einstellungen > Personen** |
| `ha_ingress_role` | `everything` | What new people may do. `child`: lights, covers, and scenes |
| `origin` | | Public address for direct access, for example `https://hus.example.com` |
| `install_integration` | `true` | Copies the integration to `/config/custom_components/hus` if it is missing or older |
| `log_level` | `info` | |

## Backup

The app is part of every Home Assistant backup. Before each one, it writes a consistent copy of its database, and after a restore it loads that copy on the next start. The database it replaces is kept until the app has started once more. If a backup breaks off halfway, the copy stays behind, but the app notices that it is outdated and leaves the database alone.

## Troubleshooting

- **A room or device is missing:** Hus shows areas with at least one device it can use. Look under **Einstellungen > Räume und Geräte**, switches and scripts are hidden there at first.
- **The integration is not discovered:** Restart Home Assistant once after the first start of the app. The log of the app says whether the integration was copied.
- **Someone sees "Noch kein Zugang":** Let the person in under **Einstellungen > Personen**. People who may only watch in Home Assistant cannot use Hus.
- **"Hier geht kein Face ID":** Open Hus directly over HTTPS.
- **The device with your passkey is gone:** Somebody else resets it under **Einstellungen > Personen**. If you are on your own, invite yourself a second account from the sidebar, and do it with that one.
- **The app does not start after a restore:** The log says "The backup could not be loaded". Restore another backup of the app.

Hus itself is in German.
