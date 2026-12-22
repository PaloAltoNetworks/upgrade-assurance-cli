# Getting started

This guide takes you from installation to your first readiness check in a few minutes.

## Requirements

* Python 3.12 or later on the computer that runs the tool (Windows, macOS or Linux).
* Network access from that computer to the management interface of each firewall, or to the Panorama that manages it
  (HTTPS, port 443).
* An administrator account on the devices. Read-only access is enough for everything except exporting tech support
  files, device states and configurations, which need the corresponding export permissions.

## Install

The recommended way to install is with [pipx](https://pipx.pypa.io/stable/), which puts the `assurance-cli` command on
your path in its own environment:

```shell
pipx install upgrade-assurance-cli
```

To install a specific branch of the source repository instead:

```shell
pipx install git+https://github.com/PaloAltoNetworks/upgrade-assurance-cli.git@<branch_name>
```

If the `assurance-cli` command is not found after the first installation, your terminal does not know pipx's folder yet.
Run this once, then close the terminal and open a new one:

```shell
pipx ensurepath
```

On Windows, if `pipx` itself is not found, run `py -m pipx ensurepath` instead. On every system the change only applies
to terminals opened afterwards.

Check the installation:

```shell
assurance-cli version
```

To move to the latest release later:

```shell
pipx upgrade upgrade-assurance-cli
```

Your inventory and the files the tool saved are not touched.

## Open the web interface

```shell
assurance-cli web
```

The command prints a link and opens it in your browser. The link carries a one-time access token: keep it private, and
use the link exactly as printed. The interface runs only on this computer and stops when you press Ctrl-C.

To look around first without touching real devices, start it in demo mode. It uses sample firewalls, a temporary
inventory, and simulated runs:

```shell
assurance-cli web --demo
```

Demo mode also comes with two maintenance windows already under way, one for a group of firewalls of different models
and HA states and one for Panoramas, with backups, snapshots and results at different stages. Open the **Maintenance
windows** page to see the progress bars, the routes, BGP peers and sessions before and after an upgrade, and a few
devices that need attention. Runs started in the demo take a few seconds and move the windows forward. The windows
exist only in demo mode.

## Add your devices

The tool keeps your devices in an inventory file, `inventory.yaml`, in the folder where you start it. If there is none,
an empty one is created (readable by you only, and ignored by git). On the **Inventory** page you can fill it in three
ways:

1. **Discover firewalls** reads the firewalls a Panorama manages, with their hostname, address, serial number, model,
   version and HA state. Choose the ones to add and the batch they go into. Add the Panorama first with
   **Add Panorama**.
2. **Import from CSV** adds many firewalls and Panoramas at once from a spreadsheet. See
   [Importing devices from a CSV file](importing-devices.md).
3. **Edit the file** directly. See [The inventory](inventory.md) for its format.

Devices are organized in **batches**, named groups such as a site or an HA pair, which you can run a task on in one
step.

## Check that the tool can reach them

Open **Connectivity**, choose your devices and start. The tool logs in to each one and reads its hostname, serial number,
model, PAN-OS version and HA state. It fills in what the inventory lacks and remembers the HA state, so that later runs
can be limited to, for example, the passive firewalls. A device it cannot reach or log in to is reported with the reason.

## Run your first readiness check

Open **Readiness checks**, choose your devices, and enter the PAN-OS version you plan to install as the **Target
version** (for example `11.1.4`). The target version makes the disk space and image checks meaningful and adds the
minimum content release check. Start the run.

Each device ends **Ready**, **Review** or **Not ready**, with every failed check listed by priority and the advice for
putting it right. See [Readiness checks](readiness-checks.md).

## Plan an upgrade

For a real upgrade, create a **maintenance window**: a named group of the devices you upgrade in one slot. Its page
walks you through the eight steps of an upgrade, from the first backup to the post-upgrade comparison, and shows what
each device still needs. See [Maintenance windows and the device page](device-and-fleet.md).

## Prefer the command line?

Every task is also a command, and every page of the web interface shows the equivalent command line. For example:

```shell
assurance-cli readiness my_batch --inventory inventory.yaml --target-version 11.1.4
```

See the [Command line reference](command-line.md). Running `assurance-cli` with no arguments opens an interactive menu in
the terminal.
