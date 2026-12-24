"""The simulated internal IT services: hosts, normal latencies, and the call tree of each
request an employee makes (VPN, web, Wi-Fi, email, file shares, printing).

The call trees follow the dependencies in taxonomy.py, so a failing service is blamed by the
same callers the correlation agent expects.
"""

from rca.data_gen.topology import Call, Topology
from rca.taxonomy import ServiceId as S

HOSTS: dict[S, tuple[str, ...]] = {
    S.VPN_GATEWAY: ("vpn-01", "vpn-02"),
    S.WIFI_CONTROLLER: ("wlc-01", "wlc-02"),
    S.WEB_PROXY: ("proxy-01", "proxy-02", "proxy-03"),
    S.MAIL_GATEWAY: ("mx-01", "mx-02"),
    S.FILE_SERVER: ("fs-01", "fs-02"),
    S.PRINT_SERVER: ("print-01",),
    S.SSO_IDP: ("idp-01", "idp-02"),
    S.RADIUS_SERVER: ("rad-01", "rad-02"),
    S.MFA_SERVICE: ("mfa-01",),
    S.FIREWALL: ("fw-01", "fw-02"),
    S.ENDPOINT_MGMT: ("epm-01",),
    S.DIRECTORY_SERVICE: ("dc-01", "dc-02", "dc-03"),
    S.DNS_RESOLVER: ("dns-01", "dns-02"),
    S.DHCP_SERVER: ("dhcp-01",),
}

BASE_LATENCY_MS: dict[S, tuple[int, int]] = {
    S.VPN_GATEWAY: (40, 15),
    S.WIFI_CONTROLLER: (25, 10),
    S.WEB_PROXY: (8, 4),
    S.MAIL_GATEWAY: (60, 20),
    S.FILE_SERVER: (15, 6),
    S.PRINT_SERVER: (80, 30),
    S.SSO_IDP: (30, 10),
    S.RADIUS_SERVER: (12, 5),
    S.MFA_SERVICE: (90, 30),
    S.FIREWALL: (2, 1),
    S.ENDPOINT_MGMT: (10, 4),
    S.DIRECTORY_SERVICE: (5, 2),
    S.DNS_RESOLVER: (2, 1),
    S.DHCP_SERVER: (6, 3),
    S.ISP_UPLINK: (25, 10),
    S.EXT_MAIL_RELAY: (150, 50),
    S.EXT_MFA_PROVIDER: (400, 150),
}

CALL_TIMEOUT_MS: dict[S, int] = {
    S.VPN_GATEWAY: 20_000,
    S.WIFI_CONTROLLER: 5_000,
    S.WEB_PROXY: 15_000,
    S.MAIL_GATEWAY: 30_000,
    S.FILE_SERVER: 10_000,
    S.PRINT_SERVER: 10_000,
    S.SSO_IDP: 8_000,
    S.RADIUS_SERVER: 3_000,
    S.MFA_SERVICE: 5_000,
    S.FIREWALL: 5_000,
}

_directory_bind = Call(S.DIRECTORY_SERVICE, "LDAP bind")
_sign_in = Call(
    S.SSO_IDP,
    "/saml/login",
    (
        _directory_bind,
        Call(S.ENDPOINT_MGMT, "/device/compliance"),
        Call(S.MFA_SERVICE, "/mfa/push", (Call(S.EXT_MFA_PROVIDER, "POST /push"),)),
    ),
)
_egress = Call(S.FIREWALL, "egress allow", (Call(S.ISP_UPLINK, "route out"),))

REQUEST_TYPES: dict[str, tuple[float, Call]] = {
    "vpn_connect": (0.15, Call(S.VPN_GATEWAY, "POST /vpn/connect", (_sign_in,))),
    "web_browse": (
        0.37,
        Call(S.WEB_PROXY, "GET https site", (Call(S.DNS_RESOLVER, "A lookup"), _egress)),
    ),
    "wifi_join": (
        0.10,
        Call(
            S.WIFI_CONTROLLER,
            "802.1X join",
            (
                Call(S.RADIUS_SERVER, "Access-Request", (_directory_bind,)),
                Call(S.DHCP_SERVER, "DHCP lease"),
            ),
        ),
    ),
    "mail_send": (
        0.18,
        Call(
            S.MAIL_GATEWAY,
            "SMTP submit",
            (
                Call(S.DIRECTORY_SERVICE, "recipient lookup"),
                Call(S.DNS_RESOLVER, "MX lookup"),
                Call(S.EXT_MAIL_RELAY, "SMTP relay"),
            ),
        ),
    ),
    "file_open": (
        0.15,
        Call(S.FILE_SERVER, "SMB open", (Call(S.DIRECTORY_SERVICE, "Kerberos ticket"),)),
    ),
    "print_job": (
        0.05,
        Call(S.PRINT_SERVER, "IPP print job", (Call(S.DIRECTORY_SERVICE, "group lookup"),)),
    ),
}

# Staff requests are spread over six entry services, so the rate is higher than the shop's
# for each service to see enough traffic during a 20 minute incident.
IT_TOPOLOGY = Topology(HOSTS, BASE_LATENCY_MS, CALL_TIMEOUT_MS, REQUEST_TYPES, traffic_scale=2.5)
