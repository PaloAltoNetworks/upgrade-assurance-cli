# upgrade-assurance-cli: Prepare, Verify and Back Up PAN-OS Upgrades

<p align="center">
<img src="https://badge.fury.io/py/upgrade-assurance-cli.svg" alt="PyPI package"/>
<img src="https://github.com/PaloAltoNetworks/upgrade-assurance-cli/actions/workflows/ci.yaml/badge.svg" alt="Tests"/>
<img src="https://img.shields.io/pypi/pyversions/upgrade-assurance-cli" alt="Supported Python versions"/>
<img src="https://img.shields.io/github/license/paloaltonetworks/upgrade-assurance-cli" alt="License"/>
</p>

`upgrade-assurance-cli` prepares PAN-OS firewalls and Panorama for an upgrade, proves they came back healthy afterward,
and keeps everything it collects along the way. It is built on
[PAN-OS Upgrade Assurance](https://github.com/PaloAltoNetworks/pan-os-upgrade-assurance), the library of checks maintained
by Palo Alto Networks Professional Services, and it applies just as well to any other change on PAN-OS.

* **Readiness checks** of device state, resources, licenses, certificates, cloud connections and backups, each with a
  priority and advice on what to do.
* **Backups** of configurations, device states and tech support files.
* **Snapshots and the post-upgrade check**, which compares the routes, sessions, interfaces and more after the upgrade
  with those before. A Panorama's snapshot holds its managed firewalls, log collectors, HA state and licenses.
* **Capacity reports** that compare what each firewall uses with what its model supports, including CPU and memory over
  the last 3 days, read from tech support files. For a Panorama, the report shows its management plane CPU and memory.
* **Run commands** to run CLI commands on many devices at once and get one report of what each returned.
* **Maintenance windows** and a page per device that track each device through the upgrade.

Everything runs on your own computer, in a web interface, an interactive terminal menu or on the command line, and
talks to your devices only through their XML API. The web interface also tells you when a newer
release exists (see [Security and data](docs/security-and-data.md) to turn this off).

## Installation

Python 3.12 or later is required. We recommend installing with [pipx](https://pipx.pypa.io/stable/), which makes the
`assurance-cli` command available:

```shell
pipx install upgrade-assurance-cli
```

To install the latest changes from this repository before they are released:

```shell
pipx install git+https://github.com/PaloAltoNetworks/upgrade-assurance-cli.git
```

## Quick start

Open the web interface. It prints a link and opens it in your browser:

```shell
assurance-cli web
```

To look around first with sample devices, without contacting anything real:

```shell
assurance-cli web --demo
```

The same tasks on the command line:

```shell
assurance-cli connectivity fw1.example.com                         # check the login and read the device's details
assurance-cli readiness fw1.example.com --target-version 11.1.4    # readiness checks
assurance-cli backup fw1.example.com --export-type device-state    # back up the device state
assurance-cli snapshot fw1.example.com                             # snapshot before the upgrade
assurance-cli capacity fw1.example.com                             # capacity report
assurance-cli commands fw1.example.com -c "show system info"       # run CLI commands
```

To work on many devices at once, list them in an [inventory](docs/inventory.md) and name a batch instead of an address.

## Documentation

The full documentation is in [docs/](docs/README.md):

| Guide | What it covers |
|---|---|
| [Getting started](docs/getting-started.md) | Install, open the web interface, add devices, run your first checks |
| [The web interface](docs/web-interface.md) | Every page and how a run works |
| [The inventory](docs/inventory.md) | Devices, batches, logins and HA states |
| [Command line reference](docs/command-line.md) | Every command and option |
| [The configuration file](docs/configuration-file.md) | Choosing checks, snapshot items and comparison settings in YAML |
| [Maintenance windows and the device page](docs/device-and-fleet.md) | Organizing and tracking an upgrade |
| [Readiness checks](docs/readiness-checks.md) | Every check, its priority and advice |
| [Snapshots and the post-upgrade check](docs/snapshots.md) | What is recorded and compared |
| [The capacity report](docs/capacity-data-sources.md) | How every figure is read and counted |
| [Platform capacity limits](docs/capacity-platform-limits.md) | The model limits and how to adjust them |
| [Run commands](docs/run-commands.md) | CLI commands on many devices, one report |
| [Importing devices from a CSV file](docs/importing-devices.md) | Adding many devices at once |
| [Security and data](docs/security-and-data.md) | What is stored, where, and how the web interface is protected |
| [Troubleshooting](docs/troubleshooting.md) | Common messages and what to do |

## Security

The tool never enters configuration mode on your devices. Run commands accepts operational commands; those other than
show, such as request or clear, can change a device, so check them before you run them. The web interface listens on
your computer only and requires a random access token. Backups, tech support files and the inventory
contain your configuration and possibly logins: keep them private and out of version control.
See [Security and data](docs/security-and-data.md).

## License

See [LICENSE](LICENSE).
