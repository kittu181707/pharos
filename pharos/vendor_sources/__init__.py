"""Keyless and optional public vendor-source adapters."""
from .gleif import gleif_search_url, lookup_gleif_entities
from .osm import osm_nominatim_url, osm_overpass_url, query_nominatim_vendors, query_osm_vendors
from .sam import lookup_sam_entities, sam_search_url
from .wikidata import (
    WIDENED_PRODUCT_CLASSES,
    sparql_widened_url,
    widened_wikidata_records,
)

__all__ = [
    "WIDENED_PRODUCT_CLASSES",
    "gleif_search_url",
    "lookup_gleif_entities",
    "lookup_sam_entities",
    "osm_nominatim_url",
    "osm_overpass_url",
    "query_nominatim_vendors",
    "query_osm_vendors",
    "sam_search_url",
    "sparql_widened_url",
    "widened_wikidata_records",
]
