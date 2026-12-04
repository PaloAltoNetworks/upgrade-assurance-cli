# Platform capacity limits

The Maximum Capacity column of the capacity analysis report shows the limits Palo Alto Networks publishes for each firewall model.

## Source

The limits are the figures Palo Alto Networks publishes on its product selection page,
https://www.paloaltonetworks.com/products/product-selection, which gives each model's figures as stated in its
datasheet. The same figures are published on the
[product comparison](https://www.paloaltonetworks.com/products/product-comparison) page.

> **Point in time.** The limits in the report are those published as of 16 November 2026. Palo Alto Networks may change
> them over time, for example with new hardware, new PAN-OS versions or updated datasheets. For the current figures,
> refer to https://www.paloaltonetworks.com/products/product-selection and the datasheet of the model.

## Where the limits are kept

The limits ship with the tool in two files in `upgrade_assurance_cli/data/`:

* `capacity_limits.yaml`: the limits of every hardware model, with the datasheet and the PAN-OS version each model's
  figures describe.
* `capacity_metrics.yaml`: the rows the capacity report shows, in order, each tied to one of those limits.

To see a model's limits, or to download the latest published figures into `./capacity_limits.yaml` (which is then used
instead of the copy that ships with the tool):

```shell
assurance-cli capacity-limits PA-440
assurance-cli capacity-limits --update
```

## Your own limits

A limit that is different in your environment can be set in `capacity-overrides.yaml`, next to the inventory. The report
marks every figure that uses it:

```yaml
models:
  PA-440:
    security_rules: 3000
```

## What the firewall itself reports

A tech support file also holds the limits the firewall enforces (`platform.xml`). For hardware the published datasheet
stays in charge: Palo Alto Networks supports those figures. The firewall's own figures are used in two cases only:

* **A model missing from the published table.** Its rows would otherwise have no limit, so the firewall's own figures
  are used, and the report says so.
* **A row the datasheet gives no figure for.**

Where the two differ, the datasheet is used and the row says what the firewall reports. Checked on 10 firewalls (PA-440,
PA-3420 and PA-5420), the two agree on every rule and object row, and differ on virtual routers of the PA-5420 (65 on the
firewall, 50 on the datasheet). Virtual wires are not compared: the file counts the wires themselves, the datasheet counts them
with their subinterfaces.

## VM-Series firewalls

A VM-Series firewall has no fixed limits: the memory it is given decides them. The report reads them from the firewall
itself, and uses the published figures for what the firewall does not state.

| Limit | Where it comes from |
|---|---|
| Max sessions | The sessions the firewall reports in `show session info`. It already reflects the VM's memory and its PAN-OS version |
| Security, NAT, decryption, QoS, policy based forwarding and application override rules; address objects and groups and their members; service objects and their group members; virtual routers and wires; custom App-ID signatures; security zones; tunnels (SSL, IPSec and IKE with XAUTH) | The limits the firewall enforces, from `platform.xml` in the tech support file (`max-policy-rule`, `max-address`, `max-vrouter` and so on) |
| Service groups, FQDN objects, IP-user mappings, SD-WAN rules, clientless SSL tunnels (published from Tier 2) and the other rows `platform.xml` does not list | The limits Palo Alto Networks publishes for the VM's **memory tier**, in [Maximum Limits Based on Memory](https://docs.paloaltonetworks.com/vm-series/activation-and-onboarding/software-ngfw/maximum-limits-based-on-memory), for VM-Series firewalls funded by Software NGFW credits. The tier is read from the tech support file (`vm-cap-tier` in `show system info`, for example `T1-8GB`) |

When the firewall's own figure differs from the published one, the report uses the firewall's and says so on that row,
since the firewall's is the one that is enforced. Checked against lab firewalls, the two agree except for virtual wires
(125 on the firewall, 12 on the page) and, on an older PAN-OS release, virtual routers.

The page lists the sessions of each memory size for three groups of PAN-OS versions (11.1, 11.2 and later, 12.2). From
PAN-OS 12.1.2 the sessions of 8 GB to 14 GB VMs were reduced (8 GB: 64,000, 9 GB and 10 GB: 128,000, 12 GB: 256,000,
14 GB: 512,000), as set out in [Changes to Default Behavior in PAN-OS 12.1](https://docs.paloaltonetworks.com/ngfw/release-notes/12-1/changes-to-default-behavior/changes-to-default-behavior-in-pan-os-12-1).
The report cross-checks the firewall's session figure with these and says so when they disagree by more than a few
percent. A firewall counts in binary (65,536) where the page rounds (64,000), which is not reported as a difference.

**Throughput** is judged on the figure Palo Alto Networks publishes for the VM's number of vCPUs and its hypervisor, in
[VM-Series Performance and Capacity on Private Clouds](https://docs.paloaltonetworks.com/vm-series/getting-started/vm-series-on-aws-performance-and-capacity-private-cloud):
the Threat Prevention figure is the limit, and the App-ID figure is shown beside it, as for hardware.

| vCPUs | ESXi: App-ID / Threat | KVM: App-ID / Threat | Hyper-V: App-ID / Threat |
|---|---|---|---|
| 2 | 2.5 / 1.2 Gbps | 2.4 / 1.2 Gbps | 1.2 Gbps / 600 Mbps |
| 4 | 5.5 / 3 Gbps | 5.5 / 3.5 Gbps | 2.5 / 1.5 Gbps |
| 8 | 10 / 5 Gbps | 10 / 5.5 Gbps | 5.5 / 3 Gbps |
| 16 | 18 / 9 Gbps | 19 / 10 Gbps | 8.2 / 5 Gbps |
| 32 | 30 / 15 Gbps | 30 / 16 Gbps | not published |

A published figure is a benchmark: what a VM reaches also depends on its host and its traffic, so a VM can read above it.
There is no figure for a number of vCPUs the page does not list, or for a public cloud (AWS, Azure, Google Cloud and
Oracle Cloud have pages of their own, which are not used yet).

A row for which neither the firewall nor Palo Alto Networks gives a figure for the VM is left out of its report.

When the page has no table for the VM's size or PAN-OS version (older than 11.1, or Tier 1 on 12.2 and later, where Tier 1
is not offered), or the file does not state the size, the report uses only what the firewall reports.

The page covers VM-Series firewalls funded with Software NGFW credits. A firewall with a legacy fixed license (VM-100,
VM-300 and so on) may have different published limits; the figures it reports itself are used as above.

## Panorama

Panorama is not in the published table of hardware limits, so a Panorama has no limits in the capacity report.
