# The inventory

The inventory is a YAML file that lists your devices, groups them in batches, and can hold their logins. The web
interface and the terminal menu use `inventory.yaml` in the folder where you start them, or the file named in the
`UA_INVENTORY` environment variable or the `--inventory` option. The commands use it with `--inventory`.

You rarely need to edit the file by hand: **Discover firewalls**, **Import from CSV**, **Add Panorama** and the batch and
device editors on the **Inventory** page write it for you. Every change made by the tool keeps the file's comments and
layout, saves the previous version as `inventory.yaml.bak`, and is undone if the result would not be a valid inventory.

## The file

```yaml
panoramas:
  - host: panorama1.example.com
    user: admin
    password_env: PANORAMA1_PASSWORD     # the password is read from this environment variable

firewalls:
  - host: fw-standalone.example.com
    user: admin
    password: example-password

batches:
  - name: datacenter-east
    user: admin
    password_env: FW_PASSWORD            # the login of every firewall in the batch
    hosts:
      - 10.1.1.5
      - 10.1.1.6
      - host: 10.1.1.7                   # one firewall with a login of its own
        user: upgrade-admin
        password_env: FW7_PASSWORD
      - host: 10.1.1.8
        name: edge-fw-08                 # its hostname, shown next to the address everywhere
        serial: "012345678901234"
        model: PA-3220

panorama_batches:
  - name: all-panoramas
    hosts:
      - panorama1.example.com
```

| Section | What it holds |
|---|---|
| `panoramas` | Panoramas, each with its own login |
| `firewalls` | Firewalls that belong to no batch |
| `batches` | Named groups of firewalls. A batch can have a login for all its firewalls |
| `panorama_batches` | Named groups of Panoramas, kept apart from the batches of firewalls |

A device entry is either just its address, or a mapping with:

| Key | Meaning |
|---|---|
| `host` | The device's own management address or name |
| `user` | The username |
| `password` | The password, saved in the file |
| `password_env` | The name of an environment variable that holds the password, so the password is not saved in the file. Use either `password` or `password_env`, not both |
| `name` | The device's hostname, shown next to its address |
| `serial`, `model` | For reference; filled in by discovery and the connectivity check |

## Connecting to devices

The tool connects to every device directly, at its own management address, so the management interface of each firewall
and Panorama must be reachable over HTTPS from the computer that runs the tool. Firewalls are not reached through
Panorama: an address written `<panorama>:<serial>` is refused, and `validate-inventory` points it out. **Discover
firewalls** reads each firewall's management address from Panorama, so the firewalls it adds are reached directly.

## Logins

For each device the username and the password are looked up separately, and the first match wins:

1. The device's own entry: a host with its own login in a batch, or an entry under `firewalls` or `panoramas`.
2. The login of the batch the device was chosen from.
3. The `--username` and `--password` options, or the `UA_USERNAME` and `UA_PASSWORD` environment variables.
4. A prompt.

A batch never borrows a login from another batch: if the same address is in two batches, each batch uses only its own
login for it.

You do not have to save every login. Only what is missing is asked for, and only once. When several devices need a login,
you choose one login for all of them, one for each batch, or one for each device. Nothing typed at a prompt or in the web
interface is ever saved.

> **Protect the file.** An inventory that contains passwords must be readable by you only (the tool creates it that way)
> and must never be committed to version control. Prefer `password_env`, which keeps passwords out of the file.

## HA state

The connectivity check reads each device's HA state from the device itself (active, passive, standalone or
non-functional) and remembers it in `inventory.state.json`, next to the inventory. Every task can then be limited to some
HA states: on the web page with **Only devices in this HA state**, on the command line with `--ha passive` (repeatable:
`active`, `passive`, `standalone`, `attention`, `unknown`).

The files kept next to the inventory are described in [Security and data](security-and-data.md).

## Checking the file

To check a file without connecting to anything:

```shell
assurance-cli validate-inventory inventory.yaml
```

It lists every device with its hostname and login (never the password) and points out problems, such as a password
environment variable that is not set or a file that other users can read. The **Inventory** page shows the same problems
at the top.

## Naming devices on the command line

Each device argument can be a batch name, an address, or a text file with one device per line, and they can be combined:

```shell
assurance-cli readiness datacenter-east --inventory inventory.yaml
assurance-cli readiness 10.1.1.6 fw-new.example.com --inventory inventory.yaml
assurance-cli readiness datacenter-east branch-offices --inventory inventory.yaml
```

A device listed more than once runs once.

## Environment variables

| Variable | Meaning |
|---|---|
| `UA_INVENTORY` | The inventory file to use |
| `UA_USERNAME` | The username for devices without one in the inventory |
| `UA_PASSWORD` | The password for devices without one in the inventory |
