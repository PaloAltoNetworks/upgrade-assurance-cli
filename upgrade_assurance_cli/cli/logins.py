"""Deciding how to ask for logins that the inventory doesn't have.

When several devices have no username/password in the inventory, there are three sensible ways to get them:

* one login for all of them (the usual case: the same account on every firewall)
* one login per batch (different customers or sites, one account each)
* a separate login for each device

`build_fallback` asks which (when there is a real choice) and returns the object that `resolve_devices` uses to ask.
The actual prompting is passed in, so the same logic serves the menu and the one-line commands.
"""

from typing import Callable

from upgrade_assurance_cli.cli.inventory import CredentialPrompter, KeyedPrompter

ALL, PER_BATCH, PER_DEVICE = "all", "batch", "each"


def build_fallback(
    needs: dict[str, list[str]],
    username: str | None,
    password: str | None,
    ask: Callable[[str, bool], str],
    choose: Callable[[dict[str, list[str]]], str],
    label: Callable[[str], str] = lambda host: host,
) -> CredentialPrompter | KeyedPrompter:
    """The fallback for devices that need a login.

    `needs` is `missing_logins(...)`. `ask(message, secret)` prompts for one value. `choose(needs)` picks ALL,
    PER_BATCH or PER_DEVICE and is only called when there is more than one device to ask about.
    `username`/`password` (command line or environment) are used for every device and never asked for.
    """
    total = sum(len(hosts) for hosts in needs.values())

    def shared() -> CredentialPrompter:
        return CredentialPrompter(
            username,
            password,
            lambda text, hide_input=False: ask(text.capitalize(), hide_input),
        )

    if total <= 1:
        return shared()
    strategy = choose(needs)
    if strategy == ALL:
        return shared()

    group_of = {host: group for group, hosts in needs.items() for host in hosts}
    if strategy == PER_BATCH:
        key_of = lambda host: group_of.get(host, host)  # noqa: E731

        def describe(key: str) -> str:
            if key == "typed addresses":
                return "the addresses you typed"
            if key == "devices file":
                return "the devices file"
            return f"batch '{key}'" if key in needs else label(key)

    else:
        key_of = lambda host: host  # noqa: E731

        def describe(key: str) -> str:
            return label(key)

    def make(key: str) -> CredentialPrompter:
        return CredentialPrompter(
            username,
            password,
            lambda text, hide_input=False: ask(
                f"{text.capitalize()} for {describe(key)}", hide_input
            ),
        )

    return KeyedPrompter(key_of, make)
