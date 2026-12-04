"""Running CLI commands on a firewall or Panorama, for the Run commands page and for custom readiness checks.

Any operational (normal mode) command can be run: show, request, test, debug, clear and the others. It is sent as an
operational request of the XML API, which cannot reach configuration mode. Commands that need an interactive terminal
(configure, less, tail, ping, ssh, ...) cannot be run through the API and are refused with the reason. The API wants a
value (an interface name, an address, a number) in double quotes; a word that cannot be a command keyword is quoted
automatically. The few commands whose API form has an attribute can be given in that XML form, such as
<show><arp><entry name='all'/></arp></show>. The answer is returned as
text: a command that prints text as it is, one that answers with structured data as one `name: value` line for each
value, indented to show what it belongs to.
"""

import re
import xml.etree.ElementTree as ET

MAX_COMMANDS = 20
MAX_LENGTH = 300
_KEYWORD = re.compile(r"[a-z][a-z0-9_-]*")
_TOKEN = re.compile(r'"[^"]*"|\S+')
_XML = re.compile(r"<([a-z][a-z0-9-]*)>.*</\1>", re.S)
# Commands of the interactive terminal only: the XML API refuses them
TERMINAL_ONLY = {
    "configure": "Configuration mode cannot be used: only operational commands can be run.",
    "exit": None, "quit": None, "less": None, "tail": None, "grep": None, "ping": None, "traceroute": None,
    "ssh": None, "telnet": None, "scp": None, "tftp": None, "tcpdump": None,
}  # fmt: skip


class CommandError(ValueError):
    """A command that is not accepted, with a reason that can be shown as it is."""


def is_xml(command: str) -> bool:
    """A command given in the XML API's own form, for the few that a command line cannot express (those whose API form
    has an attribute, such as <show><arp><entry name='all'/></arp></show>)."""
    return bool(_XML.fullmatch(command))


def check(command: str) -> str:
    """The command, tidied, or CommandError saying why it is not accepted."""
    text = " ".join(str(command or "").split())
    if not text:
        raise CommandError("Enter a command.")
    if text.startswith("<"):
        if not is_xml(text) or len(text) > MAX_LENGTH:
            raise CommandError(
                f"'{text[:60]}' is not a command in XML form, such as <show><clock/></show>."
            )
        try:
            ET.fromstring(text)
        except ET.ParseError:
            raise CommandError(f"'{text[:60]}' is not valid XML.")
        _refuse_terminal_only(_XML.fullmatch(text).group(1), text)
        return text
    if len(text) > MAX_LENGTH or any(ord(c) < 32 for c in str(command)):
        raise CommandError(f"'{text[:40]}' is too long or contains control characters.")
    _refuse_terminal_only(text.split()[0], text)
    if "|" in text:
        raise CommandError(
            f"'{text}': filters such as '| match' are not supported. Run the command on its own."
        )
    if text.count('"') % 2:
        raise CommandError(f"'{text}' has an unmatched double quote.")
    return text


def _refuse_terminal_only(first: str, text: str):
    if first in TERMINAL_ONLY:
        raise CommandError(
            f"'{text[:60]}': "
            + (
                TERMINAL_ONLY[first]
                or "this command needs an interactive terminal and cannot be run through the API."
            )
        )


def check_all(commands: list) -> list[str]:
    """Every command tidied and checked, without repeats. Raises CommandError."""
    if not isinstance(commands, list):
        raise CommandError("The commands are not valid.")
    checked = list(dict.fromkeys(check(c) for c in commands if str(c or "").strip()))
    if not checked:
        raise CommandError("Enter at least one command.")
    if len(checked) > MAX_COMMANDS:
        raise CommandError(f"At most {MAX_COMMANDS} commands can be run at once.")
    return checked


def for_api(command: str) -> str:
    """The command as the XML API wants it: every word that cannot be a keyword in double quotes."""
    words = []
    for token in _TOKEN.findall(command):
        quoted = token.startswith('"') or _KEYWORD.fullmatch(token)
        words.append(token if quoted else f'"{token}"')
    return " ".join(words)


def flatten(element: ET.Element | None, depth: int = 0) -> list[str]:
    """Structured output as readable lines: `name: value` for each value, a heading for each group."""
    if element is None:
        return []
    lines = []
    for child in element:
        name = child.get("name")
        label = child.tag if not name else f"{child.tag} {name}"
        text = (child.text or "").strip()
        if len(child):
            lines.append("  " * depth + f"{label}:")
            lines += flatten(child, depth + 1)
        else:
            lines.append("  " * depth + f"{label}: {text}")
    return lines


def output_text(answer: ET.Element) -> str:
    """What a command returned, as text."""
    result = answer.find("./result")
    if result is None:
        return ""
    if len(result):
        return "\n".join(flatten(result))
    return (result.text or "").strip("\n")


def describe_error(error: Exception) -> str:
    """Why a command did not run, in plain words."""
    text = str(error)
    if "not available to xmlapi client" in text or "invalid client cli" in text:
        return "This command needs an interactive terminal and cannot be run through the API."
    if "is unexpected" in text or "is invalid" in text:
        return "The device does not recognize this command. Check its spelling, and put any value in double quotes."
    if "not a valid XML" in text:
        return "The command could not be sent. Put any value in double quotes."
    return ""


def run(firewall, command: str) -> str:
    """Runs one checked command on a connected device (a pan-os-python object) and returns its output as text.
    Raises whatever the device or the connection raises."""
    command = check(command)
    if is_xml(command):
        return output_text(firewall.op(command, cmd_xml=False))
    return output_text(firewall.op(for_api(command)))
