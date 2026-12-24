"""Keeps app.services in step with the catalog file the app was started with."""

import psycopg

from rca.taxonomy import SERVICES, CatalogError, parse_service


def check_catalog(conn: psycopg.Connection) -> None:
    """Raise CatalogError if the database holds services the catalog does not list.

    Its rows could not be read as ServiceId, and it is probably another system's database.
    """
    stored = [row[0] for row in conn.execute("SELECT service_id FROM app.services")]
    unknown = sorted(name for name in stored if parse_service(name) != name)
    if unknown:
        raise CatalogError(
            f"the database has services that are not in the catalog: {', '.join(unknown[:10])}. "
            "Check RCA_CATALOG and which database this is; retire a service, do not delete it."
        )


def save_catalog(conn: psycopg.Connection) -> None:
    """Write the catalog's services to app.services (needs rca_owner; does not commit)."""
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO app.services (service_id, tier, owner_team, depends_on) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (service_id) DO UPDATE SET "
            "tier = EXCLUDED.tier, owner_team = EXCLUDED.owner_team, "
            "depends_on = EXCLUDED.depends_on",
            [
                (
                    info.service_id.value,
                    info.tier,
                    info.owner_team,
                    [dependency.value for dependency in info.depends_on],
                )
                for info in SERVICES.values()
            ],
        )
