# Command line reference

Every task of the tool is a command of `assurance-cli`. The web interface shows the equivalent command for every run, so a
task set up in the browser can be copied into a script.

```shell
assurance-cli --help             # every command
assurance-cli <command> --help   # the options of one command
assurance-cli                    # with no command: the interactive menu
```

## Options most commands share

| Option | Meaning |
|---|---|
| `DEVICE...` | The devices to work on: an address or name, a batch of the inventory, or a text file with one device per line. They can be combined. |
| `--inventory PATH` | The inventory file. Defaults to `UA_INVENTORY`, or `inventory.yaml` in the current folder for the web interface and the menu. See [The inventory](inventory.md) |
| `--username`, `--password` | The login for devices that have none in the inventory. Defaults to `UA_USERNAME` and `UA_PASSWORD`; asked for when missing |
| `--ha STATE` | Only devices in this HA state, as found by the last connectivity check. Repeatable: `active`, `passive`, `standalone`, `attention`, `unknown` |

Every device of a command runs at the same time. A live panel shows each device's progress; when the output is not a
terminal (a pipe or a CI job), plain log lines are printed instead. Press Ctrl-C once to stop each device at its next step,
twice to quit at once. A command exits with a non-zero status when any device failed.

## web

Opens the web interface. See [The web interface](web-interface.md).

```shell
assurance-cli web
assurance-cli web --demo                 # sample devices, nothing real is contacted
assurance-cli web --no-browser --port 8800
```

| Option | Default | Meaning |
|---|---|---|
| `--host` | `127.0.0.1` | The address to listen on. Only this computer is allowed unless `--allow-remote` is given |
| `--port` | `8765` | The port. The next free port is used if it is busy |
| `--no-browser` | | Print the link without opening a browser |
| `--demo` | | Use sample devices and a temporary inventory |
| `--allow-remote` | | Allow listening beyond this computer. The traffic is not encrypted: prefer an SSH tunnel |
| `--backup-path`, `--store-path`, `--snapshot-path`, `--report-path` | `backups`, `store`, `snapshots`, `reports` | Where exports, results, snapshots and reports are saved |

## menu

Opens the interactive menu in the terminal: discover firewalls, export files, run checks, take snapshots. It is also
what `assurance-cli` opens with no command.

## connectivity

Logs in to each device and reads its hostname, serial number, model, PAN-OS version and HA state. Hostnames, serial
numbers and models are written into the inventory (blanks filled in, changes replaced) and the HA state is remembered for
`--ha`.

```shell
assurance-cli connectivity datacenter-east --inventory inventory.yaml
```

## backup

Exports a configuration, a device state or a tech support file from each device into a folder per kind under
`--backup-path`.

```shell
assurance-cli backup datacenter-east --inventory inventory.yaml                              # running configuration
assurance-cli backup datacenter-east --inventory inventory.yaml --export-type device-state
assurance-cli backup datacenter-east --inventory inventory.yaml --export-type tech-support
```

| Option | Default | Meaning |
|---|---|---|
| `--export-type` | `configuration` | `configuration`, `device-state` or `tech-support` |
| `--backup-path` | `backups` | The folder for the exports |
| `--tech-support-generation-timeout` | `900` (15 minutes) | The longest, in seconds, to wait for each firewall to build its tech support file |
| `--tech-support-generation-check-interval` | `10` | How often, in seconds, to ask whether the file is ready |

## readiness

Runs the readiness checks on each device and saves the results. See [Readiness checks](readiness-checks.md).

```shell
assurance-cli readiness datacenter-east --inventory inventory.yaml --target-version 11.1.4
assurance-cli readiness datacenter-east --inventory inventory.yaml --profile "Datacenter upgrade"
```

| Option | Default | Meaning |
|---|---|---|
| `--target-version` | | The PAN-OS version you plan to install, such as `11.1.4`. Enables the image and minimum content checks and makes the disk space check exact |
| `--profile` | | A saved choice of checks, settings and target version, made on the web page's readiness page |
| `--config-path` | | A YAML file with the checks to run. See [The configuration file](configuration-file.md) |
| `--result-store-path` | `store` | Where the results are saved |
| `--backup-path` | `backups` | Where the recent backup check looks for exports |

## report

Reads the saved results and prints a summary.

```shell
assurance-cli report
assurance-cli report --device 10.1.1.5
```

## snapshot

Takes an operational snapshot of each firewall: routes, ARP table, sessions, licenses and more. See
[Snapshots and the post-upgrade check](snapshots.md).

```shell
assurance-cli snapshot datacenter-east --inventory inventory.yaml
```

| Option | Default | Meaning |
|---|---|---|
| `--snapshot-store-path` | `snapshots` | Where the snapshots are saved |
| `--config-path` | | A YAML file with the items to take and how to compare them. See [The configuration file](configuration-file.md) |

## compare-snapshots

Compares two snapshots, saves the comparison and prints it.

```shell
assurance-cli compare-snapshots snapshots/snapshot_10.1.1.5_1700000000.json snapshots/snapshot_10.1.1.5_1700090000.json
```

## capacity

Compares what each firewall uses with what its model supports, from tech support files, and writes one HTML report. See
[The capacity report](capacity-data-sources.md).

```shell
assurance-cli capacity datacenter-east --inventory inventory.yaml        # export a tech support file from each, then analyze
assurance-cli capacity --from-tsf backups/tech-support-files              # files exported earlier: the newest of each firewall
assurance-cli capacity 10.1.1.5 --from-tsf some_file.tgz                  # both
```

| Option | Default | Meaning |
|---|---|---|
| `--from-tsf` | | A tech support file exported earlier, or a folder of them (the newest of each firewall is used). Repeatable |
| `--backup-path` | `backups` | Where the new tech support files are saved |
| `--tech-support-generation-timeout` | `900` | The longest, in seconds, to wait for each firewall to build its tech support file |
| `--warning`, `--critical` | `70`, `90` | The percentages of a limit at which a row becomes a warning and critical |
| `--window`, `--stat` | | Judge throughput, sessions and connections per second over a time frame (`hour`, `day`, `week`, `month`, `all`) on the `average` or the `peak`, instead of the moment the file was taken |
| `--store-path`, `--report-path` | `store`, `reports` | Where each result and the report are saved |

## capacity-limits

Shows the published capacity limits of a firewall model, or updates them. See
[Platform capacity limits](capacity-platform-limits.md).

```shell
assurance-cli capacity-limits PA-440
assurance-cli capacity-limits --update
```

## commands

Runs operational commands on firewalls and Panoramas and writes one HTML report of what each returned. See
[Run commands](run-commands.md).

```shell
assurance-cli commands datacenter-east --inventory inventory.yaml -c "show system info" -c 'show interface "ethernet1/1"'
```

| Option | Default | Meaning |
|---|---|---|
| `-c`, `--command` | | An operational command. Repeat for more, up to 20 |
| `--store-path`, `--report-path` | `store`, `reports` | Where each device's output and the report are saved |

## validate-inventory

Checks an inventory file without connecting to anything, and lists every device with its hostname and login (never the
password).

```shell
assurance-cli validate-inventory inventory.yaml
```

## show-configuration

Prints the checks, snapshot items and comparison settings as they will be run, with the tool's defaults or those of
`--config-path`. Use it as the starting point for [your own configuration file](configuration-file.md).

## version

Prints the version of the tool.

## Environment variables

| Variable | Meaning |
|---|---|
| `UA_INVENTORY` | The inventory file to use |
| `UA_USERNAME`, `UA_PASSWORD` | The login for devices without one in the inventory |

## Where files are saved

| Folder | What it holds |
|---|---|
| `backups/` | Exports: `tech-support-files/`, `device-states/` and `configurations/` |
| `snapshots/` | Snapshots |
| `store/` | Readiness, post-upgrade, capacity and command results, as JSON |
| `reports/` | Capacity and command output reports, as HTML |

### File names

Every file the tool saves is named the same way, so files sort by type and read the same everywhere:

```
<type>_<hostname>_<address>_<model>_<serial>_<time>.<extension>
configuration_east-fw-01_10.20.1.11_PA-3220_007900000010001_20261211T153524Z.xml
```

| Part | What it is |
|---|---|
| type | `tech-support`, `device-state`, `configuration`, `snapshot`, `post-upgrade`, `readiness`, `readiness-report`, `capacity`, `capacity-report` or `command-output` |
| hostname, address, model, serial | Who the file is about. Anything not known is written as `-`. The tool fills in what the inventory does not say once it has connected to the device |
| time | When the file was made, in UTC (`YYYYMMDDTHHMMSSZ`), so a name means the same in every time zone |

Characters other than letters, digits, dots and hyphens are replaced by a hyphen (an IPv6 address `fe80::1` is written
`fe80-1`). Files made by earlier versions (`<type>_<address>[_<serial>]_<time>`) are still found and read. A report for
several devices is named `<type>_<number>-devices_<time>`, and a downloaded report for a window after the window.
