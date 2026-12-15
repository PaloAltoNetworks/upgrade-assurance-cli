import datetime
import difflib
import enum
import json
import os
import pathlib
import sys

import click
from typing import Annotated

from panos_upgrade_assurance.check_firewall import CheckFirewall
from panos_upgrade_assurance.snapshot_compare import SnapshotCompare
from panos_upgrade_assurance.utils import ConfigParser
from typer import Typer, Argument, Option, Exit, Context, prompt
from rich import print, table
from rich.console import Console
from rich.table import Table

from upgrade_assurance_cli.cli import actions, filenames, limits, limits_build
from upgrade_assurance_cli.cli import readiness as readiness_checks
from upgrade_assurance_cli.cli.discovery import fill_details, known_hosts
from upgrade_assurance_cli.cli import commands as commands_module
from upgrade_assurance_cli.cli.exporter import TECH_SUPPORT_TIMEOUT, BackupTypeEnum
from upgrade_assurance_cli.cli.report import (
    generate_reports_from_store,
    read_snapshot_report,
    get_snapshot_data_report,
)
from upgrade_assurance_cli.cli.facts import (
    HA_ROLES,
    facts_path,
    filter_devices,
    ha_role,
    load_facts,
    save_facts,
)
from upgrade_assurance_cli.cli.inventory import (
    CredentialPrompter,
    CredentialPrompter,
    InventoryError,
    ResolvedDevice,
    default_inventory_path,
    load_inventory,
    missing_logins,
    resolve_devices,
)
from upgrade_assurance_cli.cli.logins import ALL, PER_BATCH, PER_DEVICE, build_fallback
from upgrade_assurance_cli.cli.interactive import run_menu
from upgrade_assurance_cli.cli.inventory_report import print_inventory_report
from upgrade_assurance_cli.cli.results import DeviceResult, device_label, report_results
from upgrade_assurance_cli.cli.utils import (
    log,
    load_config,
    TestConfigs,
)

SHORT_HELP_TEXT = """PAN-OS Upgrade Assurance CLI"""

HELP_TEXT = f"""{SHORT_HELP_TEXT}

Provides access to the readiness and snapshot comparison tests via a handy CLI interface.

Run it with no arguments for an interactive menu.
"""

app = Typer(help=HELP_TEXT, short_help=SHORT_HELP_TEXT)

DEVICE_ARGUMENT = Annotated[
    list[str],
    Argument(
        help="Device IP or FQDN. "
        "Multiple are supported at the command line. "
        "Alternatively, a path to a file containing a list of devices - one per line - may be passed, "
        "or the name of a batch defined in the --inventory file.",
    ),
]
USERNAME_OPTION = Annotated[
    str | None,
    Option(
        help="Username for devices without one in the inventory - prompts if needed and not given",
        envvar="UA_USERNAME",
    ),
]
PASSWORD_OPTION = Annotated[
    str | None,
    Option(
        envvar="UA_PASSWORD",
        help="Password for devices without one in the inventory - prompts if needed and not given",
    ),
]
INVENTORY_OPTION = Annotated[
    pathlib.Path | None,
    Option(
        envvar="UA_INVENTORY",
        help="Path to a YAML inventory file providing per-device credentials and named batches of devices",
        exists=True,
        dir_okay=False,
    ),
]
HaRoleEnum = enum.Enum("HaRoleEnum", {r: r for r in HA_ROLES}, type=str)


HA_OPTION = Annotated[
    list[HaRoleEnum] | None,
    Option(
        "--ha",
        help="Only work on devices in this HA state, as found by the last connectivity check (repeatable): "
        "active, passive, standalone, attention (suspended, non-functional...) or unknown (not checked yet). "
        "Run 'assurance-cli connectivity' first so the states are known.",
    ),
]
CONFIG_OPTION = Annotated[
    pathlib.Path,
    Option(
        help="Path To Configuration file",
    ),
]


class LogLevelEnum(enum.Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _default_inventory(create: bool = False) -> pathlib.Path | None:
    """UA_INVENTORY, or inventory.yaml / inventory.yml in this folder. The menu and the web page ask for it to be
    created when it is missing, so they always have a file to add to."""
    return default_inventory_path(create)


@app.callback(invoke_without_command=True)
def setup(
    ctx: Context,
    log_level: Annotated[LogLevelEnum, Option()] = LogLevelEnum.INFO,
):
    log.setLevel(level=log_level.value)
    if ctx.invoked_subcommand is None:
        if _is_interactive():
            run_menu(_default_inventory(create=True))
        else:
            print(ctx.get_help())
        raise Exit()
    log.debug("Debug logging enabled")
    log.info("Informational logging enabled")


class FormatEnum(str, enum.Enum):
    cli_table = "cli_table"


@app.command()
def report(
    result_store_path: Annotated[
        pathlib.Path, Option(help="Location of the results")
    ] = "store",
    format: Annotated[
        FormatEnum, Option(help="Format for the report")
    ] = FormatEnum.cli_table,
    device: Annotated[
        str, Option(help="Device string for single device report")
    ] = None,
):
    """Read all the check results and generate a report.

    This command enumerates all the reports in the store and returns a report of all the results, including a timestamp,
    to the CLI.

    Alternatively, you can pass a device string in the same format
    """
    reports = generate_reports_from_store(result_store_path)

    if format == FormatEnum.cli_table:
        if device:
            print(reports.device_readiness_report_as_rich_table(device))
            print(reports.device_snapshot_report_as_rich_table(device))
            print(reports.device_capacity_report_as_rich_table(device))
        else:
            print(reports.counts_as_rich_table())
            print(reports.pass_or_fail_as_rich_string())


def exit_if_any_failed(results: list[DeviceResult]):
    """Prints the per-device summary and, if any device failed, exits with a non-zero status for scripts and CI."""
    if report_results(results):
        raise Exit(code=1)


def _ask_login_strategy(needs: dict[str, list[str]]) -> str:
    """Lists the devices that have no login in the inventory and asks whether one login serves them all."""
    total = sum(len(hosts) for hosts in needs.values())
    print(
        f"[yellow]{total} devices have no username/password in the inventory:[/yellow]"
        f" [dim](a device that has its own login, or whose batch has one, keeps it)[/dim]"
    )
    for group, hosts in list(needs.items())[:8]:
        what = (
            f"batch '{group}'"
            if group not in ("typed addresses", "devices file")
            else group
        )
        print(f"  • {what}: {len(hosts)} devices")
    options = [ALL] + ([PER_BATCH] if len(needs) > 1 else []) + [PER_DEVICE]
    return prompt(
        "How should I get their login? all = one login for all, batch = one per batch, each = a different one "
        "per device",
        type=click.Choice(options),
        default=ALL,
    )


def get_devices_from_argument(
    device: list[str],
    inventory_path: pathlib.Path | None,
    username: str | None,
    password: str | None,
    ha: list | None = None,
) -> list[ResolvedDevice]:
    """Expands the device arguments (hosts, device files, inventory batch names) and attaches credentials to each."""
    inventory_path = inventory_path or default_inventory_path()
    roles = {getattr(r, "value", r) for r in ha or []}
    only = None
    if (
        roles
    ):  # limit to the devices whose last-known HA state is one of these, before anything is asked
        facts = load_facts(facts_path(inventory_path))
        every = resolve_devices(
            device,
            load_inventory(inventory_path),
            CredentialPrompter("-", "-", lambda *a, **k: "-"),
        )
        _, left_out = filter_devices(every, facts, roles)
        only = {d.hostname for d in every if ha_role(facts.get(d.hostname)) in roles}
        if left_out:
            log.info(
                f"{left_out} of {len(every)} devices left out: their HA state is not {' or '.join(sorted(roles))}"
                + (
                    " (run 'assurance-cli connectivity' to find out the HA state of devices not checked yet)"
                    if "unknown" not in roles
                    else ""
                )
            )
        if not only:
            log.critical("No device matches the --ha filter.")
            raise Exit(code=1)
    try:
        inventory = load_inventory(inventory_path)
    except InventoryError as e:
        log.critical(str(e))
        raise Exit(code=1)

    names = inventory.host_names() if inventory else {}
    fallback = build_fallback(
        missing_logins(device, inventory, username, password),
        username,
        password,
        ask=lambda message, secret: prompt(message, hide_input=secret),
        # Only a person at a terminal can be asked; scripts get one shared login, as they always have
        choose=_ask_login_strategy if _is_interactive() else (lambda needs: ALL),
        label=lambda host: device_label(host, names.get(host)),
    )
    return resolve_devices(device, inventory, fallback, only)


@app.command()
def readiness(
    device: DEVICE_ARGUMENT,
    username: USERNAME_OPTION = None,
    password: PASSWORD_OPTION = None,
    inventory: INVENTORY_OPTION = None,
    ha: HA_OPTION = None,
    result_store_path: Annotated[
        pathlib.Path, Option(help="Path to store the results")
    ] = "store",
    config_path: CONFIG_OPTION = None,
    target_version: Annotated[
        str | None,
        Option(
            help="The PAN-OS version you are preparing to install, like 11.1.4 or 10.2.7-h3. It makes the disk space "
            "check real, and adds a check that the image is downloaded."
        ),
    ] = None,
    profile: Annotated[
        str | None,
        Option(
            help="A saved choice of checks, settings and target version (made on the web page's readiness page, "
            "kept in readiness-profiles.json next to the inventory)."
        ),
    ] = None,
    backup_path: Annotated[
        pathlib.Path,
        Option(
            help="Where earlier exports are looked for, by the 'recent_backup' check"
        ),
    ] = "backups",
):
    """Runs the 'readiness' or pre-check upgrade commands

    This command will generate a consolidated report and print it to the console. For more complex reporting behavior,
    use the `report` command.
    """
    path = inventory or default_inventory_path()
    try:
        if profile:
            saved = readiness_checks.load_profiles(
                readiness_checks.profiles_path(path)
            ).get(profile)
            if saved is None:
                log.critical(f"There is no readiness profile called '{profile}'")
                raise Exit(code=1)
            selection = saved["checks"]
            target_version = target_version or saved.get("target_version") or None
        else:
            selection = readiness_checks.selection_from_dialect(
                load_config(config_path).pre_checks
            )
        plan = readiness_checks.build_plan(selection, target_version)
    except readiness_checks.ReadinessError as e:
        log.critical(str(e))
        raise Exit(code=1)

    device_list = get_devices_from_argument(device, inventory, username, password, ha)
    results = actions.run_readiness(
        device_list,
        plan,
        pathlib.Path(result_store_path),
        target_version=target_version,
        backup_path=pathlib.Path(backup_path),
    )
    reports = generate_reports_from_store(result_store_path)
    if len(device_list) == 1:
        log.info("Only one device was provided - displaying latest results only")
        print(reports.device_readiness_report_as_rich_table(device_list[0].hostname))
    else:
        print(reports.counts_as_rich_table())
    exit_if_any_failed(results)


@app.command()
def snapshot(
    device: DEVICE_ARGUMENT,
    username: USERNAME_OPTION = None,
    password: PASSWORD_OPTION = None,
    inventory: INVENTORY_OPTION = None,
    ha: HA_OPTION = None,
    snapshot_store_path: Annotated[
        pathlib.Path, Option(help="Path to store the snapshot reports")
    ] = "snapshots",
    config_path: CONFIG_OPTION = None,
):
    """Takes an operational snapshot of the given devices.

    For each device passed, a snapshot will be taken and saved in the passed snapshot store. This can be then used to
    compare with subsequent snapshots. This command does NOT run any tests, it just pulls the data for later
    processing.
    """
    check_config = load_config(config_path).snapshot_config

    device_list = get_devices_from_argument(device, inventory, username, password, ha)
    results = actions.run_snapshot(
        device_list, check_config, pathlib.Path(snapshot_store_path)
    )
    if len(results) == 1 and results[0].success:
        print(
            get_snapshot_data_report(
                pathlib.Path(results[0].output_file)
            ).data_as_rich_table()
        )
    exit_if_any_failed(results)


@app.command()
def compare_snapshots(
    left: Annotated[pathlib.Path, Argument(help="First snapshot")],
    right: Annotated[pathlib.Path, Argument(help="Second snapshot")],
    config_path: CONFIG_OPTION = None,
    result_store_path: Annotated[
        pathlib.Path, Option(help="Path to store the results")
    ] = "store",
):
    """Compares the result of two given snapshots and creates a report. The report is saved, but it is also displayed automatically for convenience"""
    report_config = load_config(config_path).snapshot_comparison_config

    output_file, left_device = actions.compare_snapshot_files(
        left, right, report_config, pathlib.Path(result_store_path)
    )
    if output_file is None:
        print(
            "[bold red]Snapshot comparison is not possible as one, or both, of the snapshots contain null data values."
            " The most likely cause is a device connectivity failure when taking the snapshot data from the device."
            "[/bold red]"
        )
        return
    reports = read_snapshot_report(output_file)
    print(reports.device_snapshot_report_as_rich_table(left_device))


@app.command()
def show_configuration(
    config_path: CONFIG_OPTION = None,
):
    """Displays all the configured tests as they will be run. This is useful to show the defaults for this tool or validate your own provided configuration file."""
    config = load_config(config_path)
    checker = CheckFirewall(None)
    parsed_readiness_config = ConfigParser(
        valid_elements=set(checker._check_method_mapping.keys()),
        requested_config=config.pre_checks,
        explicit_elements=CheckFirewall.EXPLICIT_CHECKS,
    ).prepare_config()

    snaps_list = ConfigParser(
        valid_elements=set(checker._snapshot_method_mapping.keys()),
        requested_config=config.snapshot_config,
    ).prepare_config()

    comparison = SnapshotCompare(None, None)
    parsed_comparison_config = ConfigParser(
        valid_elements=set(comparison._functions_mapping.keys()),
        requested_config=config.snapshot_comparison_config,
    ).prepare_config()

    parsed_config_object = TestConfigs(
        pre_checks=parsed_readiness_config,
        snapshot_config=snaps_list,
        snapshot_comparison_config=parsed_comparison_config,
    )
    print(json.dumps(parsed_config_object.model_dump(), indent=4))


@app.command()
def backup(
    device: DEVICE_ARGUMENT,
    username: USERNAME_OPTION = None,
    password: PASSWORD_OPTION = None,
    inventory: INVENTORY_OPTION = None,
    ha: HA_OPTION = None,
    export_type: Annotated[
        BackupTypeEnum, Option(help="Type of backup to take")
    ] = BackupTypeEnum.configuration,
    backup_path: Annotated[
        pathlib.Path, Option(help="Path to store backups in")
    ] = "backups",
    tech_support_generation_check_interval: Annotated[
        int,
        Option(
            min=1,
            help="Tech support only: how often, in seconds, to ask a firewall whether its tech support file is "
            "ready.",
        ),
    ] = 10,
    tech_support_generation_timeout: Annotated[
        int,
        Option(
            min=1,
            help="Tech support only: the longest, in seconds, to wait for EACH firewall to finish building its "
            "tech support file before giving up on that device (default 900 = 15 minutes). Download time is not "
            "counted.",
        ),
    ] = TECH_SUPPORT_TIMEOUT,
):
    """Backup the configuration of one or more devices to the provided backup_path.

    Files are kept tidy in a subfolder per type, created if needed: configurations/, device-states/ and
    tech-support-files/.
    """
    device_list = get_devices_from_argument(device, inventory, username, password, ha)
    if export_type == BackupTypeEnum.device_state:
        known = load_inventory(inventory or default_inventory_path())
        panoramas = [
            d.hostname for d in device_list if known and known.is_panorama(d.hostname)
        ]
        if panoramas:
            log.critical(
                f"Device states are for firewalls, not Panorama ({', '.join(panoramas)}). Leave it out of the devices."
            )
            raise Exit(code=1)
    results = actions.run_backup(
        device_list,
        export_type,
        pathlib.Path(backup_path),
        tech_support_generation_timeout,
        tech_support_generation_check_interval,
    )
    exit_if_any_failed(results)


@app.command()
def menu(inventory: INVENTORY_OPTION = None):
    """Opens the interactive menu: discover firewalls, export tech support files and device states, run checks.

    The same thing happens when you run `assurance-cli` with no arguments in a terminal. Each choice asks what to
    run it on and how, shows the equivalent one-line command, and asks before starting.
    """
    if not _is_interactive():
        print(
            "[red]The menu needs an interactive terminal. Use the individual commands in scripts.[/red]"
        )
        raise Exit(code=1)
    run_menu(inventory or _default_inventory(create=True))


@app.command()
def web(
    inventory: INVENTORY_OPTION = None,
    host: Annotated[
        str,
        Option(
            help="Address to listen on. Only this machine ('127.0.0.1') is allowed unless --allow-remote is given."
        ),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        Option(
            min=0,
            max=65535,
            help="Port to listen on. The next free port is used if it is busy.",
        ),
    ] = 8765,
    no_browser: Annotated[
        bool, Option("--no-browser", help="Don't open a browser; just print the link.")
    ] = False,
    demo: Annotated[
        bool,
        Option(
            help="Try the interface on made-up firewalls and a temporary inventory. Nothing real is touched."
        ),
    ] = False,
    no_update_check: Annotated[
        bool,
        Option(
            "--no-update-check",
            envvar="UA_NO_UPDATE_CHECK",
            help="Do not ask PyPI whether a newer release exists. By default the page shows it next to the version.",
        ),
    ] = False,
    allow_remote: Annotated[
        bool,
        Option(
            help="Allow listening beyond this machine. The traffic is not encrypted: prefer an SSH tunnel."
        ),
    ] = False,
    backup_path: Annotated[
        pathlib.Path, Option(help="Where exports are saved")
    ] = "backups",
    store_path: Annotated[
        pathlib.Path, Option(help="Where check results are saved")
    ] = "store",
    snapshot_path: Annotated[
        pathlib.Path, Option(help="Where snapshots are saved")
    ] = "snapshots",
    report_path: Annotated[
        pathlib.Path, Option(help="Where reports (capacity, command output) are saved")
    ] = "reports",
):
    """Opens the web interface: every feature of the menu, in your browser.

    It runs on this machine only, protected by a random link printed here, and stops when you press Ctrl-C. The
    command line and the menu keep working exactly as before.
    """
    from upgrade_assurance_cli.web.demo import create_demo_service
    from upgrade_assurance_cli.web.server import make_server, access_url
    from upgrade_assurance_cli.web.service import Service
    import threading
    import webbrowser

    if demo:
        service = create_demo_service()
    else:
        service = Service(
            inventory_path=inventory or _default_inventory(create=True),
            backup_path=pathlib.Path(backup_path),
            store_path=pathlib.Path(store_path),
            snapshot_path=pathlib.Path(snapshot_path),
            report_path=pathlib.Path(report_path),
            check_updates=not no_update_check,
        )
    try:
        server = make_server(service, host, port, allow_remote=allow_remote)
    except (ValueError, OSError) as e:
        print(f"[bold red]{e}[/bold red]")
        raise Exit(code=1)

    url = access_url(server)
    print(
        "\n[bold cyan]PAN-OS Upgrade Assurance[/bold cyan] web interface"
        + (" [yellow](demo: made-up firewalls)[/yellow]" if demo else "")
    )
    print(f"\n  Open this link in your browser:\n\n  [bold]{url}[/bold]\n")
    print(
        "  [dim]The link holds a one-time token that keeps other programs and websites out.[/dim]"
    )
    print("  [dim]Press Ctrl-C here to stop.[/dim]\n")
    if allow_remote and host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "[bold yellow]Warning:[/bold yellow] this is reachable from the network over plain HTTP. "
            "Anyone who sees the link can use it. An SSH tunnel is safer.\n"
        )
    if not no_browser:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[dim]Stopped.[/dim]")
    finally:
        server.server_close()


@app.command()
def validate_inventory(
    file: Annotated[
        pathlib.Path,
        Argument(help="Inventory file to check", exists=True, dir_okay=False),
    ],
):
    """Checks an inventory file and lists every device with its hostname and login (passwords are never shown).

    Nothing is connected to. Catches typos, unset password environment variables and a file that others can read.
    """
    try:
        inventory = load_inventory(file)
    except InventoryError as e:
        log.critical(str(e))
        raise Exit(code=1)
    if print_inventory_report(inventory, file, Console()):
        raise Exit(code=1)


@app.command()
def version():
    """Show the version of this script, then exit"""
    from upgrade_assurance_cli import __version__

    print(
        f"Upgrade Assurance CLI version [bold bright_magenta]{__version__}[/bold bright_magenta]"
    )


@app.command()
def commands(
    device: DEVICE_ARGUMENT,
    command: Annotated[
        list[str],
        Option(
            "--command",
            "-c",
            help="An operational (normal mode) command to run; repeat for more. Put a value in double quotes, for "
            "example -c 'show interface \"ethernet1/1\"'. Configuration mode and commands that need an interactive "
            "terminal (less, tail, ping, ...) cannot be run.",
        ),
    ],
    username: USERNAME_OPTION = None,
    password: PASSWORD_OPTION = None,
    inventory: INVENTORY_OPTION = None,
    ha: HA_OPTION = None,
    store_path: Annotated[
        pathlib.Path, Option(help="Where each device's output is saved")
    ] = "store",
    report_path: Annotated[
        pathlib.Path, Option(help="Where the HTML report is written")
    ] = "reports",
):
    """Runs operational commands on firewalls and Panoramas and writes one report of what each returned.

    Every device runs at the same time. Commands other than show, such as request or clear, can change a device:
    check them before you run them.
    """
    try:
        checked = commands_module.check_all(command)
    except commands_module.CommandError as e:
        log.critical(str(e))
        raise Exit(code=1)
    device_list = get_devices_from_argument(device, inventory, username, password, ha)
    results = actions.run_commands(
        device_list,
        checked,
        pathlib.Path(store_path),
        report_path=pathlib.Path(report_path),
        on_report=lambda report: Console().print(
            f"[green]✔[/green] report: [bold]{report.resolve()}[/bold]\n  open it in a browser."
        ),
    )
    exit_if_any_failed(results)


@app.command()
def connectivity(
    device: DEVICE_ARGUMENT,
    username: USERNAME_OPTION = None,
    password: PASSWORD_OPTION = None,
    inventory: INVENTORY_OPTION = None,
):
    """Logs in to each device and reads its hostname, model, version and HA state from the device itself.

    The HA state is remembered next to the inventory (inventory.state.json), so other commands can be limited with
    --ha, for example to the passive firewalls only. The hostname, serial and model the device reports are
    written into the inventory: blanks are filled in, and a value that changed is replaced.
    """
    device_list = get_devices_from_argument(device, inventory, username, password)
    results = actions.run_connectivity_check(device_list)
    path = inventory or default_inventory_path()
    if path:
        known = known_hosts(load_inventory(path))
        save_facts(
            facts_path(path),
            {
                r.hostname: r.details["facts"]
                for r in results
                if r.success and r.details and r.hostname in known
            },
        )
        learned = {
            r.hostname: r.details
            for r in results
            if r.success and r.details and r.hostname in known
        }
        if learned:
            fill_details(path, learned)
    table = Table(title="Connectivity")
    for column in ("Device", "Result", "HA", "Details"):
        table.add_column(column, overflow="fold")
    for r in results:
        ha = ((r.details or {}).get("facts") or {}).get("ha") or {}
        table.add_row(
            r.label,
            "[green]OK[/green]" if r.success else "[bold red]FAILED[/bold red]",
            ha.get("role", "") if r.success else "",
            r.message,
        )
    Console().print(table)
    exit_if_any_failed(results)


def tsf_files(paths: list[pathlib.Path]) -> list[pathlib.Path]:
    """Tech support files from files and folders. In a folder, only the newest file of each firewall is taken."""
    found: list[pathlib.Path] = []
    for path in paths:
        if path.is_dir():
            newest: dict[str, tuple[int, pathlib.Path]] = {}
            for file in sorted(path.glob("*.tgz")):
                parsed = filenames.parse(file.name)
                parsed = parsed if parsed and parsed.type == "tech-support" else None
                key = parsed.address if parsed else file.name
                moment = parsed.epoch if parsed else int(file.stat().st_mtime)
                if key not in newest or moment > newest[key][0]:
                    newest[key] = (moment, file)
            found.extend(f for _, f in newest.values())
        elif path.is_file():
            found.append(path)
        else:
            log.critical(f"{path} does not exist.")
            raise Exit(code=1)
    return found


@app.command("capacity-limits")
def capacity_limits(
    model: Annotated[
        str | None,
        Argument(help="A firewall model, like PA-440: shows its published limits"),
    ] = None,
    update: Annotated[
        bool,
        Option(
            "--update",
            help="Download the latest limits from Palo Alto Networks' product comparison page and save them as "
            "capacity_limits.yaml in this folder (it is used before the copy that ships with the tool).",
        ),
    ] = False,
    page: Annotated[
        pathlib.Path | None,
        Option(
            help="With --update: the product comparison page saved as HTML, instead of downloading it"
        ),
    ] = None,
    data: Annotated[
        pathlib.Path | None,
        Option(
            help="With --update: the page's product data saved as JSON, instead of downloading it"
        ),
    ] = None,
    check_against: Annotated[
        list[pathlib.Path] | None,
        Option(
            "--check-against",
            help="With --update: the product selection page's comparison exported to .xlsx. Where it disagrees with "
            "the comparison page the lower figure is used, and every difference is listed in the file.",
        ),
    ] = None,
    output: Annotated[
        pathlib.Path | None,
        Option(help="With --update: where to write the limits file"),
    ] = None,
):
    """Shows the published capacity limits of a firewall model, or brings the limits up to date.

    The limits come from https://www.paloaltonetworks.com/products/product-comparison. A limit that is wrong for you
    can be corrected in capacity-overrides.yaml next to the inventory, without touching the downloaded file.
    """
    console = Console()
    if update:
        if bool(page) != bool(data):
            log.critical("Give both --page and --data, or neither to download them.")
            raise Exit(code=1)
        try:
            if page:
                html = page.read_text(encoding="utf-8")
                product_data = data.read_text(encoding="utf-8")
                captured = datetime.date.fromtimestamp(data.stat().st_mtime).isoformat()
            else:
                html, product_data = limits_build.download()
                captured = None
            table = limits_build.build(html, product_data, captured=captured)
            checks = [
                limits_build.crosscheck(
                    table,
                    limits_build.read_selection_xlsx(sheet),
                    "product_selection_xlsx",
                    sheet.name,
                )
                for sheet in check_against or []
            ]
        except (limits_build.LimitsSourceError, OSError) as e:
            log.critical(str(e))
            raise Exit(code=1)
        target = output or pathlib.Path(limits.LIMITS_FILE)
        target.write_text(limits_build.to_yaml(table), encoding="utf-8")
        console.print(
            f"[green]✔[/green] saved {target.resolve()}: {len(table['models'])} models, "
            f"{len(table['fields'])} limits each, captured {table['source']['captured']}."
        )
        for check in checks:
            changed = [d for d in check["differences"] if "used" in d]
            console.print(
                f"  checked against {check['file']}: {len(check['models_compared'])} models, "
                f"{check['figures_compared']} figures, {len(check['differences'])} differences "
                f"({len(changed)} where the lower figure was taken). They are listed in the file."
            )
        return
    inventory = default_inventory_path()
    overrides = (
        inventory.parent if inventory else pathlib.Path.cwd()
    ) / limits.OVERRIDES_FILE
    try:
        table = limits.Limits(overrides=overrides)
    except limits.LimitsError as e:
        log.critical(str(e))
        raise Exit(code=1)
    source = f"{table.source.get('name')}, captured {table.source.get('captured')}"
    if not model:
        console.print(f"{len(table.models)} models. {source}\n")
        console.print(", ".join(table.models))
        console.print("\nShow one with: assurance-cli capacity-limits PA-440")
        return
    found = table.find_model(model)
    card = next(
        (
            (name, entry)
            for name, entry in table.models.items()
            if name.lower() == model.strip().lower() and entry.get("type") == "module"
        ),
        None,
    )
    if not found and card:
        console.print(
            f"{card[0]} is not a firewall: it is a {card[1].get('role', 'card')} for {card[1].get('module_of')}. "
            f"Capacity is judged on the firewall: assurance-cli capacity-limits {card[1].get('module_of', '').split(',')[0]}"
        )
        raise Exit(code=1)
    if not found:
        close = difflib.get_close_matches(model.upper(), list(table.models), n=4)
        console.print(
            f"[yellow]{model} is not in the table.[/yellow]"
            + (f" Did you mean {', '.join(close)}?" if close else "")
            + " VM-Series limits depend on the VM's size and Panorama is not in it."
        )
        raise Exit(code=1)
    sheet = table.datasheet(found)
    out = Table(
        title=f"{found}: published limits",
        caption=f"{source}"
        + (f" · datasheet for PAN-OS {sheet['pan_os']}" if sheet.get("pan_os") else ""),
    )
    for column in ("Category", "Limit", "Value", "Note"):
        out.add_column(column, overflow="fold")
    for row in table.limits_for(found):
        shown = (
            "-"
            if row.raw is None
            else f"{row.raw:,}" if isinstance(row.raw, int) else str(row.raw)
        )
        out.add_row(
            row.category,
            row.label,
            shown
            + (" [yellow](your override)[/yellow]" if row.overridden else "")
            + (
                f" [dim](published {row.published_as}: the lower is used)[/dim]"
                if row.published_as
                else ""
            )
            + (
                " [dim](not published by Palo Alto Networks for this model)[/dim]"
                if row.corrected
                else ""
            ),
            row.note or "",
        )
    console.print(out)


@app.command()
def capacity(
    device: Annotated[
        list[str] | None,
        Argument(
            help="Firewalls to export a tech support file from and analyze: IP or FQDN, a batch from the --inventory "
            "file, or a file of devices. Leave out when using --from-tsf, or give both."
        ),
    ] = None,
    username: USERNAME_OPTION = None,
    password: PASSWORD_OPTION = None,
    inventory: INVENTORY_OPTION = None,
    ha: HA_OPTION = None,
    from_tsf: Annotated[
        list[pathlib.Path] | None,
        Option(
            "--from-tsf",
            help="A tech support file exported earlier, or a folder of them (the newest of each firewall is used), to "
            "analyze instead of or as well as new ones. Nothing is connected to for these.",
        ),
    ] = None,
    store_path: Annotated[
        pathlib.Path, Option(help="Where each firewall's result is saved")
    ] = "store",
    report_path: Annotated[
        pathlib.Path, Option(help="Where the HTML report is written")
    ] = "reports",
    backup_path: Annotated[
        pathlib.Path, Option(help="Where the new tech support files are saved")
    ] = "backups",
    tech_support_generation_timeout: Annotated[
        int,
        Option(
            min=1,
            help="The longest, in seconds, to wait for EACH firewall to finish building its tech support file "
            "(default 900 = 15 minutes). Download time is not counted.",
        ),
    ] = TECH_SUPPORT_TIMEOUT,
    window: Annotated[
        str | None,
        Option(
            help="Judge throughput, sessions and connections per second over a time frame instead of the moment the "
            "file was taken: hour, day, week, month or all (all the file holds). CPU and memory always show the last "
            "hour, 24 hours and 3 days."
        ),
    ] = None,
    stat: Annotated[
        str,
        Option(help="With --window: 'average' or 'peak' (the busiest moment)"),
    ] = "average",
    warning: Annotated[
        float, Option(help="A row is a warning from this % of its limit", min=1, max=99)
    ] = 70,
    critical: Annotated[
        float, Option(help="A row is critical from this % of its limit", min=2, max=100)
    ] = 90,
):
    """Compares what each firewall is using with what its model allows, and writes a report.

    Everything is read from tech support files: a new one is exported from each firewall named, and files exported
    earlier can be given with --from-tsf. Counts rules, objects, zones and so on from the configuration, sessions,
    connections per second and throughput from the firewall's own readings, and CPU and memory over the last 3 days,
    and sets each against the model's published limit (see 'assurance-cli capacity-limits'). The report is one HTML
    file you can open in a browser and print to PDF.
    """
    if not device and not from_tsf:
        log.critical(
            "Name a firewall to export a tech support file from, or give tech support files with --from-tsf."
        )
        raise Exit(code=1)
    files = tsf_files(from_tsf or [])
    if from_tsf and not files:
        log.critical("No tech support files (*.tgz) were found there.")
        raise Exit(code=1)
    device_list = (
        get_devices_from_argument(device, inventory, username, password, ha)
        if device
        else []
    )
    path = inventory or default_inventory_path()
    try:
        results = actions.run_capacity(
            device_list,
            pathlib.Path(store_path),
            files=files,
            report_path=pathlib.Path(report_path),
            window=window,
            stat=stat,
            warning=warning,
            critical=critical,
            overrides_path=(path.parent if path else pathlib.Path.cwd())
            / limits.OVERRIDES_FILE,
            backup_path=pathlib.Path(backup_path),
            tech_support_timeout=tech_support_generation_timeout,
            on_report=lambda report: Console().print(
                f"[green]✔[/green] report: [bold]{report.resolve()}[/bold]\n  open it in a browser; "
                "it prints to PDF from there."
            ),
        )
    except (ValueError, limits.LimitsError) as e:
        log.critical(str(e))
        raise Exit(code=1)
    if (
        len(results) == 1 and results[0].success
    ):  # one device is not summarized in a table, so say how it is doing
        Console().print(f"{results[0].label}: {results[0].message}")
    exit_if_any_failed(results)
