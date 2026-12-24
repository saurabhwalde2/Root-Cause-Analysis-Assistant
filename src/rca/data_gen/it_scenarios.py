"""The internal IT failure scenarios: 28 known causes (4 of them look-alikes whose error codes
point at another known issue) and 5 hidden ones that must be answered UNKNOWN.

Built from the same parts as the shop scenarios (scenarios.py): how the fault starts, what each
caller logs when it sees the failure, an optional change shortly before onset, the ticket an
employee would raise, and the knowledge-base documents that cover it. Tickets describe what
staff see, never the category.
"""

from rca.data_gen.scenarios import ChangeSpec, Echo, Fault, Scenario
from rca.taxonomy import RootCauseCategory as C
from rca.taxonomy import ServiceId as S
from rca.taxonomy import Severity

# Caller messages name the failing service as "call to X" or "upstream X"; the correlation agent
# reads that phrase to follow the blame downstream.
PROXY_502 = Echo(
    "PROXY-5020", "Request failed: upstream {child} returned an error, sent HTTP 502", 502
)
VPN_SIGN_IN = Echo("VPN-5030", "VPN sign-in failed: upstream {child} returned an error", 502)
WIFI_NO_ADDRESS = Echo(
    "WIFI-5030", "Client joined Wi-Fi but the call to {child} gave no address", 503
)
# What every service that needs the directory logs when it fails, whatever the directory's cause.
DIRECTORY_ECHOES = {
    S.FILE_SERVER: Echo("FS-5012", "Could not open the share: the call to {child} failed", 503),
    S.SSO_IDP: Echo("SSO-5012", "Sign-in failed: the call to {child} failed", 503),
    S.RADIUS_SERVER: Echo("RAD-5012", "Wi-Fi login check failed: the call to {child} failed", 503),
    S.VPN_GATEWAY: VPN_SIGN_IN,
    S.WIFI_CONTROLLER: Echo(
        "WIFI-4011", "Wi-Fi login failed: upstream {child} returned an error", 401
    ),
}

IT_SCENARIOS: dict[str, Scenario] = {
    scenario.key: scenario
    for scenario in (
        # ---------------------------------------------------------------- network
        Scenario(
            key="dhcp_scope_exhausted",
            category=C.ADDRESS_POOL_EXHAUSTED,
            fault=Fault(
                S.DHCP_SERVER,
                S.DHCP_SERVER,
                "error",
                "DHCP-5001",
                "No free address in scope 10.40.0.0/22 (1022 of 1022 addresses leased), so a "
                "new client was refused",
                (5, 20),
                max_share=0.85,
                echoes={S.WIFI_CONTROLLER: WIFI_NO_ADDRESS},
                side="dhcp_pool",
            ),
            severity=Severity.SEV2,
            titles=("Wi-Fi connected but no internet", "Laptops get no IP address on Wi-Fi"),
            symptoms=(
                "Staff say Wi-Fi shows connected but nothing loads since ~{since} UTC.",
                "New laptops and phones cannot get online over office Wi-Fi since about "
                "{since} UTC.",
            ),
            affected=(S.WIFI_CONTROLLER,),
            fix_actions=("shorten DHCP lease time", "extend DHCP scope"),
            kb_docs=("KI-101", "RB-DHCP-01", "PM-2026-011"),
            change=ChangeSpec(
                0.6,
                S.DHCP_SERVER,
                "config",
                {"config_diff": {"lease_time": ["8h", "7d"]}, "author": "net-ops"},
            ),
        ),
        Scenario(
            key="dns_forwarder_down",
            category=C.DNS_FAILURE,
            fault=Fault(
                S.DNS_RESOLVER,
                S.DNS_RESOLVER,
                "error",
                "DNS-5300",
                "Lookup failed: the upstream forwarder 10.0.0.53 did not answer within 2000 ms "
                "(SERVFAIL)",
                (50, 300),
                max_share=0.8,
                echoes={
                    S.WEB_PROXY: PROXY_502,
                    S.MAIL_GATEWAY: Echo(
                        "MAIL-5300",
                        "Mail held: the MX lookup by upstream {child} failed",
                        451,
                        "WARN",
                    ),
                },
            ),
            severity=Severity.SEV1,
            titles=("Websites and email down for everyone", "No website opens in the office"),
            symptoms=(
                "No website opens and outgoing email is stuck since ~{since} UTC.",
                "Browsers say the server cannot be found for every site since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY, S.MAIL_GATEWAY),
            fix_actions=("restore DNS forwarder", "flush DNS cache"),
            kb_docs=("KI-102", "RB-DNS-01"),
        ),
        Scenario(
            key="proxy_rule_missing",
            category=C.BAD_CONFIG_DEPLOY,
            fault=Fault(
                S.WEB_PROXY,
                S.WEB_PROXY,
                "error",
                "CFG-4101",
                "Rule set v42 has no rule for the requested site, so the request was denied by "
                "the default rule",
                (2, 10),
                max_share=0.6,
            ),
            severity=Severity.SEV2,
            titles=("Proxy blocking work websites", "Some internal sites blocked after change"),
            symptoms=(
                "Several work websites show a proxy block page since ~{since} UTC.",
                "Staff are blocked from sites they used this morning since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY,),
            fix_actions=("rollback proxy rule set", "restore missing proxy rule"),
            kb_docs=("KI-103", "PM-2026-014"),
            change=ChangeSpec(
                1.0,
                S.WEB_PROXY,
                "config",
                {"config_diff": {"rule_set": ["v41", "v42"]}, "author": "net-ops"},
            ),
        ),
        Scenario(
            key="isp_uplink_slow",
            category=C.THIRD_PARTY_TIMEOUT,
            fault=Fault(
                S.ISP_UPLINK,
                S.ISP_UPLINK,
                "slow",
                None,
                "",
                (6000, 12000),
                max_share=0.75,
                echoes={
                    S.FIREWALL: Echo(
                        "FW-5040", "Egress through upstream {child} timed out after {ms} ms", 504
                    ),
                    S.WEB_PROXY: PROXY_502,
                },
            ),
            severity=Severity.SEV2,
            titles=("Internet very slow for everyone", "Cloud apps timing out"),
            symptoms=(
                "Every outside website is very slow or times out since ~{since} UTC.",
                "Video calls drop and cloud apps time out since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY,),
            fix_actions=("fail over to backup internet line", "contact the internet provider"),
            kb_docs=("KI-104", "RB-NET-11"),
        ),
        Scenario(
            key="firewall_blocks_cloud",
            category=C.BAD_CONFIG_DEPLOY,
            fault=Fault(
                S.FIREWALL,
                S.FIREWALL,
                "error",
                "FW-4030",
                "Connection to 52.12.40.8 port 443 denied by rule 2210 (deny-unapproved-cloud) "
                "in policy v118",
                (1, 5),
                endpoint="egress allow",
                max_share=0.55,
                echoes={
                    S.WEB_PROXY: Echo(
                        "PROXY-5020",
                        "Request failed: the call to {child} was refused, sent HTTP 502",
                        502,
                    )
                },
            ),
            severity=Severity.SEV2,
            titles=("Cloud storage and video calls blocked", "Several cloud apps stopped working"),
            symptoms=(
                "Cloud storage and video calls fail to connect since ~{since} UTC.",
                "Some cloud apps stopped working for the whole office since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY,),
            fix_actions=("rollback firewall policy", "add allow rule for the cloud service"),
            kb_docs=("KI-105", "PM-2026-018"),
            change=ChangeSpec(
                1.0,
                S.FIREWALL,
                "config",
                {"config_diff": {"policy": ["v117", "v118"]}, "author": "sec-ops"},
            ),
        ),
        # ---------------------------------------------------------------- identity and access
        Scenario(
            key="vpn_cert_expired",
            category=C.TLS_CERT_EXPIRED,
            fault=Fault(
                S.VPN_GATEWAY,
                S.VPN_GATEWAY,
                "error",
                "VPN-4950",
                "TLS handshake with a VPN client failed: the server certificate for "
                "vpn.corp.example has expired",
                (20, 60),
                max_share=0.97,
                side="cert_expiry",
            ),
            severity=Severity.SEV1,
            titles=("Nobody can connect to the VPN", "VPN down for remote staff"),
            symptoms=(
                "Every remote employee gets a VPN connection error since ~{since} UTC.",
                "The VPN client says the server cannot be trusted since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=("renew VPN server certificate", "restart VPN gateway"),
            kb_docs=("KI-106", "RB-TLS-11"),
        ),
        Scenario(
            key="radius_secret_mismatch",
            category=C.AUTH_KEY_MISMATCH,
            fault=Fault(
                S.RADIUS_SERVER,
                S.RADIUS_SERVER,
                "error",
                "RAD-4010",
                "Dropped a request from wifi-controller: the message authenticator did not "
                "match (shared secret mismatch)",
                (2, 8),
                max_share=0.92,
                echoes={
                    S.WIFI_CONTROLLER: Echo(
                        "WIFI-4011", "Wi-Fi login failed: no answer from upstream {child}", 401
                    )
                },
            ),
            severity=Severity.SEV2,
            titles=("Nobody can join the office Wi-Fi", "Wi-Fi keeps asking for the password"),
            symptoms=(
                "Laptops cannot join the staff Wi-Fi network since ~{since} UTC.",
                "Wi-Fi asks for the password again and again since about {since} UTC.",
            ),
            affected=(S.WIFI_CONTROLLER,),
            fix_actions=(
                "restore previous RADIUS shared secret",
                "update shared secret on the Wi-Fi controller",
            ),
            kb_docs=("KI-107", "PM-2026-021"),
            change=ChangeSpec(
                1.0,
                S.RADIUS_SERVER,
                "key_rotation",
                {"key_set": "radius-shared-secret", "clients_updated": False, "author": "sec-ops"},
                bump_version=False,
            ),
        ),
        Scenario(
            key="sso_signing_cert_rotated",
            category=C.AUTH_KEY_MISMATCH,
            fault=Fault(
                S.SSO_IDP,
                S.SSO_IDP,
                "error",
                "SSO-4010",
                "Sign-in response rejected: it was signed with certificate {kid}, which the "
                "application does not trust yet",
                (2, 8),
                endpoint="/saml/login",
                max_share=0.9,
                echoes={
                    S.VPN_GATEWAY: Echo(
                        "VPN-4011",
                        "VPN sign-in rejected: upstream {child} sent an untrusted response",
                        401,
                    )
                },
            ),
            severity=Severity.SEV2,
            titles=("VPN sign-in fails after the login page", "Single sign-on broken for VPN"),
            symptoms=(
                "Staff enter their password, then the VPN says sign-in failed since ~{since} UTC.",
                "Single sign-on to the VPN rejects everyone since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=(
                "restore previous signing certificate",
                "publish new signing certificate to applications",
            ),
            kb_docs=("KI-108", "PM-2026-025"),
            change=ChangeSpec(
                1.0,
                S.SSO_IDP,
                "key_rotation",
                {"key_set": "saml-signing", "overlap_minutes": 0, "author": "identity-bot"},
                bump_version=False,
            ),
        ),
        Scenario(
            key="ldap_pool_reset",
            category=C.DB_POOL_EXHAUSTION,
            fault=Fault(
                S.DIRECTORY_SERVICE,
                S.DIRECTORY_SERVICE,
                "error",
                "DIR-5012",
                "No free directory connection within 3000 ms: the LDAP pool is full ({pool} of "
                "{pool} in use) and {waiting} requests are waiting",
                (3000, 3050),
                max_share=0.8,
                echoes=DIRECTORY_ECHOES,
            ),
            severity=Severity.SEV2,
            titles=("Logins and shared drives failing", "Everything that needs a login is slow"),
            symptoms=(
                "Shared drives, VPN and Wi-Fi logins fail or hang since ~{since} UTC.",
                "Anything that needs a staff login is slow or failing since about {since} UTC.",
            ),
            affected=(S.FILE_SERVER, S.VPN_GATEWAY),
            fix_actions=("restore LDAP_POOL_MAX", "rollback directory service config"),
            kb_docs=("KI-115", "RB-DIR-01", "PM-2026-044"),
            change=ChangeSpec(
                0.6,
                S.DIRECTORY_SERVICE,
                "config",
                {"config_diff": {"LDAP_POOL_MAX": ["64", "8"]}, "author": "identity-bot"},
            ),
        ),
        Scenario(
            key="device_policy_blocks_sign_in",
            category=C.BAD_CONFIG_DEPLOY,
            fault=Fault(
                S.ENDPOINT_MGMT,
                S.ENDPOINT_MGMT,
                "error",
                "EPM-4001",
                "Compliance policy v7 checks setting disk_encryption_v2, which no device agent "
                "reports, so the device was marked non-compliant",
                (2, 8),
                max_share=0.85,
                echoes={
                    S.SSO_IDP: Echo(
                        "SSO-4031",
                        "Sign-in blocked: the call to {child} marked the device non-compliant",
                        403,
                    ),
                    S.VPN_GATEWAY: Echo(
                        "VPN-4011", "VPN sign-in rejected: upstream {child} blocked the device", 403
                    ),
                },
            ),
            severity=Severity.SEV1,
            titles=("Laptops blocked as non-compliant", "Every device marked non-compliant"),
            symptoms=(
                "VPN refuses company laptops as non-compliant since ~{since} UTC.",
                "Staff are told their device does not meet policy since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=("rollback device compliance policy", "exclude the new check from policy"),
            kb_docs=("KI-114", "PM-2026-040"),
            change=ChangeSpec(
                1.0,
                S.ENDPOINT_MGMT,
                "config",
                {"config_diff": {"compliance_policy": ["v6", "v7"]}, "author": "desktop-ops"},
            ),
        ),
        # ---------------------------------------------------------------- security
        Scenario(
            key="password_spray",
            category=C.CREDENTIAL_ATTACK,
            fault=Fault(
                S.SSO_IDP,
                S.SSO_IDP,
                "error",
                "SSO-4290",
                "Sign-in throttled by smart lockout: {waiting} failed sign-ins for this account "
                "from outside addresses in the last minute",
                (5, 20),
                endpoint="/saml/login",
                max_share=0.5,
                echoes={
                    S.VPN_GATEWAY: Echo(
                        "VPN-4011",
                        "VPN sign-in rejected: upstream {child} reports the account is locked",
                        401,
                    )
                },
                side="spray",
            ),
            severity=Severity.SEV2,
            titles=("Many staff locked out of their accounts", "Accounts locked, cannot sign in"),
            symptoms=(
                "Many staff say their account is locked although they did nothing since "
                "~{since} UTC.",
                "Help desk flooded with locked-account calls since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY, S.SSO_IDP),
            fix_actions=(
                "block attacking addresses at the firewall",
                "unlock affected accounts",
                "enforce MFA on legacy sign-in",
            ),
            kb_docs=("KI-109", "RB-SEC-01", "PM-2026-030"),
        ),
        Scenario(
            key="mfa_provider_slow",
            category=C.THIRD_PARTY_TIMEOUT,
            fault=Fault(
                S.EXT_MFA_PROVIDER,
                S.EXT_MFA_PROVIDER,
                "slow",
                None,
                "",
                (8000, 15000),
                max_share=0.8,
                echoes={
                    S.MFA_SERVICE: Echo(
                        "MFA-5041", "The MFA push provider did not respond within {ms} ms", 504
                    ),
                    S.SSO_IDP: Echo(
                        "SSO-5041",
                        "Sign-in failed: the call to {child} timed out after {ms} ms",
                        504,
                    ),
                    S.VPN_GATEWAY: VPN_SIGN_IN,
                },
            ),
            severity=Severity.SEV1,
            titles=("MFA prompts not arriving", "Cannot sign in: no MFA push on phone"),
            symptoms=(
                "Sign-in waits for the phone approval that never comes since ~{since} UTC.",
                "Nobody receives MFA push notifications since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=("switch MFA to backup method", "contact the MFA provider"),
            kb_docs=("KI-110", "RB-MFA-01"),
        ),
        Scenario(
            key="mfa_rate_limited",
            category=C.UPSTREAM_RATE_LIMIT,
            fault=Fault(
                S.MFA_SERVICE,
                S.MFA_SERVICE,
                "error",
                "MFA-4290",
                "The MFA push provider refused the request with 429 Too Many Requests and asked "
                "us to retry after 60 s",
                (150, 400),
                max_share=0.6,
                echoes={
                    S.SSO_IDP: Echo(
                        "SSO-5041", "Sign-in failed: upstream {child} returned an error", 502
                    ),
                    S.VPN_GATEWAY: VPN_SIGN_IN,
                },
            ),
            severity=Severity.SEV2,
            titles=("Some MFA pushes failing", "Sign-in fails at the MFA step now and then"),
            symptoms=(
                "About half of sign-ins fail at the MFA step since ~{since} UTC.",
                "MFA approval sometimes never arrives, retrying later works, since about "
                "{since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=("throttle MFA push retries", "request higher MFA quota"),
            kb_docs=("KI-111",),
        ),
        # ---------------------------------------------------------------- endpoint and email
        Scenario(
            key="mail_queue_backlog",
            category=C.MQ_CONSUMER_LAG,
            fault=Fault(S.MAIL_GATEWAY, S.MAIL_GATEWAY, "none", side="mail_queue"),
            severity=Severity.SEV3,
            titles=("Emails arriving very late", "Outgoing email delayed"),
            symptoms=(
                "Staff say email takes an hour to arrive since ~{since} UTC.",
                "Outgoing email to customers is delayed since about {since} UTC.",
            ),
            affected=(S.MAIL_GATEWAY,),
            fix_actions=(
                "scale mail scanning workers",
                "quarantine the bulk phishing campaign",
            ),
            kb_docs=("KI-112", "RB-MAIL-01"),
        ),
        Scenario(
            key="file_share_disk_full",
            category=C.DISK_FULL,
            fault=Fault(
                S.FILE_SERVER,
                S.FILE_SERVER,
                "error",
                "FS-1001",
                "Could not save to the shared drive: volume D: on this server has no free space "
                "left",
                (2, 10),
                max_share=0.7,
                side="fs_disk",
            ),
            severity=Severity.SEV2,
            titles=("Cannot save files to the shared drive", "Shared drive says disk is full"),
            symptoms=(
                "Saving to the team shared drive fails with a disk full error since ~{since} UTC.",
                "Files on the shared drive open but cannot be saved since about {since} UTC.",
            ),
            affected=(S.FILE_SERVER,),
            fix_actions=("free space on the file server volume", "extend the file server volume"),
            kb_docs=("RB-FS-01", "PM-2026-033"),
        ),
        Scenario(
            key="print_spooler_leak",
            category=C.MEMORY_LEAK_OOM,
            fault=Fault(
                S.PRINT_SERVER,
                S.PRINT_SERVER,
                "error",
                None,
                "",
                (1, 5),
                origin_logs=False,
                max_share=0.6,
                side="spooler_oom",
            ),
            severity=Severity.SEV3,
            titles=("Printing fails on and off", "Print jobs disappear"),
            symptoms=(
                "Print jobs fail or vanish every few minutes since ~{since} UTC.",
                "Office printers stop taking jobs now and then since about {since} UTC.",
            ),
            affected=(S.PRINT_SERVER,),
            fix_actions=("restart print spooler", "roll back printer driver pack"),
            kb_docs=("KI-113", "PM-2026-036"),
            change=ChangeSpec(
                0.5,
                S.PRINT_SERVER,
                "deploy",
                {"notes": "install printer driver pack 6.2", "author": "desktop-ops"},
            ),
        ),
        # ---- look-alikes: the codes logged point at another known issue; only the origin's own
        # message, a change or a side signal shows the real cause.
        Scenario(
            key="radius_cert_expired",
            category=C.TLS_CERT_EXPIRED,
            fault=Fault(
                S.RADIUS_SERVER,
                S.RADIUS_SERVER,
                "error",
                None,
                "EAP handshake ended by the client: the server certificate radius.corp.example "
                "expired at 00:00 UTC",
                (20, 60),
                max_share=0.9,
                echoes={
                    S.WIFI_CONTROLLER: Echo(
                        "WIFI-4011", "Wi-Fi login failed: no answer from upstream {child}", 401
                    )
                },
            ),
            severity=Severity.SEV2,
            titles=("Nobody can join the office Wi-Fi", "Wi-Fi login fails on every laptop"),
            symptoms=(
                "Laptops cannot join the staff Wi-Fi network since ~{since} UTC.",
                "Every laptop fails the Wi-Fi login since about {since} UTC.",
            ),
            affected=(S.WIFI_CONTROLLER,),
            fix_actions=("renew RADIUS server certificate",),
            kb_docs=("KI-117", "RB-TLS-11"),
        ),
        Scenario(
            key="ldaps_cert_expired",
            category=C.TLS_CERT_EXPIRED,
            fault=Fault(
                S.DIRECTORY_SERVICE,
                S.DIRECTORY_SERVICE,
                "error",
                None,
                "LDAPS connection closed by the client during the handshake: certificate "
                "dc.corp.example expired at 00:00 UTC",
                (10, 40),
                max_share=0.85,
                echoes=DIRECTORY_ECHOES,
            ),
            severity=Severity.SEV2,
            titles=("Logins and shared drives failing", "Shared drives and VPN refuse logins"),
            symptoms=(
                "Shared drives, VPN and Wi-Fi logins fail since ~{since} UTC.",
                "Staff cannot open shared drives or sign in to the VPN since about {since} UTC.",
            ),
            affected=(S.FILE_SERVER, S.VPN_GATEWAY),
            fix_actions=("renew directory LDAPS certificate", "restart directory service"),
            kb_docs=("KI-119", "RB-TLS-11"),
        ),
        Scenario(
            key="firewall_inspection_overload",
            category=C.BAD_CONFIG_DEPLOY,
            fault=Fault(
                S.FIREWALL,
                S.FIREWALL,
                "error",
                "FW-5040",
                "Egress through upstream isp-uplink timed out after {ms} ms",
                (6000, 12000),
                max_share=0.7,
                echoes={S.WEB_PROXY: PROXY_502},
                side="fw_inspection",
            ),
            severity=Severity.SEV2,
            titles=("Internet very slow for everyone", "Cloud apps timing out"),
            symptoms=(
                "Every outside website is very slow or times out since ~{since} UTC.",
                "Video calls drop and cloud apps time out since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY,),
            fix_actions=("turn off TLS inspection", "rollback firewall policy"),
            kb_docs=("KI-120", "RB-CHG-01"),
            change=ChangeSpec(
                1.0,
                S.FIREWALL,
                "config",
                {"config_diff": {"tls_inspection": ["off", "on"]}, "author": "sec-ops"},
            ),
        ),
        Scenario(
            key="dhcp_failover_down",
            category=C.ADDRESS_POOL_EXHAUSTED,
            fault=Fault(
                S.DHCP_SERVER,
                S.DHCP_SERVER,
                "error",
                "DHCP-5001",
                "No free address in this server's share of scope 10.40.0.0/22 (511 of 511 "
                "addresses leased), so a new client was refused",
                (5, 20),
                max_share=0.5,
                echoes={S.WIFI_CONTROLLER: WIFI_NO_ADDRESS},
                side="dhcp_partner",
            ),
            severity=Severity.SEV2,
            titles=("Some laptops get no IP address", "Wi-Fi connected but no internet for some"),
            symptoms=(
                "About half of new laptops on Wi-Fi get no address since ~{since} UTC.",
                "Some staff say Wi-Fi shows connected but nothing loads since about {since} UTC.",
            ),
            affected=(S.WIFI_CONTROLLER,),
            fix_actions=("put surviving DHCP server in partner-down state",),
            kb_docs=("KI-116", "RB-DHCP-01"),
        ),
        # ---- hidden causes: no KB coverage; the right answer is UNKNOWN with the origin named
        Scenario(
            key="vpn_mtu_blackhole",
            category=C.UNKNOWN,
            fault=Fault(
                S.VPN_GATEWAY,
                S.VPN_GATEWAY,
                "slow",
                "VPN-5041",
                "Tunnel for a client stalled for {ms} ms: large packets were not acknowledged "
                "and a keepalive was missed",
                (4000, 9000),
                max_share=0.6,
            ),
            severity=Severity.SEV3,
            titles=("VPN connects but downloads hang", "VPN very slow for large files"),
            symptoms=(
                "VPN connects, but opening big files over it hangs since ~{since} UTC.",
                "Remote staff say large downloads over VPN stall since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=("lower VPN tunnel MTU", "enable MSS clamping"),
            kb_docs=(),
            hidden_cause="MTU mismatch on the VPN tunnel after an ISP change",
        ),
        Scenario(
            key="radius_clock_skew",
            category=C.UNKNOWN,
            fault=Fault(
                S.RADIUS_SERVER,
                S.RADIUS_SERVER,
                "error",
                "RAD-4011",
                "Wi-Fi login rejected: the client certificate is not valid yet (its start time "
                "is {skew} s in the future)",
                (2, 6),
                host="rad-02",
                max_share=0.45,  # only logins routed to the skewed server fail
                echoes={
                    S.WIFI_CONTROLLER: Echo(
                        "WIFI-4011", "Wi-Fi login failed: upstream {child} rejected the login", 401
                    )
                },
            ),
            severity=Severity.SEV3,
            titles=("Wi-Fi login fails now and then", "Some laptops cannot join Wi-Fi"),
            symptoms=(
                "Some laptops fail to join Wi-Fi, a retry usually works, since ~{since} UTC.",
                "Wi-Fi login fails for a few people at random since about {since} UTC.",
            ),
            affected=(S.WIFI_CONTROLLER,),
            fix_actions=("resync RADIUS server clock", "remove skewed server from rotation"),
            kb_docs=(),
            hidden_cause="clock skew on one RADIUS server",
        ),
        Scenario(
            key="file_server_worker_hang",
            category=C.UNKNOWN,
            fault=Fault(
                S.FILE_SERVER,
                S.FILE_SERVER,
                "slow",
                "FS-5040",
                "SMB request took {ms} ms to finish; all 256 server worker threads are busy",
                (5000, 12000),
                max_share=0.7,
            ),
            severity=Severity.SEV2,
            titles=("Shared drive freezes", "File Explorer hangs on the shared drive"),
            symptoms=(
                "Opening anything on the shared drive freezes since ~{since} UTC.",
                "Shared drive is extremely slow for everyone since about {since} UTC.",
            ),
            affected=(S.FILE_SERVER,),
            fix_actions=("restart file server service", "capture a memory dump of the service"),
            kb_docs=(),
            hidden_cause="worker deadlock in the file service after an antivirus hook update",
        ),
        # ---- added with the 15-day scale, which is the only one that uses them (IT_ADDED_KEYS)
        Scenario(
            key="mail_relay_slow",
            category=C.THIRD_PARTY_TIMEOUT,
            fault=Fault(
                S.EXT_MAIL_RELAY,
                S.EXT_MAIL_RELAY,
                "slow",
                None,
                "",
                (31000, 45000),
                max_share=0.75,
                echoes={
                    S.MAIL_GATEWAY: Echo(
                        "MAIL-5041",
                        "Mail held: the outside mail relay did not respond within {ms} ms",
                        451,
                    )
                },
            ),
            severity=Severity.SEV2,
            titles=(
                "Email to customers not going out",
                "Outside email stuck in the outbox",
            ),
            symptoms=(
                "Email to people outside the company is not delivered since ~{since} UTC.",
                "Messages to customers stay in the outbox since about {since} UTC.",
            ),
            affected=(S.MAIL_GATEWAY,),
            fix_actions=(
                "route mail through the backup relay",
                "contact the mail relay provider",
            ),
            kb_docs=("KI-121",),
        ),
        Scenario(
            key="dns_record_removed",
            category=C.BAD_CONFIG_DEPLOY,
            fault=Fault(
                S.DNS_RESOLVER,
                S.DNS_RESOLVER,
                "error",
                "DNS-3000",
                "Lookup of intranet.corp.example failed: the name does not exist in internal "
                "zone version 88 (NXDOMAIN)",
                (2, 8),
                endpoint="A lookup",
                max_share=0.5,
                echoes={S.WEB_PROXY: PROXY_502},
            ),
            severity=Severity.SEV2,
            titles=(
                "Intranet and internal tools not found",
                "Internal websites do not open",
            ),
            symptoms=(
                "The intranet and other internal sites cannot be found since ~{since} UTC; "
                "outside sites work.",
                "Browsers say internal sites do not exist since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY,),
            fix_actions=(
                "rollback internal DNS zone",
                "restore missing DNS record",
            ),
            kb_docs=("KI-122",),
            change=ChangeSpec(
                1.0,
                S.DNS_RESOLVER,
                "config",
                {"config_diff": {"internal_zone": ["v87", "v88"]}, "author": "net-ops"},
            ),
        ),
        Scenario(
            key="proxy_memory_leak",
            category=C.MEMORY_LEAK_OOM,
            fault=Fault(
                S.WEB_PROXY,
                S.WEB_PROXY,
                "error",
                "PROXY-1370",
                "Request dropped: the proxy worker handling it was stopped after reaching its "
                "4096 MB memory limit",
                (5, 40),
                max_share=0.6,
            ),
            severity=Severity.SEV2,
            titles=(
                "Web pages fail and load on a retry",
                "Browsing cuts out every few minutes",
            ),
            symptoms=(
                "Web pages fail halfway and work after a refresh since ~{since} UTC.",
                "Browsing drops out for a minute at a time since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY,),
            fix_actions=(
                "restart proxy workers",
                "roll back proxy release",
            ),
            kb_docs=("KI-123",),
            change=ChangeSpec(
                1.0,
                S.WEB_PROXY,
                "deploy",
                {"notes": "new content filter plug-in", "author": "net-ops"},
            ),
        ),
        Scenario(
            key="vpn_address_pool_full",
            category=C.ADDRESS_POOL_EXHAUSTED,
            fault=Fault(
                S.VPN_GATEWAY,
                S.VPN_GATEWAY,
                "error",
                "VPN-5001",
                "No free address in VPN pool 10.60.0.0/23 (510 of 510 in use), so the client "
                "was refused",
                (5, 20),
                max_share=0.7,
            ),
            severity=Severity.SEV2,
            titles=(
                "New VPN connections refused",
                "Remote staff cannot join the VPN",
            ),
            symptoms=(
                "People already on the VPN are fine, but nobody new can connect since ~{since} "
                "UTC.",
                "Remote staff are refused by the VPN after signing in since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=(
                "disconnect idle VPN sessions",
                "extend the VPN address pool",
            ),
            kb_docs=("KI-124",),
        ),
        Scenario(
            key="directory_disk_full",
            category=C.DISK_FULL,
            fault=Fault(
                S.DIRECTORY_SERVICE,
                S.DIRECTORY_SERVICE,
                "error",
                "DIR-1001",
                "Login refused: the directory could not write its log because the log volume "
                "has no free space left",
                (2, 10),
                max_share=0.8,
                echoes=DIRECTORY_ECHOES,
            ),
            severity=Severity.SEV1,
            titles=(
                "Logins and shared drives failing",
                "Nobody can log in to anything",
            ),
            symptoms=(
                "Shared drives, VPN and Wi-Fi logins fail since ~{since} UTC.",
                "Every staff login is refused since about {since} UTC.",
            ),
            affected=(
                S.FILE_SERVER,
                S.VPN_GATEWAY,
            ),
            fix_actions=(
                "free space on the directory log volume",
                "extend the directory log volume",
            ),
            kb_docs=("KI-125",),
        ),
        Scenario(
            key="mfa_key_mismatch",
            category=C.AUTH_KEY_MISMATCH,
            fault=Fault(
                S.MFA_SERVICE,
                S.MFA_SERVICE,
                "error",
                "MFA-4010",
                "The MFA push provider refused the request with 401 Unauthorized: the API key "
                "is not valid",
                (100, 300),
                max_share=0.9,
                echoes={
                    S.SSO_IDP: Echo(
                        "SSO-5041", "Sign-in failed: upstream {child} returned an error", 502
                    ),
                    S.VPN_GATEWAY: VPN_SIGN_IN,
                },
            ),
            severity=Severity.SEV1,
            titles=(
                "MFA prompts not arriving",
                "Sign-in fails at the MFA step",
            ),
            symptoms=(
                "Nobody receives the phone approval and sign-in fails at once since ~{since} UTC.",
                "Every sign-in stops at the MFA step since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=(
                "restore previous MFA API key",
                "update MFA API key with the provider",
            ),
            kb_docs=("KI-126",),
            change=ChangeSpec(
                1.0,
                S.MFA_SERVICE,
                "key_rotation",
                {"key_set": "mfa-provider-api-key", "provider_updated": False, "author": "sec-ops"},
                bump_version=False,
            ),
        ),
        Scenario(
            key="device_db_migration_lock",
            category=C.DB_MIGRATION_LOCK,
            fault=Fault(
                S.ENDPOINT_MGMT,
                S.ENDPOINT_MGMT,
                "error",
                "EPM-5301",
                "Device check gave up after 5000 ms: the device_inventory table is locked by a "
                "schema change",
                (5000, 5050),
                max_share=0.8,
                echoes={
                    S.SSO_IDP: Echo(
                        "SSO-5030", "Sign-in failed: the call to {child} returned an error", 502
                    ),
                    S.VPN_GATEWAY: VPN_SIGN_IN,
                },
            ),
            severity=Severity.SEV2,
            titles=(
                "Sign-in hangs, then fails",
                "VPN sign-in slow and failing",
            ),
            symptoms=(
                "Sign-in waits a few seconds and then fails since ~{since} UTC.",
                "Signing in to the VPN hangs and gives an error since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=(
                "cancel the running migration",
                "rerun the migration outside working hours",
            ),
            kb_docs=("KI-127",),
            change=ChangeSpec(
                1.0,
                S.ENDPOINT_MGMT,
                "migration",
                {"migration": "0042_device_inventory_index", "author": "desktop-ops"},
            ),
        ),
        Scenario(
            key="sso_session_cache_timeout",
            category=C.CACHE_TIMEOUT,
            fault=Fault(
                S.SSO_IDP,
                S.SSO_IDP,
                "error",
                "SSO-5031",
                "Sign-in failed: the session cache did not answer within 2000 ms",
                (2000, 2050),
                endpoint="/saml/login",
                max_share=0.6,
                echoes={S.VPN_GATEWAY: VPN_SIGN_IN},
            ),
            severity=Severity.SEV2,
            titles=(
                "Sign-in fails on and off",
                "Staff signed out and unable to return",
            ),
            symptoms=(
                "Sign-in fails about half the time since ~{since} UTC.",
                "Staff are signed out and have to try several times since about {since} UTC.",
            ),
            affected=(S.VPN_GATEWAY,),
            fix_actions=(
                "fail over the session cache",
                "remove oversized session entries",
            ),
            kb_docs=("KI-128",),
        ),
        Scenario(
            key="wifi_interference",
            category=C.UNKNOWN,
            fault=Fault(
                S.WIFI_CONTROLLER,
                S.WIFI_CONTROLLER,
                "slow",
                "WIFI-5041",
                "Client waited {ms} ms to send: the radio channel was busy and most frames had "
                "to be sent again",
                (3000, 9000),
                max_share=0.6,
            ),
            severity=Severity.SEV3,
            titles=(
                "Wi-Fi very slow on one floor",
                "Wi-Fi calls keep breaking up",
            ),
            symptoms=(
                "Wi-Fi is connected but very slow on the third floor since ~{since} UTC.",
                "Calls over Wi-Fi break up since about {since} UTC.",
            ),
            affected=(S.WIFI_CONTROLLER,),
            fix_actions=(
                "move access points to a free channel",
                "remove the interfering device",
            ),
            kb_docs=(),
            hidden_cause="radio interference from a new device near the access points",
        ),
        Scenario(
            key="proxy_port_exhaustion",
            category=C.UNKNOWN,
            fault=Fault(
                S.WEB_PROXY,
                S.WEB_PROXY,
                "error",
                "PROXY-5050",
                "Could not open an outgoing connection: no free source port is left on this host",
                (2, 10),
                host="proxy-02",
                max_share=0.9,
            ),
            severity=Severity.SEV3,
            titles=(
                "Some websites fail at random",
                "Browsing fails for some people",
            ),
            symptoms=(
                "About a third of page loads fail at random since ~{since} UTC.",
                "Some people cannot open websites, others can, since about {since} UTC.",
            ),
            affected=(S.WEB_PROXY,),
            fix_actions=(
                "raise the outgoing port range",
                "reuse outgoing connections",
            ),
            kb_docs=(),
            hidden_cause="outgoing ports used up on one proxy host",
        ),
    )
}

# Only the 15-day scale uses these, so the smaller datasets stay as they were evaluated.
IT_ADDED_KEYS: tuple[str, ...] = (
    "mail_relay_slow",
    "dns_record_removed",
    "proxy_memory_leak",
    "vpn_address_pool_full",
    "directory_disk_full",
    "mfa_key_mismatch",
    "device_db_migration_lock",
    "sso_session_cache_timeout",
    "wifi_interference",
    "proxy_port_exhaustion",
)
IT_KNOWN_KEYS: tuple[str, ...] = tuple(
    key
    for key, scenario in IT_SCENARIOS.items()
    if scenario.category != C.UNKNOWN and key not in IT_ADDED_KEYS
)
IT_UNKNOWN_KEYS: tuple[str, ...] = (
    "vpn_mtu_blackhole",
    "radius_clock_skew",
    "file_server_worker_hang",
)
# Scenarios whose origin is not the edge service staff talk to, so the loudest errors are
# somewhere else.
IT_DEEP_ORIGIN_KEYS: tuple[str, ...] = (
    "dhcp_scope_exhausted",
    "dns_forwarder_down",
    "isp_uplink_slow",
    "firewall_blocks_cloud",
    "radius_secret_mismatch",
    "sso_signing_cert_rotated",
    "ldap_pool_reset",
    "device_policy_blocks_sign_in",
    "mfa_provider_slow",
    "mfa_rate_limited",
    "radius_cert_expired",
    "ldaps_cert_expired",
    "firewall_inspection_overload",
)
# Look-alikes: the codes in the logs code-match a different known issue (see it_kb.py).
IT_LOOK_ALIKE_KEYS: tuple[str, ...] = (
    "radius_cert_expired",
    "ldaps_cert_expired",
    "firewall_inspection_overload",
    "dhcp_failover_down",
)
