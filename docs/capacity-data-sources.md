# Capacity Analysis Report: how it is produced

The capacity analysis report compares what a Palo Alto Networks firewall is using with what its model supports. This
page explains where every figure in the report comes from and how it is counted, so that any number in the report can
be traced and checked.

## What the report shows

The report has one section per firewall, with the firewall's hostname, model, serial number, IP address and PAN-OS
version, and when its data was read. The figures are grouped into six categories: Performance, Policies, Objects,
Interfaces, User ID and App ID, and Global Protect Client VPN.

Each row has four columns:

| Column | Meaning |
|---|---|
| Field | What is measured |
| Maximum Capacity | What the firewall model supports (see [Platform capacity limits](capacity-platform-limits.md)) |
| Customer Capacity | What the firewall holds or is doing |
| Health Status | How close the firewall is to the maximum, with the percentage |

| Health Status | Usage of the maximum |
|---|---|
| Green: within capacity limits | below 70% |
| Amber: approaching the limit | from 70% |
| Red: requires attention | from 90%, or over the maximum |

The thresholds can be set for each report; the report states the ones it used.

At the top of each firewall's section, **Utilization** shows the figures that change from moment to moment. Each is a
card with a chart over the last 3 days, and is judged as a percentage of what it can do:

| Figure | Measured against |
|---|---|
| Throughput utilization | The model's Threat Prevention throughput, the lower of the two published throughput figures. The App-ID firewall throughput comparison is shown beside it |
| Session utilization | The number of sessions the firewall reports it supports |
| Connections per second utilization | The model's published connections per second |

Each card gives the **latest** value and the **average and peak over the last hour, 24 hours and 3 days**, in amounts
(183 Mbps, 2,364 sessions) as well as percent. Under the table it says the level the figure stayed **under 95% of the
time**, its **highest reading** and when it happened, and the period the readings cover. They count towards the verdict of
the report. CPU and memory are shown separately, below.

After each firewall's section, a page titled **Where each number comes from** lists, for every row, the source it was
read from, how it was counted, the evidence found on that firewall (for example the number of rules in each virtual
system), and the source of the maximum.

## Where the figures come from

**Customer Capacity** is read from the firewall's **tech support file**: its configuration, the output of the commands
it holds, and its monitor logs. The report states when each file was taken.

* **A new file:** choose firewalls, and the tool exports a tech support file from each (it waits up to 15 minutes per
  firewall for the file to be built, which can be changed) and then analyses it. The file is kept with the other
  exported tech support files.
* **A file exported earlier:** choose it from the list of exported tech support files, or give it on the command line
  with `--from-tsf`. Nothing is connected to.

## A Panorama

The capacity report has a second mode for a Panorama, from its tech support file. A Panorama has no model limits to compare with, so the report holds
only the two figures that tell how busy it is: the **management plane CPU** and **memory**, over the last 3 days, as two charts with the peak and the average,
read the same way as a firewall's (from the management plane monitor log, `mp-monitor.log` and its rotated copies). The page for a Panorama has no
tables of rows, and the "Where each number comes from" page names the log the readings came from.

New and earlier files can be used in the same run, and each device gets a report of its own. When a firewall is managed by Panorama, the configuration counted is the
one the firewall runs, which includes what Panorama has pushed to it.

**Maximum Capacity** is the limit Palo Alto Networks publishes for the firewall model on its product selection page,
https://www.paloaltonetworks.com/products/product-selection. For Max Sessions, the maximum is the number the firewall
itself reports as supported, which reflects its actual hardware and configuration.

> **Point in time.** The maximum capacities are those published by Palo Alto Networks as of 16 November 2026, and may
> change over time. The customer figures are those of the firewall at the time its data was read, as stated in the
> report. See [Platform capacity limits](capacity-platform-limits.md) for details.

## Row by row

| Report row | Read from | How it is counted |
|---|---|---|
| Connections per second | `show session info` | The rate of new connections at the time the data was read |
| Max Sessions | `show session info` | The sessions in use at that time, against the number of sessions the firewall supports |
| Throughput | `show session info` | The throughput at that time, reported in kbps and shown in Mbps (divided by 1,000), against the model's Threat Prevention throughput |
| Security Rules | Configuration: security rulebase of each virtual system | Every rule of every virtual system, disabled rules included. The two default rules each virtual system has (intrazone-default and interzone-default) are not counted |
| NAT, Decryption, App override, QoS, SDWAN and Policy based forwarding Rules | Configuration: the matching rulebase | Every rule of every virtual system, disabled rules included |
| Address Objects | Configuration: address objects | Every address object of every virtual system and of the shared location |
| Address Groups | Configuration: address groups | Every address group, virtual systems and shared |
| Members per address group | Configuration: address group members | The members of the largest group, as the limit applies to each group |
| Service Objects, Service Groups | Configuration: services and service groups | Every one, virtual systems and shared |
| Members per service group | Configuration: service group members | The members of the largest group |
| FQDN address objects | Configuration: address objects | The address objects defined by an FQDN |
| Virtual routers | Configuration: virtual routers | Every virtual router, including the one named default |
| Virtual wires | Configuration: virtual wires | Every virtual wire |
| Security zones | Configuration: security zones | Every zone of every virtual system |
| IPv4 routes, IPv6 routes | `show routing summary` | VM-Series only. The routes the firewall counts against its limit, and the limit it prints beside them |
| ARP table entries | `show arp all` | VM-Series only. The entries in the ARP table, and the maximum the firewall prints |
| MAC table entries | `show mac all` | VM-Series only. The entries in the MAC table, and the maximum the firewall prints |
| Custom App ID signatures | Configuration: applications | Every custom application defined, virtual systems and shared |
| IP User mappings | `show user ip-user-mapping all option count` | The number of IP-to-user mappings the firewall holds |
| Max tunnels | `show vpn flow`, `show global-protect-gateway statistics` and the GlobalProtect gateway configuration | Every IPSec tunnel configured, plus the GlobalProtect users connected through a tunnel |
| Max SSL tunnels | `show global-protect-gateway statistics` and the GlobalProtect gateway configuration | The GlobalProtect users connected through an SSL tunnel |

All virtual systems are added together, because the limits apply to the firewall as a whole.

A GlobalProtect gateway configured without tunnel mode (an internal gateway, used to identify users) does not create
tunnels, so its users are not counted against the tunnel limits.

## CPU and memory

For every firewall the report shows four figures: **data plane CPU**, **data plane memory**, **management plane CPU**
and **management plane memory**. Each has a chart of its readings, with every day marked, and a table with the latest
reading and the average, with the peak beneath it, over **the last hour, 24 hours and 3 days**.

| Figure | Read from the tech support file | Each reading | Average over a period | Peak over a period |
|---|---|---|---|---|
| Data plane CPU | The data plane monitor log (`dp-monitor.log` and its rotated copies) | Every minute: the average load of the cores that process traffic | Mean of the readings | The busiest core's highest reading |
| Data plane memory | The same log: packet buffer, packet descriptors and, on models that have them, on-chip packet descriptors | Every minute: each resource in use, as a line of its own on one chart and a row of its own in the table | Mean of the readings | The highest reading |
| Management plane CPU | The management plane monitor log (`mp-monitor.log` and its rotated copies) | Every few minutes: the average and the highest CPU over the last 180 seconds | Mean of the averages | The highest of the highest values |
| Management plane memory | The same log | Every few minutes: (total memory − available memory) ÷ total memory × 100 | Mean of the readings | The highest reading |

* **The same period for all four.** The figures cover the time both monitor logs hold, up to the last 3 days, ending
  when the file was taken. A tech support file usually holds two to three days. When it holds less than 3 days, the
  3-day figure says how long it covers.
* **Each figure states what it covers:** how many readings, how often, and from when to when.
* **Data plane values** are recorded by the firewall in whole percentages, so a value under 1% is shown as "<1%".
* **Data plane memory** is judged on the fullest of its resources, so a filling packet descriptor queue is flagged even when the packet buffer is low.
* **Firewalls with several data planes** keep one data plane monitor log each. They are added together: the CPU is the
  average of all their cores and the busiest core of any, and the packet buffer is that of the fullest data plane.
* **Status.** A figure is judged on the **worse of the latest reading and the averages**, against the warning and
  critical levels of the report. The peak is shown but does not set the status, so a short burst cannot turn the report
  red.
* **When a figure is high.** At the warning level or above, the report advises opening a case with Palo Alto Networks
  Support (TAC) with a tech support file. The report measures usage; it does not say why a figure is high.

## Reading the charts

Every chart has a key above it:

| In the key | What it is on the chart |
|---|---|
| **Reading** (dark line) | The figure over time. When a chart holds more readings than it can draw, each stretch of time is drawn as the average of its readings |
| **Peak** (light line) | The highest reading in each stretch of time |
| **Average** (dashed line, with its value at the right) | The average over the whole chart |
| **Highest peak** (dot, with its value) | The single highest point |

The amber and red dotted lines are the warning and critical levels. A chart of several figures, such as the data plane's
memory, uses one color for each, named in its key. When a figure went over its limit, the scale rises above 100% so the
peak is shown in full.

## Sessions, throughput and connections per second over time

These three figures have the same card as the CPU and memory figures: a chart over the last 3 days, the latest reading,
and the average and the peak over the last hour, 24 hours and 3 days. The chart is drawn as a share of the limit, so the
same warning and critical levels apply, and its scale is read in amounts (Mbps, sessions, cps) with the percent beside
the values it labels.

| Figure | Read from the tech support file |
|---|---|
| Throughput, sessions and connections per second | The firewall's own readings every 10 minutes in the data plane monitor log (`dp-monitor.log` and its rotated copies), for the days the file covers, usually two to four. All data planes are added together, and each slot of a modular chassis is counted separately. Connections per second are also averaged since the firewall last started |
| Sessions, when the file has no such readings | The history the firewall keeps of its session table |

When the file holds less than 3 days, the 3-day figure says how long it covers. Every report is produced from the data of
that firewall's tech support file alone.

## Checking a figure

Every figure can be checked against its source:

* **On the firewall:** run the command named for the row, or look at the configuration item it names, under each
  virtual system and under Shared.
* **In a tech support file:** the command output is in `tmp/cli/techsupport_*.txt`, and the configuration in
  `opt/pancfg/mgmt/saved-configs/` (`.merged-running-config.xml` for a firewall managed by Panorama,
  `running-config.xml` otherwise).

The **Where each number comes from** page of the report gives the breakdown found on that firewall, which makes the
comparison direct.
