# Security and data

Upgrade Assurance runs entirely on your own computer. It talks to your firewalls and Panoramas through their XML API over
HTTPS. Apart from that it contacts only:

* the Palo Alto Networks product pages, when you ask it to update the published capacity limits;
* PyPI, the public package index, when the web interface is open, to tell you whether a newer release exists. It is one
  plain request for the public page of this package, asked at most once a day, and it sends nothing about you, your
  devices or your inventory. If PyPI cannot be reached, nothing is shown. To turn it off, start the web interface with
  `--no-update-check` or set the environment variable `UA_NO_UPDATE_CHECK`.

## What the tool does on your devices

* **Readiness checks, snapshots and the connectivity check** only read information from the device.
* **Run commands** and the **Command output** readiness check run the operational commands you enter. Show commands
  only read; other commands, such as `request` or `clear`, can change a device, so check them before you run them.
  Configuration mode cannot be used.
* **Exports** ask the device to produce a configuration, a device state or a tech support file and download it. Building a
  tech support file uses the device's management plane for several minutes.
* The tool never enters configuration mode, so it never changes a device's configuration.

Management interfaces commonly use self-signed certificates, so the tool does not verify the device's certificate when it
downloads an export. Run the tool from a trusted network.

## What the tool stores

Everything is kept in the folder where you run the tool:

| Location | What it holds |
|---|---|
| `inventory.yaml` | Your devices, batches and, if you choose, their logins. Created readable by you only |
| `inventory.yaml.bak` | The previous version of the inventory, kept before every change the tool makes |
| `inventory.state.json` | What the connectivity check learned: HA state, PAN-OS version |
| `maintenance-windows.json` | Your maintenance windows and their progress |
| `device-restarts.json` | When the upgrade workflow of a device was restarted |
| `readiness-profiles.json` | Saved choices of readiness checks |
| `backups/` | Tech support files, device states and configurations |
| `snapshots/` | Snapshots |
| `store/` | Results of readiness checks, post-upgrade comparisons, capacity analyses and command runs |
| `reports/` | Capacity and command output reports |
| `logs/` | A log for each device (`<device>.log`), useful when contacting support |

Device states, configurations and tech support files contain your full configuration. Treat them, and the inventory,
as confidential: keep them out of version control and shared folders. The repository's `.gitignore` already leaves them
out.

## Logins

* A login can be saved in the inventory, read from an environment variable named in the inventory (`password_env`), or
  typed when you run a task.
* A login typed in the web interface or at a prompt is used for that run only. It is never written to disk and never sent
  back by the server.
* Passwords are never shown: not in the web interface, not in `validate-inventory`, not in results or reports.

## The web interface

The web interface handles device logins, so it is strict by default:

* It listens on this computer only (`127.0.0.1`), and refuses to listen elsewhere unless started with `--allow-remote`.
* Every request needs a random access token. The printed link carries it, and a new one is made each time the interface
  starts. Keep the link private.
* Requests meant for another website or host name are refused, which also protects against attacks from other pages open
  in your browser.
* The page itself loads nothing from the internet.
* Only files the tool saved can be downloaded through it.

To use it on another computer, keep it local there and reach it through an SSH tunnel; see
[The web interface](web-interface.md#running-the-interface-on-another-computer).
