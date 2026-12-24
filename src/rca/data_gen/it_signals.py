"""Log lines of the internal IT services that come from outside request traces: everyday noise,
and the side signals some faults leave (an address pool filling up, a burst of failed sign-ins,
a disk or a mail queue filling).

The addresses of outside attackers use the 203.0.113.0/24 documentation range.
"""

from collections.abc import Callable

from rca.data_gen.log_generator import MINUTE_MS, ActiveFault, Simulator
from rca.taxonomy import ServiceId as S


def benign_noise(sim: Simulator, at_ms: int) -> None:
    """Everyday warnings that have nothing to do with incidents."""
    kind = sim.rng.randrange(5)
    if kind == 0:
        sim.emit(
            at_ms,
            S.WEB_PROXY,
            "WARN",
            "Site blocked by the URL category policy (category: gambling)",
            code="PROXY-4030",
            status=403,
            trace_id=sim.new_id("c", 12),
        )
    elif kind == 1:
        sim.emit(
            at_ms,
            S.SSO_IDP,
            "WARN",
            "Sign-in failed: wrong username or password",
            code="SSO-4012",
            status=401,
            trace_id=sim.new_id("c", 12),
            attrs={"user_id": f"u-{sim.rng.randint(10000, 99999)}"},
        )
    elif kind == 2:
        sim.emit(
            at_ms,
            S.MAIL_GATEWAY,
            "WARN",
            f"Message rejected as spam (score {sim.rng.randint(8, 15)} of 5)",
            code="MAIL-4500",
            status=550,
        )
    elif kind == 3:
        sim.emit(
            at_ms,
            S.PRINT_SERVER,
            "WARN",
            f"Printer floor{sim.rng.randint(1, 6)}-mfp is out of paper in tray 2",
            code="PRN-3001",
        )
    else:
        sim.emit(
            at_ms,
            S.WIFI_CONTROLLER,
            "INFO",
            "Client roamed to a nearer access point and kept its session",
            attrs={"endpoint": "roam"},
        )


def _address_pool_signals(sim: Simulator, active: ActiveFault) -> None:
    """Scope usage creeping towards 100 % before onset, then clients waiting for an address."""
    for step in range(8):
        used_pct = 90 + step
        sim.emit(
            active.onset_ms - (8 - step) * 2 * MINUTE_MS,
            S.DHCP_SERVER,
            "WARN",
            f"Scope 10.40.0.0/22 is {used_pct}% leased (alert above 90%); oldest lease has "
            "6 days left",
            host="dhcp-01",
            attrs={"scope_used_pct": used_pct},
        )
    at = active.onset_ms
    while at < active.end_ms:
        waiting = sim.rng.randint(20, 90)
        sim.emit(
            at,
            S.DHCP_SERVER,
            "WARN",
            f"Scope 10.40.0.0/22 is full; {waiting} clients asked for an address in the last "
            "minute and got none",
            host="dhcp-01",
            attrs={"clients_waiting": waiting},
        )
        at += sim.rng.randint(60_000, 120_000)


def _certificate_expiry_signals(sim: Simulator, active: ActiveFault) -> None:
    """Warnings in the hour before the VPN certificate expires, then the expiry itself."""
    for minutes_left in (60, 45, 30, 15, 5):
        sim.emit(
            active.onset_ms - minutes_left * MINUTE_MS,
            S.VPN_GATEWAY,
            "WARN",
            f"Server certificate for vpn.corp.example expires in {minutes_left} minutes and no "
            "renewed certificate is installed",
            host="vpn-01",
            attrs={"minutes_left": minutes_left},
        )
    sim.emit(
        active.onset_ms,
        S.VPN_GATEWAY,
        "ERROR",
        "Server certificate for vpn.corp.example has expired; new connections cannot be secured",
        host="vpn-01",
        code="VPN-4950",
    )


def _password_spray_signals(sim: Simulator, active: ActiveFault) -> None:
    """Failed sign-ins for many accounts from a few outside addresses, then lockouts."""
    attackers = [f"203.0.113.{sim.rng.randint(2, 250)}" for _ in range(4)]
    at = active.onset_ms - 3 * MINUTE_MS
    while at < active.end_ms:
        for _ in range(sim.rng.randint(15, 30)):
            user = f"u-{sim.rng.randint(10000, 99999)}"
            sim.emit(
                at + sim.rng.randrange(MINUTE_MS),
                S.SSO_IDP,
                "WARN",
                "Sign-in failed: wrong username or password (legacy protocol, no MFA)",
                code="SSO-4012",
                status=401,
                attrs={"user_id": user, "source_ip": sim.rng.choice(attackers)},
            )
            if sim.rng.random() < 0.25:
                sim.emit(
                    at + sim.rng.randrange(MINUTE_MS),
                    S.DIRECTORY_SERVICE,
                    "WARN",
                    "Account locked after 10 failed sign-ins in 5 minutes",
                    code="DIR-4775",
                    attrs={"user_id": user},
                )
        at += MINUTE_MS


def _mail_queue_signals(sim: Simulator, active: ActiveFault) -> None:
    """A burst of look-alike inbound mail, then an outbound queue that keeps growing."""
    senders = sim.rng.randint(25, 60)
    sim.emit(
        active.onset_ms,
        S.MAIL_GATEWAY,
        "WARN",
        f"Inbound burst: {sim.rng.randint(3000, 6000)} messages with the same subject from "
        f"{senders} outside senders in 10 minutes; all sent for attachment scanning",
        host="mx-01",
    )
    queued = 400
    at = active.onset_ms
    while at < active.end_ms:
        queued = int(queued * sim.rng.uniform(1.15, 1.35))
        over_threshold = queued > 2000
        sim.emit(
            at,
            S.MAIL_GATEWAY,
            "WARN" if over_threshold else "INFO",
            f"Outbound queue: {queued} messages waiting for content scanning (alert above 2000)",
            code="MAIL-4301" if over_threshold else None,
            attrs={"queued": queued},
        )
        at += sim.rng.randint(30_000, 60_000)


def _file_share_disk_signals(sim: Simulator, active: ActiveFault) -> None:
    """Disk usage warnings on one file server in the minutes before it runs out of space."""
    for step in range(6):
        used_pct = 94 + step
        sim.emit(
            active.onset_ms - (6 - step) * 2 * MINUTE_MS,
            S.FILE_SERVER,
            "WARN",
            f"Volume D: is {used_pct}% full ({(100 - used_pct) * 40} GB free); the largest new "
            "folder is a video export in the marketing share",
            host="fs-01",
            attrs={"disk_pct": used_pct},
        )


def _spooler_memory_signals(sim: Simulator, active: ActiveFault) -> None:
    """Spooler memory warnings before onset, then out-of-memory stops and restarts."""
    for minute in range(15):
        at = active.onset_ms - (15 - minute) * MINUTE_MS + sim.rng.randrange(MINUTE_MS)
        memory_gb = round(2.0 + minute * 0.13, 1)
        sim.emit(
            at,
            S.PRINT_SERVER,
            "WARN",
            f"Print spooler is using {memory_gb} GB of memory (limit 4 GB)",
            host="print-01",
            attrs={"memory_gb": memory_gb},
        )
    at = active.onset_ms
    while at < active.end_ms:
        sim.emit(
            at,
            S.PRINT_SERVER,
            "FATAL",
            "Print spooler stopped: out of memory while rendering a job with driver pack 6.2",
            host="print-01",
            code="PRN-1370",
        )
        sim.emit(
            at + sim.rng.randint(20_000, 45_000),
            S.PRINT_SERVER,
            "INFO",
            "Print spooler service restarted; queued jobs were lost",
            host="print-01",
        )
        at += sim.rng.randint(3, 6) * MINUTE_MS


def _firewall_inspection_signals(sim: Simulator, active: ActiveFault) -> None:
    """The firewall's inspection engine saturated by a policy change, while the line is healthy."""
    at = active.onset_ms - 4 * MINUTE_MS
    while at < active.end_ms:
        cpu = sim.rng.randint(94, 99)
        sim.emit(
            at,
            S.FIREWALL,
            "WARN",
            f"Inspection engine CPU at {cpu}% with {sim.rng.randint(900, 2400)} sessions "
            "queued for TLS inspection",
            host="fw-01",
            attrs={"cpu_pct": cpu},
        )
        at += 2 * MINUTE_MS
    at = active.onset_ms - 10 * MINUTE_MS
    while at < active.end_ms:
        sim.emit(
            at,
            S.FIREWALL,
            "INFO",
            f"Line probe to isp-uplink: {sim.rng.randint(9, 16)} ms round trip, no packet loss",
            host="fw-01",
            attrs={"endpoint": "line probe"},
        )
        at += 5 * MINUTE_MS


def _dhcp_partner_signals(sim: Simulator, active: ActiveFault) -> None:
    """The failover partner stops answering before onset, so this server keeps to its half."""
    at = active.onset_ms - 12 * MINUTE_MS
    while at < active.end_ms:
        sim.emit(
            at,
            S.DHCP_SERVER,
            "WARN",
            "Failover partner dhcp-02 is not answering; serving only this server's half of "
            "scope 10.40.0.0/22",
            host="dhcp-01",
            attrs={"failover_state": "communications-interrupted"},
        )
        at += 5 * MINUTE_MS


IT_SIDE_SIGNALS: dict[str, Callable[[Simulator, ActiveFault], None]] = {
    "dhcp_pool": _address_pool_signals,
    "cert_expiry": _certificate_expiry_signals,
    "spray": _password_spray_signals,
    "mail_queue": _mail_queue_signals,
    "fs_disk": _file_share_disk_signals,
    "spooler_oom": _spooler_memory_signals,
    "fw_inspection": _firewall_inspection_signals,
    "dhcp_partner": _dhcp_partner_signals,
}
