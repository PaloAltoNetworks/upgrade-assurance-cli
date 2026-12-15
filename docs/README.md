# Upgrade Assurance documentation

Upgrade Assurance prepares PAN-OS firewalls and Panorama for an upgrade, proves they came back healthy afterward, and
keeps everything it collects along the way: backups, tech support files, check results, snapshots and reports. It runs
on your own computer, in a browser or on the command line, and talks to your devices only through their XML API. The web interface also tells you when a newer release exists (see
[Security and data](security-and-data.md) to turn this off).

## Start here

| Guide | What it covers |
|---|---|
| [Getting started](getting-started.md) | Install the tool, open the web interface, add your first devices and run your first checks |
| [The web interface](web-interface.md) | Every page of the web interface and how a run works: progress, stopping, running again |
| [The inventory](inventory.md) | The inventory file: devices, batches, logins and HA states |
| [Command line reference](command-line.md) | Every command and option, with examples |
| [The configuration file](configuration-file.md) | Choosing checks, snapshot items and comparison settings in a YAML file |

## Preparing and verifying an upgrade

| Guide | What it covers |
|---|---|
| [Maintenance windows and the device page](device-and-fleet.md) | Grouping the devices of an upgrade slot, the eight-step upgrade workflow, accepting findings |
| [Readiness checks](readiness-checks.md) | Every check, its priority, what it looks at and what to do when it does not pass |
| [Snapshots and the post-upgrade check](snapshots.md) | What a snapshot records and how the post-upgrade check compares it |
| [The capacity report](capacity-data-sources.md) | How each figure of the capacity report is read and counted, including CPU and memory |
| [Platform capacity limits](capacity-platform-limits.md) | Where the published model limits come from and how to adjust them |
| [Run commands](run-commands.md) | Running CLI commands on many devices and getting one report of what each returned |

## Managing devices and data

| Guide | What it covers |
|---|---|
| [Importing devices from a CSV file](importing-devices.md) | Adding many firewalls and Panoramas at once from a spreadsheet |
| [Security and data](security-and-data.md) | What the tool stores, where, and how the web interface is protected |
| [Troubleshooting](troubleshooting.md) | Common messages and how to resolve them |
