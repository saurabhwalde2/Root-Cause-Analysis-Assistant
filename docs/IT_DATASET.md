# Internal IT dataset

The demo database holds a simulated internal IT estate, at the 15-day scale (62 incidents): the services a company's network, security, identity, endpoint and email teams run for their own staff. The earlier online-shop dataset still exists and can be generated with `--domain shop`. Both are synthetic. No real hosts, staff or addresses are used; sample accounts look like `staff.one@example.com`, and attacker addresses come from the 203.0.113.0/24 documentation range.

## How to generate and load it

```powershell
# Preview files only
uv run rca-gen --seed 42 --scale medium --out data_preview

# Load into the database (replaces incidents and clears runs, reviews and eval results)
docker compose --profile seed run --rm seed

# 15 days of logs instead of 4.5: the medium mix plus ten more problem types (62 incidents, 935,656 lines)
docker compose --profile seed run --rm -e SCALE=large seed

# The shop dataset instead
$env:DOMAIN = "shop"; docker compose --profile seed run --rm seed
```

`rca-gen --domain it|shop` picks the system, and `it` is the default. In Docker, the `DOMAIN` variable does the same (default `it`). A new database needs nothing more. One created before 2026-12-17 must be migrated before its first IT seed, because the IT labels use the `it` split that migration `0004_it_split.sql` adds:

```powershell
docker compose --profile seed run --rm seed rca-migrate
```

## What it contains (seed 42, medium)

| Item | Count |
|---|---|
| Incidents | 52 (14 known, 10 noisy, 12 cascading, 8 ambiguous, 8 unknown) |
| Log lines | 284,315 over about 110 hours |
| Error and warning lines with a code | 6,170 |
| Change events | 85 |
| Knowledge-base documents | 61 (28 known issues, 15 postmortems, 11 runbooks, 7 general) |
| Look-alike incidents (see below) | 9 of the 52 |

Every label is in the `it` evaluation split: `uv run rca-eval --split it`.

## Services

| Tier | Service | Team | What staff see when it fails |
|---|---|---|---|
| edge | vpn-gateway | team-network | VPN will not connect |
| edge | wifi-controller | team-network | Wi-Fi joins but no internet, or keeps asking for a password |
| edge | web-proxy | team-network | websites blocked or "server not found" |
| edge | mail-gateway | team-email | email late or stuck in the outbox |
| edge | file-server | team-endpoint | shared drive will not open or save |
| edge | print-server | team-endpoint | print jobs vanish |
| core | sso-idp | team-identity | sign-in fails |
| core | radius-server | team-identity | Wi-Fi login fails |
| core | mfa-service | team-security | phone approval never arrives |
| core | firewall | team-security | cloud apps blocked, internet slow |
| core | endpoint-mgmt | team-endpoint | laptop "not compliant" |
| data | directory-service | team-identity | logins and shared drives fail together |
| data | dns-resolver | team-network | every website and outgoing mail fails |
| data | dhcp-server | team-network | devices get no address |
| external | isp-uplink | vendor-isp | no logs; seen through firewall FW-5040 |
| external | ext-mail-relay | vendor-mail | no logs; seen through mail-gateway MAIL-5041 |
| external | ext-mfa-provider | vendor-mfa | no logs; seen through mfa-service MFA-5041 |

Staff requests enter at an edge service and travel down: for example, a VPN connection calls the sign-in service, which calls the directory, device management and MFA. The correlation agent follows the same path that the correlation ID records.

## Incident types

| Scenario | Category | Origin | Main code | KB coverage |
|---|---|---|---|---|
| dhcp_scope_exhausted | ADDRESS_POOL_EXHAUSTED | dhcp-server | DHCP-5001 | KI-101, RB-DHCP-01, PM-2026-011 |
| dns_forwarder_down | DNS_FAILURE | dns-resolver | DNS-5300 | KI-102, RB-DNS-01 |
| proxy_rule_missing | BAD_CONFIG_DEPLOY | web-proxy | CFG-4101 | KI-103, PM-2026-014 |
| isp_uplink_slow | THIRD_PARTY_TIMEOUT | isp-uplink | FW-5040 | KI-104, RB-NET-11 |
| firewall_blocks_cloud | BAD_CONFIG_DEPLOY | firewall | FW-4030 | KI-105, PM-2026-018 |
| vpn_cert_expired | TLS_CERT_EXPIRED | vpn-gateway | VPN-4950 | KI-106, RB-TLS-11 |
| radius_secret_mismatch | AUTH_KEY_MISMATCH | radius-server | RAD-4010 | KI-107, PM-2026-021 |
| sso_signing_cert_rotated | AUTH_KEY_MISMATCH | sso-idp | SSO-4010 | KI-108, PM-2026-025 |
| ldap_pool_reset | DB_POOL_EXHAUSTION | directory-service | DIR-5012 | KI-115, RB-DIR-01, PM-2026-044 |
| device_policy_blocks_sign_in | BAD_CONFIG_DEPLOY | endpoint-mgmt | EPM-4001 | KI-114, PM-2026-040 |
| password_spray | CREDENTIAL_ATTACK | sso-idp | SSO-4290 | KI-109, RB-SEC-01, PM-2026-030 |
| mfa_provider_slow | THIRD_PARTY_TIMEOUT | ext-mfa-provider | MFA-5041 | KI-110, RB-MFA-01 |
| mfa_rate_limited | UPSTREAM_RATE_LIMIT | mfa-service | MFA-4290 | KI-111 |
| mail_queue_backlog | MQ_CONSUMER_LAG | mail-gateway | MAIL-4301 | KI-112, RB-MAIL-01 |
| file_share_disk_full | DISK_FULL | file-server | FS-1001 | RB-FS-01, PM-2026-033 |
| print_spooler_leak | MEMORY_LEAK_OOM | print-server | PRN-1370 | KI-113, PM-2026-036 |

### Added with the 15-day scale

Only `--scale large` uses these, one incident each (`IT_ADDED_KEYS`), so the smaller datasets keep the logs and incidents they were evaluated on. Their documents are in the knowledge base at every scale.

| Scenario | Category | Origin | Main code | KB coverage |
|---|---|---|---|---|
| mail_relay_slow | THIRD_PARTY_TIMEOUT | ext-mail-relay | MAIL-5041 | KI-121 |
| dns_record_removed | BAD_CONFIG_DEPLOY | dns-resolver | DNS-3000 | KI-122 |
| proxy_memory_leak | MEMORY_LEAK_OOM | web-proxy | PROXY-1370 | KI-123 |
| vpn_address_pool_full | ADDRESS_POOL_EXHAUSTED | vpn-gateway | VPN-5001 | KI-124 |
| directory_disk_full | DISK_FULL | directory-service | DIR-1001 | KI-125 |
| mfa_key_mismatch | AUTH_KEY_MISMATCH | mfa-service | MFA-4010 | KI-126 |
| device_db_migration_lock | DB_MIGRATION_LOCK | endpoint-mgmt | EPM-5301 | KI-127 |
| sso_session_cache_timeout | CACHE_TIMEOUT | sso-idp | SSO-5031 | KI-128 |
| wifi_interference | UNKNOWN (hidden cause) | wifi-controller | WIFI-5041 | none |
| proxy_port_exhaustion | UNKNOWN (hidden cause) | web-proxy | PROXY-5050 | none |

### Look-alikes (the hard cases)

In four scenarios the error codes in the logs exactly match a *different* known issue. Matching codes to documents, which is what the no-model baseline does, gives the wrong answer. The right one needs the origin's own message (which carries no error code), a change event, or a side signal to be read.

| Scenario | Category | Origin | What the codes suggest | What shows the real cause | KB |
|---|---|---|---|---|---|
| radius_cert_expired | TLS_CERT_EXPIRED | radius-server | WIFI-4011: shared secret mismatch (KI-107) | radius-server says the client ended the EAP handshake because its certificate expired; no RAD-4010 | KI-117, RB-TLS-11 |
| ldaps_cert_expired | TLS_CERT_EXPIRED | directory-service | FS/SSO/RAD-5012: directory pool full (KI-115) | the directory says clients closed LDAPS during the handshake (certificate expired); no DIR-5012 | KI-119, RB-TLS-11 |
| firewall_inspection_overload | BAD_CONFIG_DEPLOY | firewall | FW-5040 names isp-uplink: provider slow (KI-104) | a firewall change turning TLS inspection on just before, inspection CPU warnings, line probes to the provider fast | KI-120, RB-CHG-01 |
| dhcp_failover_down | ADDRESS_POOL_EXHAUSTED | dhcp-server | DHCP-5001: scope full, shorten lease (KI-101) | refusals mention this server's share (511), partner-not-answering warnings, no lease change | KI-116, RB-DHCP-01 |

The right documents list none of the codes these incidents log; they describe the difference in their Symptoms section. The DHCP case has the same category as the ordinary full scope, so it tests the fix rather than the cause.

### Hidden causes

Three more hidden causes, used at every scale, have no KB coverage, so the right answer is UNKNOWN and a human review:

| Scenario | What is really wrong | What the logs show |
|---|---|---|
| vpn_mtu_blackhole | large packets dropped inside the tunnel | VPN-5041 tunnel stalls, no error elsewhere |
| radius_clock_skew | one RADIUS host's clock is wrong | RAD-4011 on rad-02 only, about 45 % of requests |
| file_server_worker_hang | file service worker threads hang | FS-5040 slow requests, no error code below |

The two new categories are ADDRESS_POOL_EXHAUSTED (no free network addresses) and CREDENTIAL_ATTACK (a password attack locking out accounts).

## Knowledge base

Each known issue has Symptoms, Root cause, Resolution (numbered steps with where, how and check), Verification and Escalation. Runbooks give the check-first order of work. Postmortems describe past incidents with a different trigger, so a postmortem match alone does not prove the current cause. KI-116, KI-117, KI-119 and KI-120 cover the look-alike incidents above. KI-118 (one user's phone with an old password) is a look-alike for the password spray that no incident uses, so search has a near miss to skip.

The general documents (DOC-101 to DOC-107) cover the on-call handbook, change windows, logging conventions, service ownership, severity, the password and MFA policy and laptop setup. They match no failure and are there so search has something to skip.

## Where it lives

| File | Holds |
|---|---|
| `src/rca/catalogs/demo.toml` | IT services, teams, tiers and error codes, next to the shop ones |
| `src/rca/taxonomy.py` | the two new categories |
| `src/rca/data_gen/it_topology.py` | hosts, latencies, timeouts and request paths |
| `src/rca/data_gen/it_scenarios.py` | the 33 incident types (`IT_LOOK_ALIKE_KEYS` lists the hard ones, `IT_ADDED_KEYS` those only the 15-day scale uses) |
| `src/rca/data_gen/it_signals.py` | warnings before a fault (scope filling, certificate expiry, spray burst, firewall inspection load, DHCP partner down) and everyday noise |
| `src/rca/data_gen/it_kb.py` | the 61 KB documents |
| `src/rca/data_gen/it_domain.py` | incident mix per scale, ticket samples, injections, version numbers |
| `src/rca/data_gen/planner.py` | `Domain`, which both systems fill in |
