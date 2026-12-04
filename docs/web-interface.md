# The web interface

Start the web interface with `assurance-cli web`. It opens in your browser and offers every feature of the tool, with
live progress while a task runs. Every page that starts a task also shows the equivalent command line, so anything you do
in the browser can be repeated in a script.

## The menu

| Section | Page | What it is for |
|---|---|---|
| | **Home** | The tasks at a glance, and what to do next |
| Upgrade | **Maintenance windows** | Group the devices of one upgrade slot and work through the upgrade steps together. See [Maintenance windows and the device page](device-and-fleet.md) |
| Inventory | **Inventory** | The devices and batches of the inventory, their logins, HA state and details |
| | **Discover firewalls** | Read the firewalls a Panorama manages and add them to the inventory |
| | **Connectivity** | Log in to devices and read their hostname, model, version and HA state |
| Collect | **Tech support files** | Export a tech support file from each device |
| | **Device states** | Export the device state of each firewall: the complete backup you would restore from |
| | **Configurations** | Export the running configuration of each device as XML |
| | **Run commands** | Run CLI commands on devices and get one report of what each returned. See [Run commands](run-commands.md) |
| Verify upgrades | **Capacity** | Compare what each firewall uses with what its model supports. See [The capacity report](capacity-data-sources.md) |
| | **Readiness checks** | Check that devices are ready to upgrade. See [Readiness checks](readiness-checks.md) |
| | **Snapshot baseline** | Record the running state of each firewall before the upgrade. See [Snapshots](snapshots.md) |
| | **Post-upgrade check** | Take a new snapshot and compare it with the one before. See [Snapshots](snapshots.md) |
| Review | **Results** | Every readiness, post-upgrade and capacity result, by device |
| | **Files** | Every file the tool has saved, ready to download |

Every device name in the interface is a link to its **device page**, which brings together everything known about that
device and lets you run any task on it directly.

## The inventory

The **Inventory** page lists the batches of firewalls and of Panoramas, and the devices in each, with their address,
hostname, serial number, model, PAN-OS version, HA state and whether a login is saved. Sections start collapsed; open the
ones you need. From this page you can:

* **Discover firewalls** from a Panorama, **Add Panorama**, or **Import from CSV**.
* **Check connectivity** for a batch, and **Edit batch** to rename it, change its login, or add and remove devices.
* Open a device's details to see or change its login and identity.

Problems found in the inventory, such as a device with no login or a password variable that is not set, are listed at
the top. HA pairs are shown in matching colors.

## Running a task

Every task page follows the same steps.

1. **Which devices?** Pick whole batches, individual devices, or type addresses. You can combine them. To work on only
   some HA states, for example the passive firewalls first, use **Only devices in this HA state**. The HA state comes from
   the last connectivity check.
2. **Logins.** Only shown when some devices have no saved login. Choose one login for all of them, one per batch, or one
   per device. A login typed here is used for this run only: it is never saved or sent back by the server.
3. **Options.** The settings of the task, when it has any: the time each firewall may take to build a tech support file,
   the readiness checks and target version, the snapshot items, the capacity thresholds, or the commands to run.

The panel on the right summarizes the run and shows the equivalent command line. **Start** runs the task on every
selected device at the same time. Only one task runs at a time.

## Following a run

The run page shows an overall progress bar and a line for each device with its current step. While it runs you can:

* **Stop** a single device (or **Skip** one that has not started), or stop the whole run with the **Stop** button at
  the top, which asks you to click again to confirm. A device stops at its next step.
* Leave the page. The run continues, and the page shows it again when you come back.

When it ends, each device shows its result. From there you can:

* Run the devices that did not finish again, with more time for a tech support file that ran out of time.
* **Change and run again**, to open the form with the same choices filled in.
* **Start fresh**, or open the report or the results, where the task produces them.

## Results

The **Results** page lists every readiness, post-upgrade and capacity result, newest first. Filter by kind, device or
address, and select several to remove them together. Opening a result shows its details in a panel on the right: for
readiness, every check with its outcome, reason and advice, with CSV and PDF exports; for a post-upgrade comparison, each
item with what was missing, added or changed; for capacity, every figure against its limit.

## Files

The **Files** page lists everything the tool has saved, by kind: tech support files, device states, configurations,
snapshots and reports. Each file can be downloaded. Only files the tool saved can be downloaded through the page.

## Appearance

The button at the top switches between the light and dark themes. The choice is remembered by your browser.

## Running the interface on another computer

The interface listens on this computer only. To use it on a jump host or server, keep it local there and reach it through
an SSH tunnel:

```shell
# on your computer
ssh -L 8765:127.0.0.1:8765 user@jump-host
# on the jump host
assurance-cli web --no-browser
# then open the printed link on your computer
```

`--allow-remote` makes it listen on other addresses, but the traffic is not encrypted, so the SSH tunnel is preferred.
See [Security and data](security-and-data.md).
