# The configuration file

The commands `readiness`, `snapshot`, `compare-snapshots` and `show-configuration` accept a YAML configuration file with
`--config-path`. It chooses the readiness checks to run and their settings, the snapshot items to take, and how two
snapshots are compared. Without one, the tool's defaults are used.

On the web page, the same choices are made in the **Options** of the readiness, snapshot and post-upgrade pages, and
readiness choices can be saved as profiles and used on the command line with `--profile`. A configuration file is the
way to keep the same choices for scripts.

To see the choices as they will be run, with the tool's defaults or those of your file:

```shell
assurance-cli show-configuration
assurance-cli show-configuration --config-path my-checks.yaml
```

## Sections

| Section | What it holds |
|---|---|
| `pre_checks` | The readiness checks to run, each by name, with its settings when it has any. See [Readiness checks](readiness-checks.md) for every check and its settings |
| `snapshot_config` | The items a snapshot records. See [Snapshots](snapshots.md) |
| `snapshot_comparison_config` | How each item is compared: the properties to compare or to leave out (`!name`), and how much change is accepted (`count_change_threshold`, `thresholds`) |

The checks that take several rows (ARP entries, IPsec tunnels, critical sessions and command output) list them under
`rows`; see [Checks with several rows](readiness-checks.md#checks-with-several-rows).

## Complete example

```yaml
pre_checks:
  - "active_support"
  - "candidate_config"
  - "expired_licenses"
  - "jobs"
  - "ntp_sync"
  - "panorama"
  # tests below have optional configuration
  - certificates_requirements:
      ecdsa:
        hash_method: "sha512"
      rsa:
        key_size: 1024
        hash_method: "sha1"
  - content_version:
      version: "8634-7678"
  - dynamic_updates:
      test_window: 120
  - expired_licenses:
      skip_licenses:
        - "Threat Prevention"
  - disk_usage:
      root: 95
  - ha:
      skip_config_sync: true
  - planes_clock_sync:
      diff_threshold: 30
  # tests below require additional configuration
  - arp_entry_exist:
      ip: "10.0.1.1"
  - ip_sec_tunnel_status:
      tunnel_name: "ipsec_tun"
  - session_exist:
      source: "134.238.135.137"
      destination: "10.1.0.4"
      dest_port: "80"
snapshot_comparison_config:
  - ip_sec_tunnels:
      properties:
        - "state"
  - arp_table:
      properties:
        - "!ttl"
      count_change_threshold: 10
  - nics:
      count_change_threshold: 10
  - license:
      properties:
        - "!serial"
  - routes:
      properties:
        - "!flags"
      count_change_threshold: 10
  - fib_routes:
      properties:
        - "!flags"
      count_change_threshold: 10
  - are_routes:
      properties:
        - "!uptime"
        - "!internalNextHopNum"
      count_change_threshold: 10
  - are_fib_routes:
      properties:
        - "!flags"
      count_change_threshold: 10
  - bgp_peers:
      properties:
        - "status"
  - content_version
  - session_stats:
      thresholds:
        - num-max: 10
        - num-tcp: 10
  - mtu
snapshot_config:
 - routes
 - nics
 - are_fib_routes
 - arp_table
 - license
 - fib_routes
 - are_routes
 - are_fib_routes
 - bgp_peers
 - content_version
 - session_stats
 - mtu
 - ip_sec_tunnels
```

For the full list of checks and comparison options of the underlying library, see the
[PAN-OS Upgrade Assurance documentation](https://pan.dev/panos/docs/panos-upgrade-assurance/configuration-details/).
