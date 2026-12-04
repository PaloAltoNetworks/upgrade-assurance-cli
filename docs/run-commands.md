# Run commands

**Run commands** runs CLI commands of your choice on many firewalls and Panoramas at once, and gives you one report of
what each device returned. Use it to collect the same information from a whole batch in one step, for example the
interface state, the routing table or the session counts, before and after a change.

Readiness checks can also run a command and check its output for a value you expect; see
[Checking the output of your own commands](readiness-checks.md#checking-the-output-of-your-own-commands).

## On the web page

1. Open **Run commands** under **Collect**.
2. Choose the devices: batches, individual firewalls or Panoramas, or typed addresses.
3. Enter the commands, one per row. **Add another** adds a row, up to 20.
4. Start the run. Every device runs every command, all devices at the same time.

When the run ends, **Open the report** opens the report in a new tab. It is also listed on the **Files** page, under
**Reports**.

## On the command line

```shell
assurance-cli commands datacenter-east --inventory inventory.yaml \
    -c "show system info" \
    -c 'show interface "ethernet1/1"' \
    -c "show session info"
```

The report is saved in `reports/` and each device's output in `store/`.

## Which commands can be run

Any command of the **operational (normal) mode** can be run: `show`, `request`, `test`, `debug`, `clear` and the others.
Each is sent as an operational request of the XML API, which cannot reach configuration mode.

> **Check commands before you run them.** Commands other than `show` can change a device or its traffic: for example,
> `clear session all` ends every session, and `request restart system` restarts the device. A command runs on every
> device you choose, at the same time. The web page warns you when a command is not a show command.

* **Not everything can be run through the API.** `configure` is refused, as are the commands that need an interactive
  terminal: `less`, `tail`, `grep`, `ping`, `traceroute`, `ssh`, `telnet`, `scp`, `tftp` and `tcpdump`. If the
  device refuses another command for the same reason, the report says so.
* **Values go in double quotes.** The XML API wants a value, such as an interface name, an address or a number, in
  double quotes: `show interface "ethernet1/1"`. A value that cannot be a command keyword, like `ethernet1/1`,
  `10.0.0.1` or `1234`, is quoted for you. A value that looks like a keyword, such as a zone named `trust`, must be quoted
  by hand.
* **A few commands need the XML form.** Commands whose API form carries an attribute cannot be written as a command line.
  For these, enter the XML the XML API uses, for example:
  `<show><arp><entry name='all'/></arp></show>` for `show arp all`.
* **Filters are not supported.** The API returns the whole output; filters such as `| match` cannot be used. Search the
  report instead.

To find the XML form of a command, run it on the firewall's command line after `debug cli on`: the XML it sends is
printed.

## The report

The report opens in any browser and prints to PDF.

* **The commands** that were run.
* **A summary of the devices:** hostname, address, model, serial number, PAN-OS version, and how many commands returned
  output.
* **For each device, each command** and what it returned. Output the device returns as text is shown as it is. Structured
  output is shown as one `name: value` line for each value, indented to show what it belongs to.

A command that fails on a device, for example one the device does not recognize, is reported for that device with the
reason, and the other commands still run. A device where no command returned output, or that could not be reached, is
reported as failed.
