"""Fix steps for the knowledge base's known issues and runbooks, written for the person fixing it.

Each step says what to do, where (the service, setting or system), how, and how to check that
it worked. `resolution()` renders them as the document's Resolution section:

    1. Restore the previous key to the key set
       Where: auth-service, the jwt-signing key set
       How: ...
       Check: ...

The chunker joins a section onto one line, so the "Where:", "How:" and "Check:" labels are what
keeps the parts apart for the fallback report and the model. Actions keep the wording of the
original one-line resolutions, so fix-step scoring is unaffected by the extra detail. Postmortems
keep their short "what we did" line: they record history, not instructions.
"""

from typing import NamedTuple


class Step(NamedTuple):
    """One fix step: the action, where it applies, how to do it, how to tell it worked."""

    action: str
    where: str
    how: str
    check: str


def resolution(*steps: Step) -> str:
    """The Resolution section text for `steps`, numbered from 1."""
    lines = []
    for number, step in enumerate(steps, start=1):
        lines += [
            f"{number}. {step.action}.",
            f"   Where: {step.where}.",
            f"   How: {step.how}.",
            f"   Check: {step.check}.",
        ]
    return "\n".join(lines)


RESOLUTIONS: dict[str, str] = {
    # ------------------------------------------------------------------ known issues
    "KI-007": resolution(
        Step(
            "Set DB_POOL_MAX back to 50, or roll back the release",
            "payment-service configuration, in the release values for the payment pods",
            "change DB_POOL_MAX from 10 to 50 and redeploy; if the release changed more than "
            "this one key, roll the whole release back instead",
            "the running pods report a pool size of 50 in their startup log or pool metrics",
        ),
        Step(
            "Restart payment pods so the new pool size applies",
            "payment-service pods",
            "restart one pod at a time and wait for it to be ready before the next, so "
            "checkout keeps capacity",
            "PAY-4012 errors stop within five minutes and /v1/charge p95 falls below 400 ms",
        ),
        Step(
            "Check postgres max_connections still has headroom",
            "postgres-payments",
            "compare max_connections with the pool size times the number of payment pods, "
            "plus what the reporting jobs use",
            "active connections stay below 80 % of max_connections at peak",
        ),
    ),
    "KI-010": resolution(
        Step(
            "Move the report to the read replica",
            "the nightly reconciliation job's database setting",
            "point the job's connection at the read replica host and rerun it outside the "
            "checkout peak",
            "no long report queries on the primary during the nightly window",
        ),
        Step(
            "Cap report concurrency at 2",
            "the reconciliation job's settings",
            "set the job to run at most two queries at once, so it can hold at most two pool "
            "connections",
            "pool wait time under 50 ms and no DB-2001 bursts during the window",
        ),
    ),
    "KI-003": resolution(
        Step(
            "Rebalance or split the hot keys",
            "redis-cache, the stock:* key range",
            "find the hot keys with the slow log and key statistics, then spread one product's "
            "stock over several keys or move the range to a less busy shard",
            "command time on the busiest redis node falls back under 10 ms",
        ),
        Step(
            "Add a short local cache in inventory-service for stock reads",
            "inventory-service, the stock lookup",
            "keep each stock value in memory for a few seconds so repeated reads of a popular "
            "product skip redis",
            "INV-5031 timeouts stop and cart pages load at normal speed",
        ),
        Step(
            "Add capacity to the cache cluster",
            "the redis-cache cluster",
            "add a shard or a larger node and let the keys rebalance, off-peak if possible",
            "REDIS-2001 slow-command warnings stop",
        ),
    ),
    "KI-014": resolution(
        Step(
            "Raise maxmemory or shard the dataset",
            "redis-cache configuration",
            "raise maxmemory if the host has spare memory; otherwise add a shard so each node "
            "holds less",
            "the evicted-keys rate drops to near zero",
        ),
        Step(
            "Shorten TTLs of bulky keys",
            "the services that write large cache values",
            "find the largest keys and give them shorter expiry times, so memory frees up "
            "before eviction starts",
            "INV-5031 timeouts stop",
        ),
    ),
    "KI-005": resolution(
        Step(
            "Install the renewed client certificate from the secrets store",
            "payment-service, the client certificate it uses to call the payment provider",
            "fetch the renewed certificate and key from the secrets store and update the "
            "payment-service secret; confirm the new expiry date before you apply it",
            "the secret holds a certificate valid for more than 30 days",
        ),
        Step(
            "Restart payment-service",
            "payment-service pods",
            "restart one pod at a time so each loads the new certificate",
            "TLS-4950 errors stop at once and card payments go through",
        ),
        Step(
            "Re-enable renewal automation",
            "the certificate renewal job",
            "turn the job back on and add an alert 14 days before any certificate expires",
            "the job's next run is scheduled and the expiry alert exists",
        ),
    ),
    "KI-002": resolution(
        Step(
            "Roll back the release",
            "the order-service deployment",
            "roll back to the previous version with the deployment tool; it is the fastest "
            "way back",
            "CFG-4001 and ORD-5001 errors stop and orders go through",
        ),
        Step(
            "Or restore the missing key in the config map and restart",
            "the order-service config map",
            "add back the key the release dropped (its config diff shows which) with its "
            "previous value, then restart the pods one at a time",
            "no CFG-4001 in the order-service startup log",
        ),
        Step(
            "Add a startup check for required keys",
            "order-service code",
            "stop the service at startup when a required key is missing, so a bad release never "
            "takes traffic",
            "a test deploy without the key fails before it serves a request",
        ),
    ),
    "KI-011": resolution(
        Step(
            "Re-create the flag with its previous value",
            "the feature-flag service, the flag removed in the cleanup",
            "re-create it with the value it had before; the flag service's audit log has it",
            "order-service pods stop restarting",
        ),
        Step(
            "Ship a code default",
            "order-service code",
            "read the flag with a safe default, so a missing flag no longer crashes the service",
            "no CFG-4001 for 15 minutes",
        ),
    ),
    "KI-008": resolution(
        Step(
            "Fail over to the backup provider route",
            "payment-service, the provider routing setting",
            "switch charges to the backup route; it is a configuration change and needs no deploy",
            "the PAY-5041 rate falls within minutes",
        ),
        Step(
            "Open a ticket with the provider",
            "the payment provider's support channel",
            "send the time the slowness started, a few request IDs and the response times seen",
            "the provider confirms the problem and their status page shows it",
        ),
        Step(
            "Consider lowering the timeout during the incident",
            "payment-service, the provider call timeout",
            "lower it from about five seconds so checkout fails fast instead of hanging; set it "
            "back once the provider recovers",
            "checkout errors come back quickly instead of after a long wait",
        ),
    ),
    "KI-004": resolution(
        Step(
            "Scale out notification consumers",
            "notification-service, the consumer group on orders.created",
            "add consumer instances, up to the number of partitions",
            "lag starts falling on every partition",
        ),
        Step(
            "Skip or dead-letter the poison message",
            "the stuck partition of orders.created",
            "find the offset that keeps failing and move that message to the dead-letter topic",
            "the stuck partition's offset moves again",
        ),
        Step(
            "Check the email provider latency",
            "notification-service, its calls to the email provider",
            "compare send times with normal; a slow provider makes every consumer slow",
            "NOTIF-4301 clears and lag trends to zero",
        ),
    ),
    "KI-006": resolution(
        Step(
            "Restart inventory-service to buy time",
            "inventory-service pods",
            "restart one pod at a time; memory starts low again, which buys time but does not "
            "fix the leak",
            "the intermittent 503s stop for a while",
        ),
        Step(
            "Roll back the release that introduced the cache",
            "the inventory-service deployment",
            "roll back to the version before the in-process cache was added",
            "memory use stays flat for an hour",
        ),
        Step(
            "Bound the cache size",
            "inventory-service code",
            "give the in-process cache a maximum size and evict the oldest entries",
            "no SYS-1370 after the fixed release",
        ),
    ),
    "KI-012": resolution(
        Step(
            "Warm up lazily or in batches",
            "inventory-service startup",
            "load the catalogue in batches, or on first use, instead of all at once",
            "new pods reach ready without restarts",
        ),
        Step(
            "Raise the memory limit temporarily",
            "inventory-service deployment limits",
            "raise the memory limit until the warm-up change ships, then set it back",
            "no SYS-1370 during a scale-up",
        ),
    ),
    "KI-009": resolution(
        Step(
            "Throttle provider calls client-side",
            "payment-service, its client for the payment provider",
            "set a client-side rate limit just under the provider's per-merchant limit",
            "PAY-4290 responses under 0.1 % of calls",
        ),
        Step(
            "Enable retry backoff with jitter",
            "payment-service and order-service retry settings",
            "wait longer between retries, with a random spread, so retries don't pile onto the "
            "provider",
            "the call rate to the provider stays flat while errors happen",
        ),
        Step(
            "Ask the provider for a higher limit",
            "the payment provider's account team",
            "request a higher per-merchant limit, with recent peak numbers attached",
            "the provider confirms the new limit",
        ),
    ),
    "KI-001": resolution(
        Step(
            "Restore the previous key to the key set",
            "auth-service, the jwt-signing key set",
            "publish the previous public key again next to the new one; do not remove the new "
            "key, so tokens signed with either key verify",
            "AUTH-4010 errors stop within five minutes and the gateway's 401 rate falls back "
            "to normal",
        ),
        Step(
            "Rotate again with an overlap period",
            "auth-service, the key rotation job",
            "keep the old key in the set for at least one token lifetime before removing it",
            "AUTH-4010 stays flat during the next rotation",
        ),
    ),
    "KI-013": resolution(
        Step(
            "Flush the key set cache",
            "api-gateway nodes",
            "clear the cached key set on every gateway node so each fetches the current one",
            "the 401 rate is the same on every gateway node",
        ),
        Step(
            "Reduce its TTL",
            "api-gateway configuration, the key set cache lifetime",
            "lower it from 24 hours to a few minutes",
            "the next key change reaches every node within minutes",
        ),
    ),
    # ------------------------------------------------------------------ runbooks
    "RB-DB-02": resolution(
        Step(
            "Correct the pool size or roll back",
            "payment-service configuration",
            "set DB_POOL_MAX to the intended value, or roll the release back if it changed more",
            "the pods report the intended pool size",
        ),
        Step(
            "Restart pods one at a time",
            "payment-service pods",
            "wait for each pod to be ready before restarting the next",
            "no checkout errors during the restart",
        ),
        Step(
            "Watch active connections on postgres-payments",
            "postgres-payments",
            "watch active connections against max_connections while traffic recovers",
            "pool use below 70 % and no PAY-4012 for 10 minutes",
        ),
    ),
    "RB-DB-03": resolution(
        Step(
            "Find the blocking session in pg_stat_activity and cancel the migration",
            "postgres-payments",
            "look for the session holding the lock on the busy table (pg_stat_activity joined "
            "with pg_locks) and cancel it with pg_cancel_backend",
            "no sessions wait on locks and DB-5301 clears",
        ),
        Step(
            "Reschedule it off-peak using a non-blocking pattern",
            "the migration",
            "rerun it in the night window, building indexes with CONCURRENTLY and avoiding "
            "changes that rewrite the table",
            "payments stay fast while it runs",
        ),
    ),
    "RB-CACHE-01": resolution(
        Step(
            "Split hot keys",
            "redis-cache",
            "spread a hot key over several keys so no single shard takes all the reads",
            "command latency p99 under 10 ms",
        ),
        Step(
            "Add a local cache",
            "the calling service",
            "keep hot reads in memory for a few seconds",
            "cache timeouts stop in the callers",
        ),
        Step(
            "Scale the cluster",
            "redis-cache",
            "add a shard or larger nodes",
            "slow-command warnings stop",
        ),
    ),
    "RB-TLS-01": resolution(
        Step(
            "Issue the renewed certificate",
            "the certificate authority used for partner connections",
            "request a renewal with the same subject as the expiring certificate",
            "the new certificate is valid for a year",
        ),
        Step(
            "Update the secret",
            "the service's certificate secret in the secrets store",
            "replace the certificate and its key together",
            "the secret shows the new expiry date",
        ),
        Step(
            "Restart the service",
            "the service's pods",
            "restart one pod at a time so each loads the new certificate",
            "handshakes succeed",
        ),
        Step(
            "Confirm renewal automation is enabled",
            "the certificate renewal job",
            "turn it on and alert 14 days before expiry",
            "the expiry date is more than 30 days away",
        ),
    ),
    "RB-MQ-01": resolution(
        Step(
            "Scale consumers",
            "the consumer group",
            "add instances, up to the number of partitions",
            "lag decreasing on every partition",
        ),
        Step(
            "Dead-letter poison messages",
            "the stuck partition",
            "move the message that keeps failing to the dead-letter topic",
            "the partition's offset moves again",
        ),
        Step(
            "Restart stuck members",
            "consumer instances that stopped committing offsets",
            "restart them one at a time",
            "every member commits offsets again",
        ),
    ),
    "RB-KAFKA-01": resolution(
        Step(
            "Lower retention on large topics",
            "kafka-broker topic settings",
            "lower retention.ms or retention.bytes on the largest topics",
            "disk use starts to fall",
        ),
        Step(
            "Delete old segments safely",
            "kafka-broker, the log directory /var/lib/kafka",
            "let the broker delete expired segments after the retention change; never delete "
            "files by hand while it runs",
            "disk use below 75 %",
        ),
        Step(
            "Then extend the volume",
            "the kafka-broker data volume",
            "grow the volume so the next traffic spike has room",
            "producers publish without errors (no ORD-5110)",
        ),
    ),
    "RB-NET-01": resolution(
        Step(
            "Restart DNS pods",
            "the cluster DNS",
            "restart the DNS pods one at a time",
            "lookups succeed from an affected pod",
        ),
        Step(
            "Restore the resolver config",
            "the cluster DNS configuration",
            "revert the last change to the resolver or to the network policy",
            "internal host names resolve again",
        ),
        Step(
            "Flush caches on affected services",
            "auth-service and other callers",
            "flush their DNS cache, or restart them, so failed lookups are not reused",
            "NET-5300 stops",
        ),
    ),
    "RB-DEPLOY-01": resolution(
        Step(
            "Roll back with the deployment tool",
            "the service's deployment",
            "roll back to the previous version",
            "the error rate is back to the pre-release baseline",
        ),
        Step(
            "Keep one pod for debugging",
            "the bad release",
            "keep one pod of the bad version running outside the traffic path to investigate",
            "that pod receives no traffic",
        ),
    ),
    "RB-K8S-01": resolution(
        Step(
            "Restart one pod at a time and wait for readiness between pods",
            "the service's pods",
            "delete one pod and wait for its replacement to be ready before the next",
            "all pods ready and no error spike during the restart",
        ),
    ),
    "RB-SEC-01": resolution(
        Step(
            "Publish the new key",
            "auth-service, the key set",
            "add the new public key next to the old one",
            "both keys are listed in the key set",
        ),
        Step(
            "Keep the old key in the set for at least one token lifetime",
            "auth-service, the key set",
            "wait until every token signed with the old key has expired",
            "AUTH-4010 stays flat",
        ),
        Step(
            "Then remove it",
            "auth-service, the key set",
            "remove the old key and sign only with the new one",
            "AUTH-4010 stays flat after the removal",
        ),
    ),
    "RB-PAY-02": resolution(
        Step(
            "Lower the client-side rate limit",
            "payment-service, its client for the payment provider",
            "set it below the provider's limit",
            "429 responses under 0.1 %",
        ),
        Step(
            "Enable backoff",
            "payment-service retry settings",
            "use exponential backoff with a random spread",
            "no bursts of retries in the logs",
        ),
        Step(
            "Queue non-urgent calls",
            "refunds and payment status checks",
            "move them to a queue processed at a steady rate",
            "charges get the provider's capacity first",
        ),
    ),
    "RB-OBS-01": resolution(
        Step(
            "Escalate to the owner of the first failing service",
            "the owning team, from the service ownership document",
            "send the correlation ID, the first failing span and the time it happened",
            "the owner confirms the failure in their service",
        ),
    ),
}
