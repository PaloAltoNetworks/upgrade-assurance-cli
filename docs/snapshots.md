# Snapshots and the post-upgrade check

A **snapshot** records the operational state of a firewall before an upgrade. The **post-upgrade check** takes a new snapshot of the
same items after the upgrade and compares it with the first one, item by item, so you can see what changed, what is gone and what is new.

## What a snapshot can hold

| Item | Reads | In the standard snapshot |
|---|---|---|
| Interfaces | `show interface hardware` | yes |
| Routing table | `show routing route` | yes |
| BGP peers | `show routing protocol bgp peer` | yes |
| Licenses | `request license info` | yes |
| ARP table | the ARP entries of every interface | yes |
| Session statistics | `show session info` | yes |
| IPsec tunnels | `show running tunnel flow all` | yes |
| Content version | `show system info` | no |
| Forwarding table (FIB) | `show routing fib` | no |
| Interface MTU | the MTU of every interface (subinterfaces can be included) | no |
| Jumbo frames | `show system setting jumbo-frame` | no |
| Advanced routing: routes | `show advanced-routing route` | no |
| Advanced routing: forwarding table | `show advanced-routing fib` | no |

On the web page, the snapshot action (on its run page, on a device page and in a maintenance window) lets you tick the items to take.

## Snapshots of a Panorama

A Panorama is snapshotted with items of its own, always all of them, whatever is ticked for the firewalls in the same run:

| Item | Reads | What is recorded |
|---|---|---|
| Managed firewalls | `show devices all` | Every firewall the Panorama manages and whether it is connected |
| Policy and template sync | `show devices all` | Whether each firewall's policy and templates are in sync with the Panorama |
| Log collectors | `show log-collector-group all` | Each log collector, whether it is connected and in sync, and the health of its services (when the Panorama has log collectors) |
| Panorama HA | `show high-availability state` | This Panorama's HA state, its peer's state and whether the configuration is synchronized |
| Licenses | `request license info` | Every license and when it expires |

The post-upgrade check takes them again and compares them like a firewall's: the connected state of each managed firewall, the
sync status, the state of each log collector and the HA state are what is judged by default, and a managed firewall or log collector that is gone or new
is reported. In a run that holds both firewalls and Panoramas, each kind is compared on the items its own baselines share.

## The post-upgrade check repeats what the baseline captured

There is nothing to choose for a post-upgrade check: it takes again **whatever the baseline holds** and compares it, the same items for every firewall of a run or a
maintenance window. If the baselines were not all taken with the same items, the page says so and compares the items they share, because an item that was not
recorded before the upgrade cannot be compared after it. A firewall with no baseline is snapshotted but not compared. To judge all the firewalls of a window alike,
take their baselines together with the same items.

## How much change is accepted

What can be changed for the post-upgrade check, for each item (the comparison settings you use in a maintenance window are kept with it):

* **Accepted change in count (%)**: how much the number of entries may move before the item fails.
* **Fields to compare**: leave empty for all, or list them. A name with `!` in front leaves that field out, for example `!ttl` for the ARP table.
* **Session statistics** take an accepted change per counter instead, such as `num-max=10, num-tcp=10`.

The starting settings are those of the tool's sample configuration: ARP ignores `ttl`, routes and the forwarding tables ignore `flags` (10% count change
accepted), licenses ignore `serial`, BGP peers compare `status`, IPsec tunnels compare `state`, and session statistics accept 10% on `num-max` and `num-tcp`.

## What the result shows

The device page shows, in the post-upgrade step, a line per item with its result, the number of entries before and now, how many are missing, added and changed,
and the count change against what is accepted. **Values** opens the actual numbers:

* **What changed**: each entry and property with its value before and now.
* **Counters and states**: for the session statistics, every counter before, now and the % change; for the **BGP peers** and the **IPsec tunnels**, when the firewall has
  any, each peer or tunnel with its state and its numbers (such as prefix counts and message counts) before and now, and a summary such as "Established: 3 before, 2 now".
  The state is what is judged by default; the numbers are there to show what moved.
* **Missing and new entries**: the ones in the baseline and gone now, and the ones that are new.

**CSV with the values** downloads the same: one row per entry, property or value, with the item, its result, and the values before and after.
