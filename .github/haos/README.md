# Check the published app on Home Assistant OS

Select **Actions → Home Assistant OS → Run workflow**. A manual run needs
no secrets or external Home Assistant instance.

The Ubuntu runner boots the official amd64 OVA disk with UEFI and KVM.
The workflow pins the disk version and SHA-256. Home Assistant OS downloads
Core and Supervisor during first boot. The Supervisor installs the app
version advertised by the public repository, so the result follows
what a new user can install today. The log records the versions. Changing
branches selects the test code only.

The probe creates a temporary owner, finishes onboarding, adds the
repository through the app store, installs the app and starts it with
default options. It requests an Ingress session and follows the app's
redirect within that session. The response must be **Jetzt**, the first
page of Hus, with the test owner signed in and Hus connected to Core
through the Supervisor.

Only the runner can reach the forwarded port. The job discards the VM
and keeps no guest logs, screenshots or disk images. A successful run
covers the server-rendered page. It does not exercise browser interactions
or the separate Home Assistant integration.
