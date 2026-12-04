"""Checking an inventory and showing, without revealing any password, who would log in where."""

import os
import pathlib

from rich.console import Console
from rich.table import Table

from upgrade_assurance_cli.cli.inventory import Inventory, expand_targets
from upgrade_assurance_cli.cli.runner import through_panorama


def _entries(inventory: Inventory):
    entries = [*inventory.panoramas, *inventory.firewalls]
    for batch in inventory.all_batches():
        entries.extend(batch.host_entries())
    return entries


def inventory_problems(
    inventory: Inventory, path: pathlib.Path | None = None
) -> list[str]:
    """Things worth fixing before a real run."""
    problems: list[str] = []

    for batch in inventory.all_batches():
        if not batch.hosts:
            problems.append(f"Batch '{batch.name}' has no devices.")

    wanted: dict[str, str] = {}
    for holder, where in [(e, e.host) for e in _entries(inventory)] + [
        (b, f"batch '{b.name}'") for b in inventory.all_batches()
    ]:
        if holder.password_env and holder.password_env not in os.environ:
            wanted.setdefault(holder.password_env, where)
    for variable, where in wanted.items():
        problems.append(
            f"Environment variable {variable} (used by {where}) is not set, so that login will be asked for."
        )

    for host in sorted(
        {e.host for e in _entries(inventory) if through_panorama(e.host)}
    ):
        problems.append(
            f"{host} is written <panorama>:<serial>, which is not supported. "
            "Replace it with the firewall's own management address."
        )

    _, conflicts = inventory._host_index()
    for host in sorted(conflicts):
        problems.append(
            f"{host} is listed more than once with different logins; naming it directly uses the first one."
        )

    if path and os.name == "posix" and path.exists():
        has_password = any(e.password for e in _entries(inventory)) or any(
            b.password for b in inventory.all_batches()
        )
        mode = path.stat().st_mode & 0o777
        if has_password and mode & 0o077:
            problems.append(
                f"{path} holds passwords but can be read by other users (mode {mode:o}). "
                f"Restrict it with: chmod 600 {path}"
            )
    return problems


def print_inventory_report(
    inventory: Inventory, path: pathlib.Path | None, console: Console
) -> int:
    """Prints every device with its hostname, user and whether its password is set. Returns the problem count."""
    names = inventory.host_names()
    table = Table(title=f"Inventory: {path}" if path else "Inventory")
    table.add_column("Group", no_wrap=True)
    table.add_column("Device", overflow="fold")
    table.add_column("Hostname", overflow="fold")
    table.add_column("User")
    table.add_column("Password")

    groups = [("panoramas", [p.host for p in inventory.panoramas])]
    groups += [
        (f"Panorama batch: {b.name}", [b.name]) for b in inventory.panorama_batches
    ]
    groups.append(("firewalls", [f.host for f in inventory.firewalls]))
    groups += [(f"batch: {b.name}", [b.name]) for b in inventory.batches]

    devices: set[str] = set()
    unnamed: set[str] = set()
    asked = "[yellow]asked when run[/yellow]"
    for group, targets in groups:
        for device, creds in expand_targets(targets, inventory):
            devices.add(device)
            name = names.get(device)
            if not name:
                unnamed.add(device)
            table.add_row(
                group,
                device,
                name or "[dim]-[/dim]",
                creds.user or asked,
                "set" if creds.password is not None else asked,
            )

    if not devices:
        console.print(
            "[yellow]The inventory does not contain any devices yet.[/yellow]"
        )
        return 1

    console.print(table)
    problems = inventory_problems(inventory, path)
    console.print(
        f"\n{len(inventory.all_batches())} batches, {len(devices)} devices "
        f"({len(devices) - len(unnamed)} with a hostname)."
    )
    if unnamed:
        console.print(
            "[dim]Hostnames are filled in by 'Discover firewalls from Panorama' and by "
            "'Check connectivity'.[/dim]"
        )
    if problems:
        console.print("\n[bold yellow]Worth fixing:[/bold yellow]")
        for problem in problems:
            console.print(f"  [yellow]•[/yellow] {problem}")
    else:
        console.print("[green]No problems found.[/green]")
    return len(problems)
