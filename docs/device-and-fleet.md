# The device page and maintenance windows

Every action of the tool leaves something behind: a tech support file, a device state, a configuration, a snapshot, a
readiness result, a post-upgrade comparison, a capacity reading. The web page gathers all of it by device, so nothing has
to be looked for in folders, and shows many devices side by side so that an upgrade of a group of firewalls can be run
from one place.

## The stages

Each device goes through the same four stages for an upgrade.

| Stage | Done when |
|---|---|
| **Backup** | A device state, configuration or tech support file was saved recently |
| **Readiness** | The readiness checks ran recently and nothing blocks the upgrade (no failed P1 or P2 check) |
| **Snapshot** | A snapshot of the running state was taken recently, to compare with after the upgrade |
| **Post-upgrade check** | After the upgrade, the device was compared with its snapshot. It waits for the upgrade and does not count against "ready" |

Each stage shows one of these states:

| State | Meaning |
|---|---|
| Done | It happened recently and found no problem |
| Out of date | It happened, but longer ago than the limit |
| Warnings | Readiness found only warnings (P2 findings, or a check that could not run). They are for the team to weigh and do not hold the upgrade back |
| Blocked | Readiness found a blocker (a failed P1 check) |
| Needs attention | The post-upgrade check found differences from the snapshot |
| Waiting | The post-upgrade check, before there is anything to compare |
| Not done | It never happened |

**Recently** is a setting on the window and device pages (24 hours by default; 6 hours to 30 days), because the checks are often run
the days before the window. A device is **Ready to upgrade** when backup, readiness and snapshot are all done; warnings do not prevent it, blockers do.

## The upgrade workflow

Every maintenance window gives its devices the same workflow of eight steps, in the order an upgrade is done:

| # | Step | What it is for |
|---|---|---|
| 1 | Tech support file | Save a full diagnostic file of the device |
| 2 | Device state | Save the complete backup you would restore from |
| 3 | XML configuration | Save the running configuration as XML |
| 4 | Capacity analysis | Compare what the device uses with what its model supports |
| 5 | Readiness checks | Make sure nothing stands in the way of the upgrade |
| 6 | Snapshot | Record routes, ARP, sessions and licenses before the upgrade |
| 7 | Upgrade | Upgrade the device (outside this tool), then confirm it here |
| 8 | Post-upgrade comparison | Snapshot again and compare with the one before |

* **The workflow starts when the window is made.** A step counts as done only if its file was saved after that moment, so older backups and
  results are never mistaken for work done for this upgrade. **Restart the workflow** on the window page starts counting again from now.
* **Steps can be skipped**, for all the devices that still need them or for ticked devices, and the skip can be undone. A tech support file is the usual
  example. A skipped step counts as passed.
* **Step 7 is confirmed by hand**, or is seen as done when the device runs the window's target version.
* **A window is for firewalls or for Panoramas, not both.** The snapshot and the post-upgrade comparison show the items of the kind of device the window holds, and the steps are worded for it.
* **A Panorama has one step fewer**: the device state applies to firewalls only and shows as not applicable. A Panorama has its own capacity analysis (its management plane CPU and memory over the last 3 days), snapshot and post-upgrade comparison.
* Readiness warnings do not hold the workflow back; blockers do.

Each step shows what it found where the step is: the readiness step holds the same grid of devices and checks as the Results page, and the capacity
step a grid of the devices with the worst state of each category and a link to the capacity report of each device (every device has a report of its own, so each can be opened, kept and shared on its own). A **Reports and results** strip at the top of the
window page links to the capacity reports made since the workflow started, the readiness grid, all results and the saved files, so they can always be
found again, also after leaving the page. The readiness and capacity steps each have an **Export** menu: readiness as a CSV or a PDF, capacity as one PDF with every device or a zip with the report page of each device. A device page has the same menus for that device. In the readiness and post-upgrade steps clicking a row opens the same **details drawer at the right** that the Results tab uses, with the details of that device. For readiness it lists what failed, why and what to do (with the advisory links), then what passed and what was skipped, and has the CSV and
PDF of that device. For the post-upgrade comparison it lists every item with its result, the entries before and now, and what is missing, added or changed, with a
button for the values behind each and a CSV. The comparison stays in the window, so it can be read again later, as long as it was made since the workflow started.

The readiness step also has **CSV** and **PDF** buttons: the report lists, for every device, each check with its priority, result, reason and the advice for
putting it right (with the device, check, priority, result, details and advice as columns). The capacity step has one button for the capacity
report, which covers all the devices of a run in one file.

On a device page, each step of the workflow can be opened to show what it found: the readiness step lists the checks with the reason and the advice
for each, and has the same CSV and PDF buttons; the capacity step shows the figures against the model's limits; the file steps list the saved files. On a device page the capacity and readiness steps link to their report and checks, and a capacity result in the
list of saved files opens as its report.

### Running steps 1 to 6 in one go

**Run steps 1–6** at the top of the workflow on the window page runs the tech support file, device state, XML
configuration, capacity analysis, readiness checks and snapshot one after the other, for the ticked devices or, with none
ticked, for every device of the window. The logins, the readiness checks and target version, the snapshot items and the
minutes each firewall may take to build its tech support file are asked for once, at the start.

* Each step runs only for the devices that still need it: a step that is done, skipped or does not apply is passed over.
* The capacity analysis reads the tech support file made in step 1, so the file is not built twice.
* A device whose step does not succeed stops there, with the reason, and the others carry on. Readiness findings do not
  stop a device: it goes on to the snapshot, and the findings are in the readiness step as usual.
* The run happens on the server, so it goes on if the page is closed. Stop ends it at any time.
* When it ends, the run lists each step with how many devices it ran for and how many succeeded, and the devices that
  stopped at a step and why. Fix what stopped them and run the steps again: only what is still to do runs.

The upgrade itself (step 7) and the post-upgrade comparison (step 8) stay separate, since they follow the upgrade.

On the window page every step is a block with its progress, a button that runs it for the devices that still need it (or for the ticked ones), and the list of
devices. The table shows each device's workflow as eight numbered dots, with the one to do next ringed, and a button for that step. On a device page the
same eight steps are listed one after the other, each with Run, Skip or Confirm. A device that is in no window counts work done within the chosen recent period, and **Restart the workflow** next to that choice makes earlier work stop counting, so every step starts again from now. A device that is in several windows follows the workflow of the active window that started last, and the page has a choice to follow another; the device list and the window page agree with it, step for step.
A device that is in none counts steps as done when they happened within the freshness limit.

### Accepting findings, running again, and closing a window

* **Accept.** An administrator can accept the findings of the readiness checks or of the post-upgrade comparison for a device
  (with an optional note). The step then shows as **Accepted** instead of pending, the device no longer counts as blocked or
  with warnings in the window, and the workflow can go on. A newer run is not covered by the acceptance and has to be looked
  at again. **Undo accept** brings the findings back.
* **Run again.** Each step offers **Run for the ones still to do** and **Run for all**, so devices that are done, accepted or
  skipped can be run once more together with the others.
* **Restarting one device.** **Restart the workflow** on a device page starts that device again from now. If the device is in an
  active window, its steps in the window start again too (skipped and accepted steps are cleared), so the device page and the
  window always show the same thing; the other devices of the window are not touched. A window that is complete or deactive is
  never changed by a restart. For a device in no window, a restart makes earlier work stop counting.
* **Only devices of the inventory.** A window takes devices from the inventory, since those are the ones the tool has a login for. A device
  that is known only from results kept for it, such as a capacity report made from a tech support file, is not offered when you make a window.
* **Window status.** A window is **Active**, **Complete** or **Deactive**. The status is set on the window page (**Status of this window**) or from the list of windows, which can also be filtered by it. While a
  window is active, the pages of its devices follow its workflow. When it is marked complete or deactive, the devices that are in
  no other active window start a **fresh workflow** on their own pages (earlier work stops counting). The window and its results
  stay, and it can be reactivated.

## The device page

Every device name in the tool is a link to its page: in the inventory, the job progress, the results and the windows. The page has:

* the device's identity, laid out like the inventory: serial number, model, PAN-OS version, HA state and peer, the groups it is in
  and the maintenance windows it belongs to;
* **what to do next**, with a button that does it on the spot;
* the four stages, each with a **Run now** (or **Run again**) button;
* **Run something here**: tech support file, device state, configuration, readiness, snapshot, post-upgrade check or capacity;
* **Readiness**: the verdict, the open problems by priority, and each check with its result and reason, with a button for all checks;
* **After the upgrade** and **Capacity**, with a link to the capacity report;
* **Everything saved for this device**: for each kind of file the newest files, each a download.

Nothing leaves the page. A run offers the same options as the run page (minutes per firewall for tech support files, the
folder, for readiness the version, the profile and every check with its settings, for snapshots the items to take and for the post-upgrade check how much change is accepted, the capacity warning and critical levels), asks only for the logins the inventory lacks, and shows its
progress in a panel on the page. When it ends, the stages and results are updated. The panel stays, even if you go to another page and come back,
until you close it.

Files are matched to a device by its address or its serial number, so they are still found after the address changes.
Only files this tool saved can be downloaded through the page.

## Maintenance windows

A maintenance window is the group of devices you plan to upgrade in one slot of time. It is a name, a list of devices, and optionally when it
happens, the version you are upgrading to and a note. It is a saved selection only: it starts nothing, and the devices keep their own results, so
the same device can be in several windows.

### Making one

Open **Maintenance windows**. Your windows are listed at the top. To make a new one:

1. Choose **Firewalls** or **Panorama**.
2. Choose **Batches** (the batches of the inventory for that type) or **Pick devices** and search.
3. The devices are listed with where each stands. By default a batch picks all its devices; untick any you do not want. Picking one firewall of an
   HA pair picks its peer too.
4. Give the window a name and continue. The next page is the window.

### The window page

* The counts: devices, ready to upgrade, and how many still need a backup, readiness checks or a snapshot.
* **Do it for the window**: buttons for every action. They run on the ticked devices, or on all of the window when none is ticked. The readiness checks use the window's version.
* The progress of what you started, right below the buttons, and **stop** and **try again** for the devices that failed.
* **What is holding the window back**: every failed check across the window, most important first, with how many devices it affects and which.
* A search box and filters (all, blocked, warnings, ready) for the devices of the window.
* The devices, with the inventory's columns (serial, model, PAN-OS, HA) and the four stages. Each stage has its own button to run it for that one
  device. A cross takes a device out of the window; **Add devices** adds more; **Details** sets the date, version and note.

Windows are kept in `maintenance-windows.json` next to the inventory file, so they can be copied to another computer or kept with the inventory.
