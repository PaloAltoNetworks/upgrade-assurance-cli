# Readiness checks

The readiness checks look at a firewall or a Panorama before an upgrade and report whether anything stands in the way.
This page lists every check, how important it is, where it applies and what to do when it does not pass.

## Priorities

Every check has a priority, which decides how its result counts:

| Priority | Meaning | When it does not pass |
|---|---|---|
| **P1** | Fix before the upgrade | The device is **Not ready** |
| **P2** | Fix, or accept knowingly | The device is **Review** |
| **P3** | Good to know | The device stays **Ready**; the finding is listed as an advisory |

A few checks are advisories: they never fail. They show as a **warning** with advice, and the device stays **Ready**. The master key advisory is one.

A check that could not run (it could not read what it needed) is shown as a warning and makes the device **Review**, whatever its priority. Nothing is shown as an error: only a P1 check fails, and everything else that needs a look is a warning. A check that does not
apply to the device is **skipped** with the reason, and counts neither for nor against it.

## Firewalls and Panorama

The same run covers both. Checks marked *Firewalls* are skipped on a Panorama with the reason "Panorama: this check is for firewalls", and the
check marked *Panorama* is skipped on a firewall.

## The checks

The checks are grouped in the order an upgrade is prepared. Checks marked **on** are part of the standard selection. The others are turned on when they apply to you; some need a
setting (shown below), or a target version.


### Device state

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **HA pair healthy** (`ha`) | P1 | Firewalls and Panorama | on | Both firewalls of an HA pair are active/passive and in sync. Skipped on a firewall with no HA. Default settings: Skip the config sync test: False; Accept a non-functional peer: False. | Bring both firewalls to active/passive, with the link up and the configuration in sync. Resolve a suspended or non-functional peer first. |
| **Connected to Panorama** (`panorama`) | P1 | Firewalls | on | The firewall is connected to its Panorama. Skipped on a firewall that has no Panorama set up. | Restore the connection to Panorama. |
| **No uncommitted changes** (`candidate_config`) | P1 | Firewalls and Panorama | on | There is no pending commit or candidate configuration. | Commit or revert the pending changes before the upgrade. |
| **No configuration locks** (`config_locks`) | P1 | Firewalls and Panorama | on | Nobody holds a configuration or commit lock. | Ask the administrator who holds the lock to release it, or remove it. |
| **HA preemption disabled** (`ha_preemption`) | P1 | Firewalls and Panorama | on | Preemption is turned off on the HA pair, so a device does not take the active role back by itself in the middle of an upgrade and cause an unwanted failover. It fails when preemption is enabled on this device or on its peer. Does not apply to a device that is not in an HA pair. | Disable preemption in the HA election settings of both devices to prevent an unwanted failover, commit, and turn it on again after the upgrade if you use it. |
| **Data plane ready** (`chassis_ready`) | P1 | Firewalls | on | The firewall reports that its data plane has started and the chassis is ready to pass traffic. A device that does not report it is skipped. | Wait for the data plane to finish starting and run the check again. If it does not become ready, collect a tech support file and open a case with Palo Alto Networks Support (TAC). |
| **No running jobs** (`jobs`) | P1 | Firewalls and Panorama | on | No job is running or waiting on the firewall. | Wait for the running jobs to finish. |
| **No recent process crashes** (`recent_crashes`) | P2 | Firewalls and Panorama | on | No process has crashed recently: the device holds no crash files from the last days. Default settings: Look back (days): 3. | Find out which process crashed and why before the upgrade; open a case with Palo Alto Networks Support (TAC) and attach a tech support file. |
| **Clock synced to NTP** (`ntp_sync`) | P2 | Firewalls and Panorama | on | The firewall is synchronized with an NTP server. | Configure a reachable NTP server and wait for the clock to synchronize. |
| **Management and data plane clocks** (`planes_clock_sync`) | P2 | Firewalls | on | The two clocks agree within a tolerance. Default settings: Seconds of difference allowed: 5. | Fix the NTP configuration; the clocks then agree. If the difference stays above the limit, collect a tech support file and open a case with Palo Alto Networks Support (TAC). |

### Resources

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **Disk partitions not full** (`disk_usage`) | P1 | Firewalls and Panorama | on | Each key partition is under its usage limit. Default settings: Root (/) limit, default 95 (%): 95; /dev/shm limit, default 85 (%): 85; /opt/panrepo limit, default 80 (%): 80; /opt/pancfg limit, default 90 (%): 90; /opt/panlogs limit, default 97 (%): 97. | Free space on the partition named in the result, or investigate what is filling it. |
| **Configuration size** (`config_size`) | P2 | Firewalls and Panorama | on | The configuration is not close to the largest size the device supports. A configuration near the limit slows commits and uses more management memory. A firewall is checked against its own limit, Panorama against the limit for its model and mode, and a virtual firewall against the size recommended for its memory, where a high size is shown as a warning. Default settings: Threshold (% of the limit): 90. | Reduce the number of address, address group, service, service group, FQDN and EDL objects, and delete unused security and NAT policies. If the configuration still does not fit, talk to Palo Alto Networks about a larger platform. |
| **Hardware sensors** (`environmentals`) | P2 | Firewalls | on | Fans, power supplies and temperature raise no alarm. Skipped on virtual machines. | Check the fan, power supply or temperature named in the result. |

### Backup and recovery

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **Recent backup exists** (`recent_backup`) | P2 | Firewalls and Panorama | on | A device state or configuration export of this device, made with this tool, is not older than the limit (30 days by default). Default settings: Not older than (days): 30. | Export a device state or configuration with this tool. |
| **Scheduled configuration backup** (`scheduled_backup`) | P3 | Panorama | on | A scheduled configuration export is set up, so there is always a recent backup to return to. | Set up a scheduled configuration export on Panorama (Panorama > Scheduled Config Export). |
| **Master key advisory** (`master_key`) | P3 | Firewalls and Panorama | on | Advises on the master key. A default master key is not recommended, and from PAN-OS 12.2.2 it starts a 60-day grace period, which can be extended to 120 days, after which commits and HA synchronization fail until a non-default key is set. A non-default key must be kept safe, because restoring a backup after a rollback or in disaster recovery requires it. Shown as a warning for every device; it never stops the upgrade. | Use a non-default master key (Device > Master Key and Diagnostics) and keep a copy of it in a safe place: restoring a backup, a device state or a configuration after a rollback or in disaster recovery requires it. |

### Licenses and support

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **No expired licenses** (`expired_licenses`) | P2 | Firewalls and Panorama | on | No license has expired. | Renew or remove the expired licenses. |
| **Support contract active** (`active_support`) | P1 | Firewalls and Panorama | on | The support license has not expired. The firewall must reach the update server. | Renew the support contract, and make sure the device can reach the update server. |

### Certificates

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **No expired certificates** (`expired_certificates`) | P2 | Firewalls and Panorama | on | None of the certificates configured on the device has expired or is about to. The built-in trusted root store is not listed. Default settings: Also flag those expiring within (days): 30. | Renew or remove the certificates named in the result. |
| **Device certificate valid** (`device_certificate`) | P2 | Firewalls and Panorama | on | The device has a valid device certificate, which the cloud services use to recognize it. Needs a superuser login; skipped without one. Default settings: Also flag when it expires within (days): 30. | Fetch a new device certificate (Device > Setup > Management > Device Certificate > Get certificate, which needs a one-time password from the Customer Support Portal) and check that the device can reach the certificate service. |
| **PAN-OS root certificate (G2)** (`device_root_certificate_issue`) | P3 | Firewalls and Panorama | on | The PAN-OS version includes the G2 root certificate. Older versions lose their connection to the Palo Alto Networks cloud services (threat, WildFire, URL and DNS services, logging, Strata Cloud Manager) after 30 April 2027. Minimum version by release: 10.1.14, 10.2.11, 11.0.5, 11.1.4; every 11.2 and 12.1 release has it; 10.0 and earlier must upgrade. [Palo Alto Networks advisory](https://live.paloaltonetworks.com/t5/customer-advisories/action-required-update-pan-os-before-april-30-2027-to-maintain/ta-p/1263022) | Upgrade PAN-OS to 10.1.14, 10.2.11, 11.0.5, 11.1.4, 11.2, 12.1 or later before 30 April 2027. See [Palo Alto Networks advisory](https://live.paloaltonetworks.com/t5/customer-advisories/action-required-update-pan-os-before-april-30-2027-to-maintain/ta-p/1263022) |
| **Certificate strength** (`certificates_requirements`) | P2 | Firewalls | on | The firewall's certificates meet the key size and hash you require. Default settings: RSA hash: sha256; RSA key size: 2048; ECDSA hash: sha256; ECDSA key size: 256. | Replace the certificates that are weaker than required. |
| **Cloud and Panorama certificate issue** (`cdss_and_panorama_certificate_issue`) | P2 | Firewalls | on | The firewall is not affected by the certificate expiry that hit the cloud services and Panorama connections in 2024: it runs a fixed PAN-OS version, or fixed content and has restarted since. Every release from 11.2 on is not affected. | Follow Palo Alto Networks' advisory for the certificate. |

### Cloud services

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **URL filtering cloud connected** (`url_cloud_connectivity`) | P2 | Firewalls | on | The firewall is connected to the URL filtering cloud. Skipped when no URL filtering license is installed. | Check the device's route to the URL filtering cloud and the license. |
| **MLAV cloud connected** (`mlav_connectivity`) | P3 | Firewalls | on | The firewall is connected to the machine-learning antivirus cloud. | Check the device's route to the cloud services. |
| **Advanced services cloud connected** (`advanced_services_connectivity`) | P2 | Firewalls | on | The connections to the Advanced Services clouds (WildFire upload, Advanced DNS and others) are up. | Check the device's route to the Advanced Services clouds (WildFire, DNS Security and others). |
| **App-ID Cloud Engine connected** (`ace_connectivity`) | P3 | Firewalls | on | The firewall is connected to the App-ID Cloud Engine (ACE). Skipped when the firewall is not licensed for it. | Check the device's route to the App-ID Cloud Engine and its SaaS Security license. |

### Upgrade planning

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **Target image downloaded** (`target_image`) | P2 | Firewalls and Panorama | on | The target software image, and the base image it needs, are already on the firewall. The base image is the .0 release of the target's release (11.1.0 for 11.1, 11.2.0 for 11.2), and 12.1.2 for 12.1 and 12.2.2 for 12.2, which have no earlier public release. It is only needed when the firewall runs another release. Shown as a warning. Needs a target version. | Download the target image, and its base image, to the device. |
| **Virtual firewall memory** (`vm_memory`) | P1 | Firewalls | on | The virtual firewall has the memory the target PAN-OS release requires: 8 GB for PAN-OS 12.1.2 or later, and 14 GB for 12.2.2 or later. With 8 to 14 GB the session capacity is reduced, which is shown as a warning. Does not apply to hardware firewalls or Panorama. Needs a target version. | Give the virtual firewall at least the memory the target release needs, as the result says, before the upgrade. |
| **Virtual Panorama disk** (`panorama_disk`) | P1 | Panorama | on | The virtual Panorama has the 224 GB disk that PAN-OS 12.1.2 or later requires, including 12.2 releases. Shown as a warning when the disk looks smaller: the size is estimated from the device's partitions. Does not apply to firewalls or M-Series Panorama. Needs a target version. | Migrate the disk of the virtual Panorama to 224 GB before the upgrade. |
| **Content version meets the target's minimum** (`content_minimum`) | P1 | Firewalls and Panorama | on | The installed content release is at least the minimum Palo Alto Networks requires for the target PAN-OS release. Minimum content release by target: 11.1 needs 8761, 11.2 needs 8902, 12.1 needs 9007, 12.2 needs 9007 (9157 for 12.2.4 and later). Runs when a target version is chosen. | Install a newer content release before the upgrade. |
| **Content version installed** (`content_version`) | P3 | Firewalls | off | The firewall already runs the content version you need. | Install the content version the upgrade needs. |
| **No content update in the window** (`dynamic_updates`) | P2 | Firewalls | on | No scheduled content update falls inside the window, which could disturb the upgrade. Default settings: Window (minutes, 60 to 10080): 60. | Move the scheduled content update out of the upgrade window. |

### Network

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **Jumbo frames as expected** (`global_jumbo_frame`) | P2 | Firewalls | off | The global jumbo-frame setting is what you expect. Default settings: Expected setting: True. | Set the global jumbo-frame option as expected, or turn this check off. |
| **ARP entries present** (`arp_entry_exist`) | P2 | Firewalls | off | Each ARP entry listed exists. Takes as many rows as needed: an IP address and, optionally, an interface. | Check the neighbor and the link. |
| **IPsec tunnels up** (`ip_sec_tunnel_status`) | P2 | Firewalls | off | Each IPsec tunnel listed is up. Takes as many rows as needed: a tunnel name and, optionally, its proxy IDs and whether every proxy ID must be up. | Bring the tunnel up before the upgrade. |
| **Critical sessions present** (`session_exist`) | P2 | Firewalls | off | Each session listed, one you depend on, exists. Takes as many rows as needed: source, destination and destination port. | Check the application or the path. |

### Custom

| Check | Priority | Applies to | Standard | What it checks | If it does not pass |
|---|---|---|---|---|---|
| **Command output** (`custom_commands`) | P2 | Firewalls and Panorama | off | Runs operational commands of your choice and checks that their output contains, or does not contain, the text you give. Takes as many rows as needed. See [Checking the output of your own commands](#checking-the-output-of-your-own-commands). | Look at the command's output on the device: the text you gave is missing, or appears when it should not. |

## Minimum content release by target version

When a target version is given, the content release installed on the device is compared with the minimum Palo Alto Networks
requires for that PAN-OS release line:

| Target PAN-OS | Minimum content release |
|---|---|
| 11.1 | 8761 |
| 11.2 | 8902 |
| 12.1 | 9007 |
| 12.2 | 9007, and 9157 or later when upgrading to 12.2.4 or newer |

For a release line not listed, the check is skipped and says so.

## The PAN-OS root certificate (G2)

PAN-OS versions that do not include the G2 root certificate lose their connection to the Palo Alto Networks cloud services
(Advanced Threat Prevention, WildFire, URL Filtering, DNS Security, Strata Logging Service and Strata Cloud Manager) from 30 April 2027.
The check passes when the device runs a version that includes it and fails, saying how long is left, when it does not.

| PAN-OS | Includes the G2 root certificate from |
|---|---|
| 10.0 and earlier | Never: upgrade |
| 10.1 | 10.1.14 |
| 10.2 | 10.2.11 |
| 11.0 | 11.0.5 |
| 11.1 | 11.1.4 |
| 11.2 and 12.1 and later | Every release |

Advisory: <https://live.paloaltonetworks.com/t5/customer-advisories/action-required-update-pan-os-before-april-30-2027-to-maintain/ta-p/1263022>

## The device certificate

The device certificate is how the cloud services recognize the device. The check reads `show device-certificate status` and fails when
the certificate is not valid, or expires within the number of days chosen (30 by default). That command needs a **superuser** login: with
another login the check is skipped and says why.

## Checks with several rows

**ARP entries present**, **IPsec tunnels up**, **Critical sessions present** and **Command output** take as many rows as
you need: on the readiness page, **Add another** adds a row and the trash button removes one. Each row is checked on its
own, and the check reports one result for all of them. It passes when every row is as expected; otherwise it fails and
names each row that did not pass, for example:

> 1 of 2 as expected. 192.0.2.99: Entry not found in ARP table.

Rows left empty are ignored. In a configuration file or a profile, the rows are a list under `rows`:

```yaml
pre_checks:
  - arp_entry_exist:
      rows:
        - ip: 10.1.1.1
        - ip: 10.2.2.1
          interface: ethernet1/2
```

## Checking the output of your own commands

The **Command output** check runs a command and looks for a piece of text in what it returns. Each row has:

| Setting | Meaning |
|---|---|
| **Command** | The operational command to run, for example `show system info` |
| **Text to look for** | The text the output must contain. The comparison ignores upper and lower case |
| **Must not appear** | Turn this on to require that the text is **not** in the output, for example an error state |

Structured output is searched as one `name: value` line for each value, so `sw-version: 11.1` matches a firewall
running any 11.1 release, and `model: PA-440` matches a PA-440. Output returned as text is searched as it is.

The same rules apply as for [Run commands](run-commands.md#which-commands-can-be-run): operational commands only,
values go in double quotes, and the few commands whose API form has an attribute are entered in their XML form. Use
**Run commands** first to see exactly what a command returns, then pick the text to look for.

## Palo Alto Networks articles

The checks below come with a Palo Alto Networks article. It is shown with the check's result, whether the check passed or
not, on the results and device pages and in the CSV and PDF exports. A check that did not pass shows its advice first.

| Check | Article |
|---|---|
| **HA pair healthy** (`ha`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA14u000000HELJCA4&lang=en_US |
| **Connected to Panorama** (`panorama`) | https://docs.paloaltonetworks.com/panorama/10-1/panorama-admin/troubleshooting/recover-managed-device-connectivity-to-panorama |
| **No expired licenses** (`expired_licenses`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA14u000000HArQCAW&lang=en_US |
| **Support contract active** (`active_support`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA14u000000HArQCAW&lang=en_US |
| **Recent backup exists** (`recent_backup`) | https://docs.paloaltonetworks.com/panorama/10-2/panorama-admin/administer-panorama/manage-panorama-and-firewall-configuration-backups/save-and-export-panorama-and-firewall-configurations |
| **Scheduled configuration backup** (`scheduled_backup`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA14u0000004OQ7CAM |
| **Master key advisory** (`master_key`) | https://docs.paloaltonetworks.com/pan-os/9-1/pan-os-admin/certificate-management/configure-the-master-key |
| **Configuration size** (`config_size`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA14u000000bqUICAY&lang=en_US |
| **PAN-OS root certificate (G2)** (`device_root_certificate_issue`) | https://live.paloaltonetworks.com/t5/customer-advisories/action-required-update-pan-os-before-april-30-2027-to-maintain/ta-p/1263022 |
| **No expired certificates** (`expired_certificates`) | https://docs.paloaltonetworks.com/pan-os/11-1/pan-os-admin/certificate-management/obtain-certificates |
| **Disk partitions not full** (`disk_usage`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA10g000000ClaJCAS |
| **No recent process crashes** (`recent_crashes`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA10g000000ClfUCAS |
| **URL filtering cloud connected** (`url_cloud_connectivity`) | https://docs.paloaltonetworks.com/advanced-url-filtering/administration/troubleshooting/pan-db-cloud-connectivity-issues |
| **MLAV cloud connected** (`mlav_connectivity`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA14u000000HDuDCAW |
| **Advanced services cloud connected** (`advanced_services_connectivity`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA14u000000g1JMCAY |
| **App-ID Cloud Engine connected** (`ace_connectivity`) | https://knowledgebase.paloaltonetworks.com/KCSArticleDetail?id=kA1Ki000000kA7TKAU |

## Changing what runs

On the readiness run page, open *Options* to turn checks on or off and to change their settings, and save the choice as a
profile. On the command line, use `--profile "name"`.

