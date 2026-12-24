"""The internal IT knowledge base: known issues, runbooks, postmortems and general documents for
the network, security, identity and endpoint teams.

Like the shop's (kb_generator.py), it uses its own random stream (seed + 1) and scenario
knowledge only. It never sees incident instances, so no incident ID, trace ID, timestamp or
magnitude from the evaluation set can appear. The hidden scenarios (VPN MTU, RADIUS clock skew,
file service worker hang, Wi-Fi interference, proxy ports) are deliberately absent. Fix-step
actions keep the wording of the scenarios' key fix actions, so fix-step scoring can find them.
"""

import random

from rca.data_gen.kb_generator import Doc
from rca.data_gen.kb_resolutions import Step, resolution
from rca.taxonomy import RootCauseCategory as C


def _doc(
    doc_id: str,
    doc_type: str,
    title: str,
    services: tuple[str, ...],
    codes: tuple[str, ...],
    category: C | None,
    *sections: tuple[str, str],
) -> Doc:
    """A document from its sections, in the order given."""
    return Doc(doc_id, doc_type, title, services, codes, category, tuple(sections))


def _known_issues() -> list[Doc]:
    """The known-issue documents (KI-1xx): one per known scenario, plus look-alikes."""
    return [
        _doc(
            "KI-101",
            "known_issue",
            "Wi-Fi clients get no address: DHCP scope exhausted after a lease time change",
            ("dhcp-server", "wifi-controller"),
            ("DHCP-5001", "WIFI-5030"),
            C.ADDRESS_POOL_EXHAUSTED,
            (
                "Symptoms",
                "Laptops and phones join the staff Wi-Fi but show no internet. The Wi-Fi "
                "controller logs WIFI-5030 (client got no address) and dhcp-server logs "
                "DHCP-5001 (no free address in scope). In the hour before, dhcp-server warns "
                "that the floor scope is more than 90 % leased.",
            ),
            (
                "Root cause",
                "Each office floor has one /22 scope (1,022 addresses). When the lease time is "
                "raised from 8 hours to several days, addresses of visitors and phones that "
                "left are not returned, so the scope fills within a day of busy traffic. Seen "
                "after a config change that set the lease time to 7 days.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Shorten the DHCP lease time back to 8 hours",
                        "dhcp-server, the scope options of the affected floor scope",
                        "set lease_time to 8h; if a recent config change raised it, roll that "
                        "change back instead",
                        "new leases are granted with an 8 hour lifetime",
                    ),
                    Step(
                        "Extend the DHCP scope, or add a second scope for the floor",
                        "dhcp-server and the floor's VLAN on the core switch",
                        "widen the scope to a /21 or add a second /22 with a matching "
                        "IP helper; reclaim expired leases with the lease cleanup task",
                        "scope usage falls below 80 % and DHCP-5001 stops within ten minutes",
                    ),
                    Step(
                        "Ask affected staff to reconnect to Wi-Fi",
                        "the staff devices on the affected floor",
                        "turn Wi-Fi off and on, or run ipconfig /renew on Windows",
                        "the device shows a 10.40.x.x address and websites open",
                    ),
                ),
            ),
            (
                "Verification",
                "No DHCP-5001 or WIFI-5030 for 30 minutes; scope usage stays under 80 % at peak.",
            ),
            ("Escalation", "Owner: team-network. Out of hours: the network on-call engineer."),
        ),
        _doc(
            "KI-102",
            "known_issue",
            "Every website and outgoing email fails: DNS forwarder not answering",
            ("dns-resolver", "web-proxy", "mail-gateway"),
            ("DNS-5300", "PROXY-5020", "MAIL-5300"),
            C.DNS_FAILURE,
            (
                "Symptoms",
                "Browsers report that no server can be found, the web proxy logs PROXY-5020 "
                "for most requests, and mail-gateway holds outgoing mail with MAIL-5300 (MX "
                "lookup failed). dns-resolver logs DNS-5300: the upstream forwarder did not "
                "answer (SERVFAIL).",
            ),
            (
                "Root cause",
                "The internal resolvers forward outside names to a pair of upstream "
                "forwarders. When the primary forwarder stops answering and the secondary is "
                "not configured, every outside lookup fails although the resolvers themselves "
                "are up.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Restore the DNS forwarder",
                        "dns-resolver, the forwarders setting on both resolvers",
                        "restart the forwarder service if it is down; otherwise point the "
                        "resolvers at the secondary forwarder and keep both configured",
                        "a test lookup of an outside name through each resolver answers in "
                        "under 50 ms",
                    ),
                    Step(
                        "Flush the DNS cache",
                        "dns-resolver on both hosts, then the web proxy",
                        "clear cached SERVFAIL answers on the resolvers and reload the proxy's "
                        "resolver cache",
                        "DNS-5300 stops and PROXY-5020 returns to the normal background level",
                    ),
                ),
            ),
            (
                "Verification",
                "Websites open, held mail leaves the queue, no DNS-5300 for 15 minutes.",
            ),
            ("Escalation", "Owner: team-network. The upstream forwarders belong to the ISP."),
        ),
        _doc(
            "KI-103",
            "known_issue",
            "Work websites blocked by the proxy after a rule set change",
            ("web-proxy",),
            ("CFG-4101",),
            C.BAD_CONFIG_DEPLOY,
            (
                "Symptoms",
                "Some work sites show the proxy block page while others work. web-proxy logs "
                "CFG-4101: the rule set has no rule for the site, so the default rule denied "
                "it. A config change to the proxy rule set shortly before is the usual sign.",
            ),
            (
                "Root cause",
                "Rule sets are edited as a whole file. A new version that drops or renames an "
                "allow rule sends those sites to the default deny rule.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Roll back the proxy rule set to the previous version",
                        "web-proxy, the active rule set",
                        "activate the previous version (for example v41) from the rule set "
                        "history; this takes effect without a restart",
                        "CFG-4101 stops within two minutes",
                    ),
                    Step(
                        "Restore the missing proxy rule in the new version",
                        "the proxy rule set source",
                        "compare the two versions, add the dropped allow rule back, review "
                        "and publish again",
                        "the sites from the help desk tickets open through the proxy",
                    ),
                ),
            ),
            ("Verification", "No CFG-4101 for 30 minutes after the corrected version is active."),
            ("Escalation", "Owner: team-network. Rule changes need a second reviewer."),
        ),
        _doc(
            "KI-104",
            "known_issue",
            "Internet slow or timing out: primary internet line degraded",
            ("firewall", "isp-uplink", "web-proxy"),
            ("FW-5040", "PROXY-5020"),
            C.THIRD_PARTY_TIMEOUT,
            (
                "Symptoms",
                "Every outside site is slow, video calls drop, and the firewall logs FW-5040 "
                "(egress through isp-uplink timed out). The proxy logs PROXY-5020 for the "
                "same requests. Internal services work normally.",
            ),
            (
                "Root cause",
                "The provider's line is losing or delaying packets. The line has no logs of its "
                "own; the firewall's FW-5040 timeouts are the evidence.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Fail over to the backup internet line",
                        "firewall, the default route",
                        "move the default route to the backup line (lower capacity, so pause "
                        "large backups and updates)",
                        "FW-5040 stops and outside sites load normally",
                    ),
                    Step(
                        "Contact the internet provider",
                        "the provider's support line",
                        "open a fault ticket with the circuit ID, the time it started and "
                        "the timeout rate seen",
                        "the provider confirms the fault and gives a repair time",
                    ),
                ),
            ),
            (
                "Verification",
                "Egress latency back to baseline; fail back once the provider confirms.",
            ),
            ("Escalation", "Owner: team-network. Vendor: vendor-isp."),
        ),
        _doc(
            "KI-105",
            "known_issue",
            "Cloud apps blocked after a firewall policy update",
            ("firewall", "web-proxy"),
            ("FW-4030", "PROXY-5020"),
            C.BAD_CONFIG_DEPLOY,
            (
                "Symptoms",
                "Cloud storage and video calls fail; the proxy logs PROXY-5020 (the call to "
                "firewall was refused) and the firewall logs FW-4030 naming the rule that "
                "denied the connection and the policy version.",
            ),
            (
                "Root cause",
                "A new policy version added a broad deny rule for unapproved cloud services "
                "that also matched approved ones.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Roll back the firewall policy to the previous version",
                        "firewall, the active policy",
                        "install the previous policy version on both firewalls",
                        "FW-4030 for the approved services stops within five minutes",
                    ),
                    Step(
                        "Add an allow rule for the cloud service above the deny rule",
                        "the firewall policy source",
                        "allow the approved service's address ranges, then reinstall the new "
                        "version",
                        "the service works with the new version active",
                    ),
                ),
            ),
            ("Verification", "No FW-4030 for approved services for one hour."),
            ("Escalation", "Owner: team-security. Policy changes need a change ticket."),
        ),
        _doc(
            "KI-106",
            "known_issue",
            "Nobody can connect to the VPN: server certificate expired",
            ("vpn-gateway",),
            ("VPN-4950",),
            C.TLS_CERT_EXPIRED,
            (
                "Symptoms",
                "All VPN connections fail at the start with VPN-4950 (TLS handshake failed: "
                "server certificate expired). vpn-gateway warns in the hour before that the "
                "certificate is about to expire and no renewed one is installed.",
            ),
            (
                "Root cause",
                "The yearly certificate renewal is manual. When it is missed, clients refuse "
                "the expired certificate.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Renew the VPN server certificate",
                        "vpn-gateway, the certificate store, using the internal CA",
                        "request a new certificate for vpn.corp.example with the same name, "
                        "install it with its chain",
                        "the gateway shows the new expiry date",
                    ),
                    Step(
                        "Restart the VPN gateway service so it loads the certificate",
                        "vpn-gateway, both nodes",
                        "restart one node at a time",
                        "VPN-4950 stops and staff can connect",
                    ),
                ),
            ),
            ("Verification", "Test connection succeeds from an outside network; no VPN-4950."),
            ("Escalation", "Owner: team-network. Add the new expiry date to the renewal calendar."),
        ),
        _doc(
            "KI-107",
            "known_issue",
            "Nobody can join the staff Wi-Fi: RADIUS shared secret mismatch",
            ("radius-server", "wifi-controller"),
            ("RAD-4010", "WIFI-4011"),
            C.AUTH_KEY_MISMATCH,
            (
                "Symptoms",
                "Laptops keep asking for the Wi-Fi password. wifi-controller logs WIFI-4011 "
                "(no answer from radius-server); radius-server logs RAD-4010 (message "
                "authenticator did not match). Usually right after the shared secret was "
                "rotated.",
            ),
            (
                "Root cause",
                "The shared secret was changed on radius-server but not on the Wi-Fi "
                "controller, so every request is dropped.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Restore the previous RADIUS shared secret",
                        "radius-server, the client entry for wifi-controller",
                        "put the previous secret back from the secrets vault",
                        "RAD-4010 stops within a minute",
                    ),
                    Step(
                        "Update the shared secret on the Wi-Fi controller, then rotate again",
                        "wifi-controller, the RADIUS server profile",
                        "set the new secret on the controller first, then on radius-server, "
                        "within one change window",
                        "test login with a staff laptop succeeds after the rotation",
                    ),
                ),
            ),
            ("Verification", "No RAD-4010 or WIFI-4011 for 30 minutes."),
            ("Escalation", "Owner: team-identity with team-network for the controller."),
        ),
        _doc(
            "KI-108",
            "known_issue",
            "VPN sign-in fails after a signing certificate rotation",
            ("sso-idp", "vpn-gateway"),
            ("SSO-4010", "VPN-4011"),
            C.AUTH_KEY_MISMATCH,
            (
                "Symptoms",
                "Staff enter their password and approve MFA, then the VPN says sign-in "
                "failed. vpn-gateway logs VPN-4011; sso-idp logs SSO-4010 (response signed "
                "with a certificate the application does not trust).",
            ),
            (
                "Root cause",
                "The sign-in service switched to a new signing certificate before the "
                "applications were given it (no overlap period).",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Restore the previous signing certificate as the active one",
                        "sso-idp, the token signing settings",
                        "make the previous certificate primary again; keep the new one as "
                        "secondary",
                        "SSO-4010 stops within five minutes",
                    ),
                    Step(
                        "Publish the new signing certificate to applications before switching",
                        "each connected application, starting with vpn-gateway",
                        "upload the new certificate's metadata, wait for the overlap period, "
                        "then make it primary",
                        "sign-in works with the new certificate primary",
                    ),
                ),
            ),
            ("Verification", "VPN sign-ins succeed; no SSO-4010 for one hour."),
            ("Escalation", "Owner: team-identity."),
        ),
        _doc(
            "KI-109",
            "known_issue",
            "Mass account lockouts from a password spray attack",
            ("sso-idp", "directory-service", "vpn-gateway"),
            ("SSO-4290", "DIR-4775", "SSO-4012"),
            C.CREDENTIAL_ATTACK,
            (
                "Symptoms",
                "Many staff are locked out at once. sso-idp logs SSO-4290 (smart lockout "
                "throttling) and a burst of SSO-4012 wrong-password sign-ins for many "
                "different accounts from a few outside addresses, often over a legacy "
                "protocol without MFA. directory-service logs DIR-4775 lockouts.",
            ),
            (
                "Root cause",
                "An attacker tries a few common passwords against many accounts. The lockouts "
                "are the protection working; staff are locked out as a side effect.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Block attacking addresses at the firewall",
                        "firewall, the inbound block list",
                        "add the source addresses seen in the SSO-4012 burst; prefer blocking "
                        "the whole range if they share one",
                        "the SSO-4012 burst stops within minutes",
                    ),
                    Step(
                        "Unlock affected accounts",
                        "directory-service, the accounts with DIR-4775 in the last hour",
                        "unlock in bulk after the block is in place; force a password change "
                        "for any account that also had a successful sign-in from those "
                        "addresses",
                        "help desk lockout calls stop",
                    ),
                    Step(
                        "Enforce MFA on legacy sign-in",
                        "sso-idp, the conditional access policy",
                        "block legacy protocols or require MFA for them",
                        "no more sign-ins without MFA in the sign-in log",
                    ),
                ),
            ),
            ("Verification", "No SSO-4290 or DIR-4775 bursts for 24 hours; review for compromise."),
            ("Escalation", "Owner: team-security. Raise a security incident."),
        ),
        _doc(
            "KI-110",
            "known_issue",
            "MFA push notifications not arriving: provider slow",
            ("mfa-service", "ext-mfa-provider", "sso-idp"),
            ("MFA-5041", "SSO-5041"),
            C.THIRD_PARTY_TIMEOUT,
            (
                "Symptoms",
                "Sign-in waits for the phone approval and then fails. mfa-service logs "
                "MFA-5041 (provider did not respond in time); sso-idp logs SSO-5041; VPN "
                "logs VPN-5030.",
            ),
            (
                "Root cause",
                "The outside MFA provider is slow or down. It has no logs here; MFA-5041 is "
                "the evidence.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Switch MFA to the backup method",
                        "sso-idp, the MFA method policy",
                        "allow one-time codes from the authenticator app as an alternative "
                        "to push for the duration",
                        "sign-ins succeed with codes",
                    ),
                    Step(
                        "Contact the MFA provider",
                        "the provider's status page and support",
                        "check the status page, open a ticket with the times and error rate",
                        "the provider confirms and resolves the incident",
                    ),
                ),
            ),
            ("Verification", "MFA-5041 stops; switch back to push once the provider recovers."),
            ("Escalation", "Owner: team-security. Vendor: vendor-mfa."),
        ),
        _doc(
            "KI-111",
            "known_issue",
            "Some MFA pushes fail: provider rate limit reached",
            ("mfa-service", "ext-mfa-provider"),
            ("MFA-4290",),
            C.UPSTREAM_RATE_LIMIT,
            (
                "Symptoms",
                "Part of sign-ins fail at the MFA step; mfa-service logs MFA-4290 (provider "
                "refused with 429 Too Many Requests), often at the start of the working day.",
            ),
            (
                "Root cause",
                "Push retries after failed approvals multiply requests and the account's "
                "request quota is reached.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Throttle MFA push retries",
                        "mfa-service, the retry settings",
                        "allow one automatic retry after 30 s instead of three immediate ones",
                        "MFA-4290 falls within ten minutes",
                    ),
                    Step(
                        "Request a higher MFA quota",
                        "the MFA provider account",
                        "ask the provider to raise the request quota to match head count",
                        "the provider confirms the new quota",
                    ),
                ),
            ),
            ("Verification", "No MFA-4290 during the next morning peak."),
            ("Escalation", "Owner: team-security."),
        ),
        _doc(
            "KI-112",
            "known_issue",
            "Email delayed: phishing campaign floods content scanning",
            ("mail-gateway",),
            ("MAIL-4301",),
            C.MQ_CONSUMER_LAG,
            (
                "Symptoms",
                "Email arrives an hour late. mail-gateway logs a burst of look-alike inbound "
                "messages, then MAIL-4301 as the outbound queue grows past its alert level. "
                "No errors elsewhere.",
            ),
            (
                "Root cause",
                "Every message with an attachment is scanned. A bulk phishing campaign fills "
                "the scanning workers, so normal mail waits behind it.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Quarantine the bulk phishing campaign",
                        "mail-gateway, the message trace and transport rules",
                        "find the common subject or sender pattern and send matching mail to "
                        "quarantine without scanning",
                        "the inbound burst stops reaching the scanners",
                    ),
                    Step(
                        "Scale mail scanning workers",
                        "mail-gateway, the scanning worker pool",
                        "add workers until the queue drains, then return to normal",
                        "the outbound queue falls below 2,000 and MAIL-4301 stops",
                    ),
                ),
            ),
            ("Verification", "Queue back to normal; no MAIL-4301 for one hour."),
            ("Escalation", "Owner: team-email, with team-security for the campaign."),
        ),
        _doc(
            "KI-113",
            "known_issue",
            "Printing fails on and off: spooler runs out of memory",
            ("print-server",),
            ("PRN-1370",),
            C.MEMORY_LEAK_OOM,
            (
                "Symptoms",
                "Print jobs vanish every few minutes. print-server warns that the spooler's "
                "memory use keeps growing, then logs PRN-1370 (spooler stopped: out of "
                "memory) and restarts, losing queued jobs.",
            ),
            (
                "Root cause",
                "A printer driver pack leaks memory for each job it renders. Seen after "
                "installing driver pack 6.2.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Restart the print spooler",
                        "print-server",
                        "restart the spooler service to free memory as a stopgap",
                        "printing works again for a while",
                    ),
                    Step(
                        "Roll back the printer driver pack",
                        "print-server, the installed driver packs",
                        "reinstall the previous driver pack and reassign the printers to it",
                        "spooler memory stays flat and PRN-1370 stops",
                    ),
                ),
            ),
            ("Verification", "No PRN-1370 for a full working day."),
            ("Escalation", "Owner: team-endpoint."),
        ),
        _doc(
            "KI-114",
            "known_issue",
            "All laptops marked non-compliant after a policy update",
            ("endpoint-mgmt", "sso-idp", "vpn-gateway"),
            ("EPM-4001", "SSO-4031", "VPN-4011"),
            C.BAD_CONFIG_DEPLOY,
            (
                "Symptoms",
                "VPN and cloud apps refuse company laptops as non-compliant. sso-idp logs "
                "SSO-4031 and endpoint-mgmt logs EPM-4001: the compliance policy checks a "
                "setting no device agent reports.",
            ),
            (
                "Root cause",
                "A new policy version added a check for a setting that the installed agent "
                "version does not report, so every device fails it.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Roll back the device compliance policy",
                        "endpoint-mgmt, the active compliance policy",
                        "make the previous version active and re-evaluate all devices",
                        "EPM-4001 stops and devices report compliant within 15 minutes",
                    ),
                    Step(
                        "Exclude the new check from the policy until agents support it",
                        "the compliance policy source",
                        "remove the check, or set it to report only, then republish",
                        "the new version passes on a test group",
                    ),
                ),
            ),
            ("Verification", "VPN sign-ins succeed; no SSO-4031 for one hour."),
            ("Escalation", "Owner: team-endpoint, with team-identity."),
        ),
        _doc(
            "KI-115",
            "known_issue",
            "Logins and shared drives fail: directory connection pool exhausted",
            ("directory-service", "file-server", "sso-idp", "radius-server"),
            ("DIR-5012", "FS-5012", "SSO-5012", "RAD-5012"),
            C.DB_POOL_EXHAUSTION,
            (
                "Symptoms",
                "Shared drives, VPN and Wi-Fi logins fail or hang together. Each service "
                "blames directory-service (FS-5012, SSO-5012, RAD-5012); directory-service "
                "logs DIR-5012 (no free LDAP connection, the pool is full).",
            ),
            (
                "Root cause",
                "A config change can reset LDAP_POOL_MAX to a low default (8). Normal load "
                "needs about 64 connections.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Restore LDAP_POOL_MAX to 64",
                        "directory-service configuration",
                        "set LDAP_POOL_MAX back to 64 and reload the service",
                        "the pool reports 64 connections",
                    ),
                    Step(
                        "Roll back the directory service config change",
                        "directory-service, the last config change",
                        "if more than the pool size changed, roll the whole change back",
                        "DIR-5012 stops and logins work within five minutes",
                    ),
                ),
            ),
            ("Verification", "No DIR-5012 for 30 minutes; login times back to normal."),
            ("Escalation", "Owner: team-identity."),
        ),
        # ---- look-alikes: same symptoms, different cause
        _doc(
            "KI-116",
            "known_issue",
            "Wi-Fi clients get no address: DHCP failover partner down",
            ("dhcp-server", "wifi-controller"),
            (),
            C.ADDRESS_POOL_EXHAUSTED,
            (
                "Symptoms",
                "About half of new Wi-Fi clients get no address (WIFI-5030), and dhcp-server "
                "logs DHCP-5001, so it looks like a full scope (KI-101). The difference: the "
                "refusals mention this server's share of the scope (511 addresses, not 1,022), "
                "the lease time has not changed, and dhcp-server warns that its failover "
                "partner is not answering, starting a few minutes before the first refusal.",
            ),
            (
                "Root cause",
                "With split scopes, each server only hands out its half. When the partner is "
                "down the other runs out of its half. Shortening the lease time or widening the "
                "scope does not help.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Put the surviving DHCP server in partner-down state",
                        "dhcp-server, the failover relationship",
                        "set partner-down so it may use the whole scope",
                        "WIFI-5030 stops",
                    ),
                    Step(
                        "Bring the failover partner back",
                        "the partner DHCP server (dhcp-02, site B)",
                        "restart it or fix its network path, then let the pair resynchronise",
                        "the failover state returns to normal",
                    ),
                ),
            ),
            ("Verification", "Both servers back in normal failover state."),
            ("Escalation", "Owner: team-network."),
        ),
        _doc(
            "KI-117",
            "known_issue",
            "Wi-Fi login fails for everyone: RADIUS server certificate expired",
            ("radius-server", "wifi-controller"),
            (),
            C.TLS_CERT_EXPIRED,
            (
                "Symptoms",
                "Laptops refuse to join Wi-Fi with a certificate warning. The controller logs "
                "WIFI-4011, which looks like a shared secret mismatch (KI-107), but "
                "radius-server logs no RAD-4010. Instead it logs, without an error code, that "
                "the client ended the EAP handshake because the server certificate expired.",
            ),
            (
                "Root cause",
                "The RADIUS server certificate used for EAP expired, so laptops stop the "
                "login on their side.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Renew the RADIUS server certificate",
                        "radius-server, the EAP certificate",
                        "issue a new certificate from the internal CA with the same name",
                        "the new expiry date shows on the server",
                    ),
                    Step(
                        "Restart the RADIUS service so it loads the certificate",
                        "radius-server, both hosts, one at a time",
                        "restart the service",
                        "laptops join without a warning",
                    ),
                ),
            ),
            ("Verification", "No WIFI-4011 for 30 minutes."),
        ),
        _doc(
            "KI-119",
            "known_issue",
            "Logins and shared drives fail: directory LDAPS certificate expired",
            ("directory-service", "file-server", "sso-idp", "radius-server"),
            (),
            C.TLS_CERT_EXPIRED,
            (
                "Symptoms",
                "Shared drives, VPN and Wi-Fi logins fail together and each service blames "
                "directory-service (FS-5012, SSO-5012, RAD-5012), exactly as when its "
                "connection pool is full (KI-115). The difference: directory-service logs no "
                "DIR-5012. It logs, without an error code, that clients closed the LDAPS "
                "connection during the handshake because its certificate expired.",
            ),
            (
                "Root cause",
                "The domain controllers' LDAPS certificate is renewed by hand once a year. "
                "When it lapses, every service that checks the certificate drops the "
                "connection. Raising LDAP_POOL_MAX does not help.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Renew the directory LDAPS certificate",
                        "directory-service, the certificate store on every domain controller",
                        "issue a new certificate for dc.corp.example from the internal CA",
                        "each domain controller shows the new expiry date",
                    ),
                    Step(
                        "Restart the directory service so it loads the certificate",
                        "directory-service, one domain controller at a time",
                        "restart the LDAP service",
                        "FS-5012, SSO-5012 and RAD-5012 stop within five minutes",
                    ),
                ),
            ),
            (
                "Verification",
                "Logins and shared drives work; no handshake failures for 30 minutes.",
            ),
            ("Escalation", "Owner: team-identity. Add the new expiry to the renewal calendar."),
        ),
        _doc(
            "KI-120",
            "known_issue",
            "Internet slow after turning on TLS inspection on the firewall",
            ("firewall", "web-proxy"),
            (),
            C.BAD_CONFIG_DEPLOY,
            (
                "Symptoms",
                "Every outside site is slow and the firewall logs FW-5040 egress timeouts, "
                "which name isp-uplink and look like a provider fault (KI-104). The "
                "difference: a firewall policy change turned TLS inspection on shortly before, "
                "the firewall warns that its inspection engine CPU is above 90 % with sessions "
                "queued, and its line probes to isp-uplink stay fast with no packet loss.",
            ),
            (
                "Root cause",
                "TLS inspection decrypts and scans every outbound session. Turned on for all "
                "traffic, it saturates the firewall, so sessions time out inside the firewall "
                "before they reach the line. Failing over to the backup line does not help.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Turn off TLS inspection for bulk traffic",
                        "firewall, the inspection profile in the active policy",
                        "set the profile to inspect only the high-risk categories, or off",
                        "inspection CPU falls below 60 %",
                    ),
                    Step(
                        "Roll back the firewall policy if the slowdown continues",
                        "firewall, the active policy",
                        "install the previous policy version on both firewalls",
                        "FW-5040 stops and outside sites load normally",
                    ),
                ),
            ),
            ("Verification", "No FW-5040 for 30 minutes; inspection CPU stays below 70 %."),
            ("Escalation", "Owner: team-security. Re-enable inspection only in a change window."),
        ),
        _doc(
            "KI-118",
            "known_issue",
            "One user locked out again and again: old password saved on a phone",
            ("sso-idp", "directory-service"),
            ("DIR-4775", "SSO-4012"),
            None,
            (
                "Symptoms",
                "A single account is locked every few minutes after a password change. The "
                "failed sign-ins come from one internal address, the user's phone.",
            ),
            (
                "Root cause",
                "A mail app on the phone keeps trying the old password. Not an attack: one "
                "account, one device, internal address.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Update the saved password on the user's devices",
                        "the user's phone and tablet mail apps",
                        "sign out and in again with the new password, then unlock the account",
                        "no more DIR-4775 for that account",
                    ),
                ),
            ),
            ("Verification", "Account stays unlocked for a day."),
        ),
        _doc(
            "KI-121",
            "known_issue",
            "Outgoing email held: outside mail relay not responding",
            ("mail-gateway",),
            ("MAIL-5041",),
            C.THIRD_PARTY_TIMEOUT,
            (
                "Symptoms",
                "Mail to outside addresses stays in the queue and mail-gateway logs MAIL-5041 "
                "(relay did not respond). Mail between staff still arrives.",
            ),
            (
                "Root cause",
                "All outside mail leaves through one relay run by a provider. When the provider"
                " is slow or down, the gateway waits for its timeout on every message.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Route mail through the backup relay",
                        "mail-gateway, the outbound connector",
                        "switch the outbound connector to the backup relay and retry the held "
                        "messages",
                        "test mail to an outside address arrives within two minutes",
                    ),
                    Step(
                        "Contact the mail relay provider",
                        "the provider's support portal",
                        "open a ticket with the times of the failures and the relay address",
                        "the provider confirms the fault and gives a repair time",
                    ),
                ),
            ),
            (
                "Verification",
                "No MAIL-5041 for 30 minutes and the outbound queue is back to normal.",
            ),
            ("Escalation", "Owner: team-email."),
        ),
        _doc(
            "KI-122",
            "known_issue",
            "Internal websites not found after an internal DNS zone change",
            (
                "dns-resolver",
                "web-proxy",
            ),
            ("DNS-3000",),
            C.BAD_CONFIG_DEPLOY,
            (
                "Symptoms",
                "Internal names such as the intranet do not resolve while outside websites "
                "work. dns-resolver logs DNS-3000 (name does not exist) and the web proxy logs "
                "PROXY-5020.",
            ),
            (
                "Root cause",
                "A new version of the internal zone was published without some of its records, "
                "so the resolvers correctly answer that the name does not exist. The forwarders"
                " are healthy.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Rollback internal DNS zone",
                        "dns-resolver, the internal zone files",
                        "publish the previous zone version with a higher serial number on both "
                        "resolvers",
                        "a lookup of the intranet name answers on each resolver",
                    ),
                    Step(
                        "Restore missing DNS record",
                        "the zone repository",
                        "compare the two zone versions, add the missing records back and "
                        "publish again",
                        "every record of the previous version is present in the new one",
                    ),
                ),
            ),
            (
                "Verification",
                "No DNS-3000 for 30 minutes and the intranet opens from every office.",
            ),
            ("Escalation", "Owner: team-network."),
        ),
        _doc(
            "KI-123",
            "known_issue",
            "Web pages fail at random: proxy workers run out of memory",
            ("web-proxy",),
            ("PROXY-1370",),
            C.MEMORY_LEAK_OOM,
            (
                "Symptoms",
                "Pages fail and then load on a retry. web-proxy logs PROXY-1370 (worker stopped"
                " at its memory limit), usually some hours after a release.",
            ),
            (
                "Root cause",
                "A content filter plug-in keeps memory for every request it has checked. "
                "Workers grow until the limit stops them, and the requests they were handling "
                "are lost.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Restart proxy workers",
                        "web-proxy, one host at a time",
                        "take the host out of rotation, restart its workers and put it back "
                        "before the next one",
                        "worker memory starts again below 1 GB and pages load",
                    ),
                    Step(
                        "Roll back proxy release",
                        "web-proxy, the release page",
                        "return to the last release without the plug-in change",
                        "worker memory stays flat for two hours",
                    ),
                ),
            ),
            ("Verification", "No PROXY-1370 for two hours and worker memory does not climb."),
            ("Escalation", "Owner: team-network."),
        ),
        _doc(
            "KI-124",
            "known_issue",
            "New VPN connections refused: VPN address pool full",
            ("vpn-gateway",),
            ("VPN-5001",),
            C.ADDRESS_POOL_EXHAUSTED,
            (
                "Symptoms",
                "People who are connected stay connected, but new connections are refused after"
                " sign-in. vpn-gateway logs VPN-5001 (no free address in the pool).",
            ),
            (
                "Root cause",
                "The gateway gives each session an address from a fixed pool. Idle sessions "
                "that never time out hold their address, so a busy remote day uses them all.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Disconnect idle VPN sessions",
                        "vpn-gateway, the session list",
                        "end sessions with no traffic for two hours and set the idle timeout to"
                        " two hours",
                        "free addresses appear in the pool and a new connection succeeds",
                    ),
                    Step(
                        "Extend the VPN address pool",
                        "vpn-gateway and the firewall routes",
                        "add a second address range to the pool and route it inside the network",
                        "pool usage falls below 80 % at peak",
                    ),
                ),
            ),
            ("Verification", "No VPN-5001 for a working day and pool usage stays below 80 %."),
            ("Escalation", "Owner: team-network."),
        ),
        _doc(
            "KI-125",
            "known_issue",
            "All logins refused: directory log volume full",
            (
                "directory-service",
                "file-server",
                "sso-idp",
            ),
            ("DIR-1001",),
            C.DISK_FULL,
            (
                "Symptoms",
                "Shared drives, VPN and Wi-Fi logins fail together. directory-service logs "
                "DIR-1001 (log volume full). The LDAP connection pool is not full.",
            ),
            (
                "Root cause",
                "The directory must write each change and login to its log first. When the log "
                "volume is full, for example because log backups stopped and old logs were "
                "kept, it refuses every login.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Free space on the directory log volume",
                        "directory-service hosts, the log volume",
                        "run the log backup so that old logs can be removed, or move them to "
                        "another volume; do not delete logs that are still in use",
                        "the volume has at least 20 % free and logins work",
                    ),
                    Step(
                        "Extend the directory log volume",
                        "the storage console",
                        "add space to the volume and alert at 80 % used",
                        "the directory hosts report the new size",
                    ),
                ),
            ),
            ("Verification", "No DIR-1001 for 30 minutes and logins work on every service."),
            ("Escalation", "Owner: team-identity."),
        ),
        _doc(
            "KI-126",
            "known_issue",
            "MFA fails for everyone: provider rejects our API key",
            (
                "mfa-service",
                "sso-idp",
            ),
            ("MFA-4010",),
            C.AUTH_KEY_MISMATCH,
            (
                "Symptoms",
                "Every sign-in fails at the MFA step at once, without waiting. mfa-service logs"
                " MFA-4010 (provider answered 401, API key not valid).",
            ),
            (
                "Root cause",
                "The API key for the push provider was rotated on one side only, so the "
                "provider rejects every request. The provider itself is up and answers quickly.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Restore previous MFA API key",
                        "mfa-service, the provider key in the secret store",
                        "put the previous key back and restart the service if the old key is "
                        "still active at the provider",
                        "a test sign-in receives a push",
                    ),
                    Step(
                        "Update MFA API key with the provider",
                        "the provider's admin console and the secret store",
                        "activate the new key at the provider, then switch the service to it "
                        "and retire the old key",
                        "the provider console shows requests with the new key",
                    ),
                ),
            ),
            ("Verification", "No MFA-4010 for 30 minutes and push approvals arrive."),
            ("Escalation", "Owner: team-security."),
        ),
        _doc(
            "KI-127",
            "known_issue",
            "Sign-in hangs: device management table locked by a migration",
            (
                "endpoint-mgmt",
                "sso-idp",
            ),
            ("EPM-5301",),
            C.DB_MIGRATION_LOCK,
            (
                "Symptoms",
                "Sign-in waits about five seconds and fails. endpoint-mgmt logs EPM-5301 (gave "
                "up waiting for a table lock) and sso-idp logs SSO-5030.",
            ),
            (
                "Root cause",
                "A schema change on the device inventory table holds a lock while it runs. The "
                "device check in every sign-in needs that table and gives up waiting.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Cancel the running migration",
                        "endpoint-mgmt, its database",
                        "find the session that holds the lock on the device inventory table, "
                        "confirm that it is the migration and cancel it",
                        "EPM-5301 stops within a minute",
                    ),
                    Step(
                        "Rerun the migration outside working hours",
                        "endpoint-mgmt, in the next change window",
                        "build the index without locking the table and set a short lock timeout",
                        "the migration finishes and sign-in times do not change",
                    ),
                ),
            ),
            ("Verification", "No EPM-5301 for 30 minutes and sign-in takes its normal time."),
            ("Escalation", "Owner: team-endpoint."),
        ),
        _doc(
            "KI-128",
            "known_issue",
            "Sign-in fails on and off: session cache timing out",
            (
                "sso-idp",
                "vpn-gateway",
            ),
            ("SSO-5031",),
            C.CACHE_TIMEOUT,
            (
                "Symptoms",
                "About half of sign-ins fail and people are signed out early. sso-idp logs "
                "SSO-5031 (session cache did not answer in time). Directory and MFA are "
                "healthy.",
            ),
            (
                "Root cause",
                "The sign-in service keeps sessions in a cache. A few very large session "
                "entries block the cache node while they are read, so other requests time out.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Fail over the session cache",
                        "sso-idp, the cache cluster",
                        "promote the standby cache node; staff may have to sign in once more",
                        "cache answers return below 10 ms",
                    ),
                    Step(
                        "Remove oversized session entries",
                        "sso-idp, the session cache",
                        "list the largest entries, remove them and limit the number of groups "
                        "stored in a session",
                        "no session entry is larger than 100 KB",
                    ),
                ),
            ),
            ("Verification", "No SSO-5031 for 30 minutes and sign-ins succeed the first time."),
            ("Escalation", "Owner: team-identity."),
        ),
    ]


def _runbooks() -> list[Doc]:
    """Runbooks (RB-*): how to check and fix a class of problem, step by step."""
    return [
        _doc(
            "RB-DHCP-01",
            "runbook",
            "Runbook: DHCP scope running out of addresses",
            ("dhcp-server", "wifi-controller"),
            ("DHCP-5001", "WIFI-5030"),
            C.ADDRESS_POOL_EXHAUSTED,
            (
                "Symptoms",
                "Scope usage warnings above 90 %, DHCP-5001 on dhcp-server, WIFI-5030 on the "
                "controller, users connected to Wi-Fi without internet.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Check scope usage and the lease time",
                        "dhcp-server, the scope statistics",
                        "compare leased addresses with the scope size and look at the "
                        "configured lease time and the last config change",
                        "you know whether the scope is full and why",
                    ),
                    Step(
                        "Shorten the DHCP lease time",
                        "dhcp-server, the scope options",
                        "use 8 hours for staff Wi-Fi and 1 hour for guest Wi-Fi",
                        "expired leases start returning to the pool",
                    ),
                    Step(
                        "Extend the DHCP scope if usage stays high",
                        "dhcp-server and the core switch",
                        "widen the scope or add a second scope and IP helper",
                        "usage under 80 % at peak",
                    ),
                ),
            ),
            ("Verification", "No DHCP-5001 for a working day."),
        ),
        _doc(
            "RB-DNS-01",
            "runbook",
            "Runbook: name resolution failing",
            ("dns-resolver", "web-proxy", "mail-gateway"),
            ("DNS-5300", "MAIL-5300"),
            C.DNS_FAILURE,
            (
                "Symptoms",
                "Server not found errors in browsers, PROXY-5020 or MAIL-5300 on the callers, "
                "DNS-5300 on dns-resolver.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Test the resolvers and forwarders directly",
                        "a staff laptop and each dns-resolver host",
                        "look up an internal and an outside name against each resolver; if only "
                        "outside names fail, the forwarders are the problem",
                        "you know which layer fails",
                    ),
                    Step(
                        "Restore the DNS forwarder",
                        "dns-resolver, the forwarders setting",
                        "restart it or switch to the secondary forwarder",
                        "outside lookups answer",
                    ),
                    Step(
                        "Flush the DNS cache",
                        "dns-resolver, then the proxy and mail gateway",
                        "clear cached failures so callers retry at once",
                        "DNS-5300 stops",
                    ),
                ),
            ),
            ("Verification", "Lookups answer in under 50 ms from every office network."),
        ),
        _doc(
            "RB-NET-11",
            "runbook",
            "Runbook: internet line failover",
            ("firewall", "isp-uplink"),
            ("FW-5040",),
            C.THIRD_PARTY_TIMEOUT,
            (
                "Symptoms",
                "FW-5040 egress timeouts on the firewall, slow or failing outside sites, "
                "internal services fine.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Confirm the primary line is at fault",
                        "firewall, the line monitoring page",
                        "check packet loss and latency on the primary and backup lines",
                        "loss or latency is high on the primary only",
                    ),
                    Step(
                        "Fail over to the backup internet line",
                        "firewall, the default route",
                        "move the default route and announce reduced capacity",
                        "outside sites load again",
                    ),
                    Step(
                        "Contact the internet provider",
                        "provider support",
                        "open a ticket with the circuit ID and timings",
                        "a repair time is given",
                    ),
                ),
            ),
            ("Verification", "Fail back once the primary line is clean for 30 minutes."),
        ),
        _doc(
            "RB-TLS-11",
            "runbook",
            "Runbook: renewing an expired server certificate",
            ("vpn-gateway", "radius-server"),
            ("VPN-4950",),
            C.TLS_CERT_EXPIRED,
            (
                "Symptoms",
                "Connections fail at the TLS handshake (VPN-4950), certificate expiry "
                "warnings in the hour before.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Renew the VPN server certificate from the internal CA",
                        "vpn-gateway certificate store",
                        "request a certificate with the same names; include the full chain",
                        "the new expiry date shows",
                    ),
                    Step(
                        "Restart the VPN gateway one node at a time",
                        "vpn-gateway",
                        "restart so the service loads the new certificate",
                        "handshakes succeed",
                    ),
                    Step(
                        "Add the expiry to the renewal calendar",
                        "the team calendar",
                        "set a reminder 30 days before the new expiry",
                        "the reminder exists",
                    ),
                ),
            ),
            ("Verification", "Test connections succeed; no TLS errors for one hour."),
        ),
        _doc(
            "RB-SEC-01",
            "runbook",
            "Runbook: responding to a password spray",
            ("sso-idp", "directory-service", "firewall"),
            ("SSO-4290", "SSO-4012", "DIR-4775"),
            C.CREDENTIAL_ATTACK,
            (
                "Symptoms",
                "Many accounts locked at once, a burst of wrong-password sign-ins from a few "
                "outside addresses, smart lockout throttling (SSO-4290).",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Block attacking addresses at the firewall",
                        "firewall inbound block list",
                        "block the source addresses or their range",
                        "the burst stops",
                    ),
                    Step(
                        "Check for successful sign-ins from those addresses",
                        "sso-idp sign-in log",
                        "list any success from the attacking addresses; treat those "
                        "accounts as compromised and reset them",
                        "every success is handled",
                    ),
                    Step(
                        "Unlock affected accounts",
                        "directory-service",
                        "unlock in bulk once the block is in place",
                        "lockout calls stop",
                    ),
                    Step(
                        "Enforce MFA on legacy sign-in",
                        "sso-idp conditional access",
                        "block or require MFA for legacy protocols",
                        "no MFA-less sign-ins",
                    ),
                ),
            ),
            ("Verification", "No new burst for 24 hours; security incident report filed."),
        ),
        _doc(
            "RB-MFA-01",
            "runbook",
            "Runbook: MFA provider outage",
            ("mfa-service", "ext-mfa-provider", "sso-idp"),
            ("MFA-5041",),
            C.THIRD_PARTY_TIMEOUT,
            (
                "Symptoms",
                "MFA-5041 timeouts on mfa-service, sign-in failing at the approval step.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Switch MFA to the backup method",
                        "sso-idp MFA method policy",
                        "allow authenticator codes; never turn MFA off",
                        "sign-ins succeed with codes",
                    ),
                    Step(
                        "Contact the MFA provider",
                        "provider status page and support",
                        "confirm the outage and get an estimate",
                        "the provider acknowledges it",
                    ),
                ),
            ),
            ("Verification", "Switch back to push when MFA-5041 has stopped for 30 minutes."),
        ),
        _doc(
            "RB-MAIL-01",
            "runbook",
            "Runbook: mail queue backlog",
            ("mail-gateway",),
            ("MAIL-4301",),
            C.MQ_CONSUMER_LAG,
            (
                "Symptoms",
                "MAIL-4301 queue alerts, mail delayed, no delivery errors.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Find what is filling the queue",
                        "mail-gateway message trace",
                        "group queued mail by sender and subject",
                        "the source is known",
                    ),
                    Step(
                        "Quarantine the bulk phishing campaign if that is the source",
                        "mail-gateway transport rules",
                        "send matching mail straight to quarantine",
                        "inbound burst stops",
                    ),
                    Step(
                        "Scale mail scanning workers",
                        "mail-gateway scanning pool",
                        "add workers until the queue drains",
                        "queue under 2,000",
                    ),
                ),
            ),
            ("Verification", "No MAIL-4301 for one hour."),
        ),
        _doc(
            "RB-FS-01",
            "runbook",
            "Runbook: file server volume full",
            ("file-server",),
            ("FS-1001",),
            C.DISK_FULL,
            (
                "Symptoms",
                "FS-1001 on file-server, staff cannot save to the shared drive, disk usage "
                "warnings in the minutes before.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Free space on the file server volume",
                        "file-server, volume D:",
                        "find the largest new folders, move exports and old archives to the "
                        "archive share, empty the recycle bin of the share",
                        "at least 10 % free",
                    ),
                    Step(
                        "Extend the file server volume",
                        "file-server virtual disk",
                        "add capacity and extend the volume online",
                        "FS-1001 stops",
                    ),
                    Step(
                        "Set a quota on the share that grew",
                        "file-server share quotas",
                        "set a soft quota with an alert to the share owner",
                        "the quota is active",
                    ),
                ),
            ),
            ("Verification", "Saves succeed; usage alert below 85 %."),
        ),
        _doc(
            "RB-DIR-01",
            "runbook",
            "Runbook: directory service slow or refusing connections",
            ("directory-service",),
            ("DIR-5012",),
            C.DB_POOL_EXHAUSTION,
            (
                "Symptoms",
                "Several services blame directory-service at once; DIR-5012 pool full.",
            ),
            (
                "Resolution",
                resolution(
                    Step(
                        "Check the pool size and recent config changes",
                        "directory-service configuration history",
                        "compare LDAP_POOL_MAX with the expected 64",
                        "you know whether the pool was reduced",
                    ),
                    Step(
                        "Restore LDAP_POOL_MAX",
                        "directory-service configuration",
                        "set it to 64 and reload",
                        "DIR-5012 stops",
                    ),
                ),
            ),
            ("Verification", "Login times normal; no DIR-5012."),
        ),
        _doc(
            "RB-OBS-11",
            "runbook",
            "Runbook: tracing a failure through the IT service logs",
            (),
            (),
            None,
            (
                "Resolution",
                resolution(
                    Step(
                        "Start from the service staff talk to",
                        "vpn-gateway, web-proxy, wifi-controller, mail-gateway, file-server "
                        "or print-server",
                        "take the correlation ID of a failing request",
                        "you have one failing request",
                    ),
                    Step(
                        "Follow the request downstream",
                        "the logs of every service with that correlation ID",
                        "list the lines oldest first; the first failing service is usually "
                        "the cause, the loudest one usually is not",
                        "the first failure is found",
                    ),
                ),
            ),
            ("Verification", "The owning team confirms the failure in their service."),
        ),
        _doc(
            "RB-CHG-01",
            "runbook",
            "Runbook: rolling back a network or security config change",
            ("firewall", "web-proxy", "endpoint-mgmt"),
            (),
            None,
            (
                "Resolution",
                resolution(
                    Step(
                        "Find the last change on the failing service",
                        "the change log",
                        "look for config, policy or key changes in the hour before onset",
                        "a candidate change is found",
                    ),
                    Step(
                        "Roll back the change",
                        "the service's version history",
                        "activate the previous version; do not edit the live one",
                        "errors stop",
                    ),
                ),
            ),
            ("Verification", "Errors stay at the background level for 30 minutes."),
        ),
    ]


# (category, primary id, services, codes, title, past causes) -> postmortems
_PM_SPECS = (
    (
        C.ADDRESS_POOL_EXHAUSTED,
        "PM-2026-011",
        ("dhcp-server", "wifi-controller"),
        ("DHCP-5001",),
        "Floor Wi-Fi without internet: DHCP scope full",
        ("the lease time was raised to {n} days", "a conference added 400 guest devices"),
    ),
    (
        C.BAD_CONFIG_DEPLOY,
        "PM-2026-014",
        ("web-proxy",),
        ("CFG-4101",),
        "Work sites blocked after proxy rule set release",
        ("an allow rule renamed in one rule set only", "a wildcard rule removed by mistake"),
    ),
    (
        C.BAD_CONFIG_DEPLOY,
        "PM-2026-018",
        ("firewall",),
        ("FW-4030",),
        "Cloud apps blocked by firewall policy",
        ("a broad deny rule placed above the allow rules",),
    ),
    (
        C.AUTH_KEY_MISMATCH,
        "PM-2026-021",
        ("radius-server", "wifi-controller"),
        ("RAD-4010",),
        "Office Wi-Fi down after secret rotation",
        ("the secret rotated on the server only",),
    ),
    (
        C.AUTH_KEY_MISMATCH,
        "PM-2026-025",
        ("sso-idp", "vpn-gateway"),
        ("SSO-4010",),
        "VPN sign-in outage after signing certificate change",
        ("the new certificate made primary with no overlap",),
    ),
    (
        C.CREDENTIAL_ATTACK,
        "PM-2026-030",
        ("sso-idp", "directory-service"),
        ("SSO-4290", "DIR-4775"),
        "Mass lockouts from password spray",
        ("legacy sign-in left open without MFA", "a leaked password list from another site"),
    ),
    (
        C.DISK_FULL,
        "PM-2026-033",
        ("file-server",),
        ("FS-1001",),
        "Shared drive full",
        ("a {n} GB video export saved to the team share", "shadow copies kept too long"),
    ),
    (
        C.MEMORY_LEAK_OOM,
        "PM-2026-036",
        ("print-server",),
        ("PRN-1370",),
        "Printing outage: spooler out of memory",
        ("a printer driver pack leaked memory per job",),
    ),
    (
        C.BAD_CONFIG_DEPLOY,
        "PM-2026-040",
        ("endpoint-mgmt", "sso-idp"),
        ("EPM-4001", "SSO-4031"),
        "Laptops blocked as non-compliant",
        ("a compliance check released before the agent update",),
    ),
    (
        C.DB_POOL_EXHAUSTION,
        "PM-2026-044",
        ("directory-service",),
        ("DIR-5012",),
        "Login failures: directory connection pool full",
        ("a config template reset the pool size to {n}", "a reporting script held connections"),
    ),
)


def _postmortems(rng: random.Random) -> list[Doc]:
    """Postmortems (PM-2026-*): one per past cause; the first of each spec keeps its fixed ID."""
    docs: list[Doc] = []
    used = {spec[1] for spec in _PM_SPECS}
    for category, primary, services, codes, title, causes in _PM_SPECS:
        for index, cause in enumerate(causes):
            if index == 0:
                doc_id = primary
            else:
                number = rng.choice([n for n in range(50, 99) if f"PM-2026-{n:03d}" not in used])
                doc_id = f"PM-2026-{number:03d}"
                used.add(doc_id)
            month = rng.randint(1, 10)
            past_incident = f"INC-{rng.randint(1100, 1899)}"
            minutes = rng.randint(18, 95)
            reason = cause.format(n=rng.choice((7, 14, 30, 8)))
            docs.append(
                _doc(
                    doc_id,
                    "postmortem",
                    f"{title} (2026-{month:02d})",
                    services,
                    codes,
                    category,
                    (
                        "Symptoms",
                        f"{past_incident}: {', '.join(codes)} errors for about {minutes} "
                        f"minutes; staff impact on {services[0]}.",
                    ),
                    ("Root cause", f"The trigger was {reason}."),
                    (
                        "Resolution",
                        rng.choice(
                            (
                                "Rolled back the change and corrected the setting.",
                                "Applied the runbook steps and added an alert.",
                                "Restored the previous setting and added a review step.",
                            )
                        ),
                    ),
                    ("Verification", "Errors back to baseline; follow-up actions on the board."),
                )
            )
    return docs


def _general() -> list[Doc]:
    """General IT documents that match no failure, so search has something to skip."""

    def doc(number: int, title: str, body: str) -> Doc:
        """A general document with one Overview section."""
        return _doc(f"DOC-{number:03d}", "other", title, (), (), None, ("Overview", body))

    return [
        doc(
            101,
            "IT on-call handbook",
            "Acknowledge pages within 10 minutes. Declare an incident when more than one "
            "team is affected or a critical service is down. Keep the timeline in the "
            "incident channel and update the status page every 30 minutes.",
        ),
        doc(
            102,
            "Change windows",
            "Network and security changes run Tuesday and Thursday 19:00 to 21:00. Identity "
            "key rotations need a 24 hour overlap and a second engineer.",
        ),
        doc(
            103,
            "Logging conventions for IT services",
            "Error codes use a service prefix and four digits, for example DHCP-5001. Every "
            "employee request carries a correlation ID from the first service it reaches.",
        ),
        doc(
            104,
            "Service ownership",
            "Network: VPN, Wi-Fi, proxy, DNS, DHCP (team-network). Security: firewall, MFA "
            "(team-security). Identity: sign-in, directory, RADIUS (team-identity). Endpoint: "
            "device management, file and print (team-endpoint). Email: team-email.",
        ),
        doc(
            105,
            "Incident severity for internal IT",
            "SEV1: a service every employee needs is down (VPN, sign-in, internet). SEV2: "
            "major degradation or one site down. SEV3: minor impact with a workaround. "
            "SEV4: one person or cosmetic.",
        ),
        doc(
            106,
            "Password and MFA policy",
            "Passwords have at least 14 characters and are not rotated on a schedule. MFA is "
            "required for every sign-in from outside the office and for all admin roles.",
        ),
        doc(
            107,
            "New starter laptop setup",
            "Laptops are enrolled in device management before handover. The first sign-in "
            "must be in the office to register MFA.",
        ),
    ]


def build_it_kb(rng: random.Random) -> list[Doc]:
    """Every IT knowledge-base document, in a stable order."""
    return _known_issues() + _postmortems(rng) + _runbooks() + _general()
