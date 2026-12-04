import os
import pathlib
import enum
import time
from logging import Logger
from xml.etree.ElementTree import tostring, Element

import panos.errors
import requests
import urllib3
from panos.firewall import Firewall
from panos_upgrade_assurance.firewall_proxy import FirewallProxy

from upgrade_assurance_cli.cli.runner import (
    add_serial_to_path,
    get_firewall_proxy_from_args,
    read_serial,
    setup_logger_for_runners,
)
from upgrade_assurance_cli.cli.progress import (
    Cancelled,
    pause,
    reporter_for,
    run_with_progress,
)
from upgrade_assurance_cli.cli.results import DeviceResult, friendly_error
from upgrade_assurance_cli.cli.utils import log

# How long each firewall gets to build its tech support file: 15 minutes, in seconds. The default everywhere (the command
# line, the menu and the web page); large or busy firewalls can need most of it. Download time is extra.
TECH_SUPPORT_TIMEOUT = 900

# Exports deliberately skip certificate verification (management interfaces usually have self-signed certificates).
# urllib3 would repeat its warning for every request, so it's silenced here and reported once per run instead.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class BackupTypeEnum(str, enum.Enum):
    configuration = "configuration"
    device_state = "device-state"
    tech_support_file = "tech-support"


# Each export type is kept in its own folder under the backup path, to keep a large run tidy
BACKUP_SUBFOLDERS = {
    BackupTypeEnum.configuration: "configurations",
    BackupTypeEnum.device_state: "device-states",
    BackupTypeEnum.tech_support_file: "tech-support-files",
}


class ExporterArguments:
    def __init__(
        self,
        username,
        password,
        hostname,
        output_file,
        export_type=BackupTypeEnum.configuration,
        tech_support_generation_timeout: int = TECH_SUPPORT_TIMEOUT,
        tech_support_generation_check_interval: int = 10,
        name=None,
        serial=None,
    ):
        self.serial = serial
        self.name = name
        self.output_file = output_file
        self.username = username
        self.password = password
        self.hostname = hostname
        self.export_type = export_type
        self.tech_support_generation_timeout = tech_support_generation_timeout
        self.tech_support_generation_check_interval = (
            tech_support_generation_check_interval
        )

    @property
    def device_str(self):
        return f"{self.hostname}".replace(":", "-")


def get_device_state(firewall: Firewall, verify: bool = False):
    """Patch variation of the device state command as does not seem to work within XAPI"""
    url = f"https://{firewall.hostname}:{firewall.port}/api"
    params = {
        "key": firewall.api_key,
        "type": "export",
        "category": "device-state",
    }
    return requests.post(url, params=params, verify=verify)


def _job_percent(job_xml: Element) -> int | None:
    """The job's progress percentage as reported by the device, if it gave a usable one."""
    element = job_xml.find("./result/job/progress")
    try:
        return max(0, min(100, int(element.text)))
    except (AttributeError, TypeError, ValueError):
        return None


def get_and_wait_for_job(
    firewall: Firewall,
    job_id: str | int,
    file_log: Logger,
    check_interval: int = 10,
    timeout: int = TECH_SUPPORT_TIMEOUT,
    on_progress=None,
) -> Element:
    """Gets the job by the given ID, waiting for it to finish, and returns the entire job xml if it finishes OK.
    Otherwise, raises `TimeoutError`"""
    if not job_id:
        raise ValueError("Requires job_id")
    status = "ACT"
    started = (
        time.monotonic()
    )  # the limit is real time: each check takes a little longer than its pause
    while status != "FIN" and status and time.monotonic() - started < timeout:
        pause(check_interval)  # like sleeping, but a request to stop is noticed at once
        result = firewall.op(
            f"<show><jobs><id>{job_id}</id></jobs></show>", cmd_xml=False
        )
        status = result.find("./result/job/status").text
        elapsed = int(time.monotonic() - started)
        file_log.info(f"Job {job_id} status: {status} (time: {elapsed})")
        if on_progress:
            on_progress("Generating tech support file", _job_percent(result))

    if status != "FIN":
        raise TimeoutError(
            f"Timed out waiting for {job_id} to finish. Last status: {status}"
        )

    return result.find("./result/job")


class TechSupportError(Exception):
    """Why a firewall did not produce a tech support file, in words that can be shown as they are."""


def _duration(seconds: int) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes} min" + (f" {rest} s" if rest else "") if minutes else f"{rest} s"


def _firewall_is_busy(error: Exception) -> bool:
    """Whether the firewall refused because it is already busy building a tech support file or an activity report.
    ("Another user activity report or techsupport generation is pending. Please try again later.")
    """
    text = str(error).lower()
    return "pending" in text and ("techsupport" in text or "tech support" in text)


def generate_tech_support_file(
    firewall: FirewallProxy,
    file_log: Logger,
    check_interval: int = 10,
    timeout: int = TECH_SUPPORT_TIMEOUT,
    on_progress=None,
    busy_wait: int | None = None,
):
    """Generates a tech support file by starting a job and waiting for it to be finished.

    A firewall that is already building one (somebody else's, or one a stopped run left behind) refuses a second.
    Instead of failing, this waits for it to be free, for up to `busy_wait` seconds (default: `timeout`), and then
    starts its own.

    Returns the job_id if the job completed."""
    busy_wait = timeout if busy_wait is None else busy_wait
    waiting_since = None
    while True:
        try:
            result = firewall._fw.op(
                "<request><tech-support><dump></dump></tech-support></request>",
                cmd_xml=False,
            )
            break
        except panos.errors.PanDeviceXapiError as e:
            if not _firewall_is_busy(e):
                file_log.error(f"Tech support generation command failed: {str(e)}")
                raise TechSupportError(
                    f"The firewall refused to start a tech support file: {e}"
                ) from e
            now = time.monotonic()
            waiting_since = now if waiting_since is None else waiting_since
            waited = int(now - waiting_since)
            if waited >= busy_wait:
                file_log.error(f"Still busy after {waited} s: {e}")
                raise TechSupportError(
                    f"Another tech support file (or activity report) was still being built on this firewall "
                    f"after {_duration(busy_wait)}, so this one could not start. Try again once it has finished."
                ) from e
            file_log.info(
                f"The firewall is busy with another tech support file; waiting ({waited} s)"
            )
            if on_progress:
                on_progress(
                    f"Another tech support file is being built on this firewall: waiting for it ({_duration(waited)})"
                )
            pause(check_interval)

    job_id = result.find("./result/job")
    if job_id is None:
        file_log.error(f"Could not generate tech support file: {tostring(result)}")
        raise TechSupportError(
            "The firewall did not start a tech support job. A tech support file may already be in progress on it."
        )

    job_id = job_id.text

    file_log.info(
        f"Started generation with job id {job_id}: Check interval: {check_interval}, timeout: {timeout}"
    )

    try:
        get_and_wait_for_job(
            firewall._fw, job_id, file_log, check_interval, timeout, on_progress
        )
        return job_id
    except Cancelled:
        file_log.warning(
            f"Stopped waiting for job {job_id}. The firewall may keep building the file for a few minutes."
        )
        raise Cancelled(
            "Cancelled. The firewall may keep building its file for a few minutes."
        )
    except TimeoutError as e:
        file_log.error(f"{e}")
        raise TechSupportError(
            f"Still building the file after {_duration(timeout)}, so it was given up on. "
            "Allow more minutes per firewall and try again."
        ) from e


def download_tech_support_file(
    firewall: Firewall,
    job_id: str | int,
    output_file: pathlib.Path,
    on_progress=None,
):
    """Retrieves the tech support file from the given, completed, job"""
    params = {
        "action": "get",
        "job-id": job_id,
        "type": "export",
        "category": "tech-support",
        "key": firewall.api_key,
    }
    try:
        with requests.get(
            firewall.xapi.uri, params=params, stream=True, verify=False
        ) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            last_reported = -1
            with open(output_file, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    # If you have chunk encoded response uncomment if
                    # and set chunk_size parameter to None.
                    # if chunk:
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress and total:
                        percent = done * 100 // total
                        if percent != last_reported:
                            last_reported = percent
                            on_progress(
                                f"Downloading {done / 1e6:.0f} of {total / 1e6:.0f} MB",
                                percent,
                            )
                    elif on_progress and done // 1_000_000 != last_reported:
                        last_reported = done // 1_000_000
                        on_progress(f"Downloading {done / 1e6:.0f} MB")
    except (
        BaseException
    ):  # a stop, or any failure: never leave half a file that looks like a real one
        if os.path.exists(output_file):
            os.unlink(output_file)
        raise
    return output_file


def export_config(exec_arguments: ExporterArguments) -> DeviceResult:
    """Exports the device configuration from the firewall.

    This supports running-configuration, device-state, or tech support files. Never raises: any failure is returned
    as a failed `DeviceResult`, so one bad device cannot stop the others.
    """
    file_log = setup_logger_for_runners(exec_arguments.device_str)
    try:
        return _export_config(exec_arguments, file_log)
    except Exception as e:
        file_log.critical("Export failed!", exc_info=True)
        return DeviceResult(exec_arguments.hostname, False, friendly_error(e))


def _export_config(exec_arguments: ExporterArguments, file_log: Logger) -> DeviceResult:
    hostname = exec_arguments.hostname
    export_type = exec_arguments.export_type
    progress = reporter_for(hostname)
    progress("Connecting")
    firewall = get_firewall_proxy_from_args(
        exec_arguments.username,
        exec_arguments.password,
        exec_arguments.hostname,
    )
    if (
        not exec_arguments.serial
    ):  # not in the inventory: ask the device, so the file name carries it
        exec_arguments.output_file = add_serial_to_path(
            exec_arguments.output_file, read_serial(firewall)
        )
    file_log.info(f"Exporting {export_type.value} for {exec_arguments.device_str}")
    write_bytes = b""
    if export_type == BackupTypeEnum.device_state:
        progress("Downloading device state")
        result = get_device_state(firewall._fw, verify=False)
        if result.status_code != 200:
            raise RuntimeError(
                f"The device answered the device-state request with HTTP {result.status_code}"
            )
        output_file = str(pathlib.Path(exec_arguments.output_file)) + ".tgz"
        write_bytes = result.content

    elif export_type == BackupTypeEnum.configuration:
        progress("Exporting configuration")
        result = firewall._fw.xapi.export(category=export_type.value)
        output_file = str(pathlib.Path(exec_arguments.output_file)) + ".xml"
        write_bytes = tostring(result)

    if export_type == BackupTypeEnum.tech_support_file:
        progress("Requesting tech support file")
        try:
            job_id = generate_tech_support_file(
                firewall,
                file_log,
                timeout=exec_arguments.tech_support_generation_timeout,
                check_interval=exec_arguments.tech_support_generation_check_interval,
                on_progress=progress,
            )
        except TechSupportError as e:
            return DeviceResult(hostname, False, str(e))
        if not job_id:
            return DeviceResult(
                hostname,
                False,
                "The device did not produce a tech support file (see the device log for the reason)",
            )
        output_file = str(pathlib.Path(exec_arguments.output_file)) + ".tgz"
        file_log.info(
            f"Downloading tech support file to {output_file} from job {job_id}"
        )
        download_tech_support_file(
            firewall._fw, job_id, output_file, on_progress=progress
        )
        return DeviceResult(hostname, True, output_file=output_file)

    if not write_bytes:
        return DeviceResult(
            hostname, False, f"The device returned no {export_type.value} data"
        )

    progress("Saving")
    file_log.info(f"Saving config to {output_file}")

    with open(output_file, "wb") as file:
        file.write(write_bytes)
    return DeviceResult(hostname, True, output_file=output_file)


def pooled_take_config_backup(
    exec_args: list[ExporterArguments],
) -> list[DeviceResult]:
    log.info("Exporting data")
    log.warning(
        "TLS certificates are not verified for exports (management interfaces commonly use self-signed certificates)."
    )
    kind = exec_args[0].export_type.value if exec_args else "backup"
    note = None
    if exec_args and exec_args[0].export_type == BackupTypeEnum.tech_support_file:
        minutes = exec_args[0].tech_support_generation_timeout / 60
        note = (
            f"each firewall may take up to {minutes:g} min to build its file "
            f"(--tech-support-generation-timeout)"
        )
    results = run_with_progress(
        export_config, exec_args, f"Exporting {kind}", note=note
    )
    log.info("Exports complete.")
    return results
