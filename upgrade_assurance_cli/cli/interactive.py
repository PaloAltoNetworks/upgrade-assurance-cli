"""The interactive menu: `assurance-cli` with no arguments, or `assurance-cli menu`.

Everything here is a guided front end over the same functions the one-line commands use (see `actions.py`). Each flow
asks what to run it on and how, shows a plan (with the equivalent one-line command, to learn from or script), asks for
confirmation, then runs it with live progress.

All questions go through a `Prompter`, so the flows can be driven by scripted answers in tests. A prompter returns
None when the user cancels (Ctrl-C), and that always means "go back to the menu".
"""

import datetime
import os
import pathlib
import re
import shlex
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table

from upgrade_assurance_cli.cli import actions
from upgrade_assurance_cli.cli.facts import facts_path, save_facts
from upgrade_assurance_cli.cli.discovery import (
    DiscoveredFirewall,
    ExistingEntry,
    add_firewalls_to_inventory,
    fetch_firewalls,
    find_existing,
    fill_details,
    known_hosts,
)
from upgrade_assurance_cli.cli.exporter import (
    BACKUP_SUBFOLDERS,
    TECH_SUPPORT_TIMEOUT,
    BackupTypeEnum,
)
from upgrade_assurance_cli.cli.inventory import (
    CredentialPrompter,
    Inventory,
    InventoryError,
    ResolvedDevice,
    load_inventory,
    missing_logins,
    resolve_devices,
)
from upgrade_assurance_cli.cli.inventory_report import print_inventory_report
from upgrade_assurance_cli.cli.logins import ALL, PER_BATCH, PER_DEVICE, build_fallback
from upgrade_assurance_cli.cli.report import (
    generate_reports_from_store,
    read_snapshot_report,
)
from upgrade_assurance_cli.cli.results import (
    DeviceResult,
    device_label,
    friendly_error,
    report_results,
)
from upgrade_assurance_cli.cli.utils import load_config

# ----------------------------------------------------------------------------------------------------------------
# Prompting
# ----------------------------------------------------------------------------------------------------------------


class Cancelled(Exception):
    """The user backed out of a question; the current flow stops and the menu comes back."""


class Prompter(Protocol):
    def select(
        self, message: str, choices: list[tuple[str, Any]], shortcuts: bool = False
    ) -> Any: ...

    def checkbox(
        self,
        message: str,
        choices: list[tuple[str, Any, bool, str | None]],
        required: bool = True,
    ) -> list | None: ...

    def text(
        self,
        message: str,
        default: str = "",
        validate: Callable[[str], bool | str] | None = None,
    ) -> str | None: ...

    def password(self, message: str) -> str | None: ...

    def confirm(self, message: str, default: bool = True) -> bool | None: ...

    def pause(self) -> None: ...


class QuestionaryPrompter:
    """Arrow-key menus, checkboxes with type-to-search, and hidden password entry."""

    @staticmethod
    def _style():
        import questionary

        return questionary.Style(
            [
                ("qmark", "fg:#00afff bold"),
                ("question", "bold"),
                ("pointer", "fg:#00afff bold"),
                ("highlighted", "fg:#00afff bold"),
                ("selected", "fg:#5fd75f"),
                ("answer", "fg:#5fd75f bold"),
                ("instruction", "fg:#808080"),
            ]
        )

    def select(self, message, choices, shortcuts=False):
        import questionary

        return questionary.select(
            message,
            choices=[
                questionary.Choice(title, value=value) for title, value in choices
            ],
            style=self._style(),
            use_shortcuts=shortcuts,
        ).ask()

    def checkbox(self, message, choices, required=True):
        import questionary

        return questionary.checkbox(
            message,
            choices=[
                questionary.Choice(
                    title, value=value, checked=checked, disabled=disabled
                )
                for title, value, checked, disabled in choices
            ],
            style=self._style(),
            validate=(
                (lambda picked: True if picked else "Select at least one (space bar)")
                if required
                else None
            ),
            use_search_filter=True,
            use_jk_keys=False,
            instruction="(space = toggle, a = all, i = invert, type to search, enter = confirm)",
        ).ask()

    def text(self, message, default="", validate=None):
        import questionary

        return questionary.text(
            message, default=default, validate=validate, style=self._style()
        ).ask()

    def password(self, message):
        import questionary

        return questionary.password(message, style=self._style()).ask()

    def confirm(self, message, default=True):
        import questionary

        return questionary.confirm(message, default=default, style=self._style()).ask()

    def pause(self):
        import questionary

        questionary.press_any_key_to_continue(
            "Press any key to return to the menu...", style=self._style()
        ).ask()


# ----------------------------------------------------------------------------------------------------------------
# The menu
# ----------------------------------------------------------------------------------------------------------------

MENU = [
    ("🔎  Discover firewalls from Panorama  →  add them to the inventory", "discover"),
    ("📦  Export tech support files", "tsf"),
    ("💾  Export device states", "device_state"),
    ("🗂   Export running configurations", "configuration"),
    ("✅  Pre-upgrade readiness checks", "readiness"),
    ("📸  Take a snapshot  (pre-upgrade baseline)", "snapshot"),
    (
        "🔁  Post-upgrade check  (snapshot now, compare with the baseline)",
        "post_upgrade",
    ),
    ("📈  Capacity report", "capacity"),
    ("🩺  Check connectivity and logins  (also reads each hostname)", "connectivity"),
    ("🧾  Validate the inventory", "validate"),
    ("📋  Show the latest results", "results"),
    ("📂  Switch inventory file", "switch"),
    ("👋  Quit", "quit"),
]

DEFAULT_TSF_MINUTES = TECH_SUPPORT_TIMEOUT // 60


@dataclass
class Selection:
    targets: list[str]  # what to pass on the command line: batch names and/or addresses
    devices: list[ResolvedDevice]


def _whole_number(value: str) -> bool | str:
    return (
        value.strip().isdigit() and int(value) >= 1 or "Enter a whole number, 1 or more"
    )


class Menu:
    def __init__(
        self,
        prompter: Prompter | None = None,
        console: Console | None = None,
        inventory_path: pathlib.Path | None = None,
        backup_path: pathlib.Path = pathlib.Path("backups"),
        store_path: pathlib.Path = pathlib.Path("store"),
        snapshot_path: pathlib.Path = pathlib.Path("snapshots"),
        fetch: Callable[..., list[DiscoveredFirewall]] = fetch_firewalls,
    ):
        self.p = prompter or QuestionaryPrompter()
        self.console = console or Console()
        self.inventory_path = pathlib.Path(inventory_path) if inventory_path else None
        self.backup_path = pathlib.Path(backup_path)
        self.store_path = pathlib.Path(store_path)
        self.snapshot_path = pathlib.Path(snapshot_path)
        self.fetch = fetch

    # ---- small helpers ------------------------------------------------------------------------------------

    def _need(self, value):
        if value is None:
            raise Cancelled
        return value

    def _select(self, message, choices, shortcuts=False):
        return self._need(self.p.select(message, choices, shortcuts=shortcuts))

    def _checkbox(self, message, choices, required=True):
        if not any(not disabled for _, _, _, disabled in choices):
            # The prompt library cannot show a list in which nothing can be selected
            self.console.print("[yellow]There is nothing to choose from here.[/yellow]")
            raise Cancelled
        return self._need(self.p.checkbox(message, choices, required=required))

    def _text(self, message, default="", validate=None):
        return self._need(
            self.p.text(message, default=default, validate=validate)
        ).strip()

    def _confirm(self, message, default=True) -> bool:
        return bool(self._need(self.p.confirm(message, default=default)))

    def _ask_number(self, message, default: int) -> int:
        return int(self._text(message, str(default), _whole_number))

    def load_inventory(self) -> Inventory | None:
        """The inventory as it is on disk right now (flows change the file), or None if there isn't a usable one."""
        if not self.inventory_path or not self.inventory_path.exists():
            return None
        try:
            return load_inventory(self.inventory_path)
        except InventoryError as e:
            self.console.print(f"[bold red]{e}[/bold red]")
            return None

    def _ask_inventory_path(self, must_exist: bool) -> pathlib.Path:
        default = str(self.inventory_path or "inventory.yaml")
        while True:
            path = pathlib.Path(
                self._text("Path to the inventory file", default)
            ).expanduser()
            if path.exists() or not must_exist:
                return path
            self.console.print(f"[yellow]{path} does not exist.[/yellow]")

    def _status_line(self) -> str:
        inventory = self.load_inventory()
        if inventory is None:
            where = f" ({self.inventory_path})" if self.inventory_path else ""
            return (
                f"[yellow]No inventory loaded{where}.[/yellow] 'Discover firewalls from Panorama' can create one, "
                f"or use 'Switch inventory file'."
            )
        known = known_hosts(inventory)
        named = sum(1 for name in known.values() if name)
        return (
            f"Inventory [bold]{self.inventory_path}[/bold]: {len(inventory.batches)} batches, "
            f"{len(known)} devices ({named} with a hostname)"
        )

    def _login_for(self, what: str) -> CredentialPrompter:
        """A prompter that asks for `what`'s username/password, once, when (and only if) one is missing."""

        def ask(text: str, hide_input: bool = False) -> str:
            value = (
                self.p.password(f"Password for {what}")
                if hide_input
                else self.p.text(f"Username for {what}")
            )
            return self._need(value)

        return CredentialPrompter(
            os.environ.get("UA_USERNAME"), os.environ.get("UA_PASSWORD"), ask
        )

    def _choose_login_strategy(
        self, needs: dict[str, list[str]], names: dict[str, str]
    ) -> str:
        """Lists the devices without a login and asks whether one login serves them all."""
        total = sum(len(hosts) for hosts in needs.values())
        self.console.print(
            f"\n[yellow]{total} devices have no username/password in the inventory:[/yellow]"
            f" [dim](a device that has its own login, or whose batch has one, keeps it)[/dim]"
        )
        for group, hosts in list(needs.items())[:8]:
            what = (
                f"batch '{group}'"
                if group not in ("typed addresses", "devices file")
                else group
            )
            self.console.print(f"  • {what}: {len(hosts)} devices")
        if len(needs) > 8:
            self.console.print(f"  • ... and {len(needs) - 8} more groups")

        choices = [(f"One login for all {total} devices", ALL)]
        if len(needs) > 1:
            choices.append(
                (f"One login for each batch ({len(needs)} logins)", PER_BATCH)
            )
        choices.append(
            (f"A different login for each device ({total} logins)", PER_DEVICE)
        )
        return self._select("How should I get their login?", choices)

    # ---- choosing devices ---------------------------------------------------------------------------------

    def choose_devices(self, purpose: str) -> Selection:
        inventory = self.load_inventory()
        names = inventory.host_names() if inventory else {}

        how_choices: list[tuple[str, str]] = []
        if inventory and inventory.batches:
            how_choices.append(("A batch from the inventory", "batch"))
        if inventory and known_hosts(inventory):
            how_choices.append(("Individual devices from the inventory", "devices"))
        if inventory and (inventory.batches or inventory.firewalls):
            how_choices.append(("Every firewall in the inventory", "all"))
        how_choices.append(("Type addresses myself", "manual"))

        how = (
            self._select(f"Which devices for {purpose}?", how_choices)
            if len(how_choices) > 1
            else "manual"
        )

        if how == "batch":
            picked = self._checkbox(
                "Which batches?",
                [
                    (f"{b.name}  ({len(b.hosts)} devices)", b.name, False, None)
                    for b in inventory.batches
                ],
            )
            targets = list(picked)
        elif how == "devices":
            batches_of: dict[str, list[str]] = {}
            for b in inventory.batches:
                for entry in b.host_entries():
                    batches_of.setdefault(entry.host, []).append(b.name)
            panoramas = {p.host for p in inventory.panorama_entries()}
            choices = []
            for host in known_hosts(inventory):
                where = ", ".join(batches_of.get(host, [])) or (
                    "Panorama" if host in panoramas else "firewalls"
                )
                choices.append(
                    (
                        f"{device_label(host, names.get(host)):<44} {where}",
                        host,
                        False,
                        None,
                    )
                )
            targets = list(self._checkbox("Which devices?", choices))
        elif how == "all":
            targets = [b.name for b in inventory.batches] + [
                f.host for f in inventory.firewalls
            ]
        else:
            if inventory is None:
                self.console.print(
                    "[dim]No inventory loaded: you will be asked for a login. Discover firewalls from Panorama "
                    "to build one.[/dim]"
                )
            raw = self._text(
                "Addresses, separated by spaces or commas",
                validate=lambda v: bool(v.strip()) or "Enter at least one address",
            )
            targets = [t for t in re.split(r"[\s,]+", raw) if t]

        env_user, env_password = os.environ.get("UA_USERNAME"), os.environ.get(
            "UA_PASSWORD"
        )
        needs = missing_logins(targets, inventory, env_user, env_password)
        fallback = build_fallback(
            needs,
            env_user,
            env_password,
            ask=lambda message, secret: self._need(
                self.p.password(message) if secret else self.p.text(message)
            ),
            choose=lambda found: self._choose_login_strategy(found, names),
            label=lambda host: device_label(host, names.get(host)),
        )
        devices = resolve_devices(targets, inventory, fallback)
        if not devices:
            self.console.print("[yellow]No devices selected.[/yellow]")
            raise Cancelled
        return Selection(targets, devices)

    def _command(self, sub: str, selection: Selection, extra: list[str]) -> str:
        parts = ["assurance-cli", sub, *selection.targets]
        if self.inventory_path and self.inventory_path.exists():
            parts += ["--inventory", str(self.inventory_path)]
        return shlex.join(parts + extra)

    def _confirm_plan(
        self,
        heading: str,
        rows: list[tuple[str, str]],
        selection: Selection,
        command: str,
    ) -> bool:
        details = Table.grid(padding=(0, 2))
        for key, value in rows:
            details.add_row(f"[bold]{key}[/bold]", value)

        devices = Table(show_header=True, header_style="bold", box=None, padding=(0, 2))
        devices.add_column("Device")
        devices.add_column("User")
        for device in selection.devices[:8]:
            devices.add_row(device_label(device.hostname, device.name), device.username)
        extra = len(selection.devices) - 8
        if extra > 0:
            devices.add_row(f"[dim]... and {extra} more[/dim]", "")

        self.console.print(
            Panel(
                Group(details, "", devices),
                title=f"[bold]{heading}[/bold]",
                border_style="cyan",
            )
        )
        self.console.print(f"[dim]Equivalent command:[/dim] {command}\n")
        if not self._confirm("Start?", True):
            self.console.print("[dim]Nothing was started.[/dim]")
            return False
        return True

    def _finish(self, results: list[DeviceResult], where: str | None = None):
        failed = report_results(results)
        ok = [r for r in results if r.success]
        if len(results) == 1 and ok:
            self.console.print(
                f"[green]✔[/green] {ok[0].label}: {ok[0].output_file or ok[0].message or 'done'}"
            )
        elif ok and not failed:
            self.console.print(f"[green]All {len(ok)} devices succeeded.[/green]")
        if where and ok:
            self.console.print(f"Saved under [bold]{where}[/bold]")

    # ---- the loop -----------------------------------------------------------------------------------------

    def run(self):
        self.console.print(
            Panel.fit(
                "[bold cyan]PAN-OS Upgrade Assurance[/bold cyan]\n[dim]Pick an action. Ctrl-C backs out of any "
                "question.[/dim]",
                border_style="cyan",
            )
        )
        while True:
            self.console.print(self._status_line())
            choice = self.p.select("What would you like to do?", MENU, shortcuts=True)
            if choice in (None, "quit"):
                self.console.print("[dim]Goodbye.[/dim]")
                return
            try:
                getattr(self, f"flow_{choice}")()
            except Cancelled:
                self.console.print("[dim]Cancelled.[/dim]")
            except InventoryError as e:
                self.console.print(f"[bold red]{e}[/bold red]")
            except KeyboardInterrupt:
                self.console.print("\n[yellow]Interrupted.[/yellow]")
            self.p.pause()

    # ---- discovering firewalls ----------------------------------------------------------------------------

    def flow_discover(self):
        if self.inventory_path is None:
            self.inventory_path = self._ask_inventory_path(must_exist=False)
        if self.inventory_path.exists() and self.load_inventory() is None:
            self.console.print(
                "[yellow]Fix the inventory file first (see above), then try again.[/yellow]"
            )
            return

        sources = self._choose_panoramas()
        for index, (host, user, password) in enumerate(sources):
            try:
                with self.console.status(
                    f"Asking {host} for the firewalls it manages..."
                ):
                    found = self.fetch(host, user, password)
            except Exception as e:
                self.console.print(
                    f"[bold red]Could not read from {host}:[/bold red] {friendly_error(e)}"
                )
                if index < len(sources) - 1 and not self._confirm(
                    "Continue with the next Panorama?"
                ):
                    return
                continue
            if not found:
                self.console.print(
                    f"[yellow]{host} does not manage any firewalls.[/yellow]"
                )
                continue
            self._add_discovered(host, found)

    def _choose_panoramas(self) -> list[tuple[str, str, str]]:
        """(address, user, password) for each Panorama to read from, from the inventory or typed in."""
        inventory = self.load_inventory()
        sources: list[tuple[str, str, str]] = []

        typed = inventory is None or not inventory.panorama_entries()
        if not typed:
            names = inventory.host_names()
            choices = [
                (
                    device_label(p.host, names.get(p.host)),
                    p.host,
                    len(inventory.panorama_entries()) == 1,
                    None,
                )
                for p in inventory.panorama_entries()
            ]
            choices.append(
                ("Another Panorama (type its address)", "__other__", False, None)
            )
            picked = self._checkbox(
                "Which Panorama(s) should I read the firewalls from?", choices
            )
            typed = "__other__" in picked
            for host in picked:
                if host == "__other__":
                    continue
                fallback = self._login_for(
                    f"Panorama {host}"
                )  # each Panorama is asked for separately
                creds = inventory.lookup(host)
                sources.append(
                    (
                        host,
                        creds.user if creds.user is not None else fallback.username,
                        (
                            creds.password
                            if creds.password is not None
                            else fallback.password
                        ),
                    )
                )
        if typed:
            host = self._text(
                "Panorama address",
                validate=lambda v: bool(v.strip()) or "Enter an address",
            )
            user = self._text("Username")
            password = self._need(self.p.password("Password"))
            sources.append((host, user, password))
        return sources

    def _panorama_login(self, host: str):
        """The Panorama's own entry in the inventory, if it has one."""
        inventory = self.load_inventory()
        if not inventory:
            return None
        return next((p for p in inventory.panorama_entries() if p.host == host), None)

    @staticmethod
    def _where_text(entries: list[ExistingEntry]) -> str:
        """'batch 'lab_batch'' or, for a match on serial under another address, 'batch 'x' as 10.1.1.9 (same serial)'."""
        parts = []
        for entry in entries:
            part = entry.where
            if entry.matched_by == "serial":
                part += f" as {entry.host} (same serial)"
            parts.append(part)
        return ", ".join(dict.fromkeys(parts))

    def _add_discovered(self, panorama: str, found: list[DiscoveredFirewall]):
        inventory = self.load_inventory()
        existing = {i: find_existing(inventory, fw) for i, fw in enumerate(found)}

        if not any(fw.ip for fw in found):
            self._explain_no_addresses(panorama, found)
            return

        choices = []
        for i, fw in enumerate(found):
            entries = existing[i]
            missing = sorted({m for e in entries for m in e.missing_for(fw)})
            if entries:
                status = f"[already in {self._where_text(entries)}" + (
                    f"; will fill in {', '.join(missing)}]" if missing else "]"
                )
            else:
                status = ""
            title = (
                f"{fw.hostname or '-':<26} {fw.ip or 'no IP':<16} {fw.serial:<16} {fw.model:<9} "
                f"{fw.sw_version:<11} {'connected' if fw.connected else 'DISCONNECTED'}"
                f"{' · HA ' + fw.ha_state if fw.ha_state else ''}  {status}"
            ).rstrip()
            checked = bool(fw.ip) and ((not entries and fw.connected) or bool(missing))
            choices.append(
                (title, i, checked, None if fw.ip else "no management IP known")
            )

        self.console.print(
            f"\n[bold]{panorama}[/bold] manages {len(found)} firewalls "
            f"({sum(bool(v) for v in existing.values())} already in the inventory)."
        )
        picked = self._checkbox(
            "Which firewalls should be added to the inventory?", choices
        )

        default_batch = f"{panorama}_firewalls"
        batch = self._text(
            "Batch name (an existing batch name adds to that batch)",
            default_batch,
            lambda v: bool(v.strip()) or "Enter a name",
        )

        already = [(found[i], existing[i]) for i in picked if existing[i]]
        new = [found[i] for i in picked if not existing[i] and found[i].ip]
        policy = self._ask_existing_policy(already, batch) if already else "update"

        def in_target(entries: list[ExistingEntry]) -> bool:
            return any(e.batch == batch and e.matched_by == "address" for e in entries)

        also = (
            [fw for fw, entries in already if not in_target(entries)]
            if policy == "also_add"
            else []
        )
        adding = new + also
        batch_exists = inventory is not None and inventory.get_batch(batch) is not None

        user = password = password_env = None
        if adding and not batch_exists:
            user, password, password_env = self._ask_batch_login(panorama)
        elif adding:
            self.console.print(
                f"[dim]Adding to the existing batch '{batch}'; its login is unchanged.[/dim]"
            )

        fills = [
            (fw, entries)
            for fw, entries in already
            if policy != "skip" and any(e.missing_for(fw) for e in entries)
        ]
        if not adding and not fills:
            self.console.print(
                "[bold]Nothing to change:[/bold] every selected firewall is already in the inventory with its "
                "details, or was left alone."
            )
            return

        self._print_plan(batch, batch_exists, new, also, already, fills, policy)
        if not self._confirm("Write to the inventory?", True):
            self.console.print("[dim]The inventory was not changed.[/dim]")
            return

        chosen = [found[i] for i in picked]
        # the login is written on each firewall's own entry, so each can be changed or removed on its own later
        device_logins = (
            {fw.ip: (user, password, password_env) for fw in chosen if fw.ip}
            if (user or password or password_env)
            else None
        )
        result = add_firewalls_to_inventory(
            self.inventory_path,
            chosen,
            batch,
            existing=policy,
            device_logins=device_logins,
        )
        self.console.print(
            f"[green]✔[/green] added {len(result.added)}, filled in details for {len(result.updated)}, "
            f"left {len(result.skipped)} as they were."
            + (f" Previous file kept as {result.backup}." if result.backup else "")
        )
        for fw in result.updated:
            self.console.print(
                f"  [dim]updated {fw.label} in {', '.join(result.where_updated.get(fw.ip, []))}[/dim]"
            )
        for fw, reason in result.skipped:
            self.console.print(f"  [dim]skipped {fw.label}: {reason}[/dim]")
        if result.added:
            self.console.print(
                f"Run it with: [bold]assurance-cli backup {batch} --inventory {self.inventory_path} "
                f"--export-type tech-support[/bold]"
            )

    def _ask_existing_policy(
        self, already: list[tuple[DiscoveredFirewall, list[ExistingEntry]]], batch: str
    ) -> str:
        """Calls out the selected firewalls that are already in the inventory, and asks what to do with them."""
        table = Table(
            title=f"{len(already)} of the selected firewalls are already in the inventory",
            title_justify="left",
        )
        for column in ("Firewall", "Already in", "Matched by", "Panorama can add"):
            table.add_column(column, overflow="fold")
        for fw, entries in already:
            missing = sorted({m for e in entries for m in e.missing_for(fw)})
            table.add_row(
                fw.label,
                self._where_text(entries),
                "/".join(dict.fromkeys(e.matched_by for e in entries)),
                ", ".join(missing) or "[dim]nothing new[/dim]",
            )
        self.console.print(table)
        return self._select(
            "What should happen to them?",
            [
                (
                    "Update them where they already are: fill in the missing hostname, serial and model (recommended)",
                    "update",
                ),
                (
                    f"Update them there AND also add them to the batch '{batch}'",
                    "also_add",
                ),
                ("Leave them exactly as they are", "skip"),
            ],
        )

    def _print_plan(self, batch, batch_exists, new, also, already, fills, policy):
        c = self.console
        target = (
            f"the existing batch '{batch}'"
            if batch_exists
            else f"a new batch '{batch}'"
        )
        c.print(
            f"\n[bold]Plan[/bold] for [bold]{self.inventory_path}[/bold] (appended at the end; a .bak copy is kept):"
        )
        if new:
            c.print(f"  • {len(new)} new firewalls → added to {target}")
        for fw, entries in fills:
            c.print(
                f"  • {fw.label} is already in {self._where_text(entries)} → its "
                f"{', '.join(sorted({m for e in entries for m in e.missing_for(fw)}))} will be filled in there"
            )
        if also:
            c.print(
                f"  • {len(also)} already-listed firewalls → also added to {target}. A firewall can be in several "
                f"batches; the batch you run decides which login is used."
            )
        left = [
            fw
            for fw, _ in already
            if fw not in [f for f, _ in fills] and fw not in also
        ]
        if left:
            c.print(
                f"  • {len(left)} already in the inventory → "
                + (
                    "left alone"
                    if policy == "skip"
                    else "nothing new to add, left as they are"
                )
            )
        if not new and not also:
            c.print("  • No new batch is created: nothing is being added to one.")

    def _explain_no_addresses(self, panorama: str, found: list[DiscoveredFirewall]):
        """None of the firewalls can be added without a management address; show what Panorama did send."""
        self.console.print(
            f"\n[bold yellow]{panorama} manages {len(found)} firewalls but reports no management IP address "
            f"for any of them,[/bold yellow] so none can be added to the inventory."
        )
        table = Table(box=None, padding=(0, 2))
        for column in ("Hostname", "Serial", "Model", "Connected"):
            table.add_column(column)
        for fw in found[:10]:
            table.add_row(
                fw.hostname or "-",
                fw.serial or "-",
                fw.model or "-",
                "yes" if fw.connected else "no",
            )
        self.console.print(table)
        sample = next((fw.raw for fw in found if fw.raw), {})
        if sample:
            fields = ", ".join(f"{k}={v!r}" for k, v in sample.items() if v)
            self.console.print(
                f"[dim]Fields Panorama sent for the first one: {fields}[/dim]"
            )
        self.console.print(
            "[dim]Panorama only shows an address for devices that have connected and reported one. You can add "
            "firewalls by typing their addresses in the other menu choices.[/dim]"
        )

    def _ask_batch_login(self, panorama: str):
        how = self._select(
            "What login do these firewalls use?",
            [
                ("Ask me when I run it (nothing is stored in the file)", "ask"),
                ("The same login as the Panorama", "same"),
                ("Enter a login now (stored in the file)", "enter"),
                (
                    "A username, with the password read from an environment variable",
                    "env",
                ),
            ],
        )
        if how == "ask":
            return None, None, None
        if how == "same":
            entry = self._panorama_login(panorama)
            if entry and (entry.password or entry.password_env):
                return entry.user, entry.password, entry.password_env
            self.console.print(
                "[yellow]That Panorama's password is not stored in the inventory, so it can't be copied. "
                "Enter the login instead.[/yellow]"
            )
            how = "enter"
        user = self._text("Username for these firewalls")
        if how == "env":
            variable = self._text(
                "Name of the environment variable that holds the password",
                validate=lambda v: bool(v.strip()) or "Enter a name",
            )
            return user, None, variable
        return user, self._need(self.p.password("Password for these firewalls")), None

    # ---- exports ------------------------------------------------------------------------------------------

    def _export(self, export_type: BackupTypeEnum, heading: str, purpose: str):
        selection = self.choose_devices(purpose)
        timeout = None
        if export_type == BackupTypeEnum.tech_support_file:
            minutes = self._ask_number(
                "How many minutes should EACH firewall get to build its tech support file? "
                "(large or busy ones can need 10-15; download time is extra)",
                DEFAULT_TSF_MINUTES,
            )
            timeout = minutes * 60
        folder = pathlib.Path(
            self._text("Save into which folder?", str(self.backup_path))
        )

        extra = ["--export-type", export_type.value]
        rows = [
            ("Export", export_type.value),
            ("Devices", f"{len(selection.devices)}"),
        ]
        if timeout:
            extra += ["--tech-support-generation-timeout", str(timeout)]
            rows.append(
                (
                    "Wait per firewall",
                    f"up to {timeout // 60} minutes to build its file",
                )
            )
        if folder != pathlib.Path("backups"):
            extra += ["--backup-path", str(folder)]
        rows.append(("Saved in", f"{folder / BACKUP_SUBFOLDERS[export_type]}/"))

        if not self._confirm_plan(
            heading, rows, selection, self._command("backup", selection, extra)
        ):
            return
        results = actions.run_backup(
            selection.devices, export_type, folder, timeout or TECH_SUPPORT_TIMEOUT, 10
        )
        self._finish(results, str(folder / BACKUP_SUBFOLDERS[export_type]))

    def flow_tsf(self):
        self._export(
            BackupTypeEnum.tech_support_file,
            "Export tech support files",
            "tech support files",
        )

    def flow_device_state(self):
        self._export(
            BackupTypeEnum.device_state, "Export device states", "device states"
        )

    def flow_configuration(self):
        self._export(
            BackupTypeEnum.configuration,
            "Export running configurations",
            "configuration export",
        )

    # ---- upgrade assurance --------------------------------------------------------------------------------

    def flow_readiness(self):
        selection = self.choose_devices("readiness checks")
        extra: list[str] = []
        rows = [
            ("Run", "pre-upgrade readiness checks (default test set)"),
            ("Results in", f"{self.store_path}/"),
        ]
        if not self._confirm_plan(
            "Readiness checks",
            rows,
            selection,
            self._command("readiness", selection, extra),
        ):
            return
        results = actions.run_readiness(
            selection.devices, load_config(None).pre_checks, self.store_path
        )
        reports = generate_reports_from_store(self.store_path)
        if len(selection.devices) == 1:
            self.console.print(
                reports.device_readiness_report_as_rich_table(
                    selection.devices[0].hostname
                )
            )
        else:
            self.console.print(reports.counts_as_rich_table())
        self._finish(results)

    def flow_snapshot(self):
        selection = self.choose_devices("a snapshot")
        extra: list[str] = []
        rows = [
            ("Take", "an operational snapshot (routes, ARP, sessions, licenses, ...)"),
            ("Saved in", f"{self.snapshot_path}/"),
        ]
        if not self._confirm_plan(
            "Snapshot (baseline)",
            rows,
            selection,
            self._command("snapshot", selection, extra),
        ):
            return
        results = actions.run_snapshot(
            selection.devices,
            load_config(None).snapshot_config,
            self.snapshot_path,
        )
        self._finish(results, str(self.snapshot_path))
        if any(r.success for r in results):
            self.console.print(
                "After the upgrade, choose 'Post-upgrade check' to compare against this baseline."
            )

    def flow_post_upgrade(self):
        selection = self.choose_devices("the post-upgrade check")
        baselines = actions.find_baselines(
            selection.devices, self.snapshot_path, self.store_path
        )

        missing = [d for d in selection.devices if baselines[d.hostname] is None]
        if missing:
            self.console.print(
                f"[yellow]No earlier snapshot found for {len(missing)} of {len(selection.devices)} devices "
                f"in {self.snapshot_path}/[/yellow] ({', '.join(device_label(d.hostname, d.name) for d in missing[:5])}"
                f"{'...' if len(missing) > 5 else ''}). They will get a snapshot now, but nothing to compare it with."
            )
        if len(missing) == len(selection.devices) and not self._confirm(
            "Take snapshots anyway, to use as a baseline later?", False
        ):
            return

        rows = [
            ("Step 1", "take a new snapshot of each device"),
            (
                "Step 2",
                f"compare it with the latest earlier snapshot in {self.snapshot_path}/",
            ),
            (
                "Compared",
                f"{len(selection.devices) - len(missing)} of {len(selection.devices)} devices have a baseline",
            ),
        ]
        extra: list[str] = []
        command = (
            self._command("snapshot", selection, extra)
            + "  # then: assurance-cli compare-snapshots <before> <after>"
        )
        if not self._confirm_plan("Post-upgrade check", rows, selection, command):
            return

        results = actions.run_snapshot(
            selection.devices,
            load_config(None).snapshot_config,
            self.snapshot_path,
        )
        comparisons = actions.compare_with_baselines(
            results,
            baselines,
            load_config(None).snapshot_comparison_config,
            self.store_path,
        )
        summary = Table(title="Post-upgrade comparison")
        for column in ("Device", "Compared with", "Passed", "Failed", "Verdict"):
            summary.add_column(column)
        verdicts = {
            "pass": "[green]PASS[/green]",
            "check": "[bold red]CHECK[/bold red]",
            "no_data": "[yellow]no data[/yellow]",
        }
        for c in comparisons:
            summary.add_row(
                c.label,
                f"{c.baseline_taken:%Y-%m-%d %H:%M}",
                "-" if c.passed is None else str(c.passed),
                "-" if c.failed is None else str(c.failed),
                verdicts[c.verdict],
            )

        if summary.row_count:
            self.console.print(summary)
            detail_tables = [
                c.reports.device_snapshot_report_as_rich_table(c.hostname)
                for c in comparisons
                if c.reports is not None
            ]
            if len(detail_tables) <= 3:
                for table in detail_tables:
                    self.console.print(table)
            else:
                self.console.print(
                    "[dim]Details per device: assurance-cli report --device <address>[/dim]"
                )
        self._finish(results)

    def flow_capacity(self):
        selection = self.choose_devices("a capacity report")
        extra: list[str] = []
        rows = [
            (
                "Collect",
                "a new tech support file from each firewall (up to 15 minutes each), then analyze it",
            ),
            (
                "Compare",
                "sessions, throughput, rules, objects, CPU and memory against the model's limits",
            ),
            (
                "Report",
                "one HTML page, saved in reports/ (more options: assurance-cli capacity --help)",
            ),
            ("Saved in", f"{self.store_path}/"),
        ]
        if not self._confirm_plan(
            "Capacity report",
            rows,
            selection,
            self._command("capacity", selection, extra),
        ):
            return
        results = actions.run_capacity(selection.devices, self.store_path)
        if len(results) == 1 and results[0].success:
            reports = generate_reports_from_store(self.store_path)
            self.console.print(
                reports.device_capacity_report_as_rich_table(results[0].hostname)
            )
        self._finish(results)

    def flow_connectivity(self):
        selection = self.choose_devices("the connectivity check")
        rows = [
            ("Check", "log in to each device and read its hostname, model and version")
        ]
        if not self._confirm_plan(
            "Connectivity check", rows, selection, "(interactive only)"
        ):
            return
        results = actions.run_connectivity_check(selection.devices)
        self._finish(results)

        inventory = self.load_inventory()
        if inventory is None:
            return
        known = known_hosts(inventory)
        save_facts(
            facts_path(self.inventory_path),
            {
                r.hostname: r.details["facts"]
                for r in results
                if r.success
                and r.details
                and r.details.get("facts")
                and r.hostname in known
            },
        )  # HA state and the like, so later runs can be limited to active or passive devices
        learned = {
            r.hostname: r.details
            for r in results
            if r.success and r.details and r.hostname in known
        }
        if learned and self._confirm(
            f"Save the hostname, serial and model just read from {len(learned)} devices into the inventory "
            "(blanks filled, a changed hostname, serial or model replaced)?",
            True,
        ):
            result = fill_details(self.inventory_path, learned)
            self.console.print(
                f"[green]✔[/green] filled in the details of {len(result.updated)} devices."
            )

    # ---- inventory and results ----------------------------------------------------------------------------

    def flow_validate(self):
        if self.inventory_path is None:
            self.inventory_path = self._ask_inventory_path(must_exist=True)
        inventory = self.load_inventory()
        if inventory is None:
            self.console.print(
                "[yellow]There is no usable inventory to validate.[/yellow]"
            )
            return
        print_inventory_report(inventory, self.inventory_path, self.console)

    def flow_results(self):
        if not self.store_path.exists() or not any(self.store_path.glob("*.json")):
            self.console.print(
                f"[yellow]No results yet in {self.store_path}/. Run a check first.[/yellow]"
            )
            return
        reports = generate_reports_from_store(self.store_path)
        self.console.print(reports.counts_as_rich_table())
        self.console.print(reports.pass_or_fail_as_rich_string())
        self.console.print(
            "[dim]One device in detail: assurance-cli report --device <address>[/dim]"
        )

    def flow_switch(self):
        self.inventory_path = self._ask_inventory_path(must_exist=False)
        if self.load_inventory() is None and not self.inventory_path.exists():
            self.console.print(
                "[dim]That file doesn't exist yet. 'Discover firewalls from Panorama' will create it.[/dim]"
            )


def run_menu(inventory_path: pathlib.Path | None = None):
    Menu(inventory_path=inventory_path).run()
