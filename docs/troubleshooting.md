# Troubleshooting

When a task does not succeed on a device, the tool reports the reason next to that device and carries on with the others.
This page explains the most common reasons and what to do about them. For more detail, each device has a log file,
`<device>.log`, in the `logs` folder next to the `backups` folder.

## Connecting and logging in

| Message | What it means | What to do |
|---|---|---|
| **Login rejected - check the username and password used for this device** | The device refused the login | Check the login in the inventory, or the one typed for the run. On the web page, run the task again for the failed devices with the right login |
| **Could not connect - check the address and that the management interface is reachable** | The device's management interface did not answer | Check the address, that HTTPS (port 443) is allowed from this computer to the management interface, and that the management interface allows HTTPS |
| **Timed out talking to the device - check it is reachable and not overloaded** | The device did not answer in time | Check the network path. A device whose management plane is very busy answers slowly; try again at a quieter time |

Every device is reached at its own management address. An address written `<panorama>:<serial>` is refused with
**Devices are reached at their own management address**: replace it with the firewall's management address.

## Tech support files

| Message | What to do |
|---|---|
| **Still building the file after 15 minutes, so it was given up on. Allow more minutes per firewall and try again.** | Large or busy firewalls can need longer to build their file. On the run page, the button to run the failed devices again allows more time; on the command line, raise `--tech-support-generation-timeout` |

## Readiness checks

| Result | What it means |
|---|---|
| **Skipped** with a reason | The check does not apply to this device, for example the HA checks on a firewall with no HA pair, the hardware sensors on a virtual firewall, or a firewall-only check on Panorama. A skipped check counts neither for nor against the device |
| **Could not run** | The check could not read what it needs. Check that the device is reachable and that the login can read the information, then run it again. The device is marked **Review** |
| **Target image downloaded** is not run | The image checks need a target version. Enter the version you plan to install |

See [Readiness checks](readiness-checks.md) for what each check looks at and the advice for each.

## Run commands and the Command output check

| Message | What to do |
|---|---|
| **Configuration mode cannot be used** | Only operational commands can be run. Make configuration changes on the device or in Panorama |
| **This command needs an interactive terminal** | Commands such as `less`, `tail` or `ping` cannot be run through the API. Run them on the device's command line |
| **The device does not recognize this command** | Check the spelling, and put any value in double quotes, for example `show interface "ethernet1/1"` |
| **The command could not be sent** | A value is not in double quotes, or the command needs its XML form. See [Which commands can be run](run-commands.md#which-commands-can-be-run) |
| **Filters such as '\| match' are not supported** | Run the command on its own and search the report |

## The web interface

| Situation | What to do |
|---|---|
| **Another job is still running** | Only one task runs at a time. Wait for it to finish, or stop it from its page |
| The page asks for an access token, or refuses requests | Open the interface with the link exactly as printed when it started. A new link is made each time the interface starts |
| The link does not open on another computer | The interface listens on this computer only. Use an SSH tunnel; see [The web interface](web-interface.md#running-the-interface-on-another-computer) |

## The inventory

Run `assurance-cli validate-inventory inventory.yaml`, or look at the top of the **Inventory** page, to see problems such
as a password environment variable that is not set or a device with no login. If the tool reports that the inventory
cannot be loaded, the message names each setting that is not valid. The previous version of the file is kept as
`inventory.yaml.bak`.

## Getting help

When you contact Palo Alto Networks support about a device, attach a tech support file of the device, and the device's
log file from the folder where the tool runs.
