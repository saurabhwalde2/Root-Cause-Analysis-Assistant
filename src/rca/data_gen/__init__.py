"""The synthetic data generator and its loader."""

from rca.taxonomy import USES_DEMO_CATALOG, CatalogError

if not USES_DEMO_CATALOG:
    raise CatalogError("the demo data needs the demo catalog: unset RCA_CATALOG")
