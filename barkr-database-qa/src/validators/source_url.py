import asyncio
import html
import difflib
import json
import re
import socket
import ssl
import subprocess
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from psycopg2 import sql

from .common import ValidatorResult, make_issue, record_id_expression, table_subset

REQUIRED_SOURCE_URL_COLUMN = "lot_url"
MOVOTO_MAX_WORKERS = 4
SKIPPED_COLUMN_PARTS = ("_id", "url", "image", "json", "raw", "created_at", "updated_at")
TEXT_TYPES = {"character varying", "text", "uuid", "character"}
NUMERIC_TYPES = {"integer", "bigint", "numeric", "double precision", "real", "smallint"}
DATE_TYPES = {"date", "timestamp without time zone", "timestamp with time zone"}
SOURCE_INFERRED_COLUMNS = {"creation_year_start", "creation_year_end"}
SOURCE_VERIFICATION_BYPASS_COLUMNS = {"subject_matter"}
KNOWN_AUCTION_LOCATIONS = ("New York", "London", "Paris", "Los Angeles", "Hong Kong", "Geneva")
DEFAULT_SOURCE_BACKED_COLUMNS = {
    "lot_number",
    "auction_house",
    "sale_id",
    "auction_title",
    "sale_date",
    "location",
    "currency",
    "low_estimate",
    "high_estimate",
    "price",
    "ah_low_estimate",
    "ah_high_estimate",
    "ah_bp_price",
    "ah_price",
    "ah_low_estimate_usd",
    "ah_high_estimate_usd",
    "ah_bp_price_usd",
    "ah_price_usd",
    "artist_name",
    "artist_birth",
    "artist_death",
    "artwork_title",
    "medium",
    "material",
    "dimensions",
    "length",
    "width",
    "height",
    "unit",
    "signed",
    "dated",
    "titled",
    "description_block",
    "creation_year_start",
    "creation_year_end",
    "provenance",
    "item_count",
    "edition",
    "authorship",
}
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
FIELD_ALIASES = {
    "lot_number": ("lot", "lot number", "lot no", "lot no."),
    "auction_house": ("auction house", "seller", "brand", "organization"),
    "sale_id": ("sale id", "sale number", "sale no", "auction id"),
    "auction_title": ("auction", "sale", "sale title", "auction title"),
    "sale_date": ("sale date", "auction date", "date"),
    "last_updated": ("last updated",),
    "location": ("location",),
    "currency": ("currency",),
    "low_estimate": ("low estimate", "estimate low", "estimate"),
    "high_estimate": ("high estimate", "estimate high", "estimate"),
    "price": ("price", "sold for", "hammer price", "realized price", "sale price"),
    "artist_name": ("artist", "artist name", "creator", "maker"),
    "artist_birth": ("birth", "born", "artist birth"),
    "artist_death": ("death", "died", "artist death"),
    "artwork_title": ("title", "name", "lot title"),
    "medium": ("medium",),
    "material": ("material", "materials"),
    "dimensions": ("dimensions", "size"),
    "unit": ("unit", "units"),
    "signed": ("signed", "signature"),
    "dated": ("dated", "date of work"),
    "titled": ("titled",),
    "provenance": ("provenance",),
    "subject_matter": ("subject", "subject matter"),
    "item_count": ("item count", "number of items", "quantity"),
    "edition": ("edition",),
    "authorship": ("authorship", "attribution"),
    "description_block": ("description", "catalogue note", "catalog note", "essay"),
}
FIELD_SECTION_ALIASES = {
    "provenance": ("provenance",),
    "literature": ("literature",),
    "exhibitions": ("exhibited", "exhibitions"),
    "footnotes": ("footnotes", "footnote"),
}
FOOTNOTE_SECTION_HEADINGS = {
    "provenance",
    "literature",
    "exhibited",
    "exhibitions",
    "footnotes",
    "footnote",
    "condition report",
    "saleroom notices",
    "contacts",
    "additional information",
}
FIELD_SOURCE_ALIASES = {
    "listing_status": "availability_text",
    "listingstatus": "availability_text",
    "listing_status_text": "availability_text",
    "availabilitytext": "availability_text",
    "property_status": "availability_text",
    "availability_status": "availability_text",
    "listingarea": "listing_area",
    "listingareaunits": "listing_area_units",
    "lotsize": "lot_size_value",
    "lotsizeunits": "lot_size_units",
    "mlsnumber": "mls_number",
    "mls": "mls_number",
    "mls_no": "mls_number",
    "mlsno": "mls_number",
    "photocount": "photo_count",
    "listingofficename": "listing_office_name",
    "listingoffice": "listing_office_name",
    "office_name": "listing_office_name",
    "officename": "listing_office_name",
    "seller_text": "listing_office_name",
    "agentname": "agent_name",
    "listingagentname": "agent_name",
    "listing_agent_name": "agent_name",
    "listed_by": "agent_name",
    "mlssource": "mls_source",
    "description_text": "description_block",
    "description": "description_block",
    "propertytype": "property_type",
    "price_text": "price",
    "ah_low_estimate": "low_estimate",
    "ah_high_estimate": "high_estimate",
    "ah_bp_price": "sold_price",
    "ah_bp_price_usd": "sold_price",
    "ah_price": "hammer_price",
    "ah_price_usd": "hammer_price",
    "ah_low_estimate_usd": "low_estimate",
    "ah_high_estimate_usd": "high_estimate",
}
NULL_NOT_FAILURE_COLUMNS = {"artist_death", "length", "edition"}
OPTIONAL_STRING_SOURCE_COLUMNS = {
    "lot_number",
    "auction_house",
    "sale_id",
    "auction_title",
    "location",
    "currency",
    "artist_name",
    "artwork_title",
    "medium",
    "material",
    "dimensions",
    "unit",
    "description_block",
    "provenance",
    "authorship",
}
MEDIUM_CATEGORY_EQUIVALENTS = {
    "prints": {"prints & multiples", "prints and multiples", "print", "prints"},
}
RENDER_FETCH_LOCK = threading.Lock()
US_STATE_CODES = set("al ak az ar ca co ct de fl ga hi id il in ia ks ky la me md ma mi mn ms mo mt ne nv nh nj nm ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy dc".split())
BROWSER_CHALLENGE_MARKERS = (
    "press and hold",
    "press & hold",
    "verify you are human",
    "verifying you are human",
    "human verification",
    "security verification",
    "checking your browser",
    "captcha",
    "complete the security check",
    "just a moment",
    "enable javascript and cookies to continue",
)


@dataclass
class SourceComparison:
    status: str
    comparison_method: str
    confidence: str
    source_value: object | None = None
    source_evidence: object | None = None
    message: str | None = None
    source_section: str | None = None
    source_location: str | None = None


def _field_check_details(values, field_issues, page_text, source_fields, source_url, unavailable_reason=None):
    issue_by_column = {}
    for issue in field_issues:
        issue_by_column.setdefault(issue.column_name, issue)

    details = []
    for column, actual in values.items():
        issue = issue_by_column.get(column)
        if issue:
            status = "FAIL" if issue.status == "FAIL" else "REVIEW"
            exact_c21_status_missing = (
                FIELD_SOURCE_ALIASES.get(column, column) == "availability_text"
                and source_fields.get("century21_exact_status_unavailable")
            )
            details.append({
                "column": column,
                "status": status,
                "json_value": actual,
                "website_value": None if exact_c21_status_missing else _website_report_value(
                    column, issue.source_value, source_fields
                ),
                "website_evidence": None if exact_c21_status_missing else (
                    issue.source_evidence
                    if issue.source_evidence is not None
                    else issue.source_text
                    if issue.source_text is not None
                    else None
                    if issue.source_value is None
                    else _find_page_evidence(actual, page_text)
                ),
                "message": issue.message,
            })
        elif unavailable_reason:
            details.append({
                "column": column,
                "status": "REVIEW",
                "json_value": actual,
                "website_value": None,
                "website_evidence": None,
                "message": unavailable_reason,
            })
        elif _is_empty(actual) and (
            column in (source_fields.get("explicit_empty_facts") or {})
            or FIELD_SOURCE_ALIASES.get(column, column) in (source_fields.get("explicit_empty_facts") or {})
        ):
            empty_facts = source_fields["explicit_empty_facts"]
            evidence = empty_facts.get(column) or empty_facts[FIELD_SOURCE_ALIASES.get(column, column)]
            details.append({
                "column": column,
                "status": "PASS",
                "json_value": actual,
                "website_value": None,
                "website_evidence": evidence,
                "message": f"The source page shows '{evidence}', which represents an empty value; the JSON null matches.",
            })
        elif _is_empty(actual):
            expected = _expected_from_source(column, page_text, source_fields)
            details.append({
                "column": column,
                "status": "PASS",
                "json_value": actual,
                "website_value": _website_report_value(column, expected, source_fields) if expected is not None else None,
                "website_evidence": _source_evidence_for(column, expected, source_fields) if expected is not None else None,
                "message": (
                    "The empty JSON value is accepted for this optional source field."
                    if expected is not None
                    else "The JSON value and website value are both null."
                ),
            })
        # Checked before the generic zero branch: a C21 lot size of 0 gets its specific explanation.
        elif _zero_lot_size_is_unlisted(column, actual, page_text, source_fields, source_url, values):
            details.append({
                "column": column,
                "status": "PASS",
                "json_value": actual,
                "website_value": None,
                "website_evidence": "Lot size is not listed on the Century 21 page.",
                "message": f"The source page does not provide a lot size; JSON value {actual!r} is accepted for a missing value.",
            })
        elif _numeric_zero(actual) and _expected_from_source(column, page_text, source_fields) is None:
            details.append({
                "column": column,
                "status": "PASS",
                "json_value": actual,
                "website_value": None,
                "website_evidence": None,
                "message": "The JSON zero is accepted because the successfully loaded website does not list a value for this field.",
            })
        elif _default_listing_area_unit_without_area(column, actual, source_fields, values):
            details.append({
                "column": column,
                "status": "PASS",
                "json_value": actual,
                "website_value": None,
                "website_evidence": source_fields.get("listing_area_evidence"),
                "message": "The listing-area unit is accepted as a default because neither JSON nor the website provides a listing-area value.",
            })
        elif _derived_currency_value_is_not_direct_source_field(column, source_fields):
            details.append({
                "column": column,
                "status": "REVIEW",
                "json_value": actual,
                "website_value": None,
                "website_evidence": None,
                "message": "This converted currency value cannot be checked directly against the page's listed currency.",
            })
        elif _missing_source_value_is_not_reportable(column, source_fields) and _expected_from_source(column, page_text, source_fields) is None:
            details.append({
                "column": column,
                "status": "REVIEW",
                "json_value": actual,
                "website_value": None,
                "website_evidence": None,
                "message": "This field has no direct source-page mapping and requires review.",
            })
        else:
            expected = _expected_from_source(column, page_text, source_fields)
            evidence = _find_page_evidence(actual, page_text)
            mapped_evidence = _source_evidence_for(column, expected, source_fields) if expected is not None else None
            source_column = FIELD_SOURCE_ALIASES.get(column, column)
            if (
                column in {"price_text", "price_per_sqft"}
                or source_column in {
                    "listing_area", "listing_area_units",
                    "lot_size", "lot_size_value", "lot_size_units",
                    "mls_number", "photo_count", "listing_office_name",
                    "agent_name", "mls_source",
                }
            ) and mapped_evidence:
                evidence = mapped_evidence
            partial_match = not value_appears_in_page(actual, page_text) and _is_substantial_partial_match(actual, page_text)
            if column == "currency" and _normalize_currency(actual) == "USD" and _is_us_coldwell_listing_url(source_url):
                price_symbol = re.search(r"\$\s*[\d,]+(?:\.\d{2})?", page_text)
                if price_symbol:
                    evidence = f"Listed price shown as {price_symbol.group(0)}; the listing is in a US state, so the dollar amount is USD."
            details.append({
                "column": column,
                "status": "PASS",
                "json_value": actual,
                "website_value": _website_report_value(
                    column, expected if expected is not None else evidence if partial_match else actual, source_fields
                ),
                "website_evidence": evidence or "Value found in the fetched page text or structured page data.",
                "message": (
                    _describe_lot_number_mismatch(actual, evidence)
                    or "Most of the JSON text appears on the page; marked PASS under the presence check."
                    if partial_match
                    else "JSON value is present on the listing page after punctuation and whitespace normalization."
                ),
            })
    return details


def _find_page_evidence(value, page_text: str, context_chars: int = 90) -> str | None:
    """Return the original page excerpt that supports a normalized value match."""
    needle = _normalize_compact_text(value).replace(" ", "")
    if not needle:
        return None

    normalized_chars = []
    source_positions = []
    for position, char in enumerate(str(page_text)):
        # This mirrors _normalize_compact_text while preserving offsets into
        # the original fetched text so reports can show the actual evidence.
        lowered = char.lower()
        if lowered.isascii() and lowered.isalnum():
            normalized_chars.append(lowered)
            source_positions.append(position)

    page = "".join(normalized_chars)
    match_start = page.find(needle)
    match_length = len(needle)
    if match_start < 0:
        match = difflib.SequenceMatcher(None, needle, page, autojunk=False).find_longest_match()
        if match.size < 10:
            return None
        match_start = match.b
        match_length = match.size

    start = max(0, source_positions[match_start] - context_chars)
    end = min(len(page_text), source_positions[match_start + match_length - 1] + context_chars + 1)
    excerpt = re.sub(r"\s+", " ", str(page_text)[start:end]).strip()
    if start:
        excerpt = "…" + excerpt
    if end < len(page_text):
        excerpt += "…"
    return excerpt


def _describe_lot_number_mismatch(json_value, page_evidence: str | None) -> str | None:
    if not page_evidence:
        return None
    json_lots = re.findall(r"\blot\s*(?:#\s*)?([a-z0-9-]+)", _normalize_text(str(json_value)))
    page_lots = re.findall(r"\blot\s*(?:#\s*)?([a-z0-9-]+)", _normalize_text(page_evidence))
    if json_lots and page_lots and json_lots[0] != page_lots[0]:
        return (
            "Most of the JSON text appears on the page, but the lot number differs: "
            f"JSON says Lot {json_lots[0]}; the website says Lot {page_lots[0]}."
        )
    return None


def _is_substantial_partial_match(value, page_text: str) -> bool:
    """Accept a substantial text presence even when one part differs."""
    value_tokens = _normalize_compact_text(value).split()
    if len(value_tokens) < 4:
        return False
    page_tokens = set(_normalize_compact_text(page_text).split())
    matched = sum(token in page_tokens for token in value_tokens)
    return matched >= 4 and matched / len(value_tokens) >= 0.75


def validate(conn, schema, rules, qa_run_id, table_filter=None) -> ValidatorResult:
    config = rules.get("source_url_validation", {})
    max_workers = int(config.get("max_workers", 8))
    timeout_seconds = int(config.get("timeout_seconds", 15))
    max_records_per_table = config.get("max_records_per_table")
    source_backed_columns = set(config.get("source_backed_columns", DEFAULT_SOURCE_BACKED_COLUMNS))
    record_progress_callback = config.get("record_progress_callback")
    progress_total = 0
    if record_progress_callback and getattr(conn, "is_file_source", False):
        for table in table_subset(schema, table_filter).values():
            progress_total += len(conn.records_for(table.name))
    progress_done = 0

    issues = []
    checks = 0
    errors = []

    if record_progress_callback and getattr(conn, "is_file_source", False):
        for table in table_subset(schema, table_filter).values():
            for record in conn.records_for(table.name):
                if _is_empty(record.get(REQUIRED_SOURCE_URL_COLUMN)):
                    progress_done += 1
                    field_results = _field_check_details(
                        record, [], None, {}, None,
                        "Cannot check this listing because lot_url is missing.",
                    )
                    record_progress_callback(
                        progress_done, progress_total, None, "REVIEW",
                        _file_record_id(table, record), field_results,
                    )

    for table in table_subset(schema, table_filter).values():
        url_column = _source_url_column(table)
        if not url_column:
            continue
        comparable_columns = _comparable_columns(table, url_column, source_backed_columns)
        if not comparable_columns:
            if record_progress_callback and getattr(conn, "is_file_source", False):
                for record in conn.records_for(table.name):
                    if not _is_empty(record.get(url_column)):
                        progress_done += 1
                        field_results = _field_check_details(
                            record, [], None, {}, None,
                            "No comparable listing columns were available for checking.",
                        )
                        record_progress_callback(
                            progress_done, progress_total, record.get(url_column),
                            "REVIEW", _file_record_id(table, record), field_results,
                        )
            continue

        try:
            rows = _fetch_rows(conn, table, url_column, comparable_columns, max_records_per_table)
        except Exception as exc:
            errors.append(f"source_url {table.name}: {exc}")
            continue

        page_cache = _fetch_pages_parallel(
            [row["source_url"] for row in rows],
            max_workers,
            timeout_seconds,
            progress_callback=config.get("progress_callback"),
        )
        for row in rows:
            source_url = row["source_url"]
            page_result = page_cache.get(source_url)
            if not page_result or page_result["error"]:
                checks += 1
                website_status = _website_status(page_result)
                fetch_error = page_result["error"] if page_result else "unknown error"
                issues.append(
                    _make_source_issue(
                        qa_run_id, rules, table.name, url_column, row["record_id"],
                        f"SRC-VERIFY-{website_status}", "Exact lot_url must be accessible for source verification",
                        _website_fetch_severity_key(website_status), "REVIEW", source_url,
                        _website_fetch_expected_value(website_status),
                        _website_fetch_message(table.name, url_column, website_status, fetch_error),
                    )
                )
                if record_progress_callback:
                    progress_done += 1
                    field_results = _field_check_details(
                        row["values"], [], None, {}, None,
                        f"Cannot check values because the page could not be fetched: {fetch_error}",
                    )
                    record_progress_callback(
                        progress_done, progress_total, source_url, "REVIEW",
                        row["record_id"], field_results,
                    )
                continue

            page_text = page_result["text"]
            source_fields = page_result.get("fields") or {}
            issue_start = len(issues)
            for column, actual in row["values"].items():
                expected = _expected_from_source(column, page_text, source_fields)
                if _is_empty(actual):
                    if expected is not None:
                        if _empty_actual_is_not_failure(column, expected, source_fields):
                            if _empty_actual_should_report_not_verifiable(column, expected):
                                checks += 1
                                issues.append(
                                    _make_source_issue(
                                        qa_run_id, rules, table.name, column, row["record_id"],
                                        "SRC-VERIFY-NOT-VERIFIABLE", "Source field requires business-rule confirmation",
                                "source_verification_mismatch", "FAIL", actual, expected,
                                f"{table.name}.{column} has no database value, but the loaded source page contains evidence for it.",
                                    )
                                )
                            continue
                        checks += 1
                        issues.append(
                            _make_source_issue(
                                qa_run_id, rules, table.name, column, row["record_id"],
                                "SRC-VERIFY-MISMATCH", "Database value must match exact source lot page",
                                "source_verification_mismatch", "FAIL", actual, expected,
                                f"{table.name}.{column} is empty, but the source lot page contains evidence for this value.",
                            )
                        )
                    continue

                checks += 1
                if expected is not None:
                    if _derived_currency_value_is_not_direct_source_field(column, source_fields):
                        continue
                    comparison = _compare_source_value(column, actual, expected, source_fields, page_text, source_url)
                    if comparison.status == "PASS":
                        continue
                    # A near-identical spelling of the extracted value (FUZZY_TEXT_MATCH) is a real
                    # spelling or mapping error; "most of the words appear on the page" must not hide it.
                    if (
                        comparison.comparison_method != "FUZZY_TEXT_MATCH"
                        and FIELD_SOURCE_ALIASES.get(column, column) != "description_block"
                        and _is_substantial_partial_match(actual, page_text)
                    ):
                        continue
                    issues.append(
                        _make_source_issue(
                            qa_run_id, rules, table.name, column, row["record_id"],
                            "SRC-VERIFY-MISMATCH", "Database value must be supported by exact source lot page",
                            "source_verification_mismatch", comparison.status, actual, comparison.source_value,
                            comparison.message or f"{table.name}.{column} is contradicted by the exact source lot page.",
                            comparison=comparison,
                        )
                    )
                elif expected is None:
                    if FIELD_SOURCE_ALIASES.get(column, column) == "price_per_sqft":
                        evidence = source_fields.get("square_feet_evidence") or "No explicit price-per-square-foot value was found on the listing page."
                        issues.append(
                            _make_source_issue(
                                qa_run_id, rules, table.name, column, row["record_id"],
                                "SRC-VERIFY-NOT-LISTED", "Price per square foot must be explicitly listed on the source page",
                                "source_verification_mismatch", "FAIL", actual,
                                "Not explicitly listed on website",
                                "The website does not state a price per square foot. The pipeline does not calculate one from the listing price and area.",
                                comparison=SourceComparison(
                                    "FAIL", "DIRECT_PRICE_PER_SQFT_NOT_LISTED", "HIGH",
                                    "Not explicitly listed on website", evidence,
                                ),
                            )
                        )
                        continue
                    if (
                        _is_century21_url(source_url)
                        and FIELD_SOURCE_ALIASES.get(column, column) == "availability_text"
                        and source_fields.get("century21_exact_status_unavailable")
                    ):
                        checks += 1
                        issues.append(
                            _make_source_issue(
                                qa_run_id, rules, table.name, column, row["record_id"],
                                "SRC-VERIFY-STATUS-NOT-FOUND", "Listing status must match the exact source page",
                                "source_verification_mismatch", "FAIL", actual, None,
                                f"{table.name}.{column} does not match a status badge in the loaded exact listing summary.",
                                comparison=SourceComparison(
                                    "FAIL", "EXACT_LISTING_STATUS_NOT_FOUND", "HIGH", None, None,
                                    "No status badge was found next to the requested listing's property facts.",
                                ),
                            )
                        )
                        continue
                    if column == "square_feet" and source_fields.get("square_feet_evidence"):
                        website_value = "Not listed as a property fact"
                        evidence = source_fields["square_feet_evidence"]
                        issues.append(
                            _make_source_issue(
                                qa_run_id, rules, table.name, column, row["record_id"],
                                "SRC-VERIFY-SQUARE-FOOTAGE-NOT-LISTED", "Square footage must match the listing's property facts",
                                "source_verification_mismatch", "FAIL", actual, website_value,
                                f"The page does not list property square footage: {evidence} Text elsewhere may describe a minimum building requirement, which is not the property's square footage.",
                                comparison=SourceComparison(
                                    "FAIL", "LISTING_FACT_NOT_LISTED", "HIGH", website_value, evidence,
                                ),
                            )
                        )
                        continue
                    if _numeric_zero(actual):
                        continue
                    if _default_listing_area_unit_without_area(column, actual, source_fields, row["values"]):
                        continue
                    comparison = _contextual_source_support(column, actual, page_text, source_fields, source_url)
                    if comparison and comparison.status == "PASS":
                        continue
                    if _is_substantial_partial_match(actual, page_text):
                        continue
                    if _zero_lot_size_is_unlisted(column, actual, page_text, source_fields, source_url, row["values"]):
                        continue
                    if _missing_source_value_is_not_reportable(column, source_fields):
                        continue
                    if config.get("fail_on_unmatched_values", False):
                        checks += 1
                        page_evidence = _find_page_evidence(actual, page_text)
                        mismatch_message = _describe_lot_number_mismatch(actual, page_evidence)
                        issues.append(
                            _make_source_issue(
                                qa_run_id, rules, table.name, column, row["record_id"],
                                "SRC-VERIFY-NOT-FOUND", "Scraped value must appear on the exact source page",
                                "source_verification_mismatch", "FAIL", actual,
                                "value present in the fetched page text or structured data",
                                mismatch_message or f"{table.name}.{column} value was not found on the fetched lot page after punctuation and whitespace normalization.",
                                comparison=SourceComparison(
                                    "FAIL", "NORMALIZED_VALUE_NOT_FOUND", "HIGH",
                                    _expected_from_source(column, page_text, source_fields)
                                    or (source_fields.get("name") if column in {"address", "title"} else None),
                                    page_evidence,
                                ),
                            )
                        )
                        continue
                    issues.append(
                        _make_source_issue(
                            qa_run_id, rules, table.name, column, row["record_id"],
                            "SRC-VERIFY-NOT-FOUND", "Loaded source page must support the database value",
                            "source_verification_mismatch", "FAIL", actual, f"field exposed on {source_url}",
                            f"{table.name}.{column} could not be extracted or found on the loaded exact source lot page.",
                            comparison=SourceComparison(
                                "FAIL", "NO_FIELD_SPECIFIC_EVIDENCE", "HIGH", None, None
                            ),
                        )
                    )

            if record_progress_callback:
                record_issues = issues[issue_start:]
                field_results = _field_check_details(
                    row["values"], record_issues, page_text, source_fields, source_url
                )
                field_statuses = {field["status"] for field in field_results}
                row_status = "FAIL" if "FAIL" in field_statuses else "REVIEW" if "REVIEW" in field_statuses else "PASS"
                progress_done += 1
                record_progress_callback(
                    progress_done, progress_total, source_url, row_status,
                    row["record_id"], field_results,
                )

    return ValidatorResult(issues, checks, errors)


def expected_value_from_source(column_name: str, page_text: str):
    return _expected_from_source(column_name, page_text, {})


def value_appears_in_page(value, page_text: str) -> bool:
    # Ignore punctuation and repeated whitespace so scraped addresses and titles
    # still match when the site formats commas, hashes, or separators differently.
    normalized_page = f" {_normalize_compact_text(page_text)} "
    candidates = _value_candidates(value)
    return any(
        f" {_normalize_compact_text(candidate)} " in normalized_page
        for candidate in candidates
        if _normalize_compact_text(candidate)
    )


def _candidate_appears_in_text(candidate: str, normalized_text: str) -> bool:
    if not candidate:
        return False
    pattern = rf"(?<![a-z0-9]){re.escape(candidate)}(?![a-z0-9])"
    return re.search(pattern, normalized_text) is not None


def _contextual_source_support(column_name: str, actual, page_text: str, source_fields: dict, source_url: str | None = None) -> SourceComparison | None:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column in {"listing_area", "listing_area_units", "lot_size", "lot_size_value", "lot_size_units"}:
        # Never validate a size using arbitrary page text: ZIP codes, metadata,
        # and recommendation cards commonly contain unrelated numbers/units.
        return None
    if source_column == "description_block":
        # Description fields must match the listing's description section,
        # not a coincidental occurrence elsewhere on the page.
        return None
    if source_column == "sale_date":
        return _sale_date_context_match(column_name, actual, page_text)
    if source_column == "lot_number":
        return _lot_number_context_match(column_name, actual, page_text, source_url)
    if source_column in {"low_estimate", "high_estimate", "sold_price", "hammer_price", "price"}:
        return _numeric_context_match(column_name, actual, page_text)
    if source_column == "provenance":
        return _provenance_context_match(column_name, actual, page_text, source_fields)
    if source_column == "material":
        if _ordered_significant_tokens_present(actual, page_text):
            return SourceComparison(
                "PASS",
                "PAGE_TEXT_TOKEN_CONTEXT_MATCH",
                "MEDIUM",
                actual,
                actual,
                f"{column_name} is supported by ordered material tokens on the exact lot page.",
                "exact_lot",
                "lot_url",
            )
        return None
    if value_appears_in_page(actual, page_text):
        return SourceComparison(
            "PASS",
            "PAGE_TEXT_PRESENCE_MATCH",
            "MEDIUM",
            actual,
            actual,
            f"{column_name} is present on the exact lot page.",
            "exact_lot",
            "lot_url",
        )
    return None


def _lot_number_supported_by_url(actual, source_url: str | None) -> bool:
    return _url_lot_identifier(source_url) == _normalize_lot_number(actual)


def _sale_date_context_match(column_name: str, actual, page_text: str) -> SourceComparison | None:
    normalized_actual = _normalize_date(actual)
    if not normalized_actual:
        return None
    lines = _clean_lines(page_text)
    for index, line in enumerate(lines):
        matched_date = _matching_date_in_text(normalized_actual, line) or _matching_sale_range_end_date(normalized_actual, line)
        if not matched_date:
            continue
        if _line_is_in_section(lines, index, {"provenance", "literature", "exhibited", "exhibitions", "condition report"}):
            continue
        context = _date_context(lines, index)
        normalized_context = _normalize_text(context)
        if _has_sale_date_context(normalized_context):
            return SourceComparison(
                "PASS",
                "DATE_NORMALIZED_CONTEXT_MATCH",
                "HIGH",
                matched_date,
                context,
                "The source page contains the sale date in a different display format. After date normalization, it matches the database value.",
                "sale_information",
                "lot_url",
            )
    return None


def _lot_number_context_match(column_name: str, actual, page_text: str, source_url: str | None) -> SourceComparison | None:
    normalized_actual = _normalize_lot_number(actual)
    if not normalized_actual:
        return None
    lot_pattern = rf"(?<![a-z0-9])lot\s*(?:no\.?|number)?\s*[:#-]?\s*{re.escape(normalized_actual)}(?![a-z0-9])"
    for line in _clean_lines(page_text):
        if re.search(lot_pattern, _normalize_text(line), flags=re.I):
            evidence = line.strip()
            return SourceComparison(
                "PASS",
                "LOT_NUMBER_CONTEXT_MATCH",
                "HIGH",
                normalized_actual,
                evidence,
                "The exact source lot page identifies the item as this lot number, matching the database value.",
                "lot_heading",
                "lot_url",
            )
    url_lot = _url_lot_identifier(source_url)
    if url_lot and url_lot == normalized_actual:
        confidence = "HIGH" if _url_lot_identifier_is_reliable(source_url) else "MEDIUM"
        return SourceComparison(
            "PASS",
            "URL_CONTEXT_MATCH",
            confidence,
            url_lot,
            f"URL lot identifier {url_lot}",
            "The exact source lot URL contains a lot identifier matching the database value.",
            "lot_url",
            "lot_url",
        )
    return None


def _provenance_context_match(column_name: str, actual, page_text: str, source_fields: dict) -> SourceComparison | None:
    provenance_text = source_fields.get("provenance_evidence") or _extract_heading_section(page_text, FIELD_SECTION_ALIASES["provenance"])
    if not provenance_text:
        return None
    actual_text = _normalize_compact_text(actual)
    evidence_text = _normalize_compact_text(provenance_text)
    if actual_text and evidence_text and (actual_text in evidence_text or _ordered_significant_tokens_present(actual, provenance_text)):
        return SourceComparison(
            "PASS",
            "PROVENANCE_SECTION_CONTEXT_MATCH",
            "HIGH",
            actual,
            provenance_text,
            "The source page provenance section contains evidence supporting the database value.",
            "provenance",
            "lot_url",
        )
    return None


def _numeric_context_match(column_name: str, actual, page_text: str) -> SourceComparison | None:
    actual_number = _to_decimal(actual)
    if actual_number is None:
        return None
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    lines = _clean_lines(page_text)
    context_keywords = _numeric_context_keywords(source_column)
    weak_match = None
    for index, line in enumerate(lines):
        evidence = _numeric_evidence_in_text(actual_number, line)
        if not evidence:
            continue
        context = _numeric_context(lines, index)
        normalized_context = _normalize_text(context)
        if any(keyword in normalized_context for keyword in context_keywords):
            return SourceComparison(
                "PASS",
                "NORMALIZED_SOURCE_VALUE_MATCH",
                "HIGH",
                evidence,
                context,
                f"{column_name} is present on the exact source page after numeric normalization.",
                _numeric_source_section(source_column),
                "lot_url",
            )
        weak_match = weak_match or SourceComparison(
            "PASS",
            "NORMALIZED_VALUE_FOUND_ON_SOURCE",
            "MEDIUM",
            evidence,
            context,
            f"{column_name} is present on the exact source page after numeric normalization.",
            "exact_lot",
            "lot_url",
        )
    return weak_match


def _numeric_context_keywords(source_column: str) -> tuple[str, ...]:
    if source_column in {"low_estimate", "high_estimate"}:
        return ("estimate", "estimated", "low estimate", "high estimate")
    if source_column in {"sold_price", "price"}:
        return ("price realised", "price realized", "sold for", "sale price", "realised", "realized", "result")
    if source_column == "hammer_price":
        return ("hammer", "hammer price", "price realised", "price realized", "sold for")
    return ("price", "estimate", "sold")


def _numeric_source_section(source_column: str) -> str:
    if source_column in {"low_estimate", "high_estimate"}:
        return "estimate"
    if source_column in {"sold_price", "price", "hammer_price"}:
        return "price_realised"
    return "exact_lot"


def _numeric_context(lines: list[str], index: int) -> str:
    start = max(index - 2, 0)
    end = min(index + 3, len(lines))
    return "\n".join(lines[start:end])


def _numeric_evidence_in_text(actual_number: Decimal, text: str) -> str | None:
    for evidence in _numeric_evidence_tokens(text):
        token_number = _to_decimal(evidence)
        if token_number is not None and token_number == actual_number:
            return evidence
    return None


def _numeric_evidence_tokens(text: str) -> list[str]:
    tokens = []
    currency_prefix = r"(?:[A-Z]{3}|US\$|HK\$|[$\u00a3\u20ac])?\s*"
    number = r"\d{1,3}(?:[,\s]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
    for match in re.finditer(rf"{currency_prefix}({number})", str(text), flags=re.I):
        tokens.append(match.group(0).strip())
    return tokens


def _matching_date_in_text(normalized_date: str, text: str) -> str | None:
    for candidate in _date_candidates(normalized_date):
        if _candidate_appears_in_text(_normalize_text(candidate), _normalize_text(text)):
            return candidate
    return None


def _matching_sale_range_end_date(normalized_date: str, text: str) -> str | None:
    normalized_actual = _normalize_date(normalized_date)
    if not normalized_actual:
        return None
    same_month_pattern = (
        r"\b\d{1,2}\s*(?:-|–|—|to)\s*(\d{1,2})\s+"
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+(\d{4})\b"
    )
    for match in re.finditer(same_month_pattern, text, flags=re.I):
        end_day, month, year = match.groups()
        candidate = f"{end_day} {month} {year}"
        if _normalize_date(candidate) == normalized_actual:
            return match.group(0)

    cross_month_pattern = (
        r"\b\d{1,2}\s+"
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"
        r"\s*(?:-|–|—|to)\s*(\d{1,2})\s+"
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+(\d{4})\b"
    )
    for match in re.finditer(cross_month_pattern, text, flags=re.I):
        end_day, month, year = match.groups()
        candidate = f"{end_day} {month} {year}"
        if _normalize_date(candidate) == normalized_actual:
            return match.group(0)
    return None


def _date_candidates(value) -> list[str]:
    normalized_date = _normalize_date(value)
    if not normalized_date:
        return []
    parsed_date = datetime.strptime(normalized_date, "%Y-%m-%d").date()
    return list(
        dict.fromkeys(
            [
                parsed_date.isoformat(),
                parsed_date.strftime("%d %b %Y"),
                parsed_date.strftime("%d %B %Y"),
                f"{parsed_date.day} {parsed_date.strftime('%b')} {parsed_date.year}",
                f"{parsed_date.day} {parsed_date.strftime('%B')} {parsed_date.year}",
                parsed_date.strftime("%b %d, %Y"),
                parsed_date.strftime("%B %d, %Y"),
                f"{parsed_date.strftime('%b')} {parsed_date.day}, {parsed_date.year}",
                f"{parsed_date.strftime('%B')} {parsed_date.day}, {parsed_date.year}",
                f"{parsed_date.strftime('%b')} {parsed_date.day},{parsed_date.year}",
                f"{parsed_date.strftime('%B')} {parsed_date.day},{parsed_date.year}",
            ]
        )
    )


def _date_context(lines: list[str], index: int) -> str:
    start = max(index - 2, 0)
    end = min(index + 3, len(lines))
    return "\n".join(lines[start:end])


def _has_sale_date_context(normalized_context: str) -> bool:
    positive_patterns = (
        r"\bsale date\b",
        r"\bauction date\b",
        r"\bauction information\b",
        r"\bonline auction\b",
        r"\bonline sale\b",
        r"\bauction\b",
        r"\bsale\b",
        r"\bclosed\b",
        r"\bclosing\b",
        r"\bends?\b",
        r"\bended\b",
    )
    negative_patterns = (
        r"\bprovenance\b",
        r"\bacquired\b",
        r"\bpurchased\b",
        r"\bprivate collection\b",
        r"\bliterature\b",
        r"\bexhibited\b",
    )
    return any(re.search(pattern, normalized_context) for pattern in positive_patterns) and not any(
        re.search(pattern, normalized_context) for pattern in negative_patterns
    )


def _line_is_in_section(lines: list[str], index: int, section_names: set[str]) -> bool:
    for previous in reversed(lines[:index]):
        normalized = _normalize_heading(previous)
        if normalized in section_names:
            return True
        if normalized in FOOTNOTE_SECTION_HEADINGS and normalized not in section_names:
            return False
    return False


def _url_lot_identifier(source_url: str | None) -> str | None:
    if not source_url:
        return None
    patterns = [
        r"(?:/lot/|[?&]lot=)([A-Z0-9.-]+)",
        r"/[^/?#]*-(\d+)(?:/|$)",
    ]
    for pattern in patterns:
        match = re.search(pattern, source_url, flags=re.I)
        if match:
            return _normalize_lot_number(match.group(1))
    return None


def _url_lot_identifier_is_reliable(source_url: str | None) -> bool:
    if not source_url:
        return False
    host = urlparse(source_url).netloc.lower()
    return any(host.endswith(domain) for domain in ("christies.com", "bonhams.com", "sothebys.com"))


def _ordered_significant_tokens_present(actual, page_text: str) -> bool:
    actual_tokens = _significant_tokens(actual)
    page_tokens = _significant_tokens(page_text)
    if not actual_tokens:
        return False
    page_index = 0
    for token in actual_tokens:
        try:
            page_index = page_tokens.index(token, page_index) + 1
        except ValueError:
            return False
    return True


def _significant_tokens(value) -> list[str]:
    stopwords = {"a", "an", "the", "in", "on", "with", "and", "or", "of", "to"}
    return [token for token in _normalize_compact_text(value).split() if token not in stopwords]


def _expected_from_source(column_name: str, page_text: str, source_fields: dict):
    column_name = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if column_name == "title":
        return _first_present(
            source_fields.get("listing_title"),
            source_fields.get("name"),
            source_fields.get("artwork_title"),
            source_fields.get("title"),
        )
    if column_name in source_fields and source_fields.get(column_name) not in (None, ""):
        return source_fields.get(column_name)
    if column_name in SOURCE_INFERRED_COLUMNS:
        years = source_fields.get("creation_years") or _extract_artwork_creation_years(source_fields.get("description_block") or page_text)
        if not years:
            return None
        return years[0] if column_name == "creation_year_start" else years[-1]
    return None


def _derived_currency_value_is_not_direct_source_field(column_name: str, source_fields: dict) -> bool:
    if not column_name.endswith("_usd"):
        return False
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column not in {"low_estimate", "high_estimate", "sold_price", "hammer_price"}:
        return False
    source_currency = _normalize_currency(source_fields.get("currency") or "")
    return source_currency and source_currency != "USD" and source_fields.get(source_column) not in (None, "")


def _extract_artwork_creation_year(page_text: str) -> int | None:
    years = _extract_artwork_creation_years(page_text)
    return years[0] if years else None


def _extract_artwork_creation_years(page_text: str) -> tuple[int, int] | None:
    normalized = _normalize_text(page_text)
    normalized = re.sub(r"\(\s*(?:born|b\.)?\s*(?:1[4-9]\d{2}|20\d{2})\s*-\s*(?:1[4-9]\d{2}|20\d{2})\s*\)", " ", normalized)
    normalized = re.sub(r"\(\s*(?:born|b\.)\s*(?:1[4-9]\d{2}|20\d{2})\s*\)", " ", normalized)
    candidates = []
    context_patterns = [
        r"\b(?:dated|executed|painted|created|printed|conceived|circa|ca\.?|c\.)\s*((?:1[4-9]\d{2})|(?:20\d{2}))\s*(?:-|to|/)\s*((?:1[4-9]\d{2})|(?:20\d{2}))\b",
        r"\b((?:1[4-9]\d{2})|(?:20\d{2}))\s*(?:-|to|/)\s*((?:1[4-9]\d{2})|(?:20\d{2}))\b",
        r",\s*((?:1[4-9]\d{2})|(?:20\d{2}))\s+(?:oil|acrylic|watercolor|screenprint|lithograph|etching|print|gelatin|bronze|ink|pencil|pastel|mixed media)",
        r"\b(?:dated|executed|painted|created|printed|conceived|circa|c\.)\s*((?:1[4-9]\d{2})|(?:20\d{2}))\b",
        r"\b((?:1[4-9]\d{2})|(?:20\d{2}))\s+(?:oil|acrylic|watercolor|screenprint|lithograph|etching|print|gelatin|bronze|ink|pencil|pastel|mixed media)",
        r",\s*((?:1[4-9]\d{2})|(?:20\d{2}))\b",
    ]
    current_year = datetime.now().year + 1
    for pattern in context_patterns:
        for match in re.finditer(pattern, normalized):
            start_year = int(match.group(1))
            end_year = int(match.group(2)) if match.lastindex and match.lastindex > 1 else start_year
            if 1400 <= start_year <= current_year and 1400 <= end_year <= current_year:
                candidates.append((start_year, end_year))
    return candidates[0] if candidates else None


def _source_url_column(table) -> str | None:
    return REQUIRED_SOURCE_URL_COLUMN if REQUIRED_SOURCE_URL_COLUMN in table.columns else None


def _comparable_columns(table, source_url_column: str, source_backed_columns: set[str]) -> list[str]:
    columns = []
    source_backed_columns = set(source_backed_columns) - SOURCE_VERIFICATION_BYPASS_COLUMNS
    for name, column in table.columns.items():
        lowered = name.lower()
        if name == source_url_column or lowered == "id":
            continue
        if name != "sale_id" and any(part in lowered for part in SKIPPED_COLUMN_PARTS):
            continue
        if name in source_backed_columns and (column.data_type in TEXT_TYPES or column.data_type in NUMERIC_TYPES or column.data_type in DATE_TYPES):
            columns.append(name)
    return columns


def _fetch_rows(conn, table, url_column: str, comparable_columns: list[str], limit: int | None) -> list[dict]:
    if getattr(conn, "is_file_source", False):
        rows = []
        for record in conn.records_for(table.name):
            source_url = record.get(url_column)
            if _is_empty(source_url):
                continue
            rows.append(
                {
                    "record_id": _file_record_id(table, record),
                    "source_url": source_url,
                    "values": {column: record.get(column) for column in comparable_columns},
                }
            )
            if limit and len(rows) >= int(limit):
                break
        return rows

    selected_columns = [record_id_expression(table), sql.Identifier(url_column)]
    selected_columns.extend(sql.Identifier(column) for column in comparable_columns)
    query = sql.SQL("SELECT {} FROM {} WHERE {} IS NOT NULL AND BTRIM({}::text) <> ''").format(
        sql.SQL(", ").join(selected_columns),
        sql.Identifier(table.name),
        sql.Identifier(url_column),
        sql.Identifier(url_column),
    )
    if limit:
        query += sql.SQL(" LIMIT {}").format(sql.Literal(int(limit)))

    rows = []
    with conn.cursor() as cur:
        cur.execute(query)
        for db_row in cur.fetchall():
            rows.append(
                {
                    "record_id": str(db_row[0]),
                    "source_url": db_row[1],
                    "values": dict(zip(comparable_columns, db_row[2:])),
                }
            )
    return rows


def _file_record_id(table, record: dict) -> str:
    for key in table.primary_keys:
        if not _is_empty(record.get(key)):
            return str(record.get(key))
    for key in ("id", "record_id", "lot_number", "lot_url"):
        if not _is_empty(record.get(key)):
            return str(record.get(key))
    return str(abs(hash(tuple(sorted((key, str(value)) for key, value in record.items())))))


def _fetch_pages_parallel(
    urls: list[str],
    max_workers: int,
    timeout_seconds: int,
    progress_callback=None,
) -> dict[str, dict]:
    unique_urls = sorted(set(urls))
    results = {}

    def store_result(url, result):
        results[url] = result
        if progress_callback:
            progress_callback(len(results), len(unique_urls), url, result)

    browser_urls = [url for url in unique_urls if _requires_visible_listing_browser(url)]
    browser_url_set = set(browser_urls)
    other_urls = [url for url in unique_urls if url not in browser_url_set]
    with ThreadPoolExecutor(max_workers=max(max_workers, 1)) as executor:
        futures = {executor.submit(_fetch_page_text, url, timeout_seconds): url for url in other_urls}

        # These sources reject or cannot satisfy the plain HTTP downloader, so
        # verification and client-rendered listing data are handled in Chrome.
        if browser_urls:
            _fetch_visible_listing_pages(
                browser_urls,
                timeout_seconds,
                lambda url, result: store_result(url, result),
            )

        for future in as_completed(futures):
            url = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                result = {"text": None, "error": str(exc)}
            store_result(url, result)
    return results


def _fetch_page_text(url: str, timeout_seconds: int) -> dict:
    if _is_jamesedition_url(url):
        return _fetch_jamesedition_capture(url)
    last_result = None
    for candidate_url in _candidate_source_urls(url):
        result = _fetch_candidate_page_text(candidate_url, timeout_seconds)
        if not result.get("error"):
            result["requested_url"] = url
            result["resolved_url"] = candidate_url
            return result
        last_result = result
        if result.get("error_type") not in {"WEBSITE_RATE_LIMITED", "WEBSITE_ACCESS_RESTRICTED", "WEBSITE_UNAVAILABLE"}:
            break
    return last_result or {"text": None, "error": "unknown fetch error", "error_type": "WEBSITE_UNAVAILABLE"}


def _is_movoto_url(url: str) -> bool:
    return urlparse(url).netloc.lower().removeprefix("www.").endswith("movoto.com")


def _is_century21_url(url: str) -> bool:
    return urlparse(url).netloc.lower().removeprefix("www.").endswith("century21.com")


def _is_jamesedition_url(url: str) -> bool:
    return urlparse(url).netloc.lower().removeprefix("www.").endswith("jamesedition.com")


def _requires_visible_listing_browser(url: str) -> bool:
    return _is_movoto_url(url) or _is_century21_url(url)


def _jamesedition_capture_path(url: str) -> Path:
    match = re.search(r"-(\d+)/?$", urlparse(url).path)
    capture_name = f"{match.group(1)}.html" if match else f"listing-{abs(hash(url))}.html"
    return (
        Path(__file__).resolve().parents[3]
        / "barkr-raw-data-check"
        / "manual_page_captures"
        / "jamesedition"
        / capture_name
    )


def _fetch_jamesedition_capture(url: str, capture_path: Path | None = None) -> dict:
    capture_path = capture_path or _jamesedition_capture_path(url)
    if not capture_path.is_file():
        return {
            "text": None,
            "fields": {},
            "error": (
                "JamesEdition requires a page saved from an ordinary browser. "
                f"Save this listing as HTML at: {capture_path}"
            ),
            "error_type": "WEBSITE_ACCESS_RESTRICTED",
            "requested_url": url,
            "resolved_url": url,
        }
    try:
        raw_html = capture_path.read_bytes().decode("utf-8", errors="replace")
        fields = _extract_source_fields(raw_html, url)
        visible_text = _html_to_text(raw_html)
        unavailable_reason = _listing_unavailable_reason(visible_text, url)
        if unavailable_reason:
            return {
                "text": None,
                "fields": fields,
                "error": unavailable_reason,
                "error_type": "LISTING_UNAVAILABLE",
                "requested_url": url,
                "resolved_url": str(capture_path),
            }
        fields["search_text"] = " ".join(
            part for part in (fields.get("search_text"), visible_text) if part
        )
        return {
            "text": fields["search_text"],
            "fields": fields,
            "error": None,
            "error_type": None,
            "requested_url": url,
            "resolved_url": str(capture_path),
        }
    except Exception as exc:
        return {
            "text": None,
            "fields": {},
            "error": f"Could not read JamesEdition manual capture {capture_path}: {exc}",
            "error_type": "WEBSITE_PARSE_ERROR",
            "requested_url": url,
            "resolved_url": str(capture_path),
        }


def _has_browser_challenge(page_text: str | None) -> bool:
    lowered = (page_text or "").lower()
    return any(marker in lowered for marker in BROWSER_CHALLENGE_MARKERS)


def _fetch_visible_listing_pages(urls: list[str], timeout_seconds: int, on_result) -> None:
    """Fetch dynamic listings in one visible, persistent Chrome session."""
    executable_path = _installed_browser_path()
    if executable_path is None:
        failure = {
            "text": None, "error": "Chrome or Edge was not found; cannot open listing pages",
            "error_type": "WEBSITE_UNAVAILABLE",
        }
        for url in urls:
            on_result(url, failure.copy())
        return
    try:
        from playwright.async_api import async_playwright
    except Exception:
        failure = {
            "text": None,
            "error": "Playwright is required to open listing pages; install barkr-raw-data-check/requirements.txt",
            "error_type": "WEBSITE_UNAVAILABLE",
        }
        for url in urls:
            on_result(url, failure.copy())
        return

    # Use a dedicated, extension-free profile for listing verification. The
    # earlier shared profile accumulated managed extensions and stale security
    # state that could prevent a legitimate Cloudflare check from completing.
    profile_dir = Path(__file__).resolve().parents[3] / "barkr-raw-data-check" / "browser_profile" / "listing_chrome_v3"
    devtools_file = profile_dir / "DevToolsActivePort"
    reported_urls = set()
    chrome_process = None
    browser = None
    keep_chrome_open = False

    def report(url, result):
        reported_urls.add(url)
        on_result(url, result)

    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
        # Reuse the live Chrome session when a prior pipeline run left it open.
        # Never delete DevToolsActivePort before checking it: that file is the
        # only way to attach to Chrome when it was started with port=0.
        port = None
        if devtools_file.exists():
            try:
                saved_port = devtools_file.read_text(encoding="utf-8").splitlines()[0].strip()
                with urlopen(f"http://127.0.0.1:{saved_port}/json/version", timeout=2) as response:
                    version_info = json.loads(response.read().decode("utf-8"))
                if version_info.get("webSocketDebuggerUrl"):
                    port = saved_port
            except Exception:
                port = None

        if port is None:
            devtools_file.unlink(missing_ok=True)
            # Launch Chrome normally with a durable dedicated profile, then
            # attach over local DevTools. Playwright's launcher sets automation
            # flags that can trigger Movoto's verification screen.
            chrome_process = subprocess.Popen(
                [
                    str(executable_path),
                    f"--user-data-dir={profile_dir}",
                    "--remote-debugging-port=0",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "about:blank",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if chrome_process.poll() is not None:
                    raise RuntimeError(
                        "Chrome exited before its browser session was ready. "
                        "Close any leftover Movoto pipeline Chrome window and retry."
                    )
                if devtools_file.exists():
                    port = devtools_file.read_text(encoding="utf-8").splitlines()[0].strip()
                    break
                time.sleep(0.25)
            if port is None:
                raise TimeoutError("Chrome DevTools did not become ready within 30 seconds")

        async def fetch_movoto_batch():
            async with async_playwright() as playwright:
                browser = await playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                try:
                    nonlocal keep_chrome_open
                    keep_chrome_open = True
                    if not browser.contexts:
                        raise RuntimeError("Chrome opened without a browser context")
                    context = browser.contexts[0]
                    opened_pages = []

                    async def page_body(page):
                        try:
                            return await page.locator("body").inner_text(timeout=10_000)
                        except Exception:
                            return None

                    async def wait_for_verification(page, listing_url):
                        body_text = await page_body(page)
                        challenge_seen = False
                        verification_timeout = 90 if _is_jamesedition_url(listing_url) else 300
                        verification_deadline = time.monotonic() + verification_timeout
                        # Do not create another tab while any detected challenge
                        # remains, or while the page cannot be inspected. Keep
                        # the page and shared session alive during this gate.
                        while body_text is None or _has_browser_challenge(
                            " ".join((await page.title(), body_text or ""))
                        ):
                            if time.monotonic() >= verification_deadline:
                                raise TimeoutError(
                                    f"Website verification did not clear within {verification_timeout} seconds: "
                                    f"{listing_url}"
                                )
                            if body_text is not None and not challenge_seen:
                                challenge_seen = True
                                print(
                                    f"Website verification is open in a browser tab. Switch to that tab to complete it; "
                                    f"the pipeline is paused until it clears: {listing_url}",
                                    flush=True,
                                )
                            await page.wait_for_timeout(1000)
                            body_text = await page_body(page)
                        return body_text, challenge_seen

                    async def wait_for_session_clear():
                        # A challenge can survive in an existing tab or session
                        # state. Recheck all open tabs before each new listing.
                        for existing_page in context.pages:
                            if existing_page.is_closed():
                                continue
                            body_text = await page_body(existing_page)
                            if body_text is None or _has_browser_challenge(
                                " ".join((await existing_page.title(), body_text or ""))
                            ):
                                await wait_for_verification(existing_page, existing_page.url)

                    async def wait_for_century21_render(page, url):
                        # Century 21 initially serves a client-rendered shell
                        # whose document title is "C21 loading...". Wait until
                        # Chrome has replaced it with the actual listing title.
                        deadline = time.monotonic() + max(timeout_seconds, 45)
                        while time.monotonic() < deadline:
                            title = (await page.title()).strip().lower()
                            body_text = await page_body(page)
                            if body_text and _has_browser_challenge(
                                " ".join((title, body_text))
                            ):
                                await wait_for_verification(page, url)
                                continue
                            if title and "c21 loading" not in title and body_text:
                                return body_text
                            await page.wait_for_timeout(500)
                        raise TimeoutError(f"Century 21 listing did not finish rendering: {url}")

                    async def fetch_one(url, page):
                        challenge_was_detected = False
                        try:
                            response = await page.goto(
                                url,
                                wait_until="domcontentloaded",
                                timeout=max(timeout_seconds, 45) * 1000,
                            )
                            await page.wait_for_timeout(2000)
                            body_text, challenge_was_detected = await wait_for_verification(page, url)
                            if _is_century21_url(url):
                                body_text = await wait_for_century21_render(page, url)

                            challenge_cleared = challenge_was_detected and not _has_browser_challenge(
                                " ".join((await page.title(), body_text))
                            )
                            status_code = response.status if response else None
                            unavailable_reason = _listing_unavailable_reason(body_text, page.url)
                            if unavailable_reason:
                                result = {
                                    "text": None,
                                    "error": unavailable_reason,
                                    "error_type": "LISTING_UNAVAILABLE",
                                }
                            elif status_code and status_code >= 400 and not challenge_cleared:
                                result = {
                                    "text": None,
                                    "error": f"HTTP {status_code}",
                                    "error_type": _http_error_type(status_code),
                                }
                            else:
                                html_text = await page.content()
                                visible_body = await page_body(page)
                                visible_page_text = " ".join((await page.title(), visible_body or ""))
                                if visible_body is None or _has_browser_challenge(visible_page_text):
                                    body_text, _ = await wait_for_verification(page, url)
                                    html_text = await page.content()
                                    visible_body = await page_body(page)
                                    visible_page_text = " ".join((await page.title(), visible_body or ""))
                                if visible_body is None or _has_browser_challenge(visible_page_text):
                                    raise RuntimeError("website verification did not clear")
                                fields = _extract_source_fields(html_text, url)
                                verification_body_text = (
                                    _century21_primary_listing_text(body_text)
                                    if _is_century21_url(url)
                                    else body_text
                                )
                                fields["search_text"] = " ".join(
                                    part for part in (fields.get("search_text"), verification_body_text) if part
                                )
                                result = {
                                    "text": fields["search_text"],
                                    "fields": fields,
                                    "error": None,
                                    "error_type": None,
                                    "resolved_url": page.url,
                                }
                        except Exception as exc:
                            result = {
                                "text": None,
                                "error": f"Browser listing check failed: {exc}",
                                "error_type": "WEBSITE_UNAVAILABLE",
                            }
                        result["requested_url"] = url
                        result["resolved_url"] = result.get("resolved_url") or url
                        report(url, result)
                        return result

                    # Keep groups capped at four, but pass the verification
                    # gate before creating each listing tab. Process each page
                    # through its challenge check before opening the next one.
                    jamesedition_verification_failure = None
                    for batch_start in range(0, len(urls), MOVOTO_MAX_WORKERS):
                        batch = urls[batch_start:batch_start + MOVOTO_MAX_WORKERS]
                        batch_pages = []
                        try:
                            for url in batch:
                                if jamesedition_verification_failure and _is_jamesedition_url(url):
                                    skipped_result = jamesedition_verification_failure.copy()
                                    skipped_result["requested_url"] = url
                                    skipped_result["resolved_url"] = url
                                    report(url, skipped_result)
                                    continue
                                await wait_for_session_clear()
                                page = await context.new_page()
                                batch_pages.append(page)
                                opened_pages.append(page)
                                result = await fetch_one(url, page)
                                if (
                                    _is_jamesedition_url(url)
                                    and result.get("error")
                                    and "verification did not clear" in result["error"].lower()
                                ):
                                    jamesedition_verification_failure = {
                                        "text": None,
                                        "fields": {},
                                        "error": (
                                            "JamesEdition verification could not be completed in this browser "
                                            "session; skipped the remaining JamesEdition listings"
                                        ),
                                        "error_type": "WEBSITE_ACCESS_RESTRICTED",
                                    }
                                    if not page.is_closed():
                                        await page.close()
                                    if page in batch_pages:
                                        batch_pages.remove(page)
                                    if page in opened_pages:
                                        opened_pages.remove(page)
                        finally:
                            # Retain the batch's tabs for its entire processing
                            # lifetime; close them only after all checks clear.
                            for page in batch_pages:
                                if not page.is_closed():
                                    await page.close()
                                if page in opened_pages:
                                    opened_pages.remove(page)
                finally:
                    for page in opened_pages:
                        if not page.is_closed():
                            await page.close()
                    # Leaving the Playwright context disconnects from CDP; do
                    # not close the user's persistent Chrome browser/session.

        asyncio.run(fetch_movoto_batch())
    except Exception as exc:
        failure = {
            "text": None,
            "error": f"Browser listing session failed: {exc}",
            "error_type": "WEBSITE_UNAVAILABLE",
        }
        for url in urls:
            if url not in reported_urls:
                report(url, failure.copy())
    finally:
        if chrome_process and chrome_process.poll() is None and not keep_chrome_open:
            chrome_process.terminate()


def _fetch_candidate_page_text(url: str, timeout_seconds: int) -> dict:
    request = Request(url, headers=BROWSER_HEADERS)
    try:
        with urlopen(request, timeout=timeout_seconds, context=_ssl_context()) as response:
            raw = response.read(2_000_000)
            encoding = response.headers.get_content_charset() or "utf-8"
    except HTTPError as exc:
        error_type = _http_error_type(exc.code)
        return {"text": None, "error": f"HTTP {exc.code}", "error_type": error_type}
    except TimeoutError:
        return {"text": None, "error": "request timed out", "error_type": "WEBSITE_TIMEOUT"}
    except URLError as exc:
        if isinstance(exc.reason, socket.timeout):
            return {"text": None, "error": "request timed out", "error_type": "WEBSITE_TIMEOUT"}
        return {"text": None, "error": str(exc.reason), "error_type": "WEBSITE_UNAVAILABLE"}

    decoded = raw.decode(encoding, errors="replace")
    try:
        fields = _extract_source_fields(decoded, url)
        rendered_text = _fetch_rendered_page_text_if_needed(url, fields, timeout_seconds)
        if rendered_text:
            rendered_fields = _extract_source_fields(rendered_text, url)
            fields.update(rendered_fields)
            fields["search_text"] = " ".join(
                str(value)
                for value in [
                    fields.get("search_text"),
                    rendered_text,
                ]
                if value
            )
    except Exception as exc:
        return {"text": None, "error": str(exc), "error_type": "WEBSITE_PARSE_ERROR"}
    visible_text = rendered_text or _html_to_text(decoded)
    unavailable_reason = _listing_unavailable_reason(visible_text)
    if unavailable_reason:
        return {
            "text": None,
            "error": unavailable_reason,
            "error_type": "LISTING_UNAVAILABLE",
        }
    return {"text": fields["search_text"], "fields": fields, "error": None, "error_type": None}


def _fetch_rendered_page_text_if_needed(url: str, fields: dict, timeout_seconds: int) -> str | None:
    if not _should_fetch_rendered_page(url, fields):
        return None
    return _fetch_rendered_page_text(url, timeout_seconds)


def _should_fetch_rendered_page(url: str, fields: dict) -> bool:
    host = urlparse(url).netloc.lower()
    if not host.endswith("christies.com"):
        return False
    rendered_fields = ("sale_date", "low_estimate", "high_estimate", "sold_price")
    return any(fields.get(field) in (None, "") for field in rendered_fields)


def _fetch_rendered_page_text(url: str, timeout_seconds: int) -> str | None:
    executable_path = _installed_browser_path()
    if executable_path is None:
        return None
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None

    browser = None
    playwright = None
    try:
        with RENDER_FETCH_LOCK:
            playwright = sync_playwright().start()
            browser = playwright.chromium.launch(headless=True, executable_path=str(executable_path))
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=max(timeout_seconds, 45) * 1000)
            page.wait_for_timeout(min(max(timeout_seconds, 5), 8) * 1000)
            return page.locator("body").inner_text(timeout=10_000)
    except Exception:
        return None
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if playwright:
            try:
                playwright.stop()
            except Exception:
                pass


def _installed_browser_path() -> Path | None:
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ]
    return next((path for path in candidates if path.exists()), None)


def _ssl_context():
    # Use the operating system trust store. On managed Windows machines it can
    # contain the trusted inspection/proxy roots used by the installed browser;
    # certifi's separate bundle may reject the same page as an SSL failure.
    return ssl.create_default_context()


def _is_us_coldwell_listing_url(url: str) -> bool:
    parsed = urlparse(url)
    state = re.search(r"/([a-z]{2})/", parsed.path.lower())
    return parsed.netloc.lower().endswith("coldwellbanker.com") and bool(state and state.group(1) in US_STATE_CODES)


def _http_error_type(status_code: int) -> str:
    if status_code == 429:
        return "WEBSITE_RATE_LIMITED"
    if status_code in {401, 403}:
        return "WEBSITE_ACCESS_RESTRICTED"
    return "WEBSITE_UNAVAILABLE"


def _listing_unavailable_reason(page_text: str | None, resolved_url: str | None = None) -> str | None:
    """Recognize successful HTTP pages that contain an unavailable-listing screen."""
    normalized = _normalize_compact_text(page_text or "")
    markers = (
        "content not found",
        "sorry we couldn t find this property",
        "this property may have been sold or taken off the market",
        "this property is no longer available",
        "this home is no longer available",
        "this listing is no longer available",
        "property not found",
        "listing not found",
        "lot not found",
    )
    matched = next((marker for marker in markers if marker in normalized), None)
    if matched:
        return f"The website loaded an unavailable-listing page: {matched}."
    if urlparse(resolved_url or "").path.rstrip("/").lower() == "/404":
        return "The website redirected the listing to its /404 page."
    return None


def _candidate_source_urls(url: str) -> list[str]:
    candidates = [url]
    parsed = urlparse(url)
    if parsed.netloc.lower().endswith("hindmanauctions.com") and parsed.path.startswith("/auctions/"):
        candidates.append(f"https://freemansauction.com/auction/{parsed.path[len('/auctions/'):].lstrip('/')}")
    elif parsed.netloc.lower().endswith("freemansauction.com") and parsed.path.startswith("/auction/"):
        candidates.append(f"https://hindmanauctions.com/auctions/{parsed.path[len('/auction/'):].lstrip('/')}")
    return list(dict.fromkeys(candidates))


def _extract_source_fields(raw_html: str, url: str) -> dict:
    structured = _extract_structured_json(raw_html)
    product = _first_structured_item(structured, "Product") or {}
    plain_text = _html_to_text(raw_html)
    listing_text = (
        _century21_primary_listing_text(plain_text)
        if _is_century21_url(url)
        else plain_text
    )
    structured_text = json.dumps(structured, default=str)
    full_source_text = (
        listing_text
        if _is_century21_url(url)
        else "\n".join(value for value in [listing_text, structured_text] if value)
    )
    title = _extract_title(raw_html)
    century21_listing_title = (
        _extract_century21_visible_title(raw_html, listing_text, url)
        if _is_century21_url(url)
        else None
    )
    century21_html_status = (
        _extract_century21_status_from_html(raw_html)
        if _is_century21_url(url)
        else None
    )
    century21_listing_details = (
        _extract_century21_listing_details_from_html(raw_html)
        if _is_century21_url(url)
        else {}
    )
    century21_mls = century21_listing_details.get("mls_number", {})
    century21_photos = _extract_century21_photo_count_from_html(raw_html) if _is_century21_url(url) else {}
    meta = _extract_meta_fields(raw_html)
    labeled = _extract_labeled_fields(full_source_text)
    sections = _extract_field_sections(full_source_text)
    lot_text = _extract_lot_text(listing_text, url)
    movoto_description = _extract_movoto_description(plain_text) if _is_movoto_url(url) else None
    century21_description = _extract_century21_description(listing_text) if _is_century21_url(url) else None
    description = _first_present(
        century21_description,
        product.get("description"),
        labeled.get("description_block"),
        movoto_description,
        meta.get("description") if _is_movoto_url(url) else None,
        _extract_lot_description(lot_text),
    )
    description = _strip_artist_heading_from_description(description)
    name = _first_present(product.get("name"), meta.get("title"), title)
    description_text = description or ""
    lot_scoped_text = " ".join(str(value) for value in [description, lot_text] if value)
    dimensions = _extract_dimensions(description_text)
    artwork_title, artwork_title_evidence = _extract_artwork_title(lot_scoped_text, product, meta, title, labeled, url)
    artist_name = _first_present(labeled.get("artist_name"), _extract_artist_name(lot_scoped_text, url))
    century21_html_area = _extract_century21_area_from_html(raw_html) if _is_century21_url(url) else {}
    century21_summary_area = _extract_century21_summary_area(listing_text, url) if _is_century21_url(url) else {}
    century21_structured_area = _extract_structured_listing_area(product) if _is_century21_url(url) else {}
    century21_listing_area = century21_html_area or century21_summary_area or century21_structured_area
    century21_html_price = _extract_century21_price_from_html(raw_html) if _is_century21_url(url) else {}
    century21_summary_price = (
        century21_html_price
        if century21_html_price.get("found")
        else _extract_century21_summary_price(listing_text, url)
        if _is_century21_url(url)
        else {}
    )
    lot_size_text = listing_text
    lot_size = _extract_lot_size_info(lot_size_text)
    fields = {
        "title": title,
        "listing_title": century21_listing_title,
        "listing_title_evidence": century21_listing_title,
        "name": name,
        "description_block": description,
        "property_type": _extract_century21_property_type(listing_text) if _is_century21_url(url) else None,
        "lot_size": lot_size.get("display"),
        "lot_size_value": lot_size.get("value"),
        "lot_size_units": lot_size.get("units"),
        "lot_size_evidence": lot_size.get("evidence"),
        "listing_area": century21_listing_area.get("value"),
        "listing_area_units": century21_listing_area.get("units"),
        "listing_area_display": century21_listing_area.get("display"),
        "listing_area_evidence": century21_listing_area.get("evidence"),
        "mls_number": century21_mls.get("value"),
        "mls_number_evidence": century21_mls.get("evidence"),
        "listing_office_name": (century21_listing_details.get("listing_office_name") or {}).get("value"),
        "listing_office_name_evidence": (century21_listing_details.get("listing_office_name") or {}).get("evidence"),
        "agent_name": (century21_listing_details.get("agent_name") or {}).get("value"),
        "agent_name_evidence": (century21_listing_details.get("agent_name") or {}).get("evidence"),
        "mls_source": (century21_listing_details.get("mls_source") or {}).get("value"),
        "mls_source_evidence": (century21_listing_details.get("mls_source") or {}).get("evidence"),
        "photo_count": century21_photos.get("value"),
        "photo_count_evidence": century21_photos.get("evidence"),
        "lot_number": _extract_lot_number(url, lot_text or plain_text, labeled),
        "artwork_title": artwork_title,
        "artwork_title_evidence": artwork_title_evidence,
        "auction_title": _first_present(labeled.get("auction_title"), _extract_auction_title(plain_text)),
        "auction_house": _first_present(_extract_seller(product), labeled.get("auction_house"), _extract_auction_house(url, lot_text or plain_text)),
        "sale_id": _first_present(labeled.get("sale_id"), _extract_sale_id(url)),
        # Product releaseDate commonly describes the artwork, not the auction.
        # Only accept a date extracted with explicit sale/auction context.
        "sale_date": _first_present(labeled.get("sale_date"), _extract_sale_date(lot_text or plain_text)),
        "last_updated": labeled.get("last_updated"),
        "availability_text": (
            century21_html_status or _extract_century21_listing_status(listing_text, url)
            if _is_century21_url(url)
            else _extract_listing_status(plain_text, product)
        ),
        "location": _first_present(labeled.get("location"), _extract_location(lot_text or plain_text)),
        "currency": _first_present(
            _nested_get(product, ("offers", "priceCurrency")),
            labeled.get("currency"),
            _extract_currency(lot_text or plain_text),
            "USD" if _is_us_coldwell_listing_url(url) and re.search(r"\$\s*[\d,]+", lot_text or plain_text) else None,
        ),
        "price": (
            century21_summary_price.get("value")
            if _is_century21_url(url)
            else _first_present(_nested_get(product, ("offers", "price")), labeled.get("price"))
        ),
        "price_display_value": century21_summary_price.get("display"),
        "price_evidence": century21_summary_price.get("evidence"),
        **_extract_sold_price_fields(lot_text or plain_text),
        "hammer_price": labeled.get("hammer_price"),
        "low_estimate": labeled.get("low_estimate"),
        "high_estimate": labeled.get("high_estimate"),
        "artist_name": artist_name,
        "artist_birth": _first_present(labeled.get("artist_birth"), _extract_artist_birth(lot_scoped_text, artist_name, url)),
        "artist_death": _first_present(labeled.get("artist_death"), _extract_artist_death(lot_scoped_text, artist_name, url)),
        "medium": labeled.get("medium"),
        "material": _first_present(labeled.get("material"), _extract_material(description_text)),
        "dimensions": labeled.get("dimensions"),
        "length": dimensions.get("length"),
        "width": dimensions.get("width"),
        "height": dimensions.get("height"),
        "width_values": dimensions.get("width_values"),
        "height_values": dimensions.get("height_values"),
        "length_values": dimensions.get("length_values"),
        "dimension_evidence": dimensions.get("evidence"),
        "unit": _first_present(labeled.get("unit"), dimensions.get("unit")),
        "signed": _extract_evidence("signed", _normalize_text(description_text)),
        "dated": _extract_evidence("dated", _normalize_text(description_text)),
        "titled": _extract_evidence("titled", _normalize_text(description_text)),
        "provenance": _first_present(sections.get("provenance_value"), labeled.get("provenance")),
        "provenance_evidence": _first_present(sections.get("provenance_evidence"), labeled.get("provenance")),
        "subject_matter": labeled.get("subject_matter"),
        "item_count": _first_present(labeled.get("item_count"), _extract_item_count_from_title_evidence(artwork_title_evidence, artwork_title)),
        "edition": labeled.get("edition"),
        "authorship": labeled.get("authorship"),
    }
    if _is_century21_url(url):
        fields["explicit_empty_facts"] = _extract_century21_empty_facts(listing_text)
        fields["century21_exact_status_unavailable"] = not bool(fields.get("availability_text"))
    if _is_us_coldwell_listing_url(url):
        fields["price"] = fields.get("price") or _extract_visible_price(plain_text)
        fields["square_feet"], fields["square_feet_evidence"] = _extract_square_feet_info(plain_text)
        price_number = _to_decimal(fields.get("price"))
        if price_number is not None:
            fields["price_display_value"] = _extract_price_evidence(plain_text, price_number)
            fields["price_evidence"] = f"Listing price shown as {fields['price_display_value']}" if fields["price_display_value"] else str(price_number)
        explicit_ppsf, ppsf_evidence = _extract_explicit_price_per_sqft(plain_text, product)
        if explicit_ppsf is not None:
            fields["price_per_sqft"] = explicit_ppsf
            displayed_amount = re.search(r"(?:US\$|\$)\s*([\d,]+(?:\.\d{1,2})?)", ppsf_evidence or "", flags=re.I)
            amount_text = displayed_amount.group(1) if displayed_amount else f"{explicit_ppsf:,.2f}".rstrip("0").rstrip(".")
            fields["price_per_sqft_display"] = f"${amount_text}/sq ft"
            fields["price_per_sqft_evidence"] = ppsf_evidence
    fields["creation_years"] = _extract_artwork_creation_years(description or name or "")
    if fields.get("availability_text"):
        fields["availability_text_evidence"] = _find_page_evidence(fields["availability_text"], listing_text, context_chars=55)
    fields["raw_source_text"] = description
    fields["normalized_source_text"] = _normalize_description_text(description) if description else None
    fields["search_text"] = " ".join(str(value) for value in [title, name, description, json.dumps(product, default=str), lot_text, listing_text, sections.get("all_section_text")] if value)
    return {key: value for key, value in fields.items() if value not in (None, "")}


def _extract_listing_status(page_text: str, product: dict) -> str | None:
    """Extract a real estate listing status from its visible page or schema data."""
    statuses = (
        "Active Under Contract", "Coming Soon", "Under Contract",
        "Pending", "Contingent", "Active", "Closed", "Sold", "Off Market", "For Sale",
    )
    status_map = {_normalize_compact_text(status): status for status in statuses}

    structured_status = _nested_get(product, ("offers", "availability")) or product.get("availability")
    if structured_status:
        label = str(structured_status).rstrip("/").rsplit("/", 1)[-1]
        mapped = {"instock": "Active", "soldout": "Sold"}.get(label.lower())
        if mapped:
            return mapped
        normalized = _normalize_compact_text(label)
        if normalized in status_map:
            return status_map[normalized]

    lines = [line.strip() for line in str(page_text).splitlines() if line.strip()]
    # Listing sites commonly render the status as a standalone badge.
    for line in lines:
        normalized = _normalize_compact_text(line)
        if normalized in status_map:
            return status_map[normalized]
    searchable = _normalize_text(page_text)
    for status in statuses:
        if re.search(rf"(?<![a-z]){re.escape(status.lower())}(?![a-z])", searchable):
            return status
    return None


def _extract_product_json(raw_html: str) -> dict | None:
    return _first_structured_item(_extract_structured_json(raw_html), "Product")


def _extract_lot_text(page_text: str, url: str) -> str:
    lot_match = re.search(r"/lot/([A-Z0-9.-]+)(?:/|$)", url, flags=re.I)
    if not lot_match:
        return page_text
    lot_number = re.escape(lot_match.group(1))
    pattern = rf"(?is)\blot\s*{lot_number}\b(.*?)(?=\n\s*lot\s+\d+\b|\n\s*upcoming lots\b|\n\s*related lots\b|\n\s*more from this auction\b|$)"
    match = re.search(pattern, page_text)
    if not match:
        return page_text
    return f"LOT {lot_match.group(1)}\n{match.group(1).strip()}"


def _extract_lot_description(lot_text: str) -> str | None:
    if not lot_text:
        return None
    lines = _clean_lines(lot_text)
    if not lines:
        return None
    description_start = None
    for index, line in enumerate(lines):
        normalized = _normalize_text(line)
        if _line_has_material_evidence(normalized):
            previous = _normalize_text(lines[index - 1]) if index else ""
            if previous.startswith(("estimate", "sold for", "prints & multiples", "prints and multiples")):
                description_start = index
            else:
                description_start = max(index - 1, 0)
            break
    if description_start is None:
        return None
    description_lines = []
    for line in lines[description_start:]:
        normalized = _normalize_text(line)
        if normalized.startswith(("estimate", "sold for", "auction information", "view condition report")):
            break
        description_lines.append(line)
    return "\n".join(description_lines).strip() or None


def _extract_movoto_description(page_text: str) -> str | None:
    """Read Movoto's Property description section, stopping at the next facts block."""
    lines = _clean_lines(_normalize_section_lines(page_text))
    stop_headings = {
        "view less", "view more", "listed by", "listing agent", "listing office",
        "source", "home facts", "property facts", "property history", "home value",
        "price history", "schools", "neighborhood", "similar homes", "nearby homes",
        "contact agent", "mortgage calculator", "request a tour", "map",
    }
    for index, line in enumerate(lines):
        heading = _normalize_heading(line)
        if heading not in {"property description", "description"}:
            continue
        description_lines = []
        for candidate in lines[index + 1:]:
            normalized = _normalize_heading(candidate)
            if normalized in stop_headings:
                break
            description_lines.append(candidate)
        description = re.sub(r"\s+", " ", " ".join(description_lines)).strip()
        if description:
            return description
    return None


def _extract_century21_description(page_text: str) -> str | None:
    """Return the visible copy under Century 21's “About this home” heading."""
    lines = _clean_lines(_normalize_section_lines(page_text))
    stop_headings = {
        "property details", "property features", "features", "facts and features",
        "listing details", "listing information", "home facts", "property facts",
        "price history", "property history", "schools", "neighborhood",
        "similar homes", "nearby homes", "around this home", "contact an agent",
        "mortgage calculator", "map", "virtual tour", "open house",
    }
    for index, line in enumerate(lines):
        if _normalize_heading(line) != "about this home":
            continue
        description_lines = []
        for candidate in lines[index + 1:]:
            if _normalize_heading(candidate) in stop_headings:
                break
            description_lines.append(candidate)
        description = re.sub(r"\s+", " ", " ".join(description_lines)).strip()
        if description:
            return description
    return None


def _extract_century21_empty_facts(page_text: str) -> dict[str, str]:
    """Capture explicit dash placeholders for listing-summary facts."""
    empty_facts = {}
    patterns = {
        "beds": r"(?:[-–—]\s*beds?|beds?\s*[-–—])",
        "baths": r"(?:[-–—]\s*baths?|baths?\s*[-–—])",
    }
    for field, pattern in patterns.items():
        match = re.search(rf"(?im)^\s*({pattern})\s*$", str(page_text))
        if match:
            empty_facts[field] = re.sub(r"\s+", " ", match.group(1)).strip()
    area_match = re.search(
        r"(?im)^\s*((?:-|\u2013|\u2014)\s*(?:sq\.?\s*ft\.?|sqft|square\s+feet))\s*$",
        str(page_text),
    )
    if area_match:
        evidence = re.sub(r"\s+", " ", area_match.group(1)).strip()
        empty_facts["listing_area"] = evidence
        empty_facts["listing_area_units"] = evidence
    return empty_facts


def _extract_century21_status_from_html(raw_html: str) -> str | None:
    """Read Century 21's dedicated listing-status element before text fallback."""
    statuses = (
        "Active Under Contract", "Coming Soon", "Under Contract", "Pending",
        "Contingent", "Active", "Closed", "Sold", "Off Market", "For Sale",
    )
    status_map = {_normalize_compact_text(status): status for status in statuses}
    indicator_pattern = re.compile(
        r"(?is)<(?P<tag>[a-z0-9]+)\b(?P<attrs>[^>]*\bclass\s*=\s*([\"'])[^\"']*\bany-listing-status-indicator\b[^\"']*\3[^>]*)>"
        r"(?P<body>.*?)</(?P=tag)>",
    )
    for indicator in indicator_pattern.finditer(str(raw_html)):
        body = indicator.group("body")
        value_match = re.search(
            r"(?is)<span\b[^>]*\bclass\s*=\s*([\"'])[^\"']*\bstatus-value\b[^\"']*\1[^>]*>(.*?)</span>",
            body,
        )
        if not value_match:
            continue
        displayed = re.sub(r"\s+", " ", _html_to_text(value_match.group(2))).strip()
        normalized = _normalize_compact_text(displayed)
        if normalized in status_map:
            return status_map[normalized]
    return None


def _extract_century21_listing_details_from_html(raw_html: str) -> dict:
    """Map labeled Century 21 listing-detail rows to canonical source fields."""
    source = str(raw_html or "")
    section_start = re.search(
        r"(?is)<section\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\bdetail-listed-by\b)[^>]*>",
        source,
    )
    if not section_start:
        return {}

    section_tail = source[section_start.end():]
    next_section = re.search(
        r"(?is)<section\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\bproperty-detail-price-summary\b)",
        section_tail,
    )
    if next_section:
        section_tail = section_tail[:next_section.start()]

    row_pattern = re.compile(
        r"(?is)<span\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\blabel\b)[^>]*>(.*?)</span>"
        r"(?:(?!<span\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\blabel\b)).)*?"
        r"<span\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\bdata\b)[^>]*>(.*?)</span>"
    )
    label_fields = {
        "listed by": ("agent_name", "Listed by"),
        "office": ("listing_office_name", "Office"),
        "mls": ("mls_number", "MLS#"),
        "source": ("mls_source", "Source"),
    }
    fields = {}
    for match in row_pattern.finditer(section_tail):
        label = re.sub(r"\s+", " ", _html_to_text(match.group(1))).strip()
        value = re.sub(r"\s+", " ", _html_to_text(match.group(2))).strip()
        mapping = label_fields.get(_normalize_compact_text(label))
        if not mapping or not value:
            continue
        field_name, display_label = mapping
        fields.setdefault(field_name, {
            "value": value,
            "evidence": f"{display_label}: {value}",
        })
    return fields


def _extract_century21_mls_from_html(raw_html: str) -> dict:
    """Backward-compatible MLS helper backed by labeled detail extraction."""
    return _extract_century21_listing_details_from_html(raw_html).get("mls_number", {})


def _extract_century21_photo_count_from_html(raw_html: str) -> dict:
    """Read total photos from labels such as 'View photo 2 of 52'."""
    source = str(raw_html or "")
    section_start = re.search(
        r"(?is)<section\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\bproperty-detail-photos\b)[^>]*>",
        source,
    )
    if not section_start:
        return {}
    section_tail = source[section_start.end():]
    section_end = re.search(r"(?is)</section\s*>", section_tail)
    photo_html = section_tail[:section_end.start()] if section_end else section_tail

    labels = re.finditer(
        r"(?is)\baria-label\s*=\s*([\"'])(.*?)\1",
        photo_html,
    )
    for label_match in labels:
        label = re.sub(r"\s+", " ", html.unescape(label_match.group(2))).strip()
        count_match = re.fullmatch(r"view\s+photo\s+\d+\s+of\s+(\d+)", label, flags=re.I)
        if count_match:
            return {"value": int(count_match.group(1)), "evidence": label}

    # Some viewport variants expose only a single "View N photos" control.
    visible = re.sub(r"\s+", " ", _html_to_text(photo_html)).strip()
    count_match = re.search(r"\bview\s+(\d+)\s+photos?\b", visible, flags=re.I)
    if count_match:
        evidence = re.sub(r"\s+", " ", count_match.group(0)).strip()
        return {"value": int(count_match.group(1)), "evidence": evidence}
    return {}


def _extract_century21_listing_status(page_text: str, url: str) -> str | None:
    """Use only a status badge in the requested Century 21 listing summary."""
    parts = [part for part in urlparse(url).path.split("/") if part]
    if len(parts) < 2:
        return None
    slug = parts[-2]
    slug_tokens = slug.split("-")
    if len(slug_tokens) < 2:
        return None
    # Street suffixes are often expanded in the page copy ("Street" vs "st"),
    # and Century 21 sometimes omits a compass direction from the displayed
    # heading ("855 Main Street" for the URL slug "855-w-main-st"). Try the
    # most specific URL-derived address first, then narrowly relaxed variants.
    street_suffixes = {
        "aly", "ave", "blvd", "cir", "ct", "dr", "expy", "hwy", "ln",
        "pkwy", "pl", "rd", "sq", "st", "ter", "trl", "vw", "way",
    }
    directions = {
        "n", "s", "e", "w", "ne", "nw", "se", "sw",
        "north", "south", "east", "west", "northeast", "northwest",
        "southeast", "southwest",
    }
    anchor_token_variants = [slug_tokens]
    if slug_tokens[-1] in street_suffixes:
        anchor_token_variants.append(slug_tokens[:-1])
    anchor_token_variants.extend(
        [token for token in tokens if token not in directions]
        for tokens in list(anchor_token_variants)
    )
    anchors = list(dict.fromkeys(
        _normalize_compact_text(" ".join(tokens))
        for tokens in anchor_token_variants
        if len(tokens) >= 2
    ))
    statuses = (
        "active under contract", "coming soon", "under contract", "pending",
        "contingent", "active", "closed", "sold", "off market", "for sale",
    )
    searchable = _normalize_compact_text(page_text)

    # The address normally occurs first in the SEO title and again in the
    # rendered property summary. Anchor on the summary's "Listed by" boundary
    # and inspect the facts immediately before it, instead of accepting the
    # first address occurrence on the page.
    for listed_by_match in re.finditer(r"(?<![a-z])listed by(?![a-z])", searchable):
        summary = searchable[max(0, listed_by_match.start() - 900):listed_by_match.start()]
        if not any(re.search(rf"(?<![a-z0-9]){re.escape(anchor)}(?![a-z0-9])", summary) for anchor in anchors):
            continue
        # The compact normalizer removes currency symbols and turns
        # comma-grouped prices into space-separated digits.
        has_price = bool(re.search(r"\b\d{3,}(?:\s+\d{3})?\b", summary))
        has_listing_facts = bool(
            has_price
            and re.search(
                r"\b(?:\d+\s*)?(?:beds?|baths?|sq\s*ft|single family|townhouse|multi family|manufactured|lots?\s+(?:/\s*)?land|land)\b",
                summary,
            )
        )
        if not has_listing_facts:
            continue
        matches = [
            (match.start(), status)
            for status in statuses
            for match in re.finditer(rf"(?<![a-z]){re.escape(status)}(?![a-z])", summary)
        ]
        # Ignore a shorter status contained inside a longer one, such as
        # "active" inside "active under contract".
        matches = [
            item for item in matches
            if not any(
                other_start <= item[0] < other_start + len(other_status)
                and len(other_status) > len(item[1])
                for other_start, other_status in matches
            )
        ]
        if matches:
            return max(matches, key=lambda item: item[0])[1].title()
    return None


def _extract_century21_area_from_html(raw_html: str) -> dict:
    """Read the area facet from Century 21's rendered property-facets HTML."""
    unit_pattern = r"(?:sq\.?\s*ft\.?|sqft|square\s+(?:foot|feet)|sf)"
    facet_lists = re.finditer(
        r"(?is)<ul\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\bproperty-facets\b)[^>]*>(.*?)</ul>",
        str(raw_html or ""),
    )
    for facet_list in facet_lists:
        for item in re.finditer(r"(?is)<li\b[^>]*>(.*?)</li>", facet_list.group(1)):
            text = re.sub(r"\s+", " ", _html_to_text(item.group(1))).strip()
            text = text.strip('"\'').strip()
            match = re.fullmatch(
                rf"([\d,]+(?:\.\d+)?)\s*[\"']?\s*({unit_pattern})[\"']?",
                text,
                flags=re.I,
            )
            if match:
                value = _to_decimal(match.group(1))
                if value is not None:
                    return {
                        "value": value,
                        "units": "sq. ft.",
                        "display": f"{match.group(1)} sq. ft.",
                        "evidence": text,
                    }
            if re.fullmatch(
                rf"(?:-|\u2013|\u2014)\s*[\"']?\s*{unit_pattern}[\"']?",
                text,
                flags=re.I,
            ):
                return {
                    "value": None,
                    "units": None,
                    "display": None,
                    "evidence": text,
                }
    return {}


def _extract_century21_summary_area(page_text: str, url: str) -> dict:
    """Read the square-foot size card from the requested listing summary."""
    parts = [part for part in urlparse(url).path.split("/") if part]
    if len(parts) < 2:
        return {}
    slug_tokens = parts[-2].split("-")
    if len(slug_tokens) < 2:
        return {}
    suffixes = {
        "aly", "ave", "blvd", "cir", "ct", "dr", "expy", "hwy", "ln",
        "pkwy", "pl", "rd", "sq", "st", "ter", "trl", "vw", "way",
    }
    directions = {
        "n", "s", "e", "w", "ne", "nw", "se", "sw",
        "north", "south", "east", "west", "northeast", "northwest",
        "southeast", "southwest",
    }
    variants = [slug_tokens]
    if slug_tokens[-1] in suffixes:
        variants.append(slug_tokens[:-1])
    variants.extend([token for token in tokens if token not in directions] for tokens in list(variants))
    anchors = list(dict.fromkeys(
        _normalize_compact_text(" ".join(tokens)) for tokens in variants if len(tokens) >= 2
    ))

    text = re.sub(r"\s+", " ", str(page_text))
    unit_pattern = r"(?:sq\.?\s*ft\.?|sqft|square\s+(?:foot|feet)|sf)"
    for listed_by_match in re.finditer(r"(?i)\blisted\s+by\b", text):
        summary = text[max(0, listed_by_match.start() - 900):listed_by_match.start()]
        compact_summary = _normalize_compact_text(summary)
        if not any(
            re.search(rf"(?<![a-z0-9]){re.escape(anchor)}(?![a-z0-9])", compact_summary)
            for anchor in anchors
        ):
            continue
        matches = list(re.finditer(
            rf"\b([\d,]+(?:\.\d+)?)\s*({unit_pattern})\b", summary, flags=re.I
        ))
        if not matches:
            missing = re.search(
                rf"(?<![\w.])((?:-|\u2013|\u2014))\s*({unit_pattern})\b",
                summary,
                flags=re.I,
            )
            if missing:
                return {
                    "value": None,
                    "units": None,
                    "display": None,
                    "evidence": re.sub(r"\s+", " ", missing.group(0)).strip(),
                }
            continue
        # Beds, baths, area, property type, status is Century 21's summary
        # order, so the last square-foot value before "Listed by" is the card.
        match = matches[-1]
        value = _to_decimal(match.group(1))
        if value is None:
            continue
        return {
            "value": value,
            "units": "sq. ft.",
            "display": f"{match.group(1)} sq. ft.",
            "evidence": re.sub(r"\s+", " ", match.group(0)).strip(),
        }
    return {}


def _extract_structured_listing_area(product: dict) -> dict:
    """Use Product.floorSize as a fallback when Century 21 omits the visible area card."""
    floor_size = product.get("floorSize") if isinstance(product.get("floorSize"), dict) else {}
    value = _to_decimal(floor_size.get("value"))
    if value is None or value <= 0:
        return {}
    raw_units = floor_size.get("unitCode") or floor_size.get("unitText") or floor_size.get("unit")
    normalized_units = _normalize_area_unit(raw_units or "")
    units = "sq. ft." if normalized_units == "sq ft" else "Acres" if normalized_units == "acres" else str(raw_units).strip() or None
    display = f"{value:,} {units}" if units else str(value)
    if display.endswith(".0 sq. ft."):
        display = display.replace(".0 sq. ft.", " sq. ft.")
    return {
        "value": value,
        "units": units,
        "display": display,
        "evidence": f"Structured listing floorSize: {display}",
    }


def _extract_century21_price_from_html(raw_html: str) -> dict:
    """Read the visible price from Century 21's property-detail summary."""
    summaries = list(re.finditer(
        r"(?is)<section\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\bproperty-detail-summary\b)[^>]*>(.*?)</section>",
        str(raw_html or ""),
    ))
    if not summaries:
        return {}

    for summary in summaries:
        price_element = re.search(
            r"(?is)<div\b(?=[^>]*\bclass\s*=\s*[\"'][^\"']*\bprice\b)[^>]*>(.*?)</div>",
            summary.group(1),
        )
        if not price_element:
            continue
        evidence = re.sub(r"\s+", " ", _html_to_text(price_element.group(1))).strip()
        match = re.fullmatch(r"(?:US\$|\$)\s*([\d,]+(?:\.\d{1,2})?)", evidence, flags=re.I)
        value = _to_decimal(match.group(1)) if match else None
        if value is None or value <= 0:
            return {"found": True, "value": None, "display": None, "evidence": None}
        display = re.sub(r"\s+", "", evidence)
        return {"found": True, "value": value, "display": display, "evidence": evidence}

    # The exact listing summary loaded, but it has no price element. Do not
    # borrow a price from metadata or a recommended-listing card elsewhere.
    return {"found": True, "value": None, "display": None, "evidence": None}


def _extract_century21_summary_price(page_text: str, url: str) -> dict:
    """Read a price only when it is visibly shown in the requested listing summary."""
    parts = [part for part in urlparse(url).path.split("/") if part]
    if len(parts) < 2:
        return {}
    slug_tokens = parts[-2].split("-")
    if len(slug_tokens) < 2:
        return {}
    suffixes = {
        "aly", "ave", "blvd", "cir", "ct", "dr", "expy", "hwy", "ln",
        "pkwy", "pl", "rd", "sq", "st", "ter", "trl", "vw", "way",
    }
    anchor_tokens = slug_tokens[:-1] if slug_tokens[-1] in suffixes else slug_tokens
    anchor = _normalize_compact_text(" ".join(anchor_tokens))
    text = re.sub(r"\s+", " ", str(page_text))

    for listed_by_match in re.finditer(r"(?i)\blisted\s+by\b", text):
        summary = text[max(0, listed_by_match.start() - 1200):listed_by_match.start()]
        if not anchor or anchor not in _normalize_compact_text(summary):
            continue
        prices = list(re.finditer(r"(?:US\$|\$)\s*([\d,]+(?:\.\d{1,2})?)", summary, flags=re.I))
        if not prices:
            return {}
        match = prices[-1]
        value = _to_decimal(match.group(1))
        if value is None or value <= 0:
            return {}
        display = re.sub(r"\s+", "", match.group(0))
        return {"value": value, "display": display, "evidence": display}
    return {}


def _century21_primary_listing_text(page_text: str) -> str:
    """Exclude recommendation cards before extracting current-property facts."""
    recommendation_heading = re.search(
        r"(?im)^\s*(?:new listings near\b.*|similar homes\s*$|nearby homes\s*$|around this home\s*$)",
        str(page_text),
    )
    return str(page_text)[:recommendation_heading.start()] if recommendation_heading else str(page_text)


def _extract_century21_property_type(page_text: str) -> str | None:
    """Read the property-type badge in Century 21's listing summary."""
    text = re.sub(r"\s+", " ", str(page_text))
    lines = _clean_lines(_normalize_section_lines(page_text))
    listed_by_index = next(
        (index for index, line in enumerate(lines) if _normalize_heading(line).startswith("listed by")),
        None,
    )
    if listed_by_index is None:
        return None
    labels = {
        "single family": "Single Family",
        "single family home": "Single Family Home",
        "townhouse": "Townhouse",
        "townhome": "Townhome",
        "multi family": "Multi-family",
        "condo": "Condo",
        "condominium": "Condominium",
        "land": "Land",
        "lot land": "Lot/Land",
        "manufactured": "Manufactured",
        "manufactured home": "Manufactured Home",
        "mobile manufactured": "Mobile / Manufactured",
        "mobile manufactured home": "Mobile / Manufactured",
        "mobile home": "Mobile Home",
        "apartment": "Apartment",
        "farm": "Farm",
        "commercial": "Commercial",
        "duplex": "Duplex",
        "triplex": "Triplex",
        "quadruplex": "Quadruplex",
    }
    # The property badge sits immediately before the agent attribution, with
    # the address, price, and feature badges in this same short block.
    for line in reversed(lines[max(0, listed_by_index - 18):listed_by_index]):
        label = labels.get(_normalize_heading(line))
        if label:
            return label

    # Some Century 21 pages render the summary badges in one text node, such
    # as "3,360 sq. ft. Multi-family Pending", rather than one line per badge.
    listed_by_match = re.search(r"(?i)\blisted\s+by\b", text)
    if listed_by_match:
        summary = text[max(0, listed_by_match.start() - 1800):listed_by_match.start()]
        type_patterns = (
            (r"\bsingle[- ]family(?:\s+(?:home|residence))?\b", "Single Family"),
            (r"\btown(?:house|home)\b", "Townhouse"),
            (r"\bmulti[- ]?family\b", "Multi-family"),
            (r"\bcondominium\b", "Condominium"),
            (r"\bcondo\b", "Condo"),
            (r"\blot\s*/\s*land\b", "Lot/Land"),
            (r"\bland\b", "Land"),
            (r"\bmobile\s*/\s*manufactured\b", "Mobile / Manufactured"),
            (r"\bmanufactured(?:\s+home)?\b", "Manufactured Home"),
            (r"\bmobile\s+home\b", "Mobile Home"),
            (r"\bapartment\b", "Apartment"),
            (r"\bfarm\b", "Farm"),
            (r"\bcommercial\b", "Commercial"),
            (r"\bduplex\b", "Duplex"),
            (r"\btriplex\b", "Triplex"),
            (r"\bquadruplex\b", "Quadruplex"),
        )
        matches = [
            (match.start(), label)
            for pattern, label in type_patterns
            for match in re.finditer(pattern, summary, flags=re.I)
        ]
        if matches:
            return max(matches, key=lambda item: item[0])[1]
    return None


def _strip_artist_heading_from_description(description: str | None) -> str | None:
    if not description:
        return description
    lines = _clean_lines(description)
    if len(lines) < 2:
        return description
    first = lines[0]
    second = lines[1]
    if _is_artist_heading_line(first) and not _line_has_material_evidence(_normalize_text(second)):
        return "\n".join(lines[1:]).strip()
    if len(lines) >= 3 and _looks_like_artist_name_line(first) and _looks_like_artist_life_dates_line(second):
        return "\n".join(lines[2:]).strip()
    return description


def _is_artist_heading_line(line: str) -> bool:
    return bool(re.search(r"(?i)\((?:born|b\.)?\s*\d{4}(?:\s*-\s*(?:\d{4})?)?\)", line))


def _looks_like_artist_name_line(line: str) -> bool:
    normalized = _normalize_text(line)
    if _looks_like_non_artist_ui_text(line):
        return False
    if len(normalized.split()) > 8:
        return False
    if re.search(r"(?i)\blot\b|sold for|estimate|auction|prints", normalized):
        return False
    return bool(re.match(r"^[^\W\d_][^\d_]+$", normalized, flags=re.UNICODE))


def _looks_like_non_artist_ui_text(line: str) -> bool:
    normalized = _normalize_text(line)
    if not normalized:
        return True
    return bool(
        normalized.startswith(("follow ", "share ", "previous lot", "next lot", "ask about this lot", "own a similar item"))
        or " vivienne westwood" in normalized and normalized.startswith("follow")
    )


def _looks_like_artist_life_dates_line(line: str) -> bool:
    return bool(re.fullmatch(r"(?i)\(?\s*(?:born|b\.)?\s*\d{4}(?:\s*-\s*(?:\d{4})?)?\s*\)?", line.strip()))


def _line_has_material_evidence(normalized_line: str) -> bool:
    has_medium = re.search(r"\b(etching|screenprint|lithograph|woodcut|oil|acrylic|watercolor|bronze|ink|pencil|pastel|drypoint|engraving)\b", normalized_line)
    has_support = re.search(r"\b(paper|canvas|wove|laid|panel|board|linen|colors|colour|watermark|sheet|plate)\b", normalized_line)
    return bool(has_medium and has_support)


def _extract_structured_json(raw_html: str) -> list:
    decoder = json.JSONDecoder()
    items = []
    for match in re.finditer(r"(?is)<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", raw_html):
        try:
            parsed = json.loads(html.unescape(match.group(1)).strip())
        except json.JSONDecodeError:
            continue
        items.extend(_flatten_jsonld(parsed))
    for match in re.finditer(r'\{"@context"\s*:\s*"https://schema\.org/?".*?"@type"\s*:\s*"Product"', raw_html):
        try:
            product, _ = decoder.raw_decode(html.unescape(raw_html[match.start():]))
        except json.JSONDecodeError:
            continue
        items.extend(_flatten_jsonld(product))
    return items


def _flatten_jsonld(value) -> list:
    if isinstance(value, list):
        flattened = []
        for item in value:
            flattened.extend(_flatten_jsonld(item))
        return flattened
    if not isinstance(value, dict):
        return []
    graph = value.get("@graph")
    if isinstance(graph, list):
        return [value] + _flatten_jsonld(graph)
    return [value]


def _first_structured_item(items: list, item_type: str) -> dict | None:
    for item in items:
        types = item.get("@type")
        if types == item_type or (isinstance(types, list) and item_type in types):
            return item
    return None


def _extract_title(raw_html: str) -> str | None:
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw_html)
    if not match:
        return None
    return html.unescape(re.sub(r"\s+", " ", match.group(1))).strip()


def _extract_century21_visible_title(raw_html: str, page_text: str, url: str) -> str | None:
    """Return the visible property-address heading, not Century 21's SEO title."""
    parts = [part for part in urlparse(url).path.split("/") if part]
    slug = parts[-2].split("--", 1)[0] if len(parts) >= 2 else ""
    slug_tokens = [token for token in slug.lower().split("-") if token]
    street_suffixes = {
        "aly", "ave", "blvd", "cir", "ct", "dr", "expy", "hwy", "ln",
        "pkwy", "pl", "rd", "sq", "st", "ter", "trl", "vw", "way",
    }
    anchor_tokens = slug_tokens[:-1] if slug_tokens and slug_tokens[-1] in street_suffixes else slug_tokens
    anchor = _normalize_compact_text(" ".join(anchor_tokens))

    def is_listing_heading(candidate: str) -> bool:
        normalized = _normalize_compact_text(candidate)
        if not normalized or "trusted home listing" in normalized or "century 21" in normalized:
            return False
        return bool(anchor and anchor in normalized)

    for match in re.finditer(r"(?is)<h1\b([^>]*)>(.*?)</h1>", raw_html):
        attributes = match.group(1)
        candidate = re.sub(r"\s+", " ", _html_to_text(match.group(2))).strip()
        class_match = re.search(r"(?i)\bclass\s*=\s*([\"'])(.*?)\1", attributes)
        classes = set((class_match.group(2) if class_match else "").lower().split())
        title_match = re.search(r"(?i)\btitle\s*=\s*([\"'])(.*?)\1", attributes)
        attribute_title = html.unescape(title_match.group(2)).strip() if title_match else None
        if "title" in classes:
            explicit_title = candidate or attribute_title
            if explicit_title and "trusted home listing" not in _normalize_compact_text(explicit_title):
                return explicit_title
        if is_listing_heading(candidate):
            return candidate

    # Fallback for rendered snapshots where heading tags are unavailable but
    # the visible address remains on its own line.
    for line in _clean_lines(page_text):
        candidate = re.sub(r"\s+", " ", line).strip()
        if is_listing_heading(candidate) and re.search(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b", candidate, flags=re.I):
            return candidate
    return None


def _html_to_text(raw_html: str) -> str:
    without_scripts = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_html)
    with_line_breaks = re.sub(r"(?is)<\s*(br|/p|/div|/li|/section|/article|/h[1-6]|tr)\b[^>]*>", "\n", without_scripts)
    with_line_breaks = re.sub(r"(?is)<\s*(p|div|li|section|article|h[1-6]|th|td)\b[^>]*>", "\n", with_line_breaks)
    without_tags = re.sub(r"(?s)<[^>]+>", " ", with_line_breaks)
    return html.unescape(without_tags)


def _value_candidates(value) -> list[str]:
    text = str(value).strip()
    candidates = [_normalize_text(text)]
    candidates.extend(_normalize_text(variant) for variant in _date_candidates(text))
    number = _to_decimal(value)
    if number is not None:
        as_float = float(number)
        try:
            candidates.extend(
                [
                    _normalize_text(f"{as_float:g}"),
                    _normalize_text(f"{as_float:,.0f}"),
                    _normalize_text(f"{as_float:,.2f}"),
                ]
            )
        except ValueError:
            pass
    return list(dict.fromkeys(candidates))


def _values_equal(actual, expected) -> bool:
    actual_number = _to_decimal(actual)
    expected_number = _to_decimal(expected)
    if actual_number is not None and expected_number is not None:
        return actual_number == expected_number
    actual_years = _extract_artwork_creation_years(str(actual))
    expected_years = _extract_artwork_creation_years(str(expected))
    if actual_years and expected_years:
        return actual_years == expected_years
    return _normalize_text(str(actual)) == _normalize_text(str(expected))


def _mapped_values_match(column_name: str, actual, expected) -> bool:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column == "last_updated":
        return _normalize_last_updated(actual) == _normalize_last_updated(expected)
    if source_column in {"lot_number"}:
        return _normalize_lot_number(actual) == _normalize_lot_number(expected)
    if source_column in {"sale_date"}:
        return _normalize_date(actual) == _normalize_date(expected)
    if source_column in {"currency"}:
        return _normalize_currency(actual) == _normalize_currency(expected)
    if source_column == "property_type":
        return _normalize_property_type(actual) == _normalize_property_type(expected)
    if source_column in {"lot_size_units", "listing_area_units"}:
        return _normalize_area_unit(actual) == _normalize_area_unit(expected)
    if source_column == "lot_size":
        actual_area = _normalize_area_measurement(actual)
        expected_area = _normalize_area_measurement(expected)
        return bool(actual_area and expected_area and actual_area == expected_area)
    if source_column in {"signed", "dated", "titled"}:
        return _normalize_yes_no(actual) == _normalize_yes_no(expected)
    if source_column == "material":
        actual_text = _normalize_compact_text(actual)
        expected_text = _normalize_compact_text(expected)
        return bool(actual_text and expected_text and (actual_text in expected_text or expected_text in actual_text))
    if source_column in {"auction_title", "artwork_title", "artist_name", "auction_house", "location", "unit"}:
        return _normalize_compact_text(actual) == _normalize_compact_text(expected)
    if source_column == "medium" and _medium_matches(actual, expected):
        return True
    if source_column in {"length", "width", "height"}:
        return _values_equal(actual, expected)
    if column_name == "description_block":
        actual_text = _normalize_description_text(str(actual))
        expected_text = _normalize_description_text(str(expected))
        return bool(actual_text and expected_text and (actual_text in expected_text or expected_text in actual_text))
    return _values_equal(actual, expected)


def _normalize_property_type(value) -> str:
    normalized = _normalize_compact_text(value)
    aliases = {
        "sfr": "single family",
        "single family residence": "single family",
        "single family home": "single family",
        "mfr": "multi family",
        "multifamily": "multi family",
        "multi family residence": "multi family",
        "townhome": "townhouse",
        "condominium": "condo",
        "mfd": "manufactured home",
        "mobile manufactured": "manufactured home",
        "mobile manufactured home": "manufactured home",
        "mobile home": "manufactured home",
        "manufactured": "manufactured home",
    }
    return aliases.get(normalized, normalized)


def _normalize_area_unit(value) -> str:
    normalized = _normalize_compact_text(value)
    if normalized in {"sq ft", "sqft", "square foot", "square feet", "sf"}:
        return "sq ft"
    if normalized in {"acre", "acres", "ac"}:
        return "acres"
    return normalized


def _normalize_area_measurement(value) -> tuple[Decimal, str] | None:
    match = re.fullmatch(
        r"\s*([\d,]+(?:\.\d+)?)\s*(sq\.?\s*ft\.?|sqft|square\s+(?:foot|feet)|sf|acres?|ac)\s*",
        str(value),
        flags=re.I,
    )
    if not match:
        return None
    number = _to_decimal(match.group(1))
    return (number, _normalize_area_unit(match.group(2))) if number is not None else None


def _default_listing_area_unit_without_area(column_name, actual, source_fields, record_values=None) -> bool:
    """Ignore a default sq-ft unit when neither side contains an area value."""
    if FIELD_SOURCE_ALIASES.get(column_name, column_name) != "listing_area_units":
        return False
    if _normalize_area_unit(actual) != "sq ft":
        return False
    if source_fields.get("listing_area") not in (None, "") or source_fields.get("listing_area_units") not in (None, ""):
        return False
    values = record_values or {}
    json_areas = [values.get(key) for key in ("listing_area", "listingarea") if key in values]
    return not any(not _is_empty(value) and not _numeric_zero(value) for value in json_areas)


def _zero_lot_size_is_unlisted(column_name, actual, page_text, source_fields, source_url, record_values=None) -> bool:
    """Treat scraper default zero lot-size values as empty when C21 lists no lot size."""
    if not _is_century21_url(source_url or ""):
        return False
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column == "lot_size":
        is_zero_lot_size = bool(re.fullmatch(r"\s*0(?:\.0+)?\s*(?:acres?|ac)\s*", str(actual), flags=re.I))
    elif source_column == "lot_size_value":
        units = (record_values or {}).get("lot_size_units")
        is_zero_lot_size = _to_decimal(actual) == 0 and _normalize_compact_text(units or "") in {"acre", "acres", "ac"}
    elif source_column == "lot_size_units":
        values = record_values or {}
        is_zero_lot_size = (
            _normalize_compact_text(actual or "") in {"acre", "acres", "ac"}
            and _to_decimal(values.get("lot_size_value")) == 0
        )
    else:
        return False
    if not is_zero_lot_size:
        return False
    if source_fields.get("lot_size") not in (None, "") or source_fields.get("lot_size_evidence"):
        return False
    if re.search(r"(?i)\b(?:lot\s*size|lot\s*area)\b", str(page_text)):
        return False
    return True


def _normalize_last_updated(value) -> str:
    text = str(value).strip()
    for date_format in (
        "%B %d, %Y, %I:%M %p",
        "%B %d, %Y %I:%M %p",
        "%b %d, %Y, %I:%M %p",
        "%b %d, %Y %I:%M %p",
    ):
        try:
            return datetime.strptime(text, date_format).isoformat()
        except ValueError:
            pass
    return _normalize_compact_text(text)


def _compare_source_value(column_name: str, actual, expected, source_fields: dict, page_text: str, source_url: str | None = None) -> SourceComparison:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    source_evidence = _source_evidence_for(column_name, expected, source_fields)
    if _mapped_values_match(column_name, actual, expected):
        return SourceComparison(
            "PASS",
            _exact_match_method(column_name, actual, expected),
            "HIGH",
            expected,
            source_evidence,
            f"{column_name} is supported by field-specific source evidence.",
        )

    if source_column in {"length", "width", "height"}:
        dimension_result = _compare_dimension_candidates(column_name, actual, source_fields)
        if dimension_result:
            return dimension_result

    if source_column in {
        "auction_title", "artwork_title", "material", "description_block",
        "provenance", "listing_office_name", "agent_name", "mls_source",
    }:
        text_result = _compare_text_support(column_name, actual, expected, source_fields, page_text)
        if text_result:
            return text_result

    if source_column not in {"signed", "dated", "titled"}:
        contextual_result = _contextual_source_support(column_name, actual, page_text, source_fields, source_url)
        if contextual_result:
            return contextual_result

    if source_column in {"artist_name", "auction_title", "auction_house", "location", "unit"}:
        fuzzy = _fuzzy_text_comparison(column_name, actual, expected, source_evidence)
        if fuzzy:
            return fuzzy

    if source_column in {"signed", "dated", "titled"}:
        return SourceComparison(
            "FAIL",
            "SOURCE_CONTRADICTION",
            "HIGH",
            expected,
            source_evidence,
            f"{column_name} is contradicted by explicit lot-page evidence.",
        )

    return SourceComparison(
        "FAIL",
        _exact_match_method(column_name, actual, expected),
        "HIGH",
        expected,
        source_evidence,
        (
        f"{column_name} does not match the listing's Property description section."
            if source_column == "description_block" and not _is_century21_url(source_url or "")
            else f"{column_name} does not match the listing's About this home section."
            if source_column == "description_block"
            else f"{column_name} is contradicted by the value mapped from the exact source lot page."
        ),
    )


def _compare_text_support(column_name: str, actual, expected, source_fields: dict, page_text: str) -> SourceComparison | None:
    actual_text = _normalize_compact_text(actual)
    expected_text = _normalize_compact_text(expected)
    if not actual_text or not expected_text:
        return None
    source_evidence = _source_evidence_for(column_name, expected, source_fields)
    if FIELD_SOURCE_ALIASES.get(column_name, column_name) == "description_block":
        support_text = expected_text
    else:
        support_text = _normalize_compact_text(
            " ".join(
                str(value)
                for value in [source_fields.get("description_block"), source_fields.get("search_text"), page_text]
                if value
            )
        )
    if expected_text in actual_text:
        extra_text = _normalized_difference(actual_text, expected_text)
        if not extra_text or _additional_text_supported(extra_text, support_text):
            return SourceComparison(
                "PASS",
                _semantic_text_method(column_name),
                "HIGH",
                expected,
                source_evidence,
                f"The source {column_name} is contained in the database value, and the additional database information is supported by the lot page.",
            )
        return SourceComparison(
            "FAIL",
            f"{_semantic_text_method(column_name)}_REQUIRES_SUPPORT",
            "HIGH",
            expected,
            source_evidence,
            f"The source {column_name} is contained in the database value, but the additional database information is not supported by the loaded lot page.",
        )
    if actual_text in expected_text:
        return SourceComparison(
            "PASS",
            _semantic_text_method(column_name),
            "HIGH",
            expected,
            source_evidence,
            f"The database {column_name} contains the core source information; extra source catalogue text is not treated as a contradiction.",
        )
    if _catalogue_aware_title_match(actual_text, expected_text, support_text):
        return SourceComparison(
            "PASS",
            "SUPPORTED_CATALOGUE_MATCH",
            "HIGH",
            expected,
            source_evidence,
            f"The database {column_name} is supported by catalogue or edition evidence on the lot page.",
        )
    return None


def _fuzzy_text_comparison(column_name: str, actual, expected, source_evidence) -> SourceComparison | None:
    actual_text = _normalize_compact_text(actual)
    expected_text = _normalize_compact_text(expected)
    if not actual_text or not expected_text:
        return None
    if _strip_accents(actual_text) == _strip_accents(expected_text):
        return SourceComparison(
            "PASS",
            "UNICODE_NORMALIZED_MATCH",
            "HIGH",
            expected,
            source_evidence,
            f"{column_name} differs only by accent or Unicode normalization.",
        )
    distance = _levenshtein_distance(actual_text, expected_text)
    max_len = max(len(actual_text), len(expected_text))
    if max_len and distance / max_len <= 0.08:
        return SourceComparison(
            "FAIL",
            "FUZZY_TEXT_MATCH",
            "HIGH",
            expected,
            source_evidence,
            f"{column_name} appears to contain a spelling or mapping error compared with the exact lot page.",
        )
    return None


def _compare_dimension_candidates(column_name: str, actual, source_fields: dict) -> SourceComparison | None:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    values = source_fields.get(f"{source_column}_values") or []
    for value in values:
        if _values_equal(actual, value):
            return SourceComparison(
                "PASS",
                "DIMENSION_CANDIDATE_MATCH",
                "HIGH",
                value,
                source_fields.get("dimension_evidence") or value,
                f"{column_name} is present in one of the dimension values listed on the exact lot page.",
            )
    return None


def _source_evidence_for(column_name: str, expected, source_fields: dict):
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column == "price":
        return source_fields.get("price_evidence") or expected
    if source_column == "price_per_sqft":
        return source_fields.get("price_per_sqft_evidence") or expected
    if source_column == "availability_text":
        return source_fields.get("availability_text_evidence") or expected
    if source_column == "mls_number":
        return source_fields.get("mls_number_evidence") or expected
    if source_column == "photo_count":
        return source_fields.get("photo_count_evidence") or expected
    if source_column in {"listing_office_name", "agent_name", "mls_source"}:
        return source_fields.get(f"{source_column}_evidence") or expected
    if source_column in {"lot_size", "lot_size_value", "lot_size_units"}:
        return source_fields.get("lot_size_evidence") or expected
    if source_column in {"listing_area", "listing_area_units"}:
        return source_fields.get("listing_area_evidence") or expected
    if source_column in {"sold_price", "low_estimate", "high_estimate", "hammer_price"}:
        return source_fields.get(f"{source_column}_evidence") or expected
    if source_column in {"artwork_title", "item_count"}:
        return source_fields.get("artwork_title_evidence") or expected
    if source_column in {"material", "description_block", "signed", "dated", "titled", "creation_year_start", "creation_year_end"}:
        return source_fields.get("description_block") or expected
    if source_column == "provenance":
        return source_fields.get("provenance_evidence") or expected
    if source_column in {"length", "width", "height"}:
        return source_fields.get("dimension_evidence") or expected
    return expected


def _website_report_value(column_name: str, value, source_fields: dict):
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column == "price":
        return source_fields.get("price_display_value") or value
    if source_column == "price_per_sqft":
        return source_fields.get("price_per_sqft_display") or value
    if column_name == "lotsize":
        return source_fields.get("lot_size_value") if source_fields.get("lot_size_value") is not None else value
    if column_name == "lotsizeunits":
        return source_fields.get("lot_size_units") or value
    return value


def _semantic_text_method(column_name: str) -> str:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    return "SEMANTIC_MATCH" if source_column == "provenance" else "CONTAINMENT_MATCH"


def _exact_match_method(column_name: str, actual, expected) -> str:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if _to_decimal(actual) is not None and _to_decimal(expected) is not None:
        return "NUMERIC_MATCH"
    if source_column in {"signed", "dated", "titled"}:
        return "BOOLEAN_EVIDENCE_MATCH"
    if source_column in {"sale_date", "creation_year_start", "creation_year_end"}:
        return "DATE_YEAR_MATCH"
    return "FIELD_SPECIFIC_MATCH"


def _normalized_difference(container: str, contained: str) -> str:
    return re.sub(r"\s+", " ", container.replace(contained, " ")).strip()


def _additional_text_supported(extra_text: str, support_text: str) -> bool:
    if not extra_text:
        return True
    compact_extra = _normalize_compact_text(extra_text)
    if compact_extra in support_text:
        return True
    tokens = [token for token in compact_extra.split() if token not in {"the", "a", "an", "of", "and"}]
    if not tokens:
        return True
    return all(token in support_text for token in tokens)


def _catalogue_aware_title_match(actual_text: str, expected_text: str, support_text: str) -> bool:
    actual_core = re.sub(r"\b\d{1,4}\b$", "", actual_text).strip()
    expected_core = re.sub(r"\b\d{1,4}\b$", "", expected_text).strip()
    if actual_core and expected_core and (actual_core in expected_core or expected_core in actual_core):
        return True
    actual_without_parenthetical = re.sub(r"\s*\b(?:mourlot|harris|delteil|bartsch|hollstein|hind|ash|fletcher)\s+\d+[a-z-]*\b", "", actual_text).strip()
    expected_without_parenthetical = re.sub(r"\s*\b(?:mourlot|harris|delteil|bartsch|hollstein|hind|ash|fletcher)\s+\d+[a-z-]*\b", "", expected_text).strip()
    if actual_without_parenthetical and expected_without_parenthetical and actual_without_parenthetical == expected_without_parenthetical:
        extra = _normalized_difference(actual_text, actual_without_parenthetical)
        return _additional_text_supported(extra, support_text)
    return False


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(char for char in normalized if not unicodedata.combining(char))
    replacements = {
        "á": "a", "à": "a", "â": "a", "ä": "a", "ã": "a",
        "é": "e", "è": "e", "ê": "e", "ë": "e",
        "í": "i", "ì": "i", "î": "i", "ï": "i",
        "ó": "o", "ò": "o", "ô": "o", "ö": "o", "õ": "o",
        "ú": "u", "ù": "u", "û": "u", "ü": "u",
        "ñ": "n", "ç": "c",
    }
    return "".join(replacements.get(char, char) for char in value)


def _levenshtein_distance(left: str, right: str) -> int:
    if left == right:
        return 0
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_char in enumerate(right, start=1):
            insert_cost = current[right_index - 1] + 1
            delete_cost = previous[right_index] + 1
            replace_cost = previous[right_index - 1] + (left_char != right_char)
            current.append(min(insert_cost, delete_cost, replace_cost))
        previous = current
    return previous[-1]


def _normalize_text(value: str) -> str:
    normalized = html.unescape(str(value)).lower()
    normalized = normalized.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    normalized = re.sub(r"[\s\xa0]+", " ", normalized)
    normalized = normalized.replace("\u2019", "'").replace("\u2018", "'")
    normalized = normalized.replace("\u201c", '"').replace("\u201d", '"')
    normalized = normalized.replace("circa ", "c. ")
    return normalized.strip()


def _is_empty(value) -> bool:
    return value is None or str(value).strip() == ""


def _numeric_zero(value) -> bool:
    """Return true only for numeric zero values, not booleans or blank values."""
    if isinstance(value, bool) or _is_empty(value):
        return False
    number = _to_decimal(value)
    return number == 0 if number is not None else False


def _extract_meta_fields(raw_html: str) -> dict:
    fields = {}
    for match in re.finditer(r"(?is)<meta\s+([^>]+)>", raw_html):
        attrs = dict(re.findall(r"([a-zA-Z_:.-]+)\s*=\s*[\"'](.*?)[\"']", match.group(1)))
        key = attrs.get("property") or attrs.get("name")
        content = attrs.get("content")
        if not key or not content:
            continue
        normalized_key = key.lower()
        if normalized_key in {"og:title", "twitter:title"}:
            fields["title"] = html.unescape(content).strip()
        elif normalized_key in {"description", "og:description", "twitter:description"}:
            fields["description"] = html.unescape(content).strip()
    return fields


def _extract_labeled_fields(page_text: str) -> dict:
    normalized = re.sub(r"[\r\n\t]+", "\n", page_text)
    normalized = re.sub(r"[ ]{2,}", " ", normalized)
    fields = {}
    for column, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            pattern = rf"(?im)(?:^|\n)\s*{re.escape(alias)}\s*[:\-]\s*(.+?)(?=\n\s*[A-Z][A-Za-z /().-]{{1,35}}\s*[:\-]|\n{{2,}}|$)"
            match = re.search(pattern, normalized)
            if match:
                fields[column] = match.group(1).strip()
                break
    # Coldwell Banker renders this label and its date on separate lines in the
    # page body, while other listing sites put the value after the colon.
    last_updated = re.search(
        r"^\s*last\s+updated\s*:\s*([^\r\n]+)|"
        r"^\s*last\s+updated\s*:?\s*(?:\r?\n\s*)+([^\r\n]+)",
        normalized,
        flags=re.I | re.M,
    )
    if last_updated:
        fields["last_updated"] = (last_updated.group(1) or last_updated.group(2)).strip()
    estimate_match = re.search(r"(?i)\bestimate\s*[:\-]?\s*(?:[A-Z]{3}|[$\u00a3\u20ac])?\s*([\d,]+(?:\.\d+)?)\s*(?:-|to|\u2013|\u2014)\s*(?:[A-Z]{3}|[$\u00a3\u20ac])?\s*([\d,]+(?:\.\d+)?)", page_text)
    if estimate_match:
        fields.setdefault("low_estimate", estimate_match.group(1))
        fields.setdefault("high_estimate", estimate_match.group(2))
    return fields


def _extract_field_sections(page_text: str) -> dict:
    fields = {}
    all_section_text = []
    for field, aliases in FIELD_SECTION_ALIASES.items():
        section = _extract_heading_section(page_text, aliases)
        if not section:
            continue
        value = _strip_section_heading(section, aliases)
        if value:
            fields[f"{field}_value"] = value
            fields[f"{field}_evidence"] = section
            all_section_text.append(section)
    if all_section_text:
        fields["all_section_text"] = "\n\n".join(all_section_text)
    return fields


def _extract_heading_section(page_text: str, heading_aliases: tuple[str, ...]) -> str | None:
    lines = _clean_lines(_normalize_section_lines(page_text))
    for index, line in enumerate(lines):
        if not _line_is_heading(line, heading_aliases):
            continue
        section_lines = [line]
        for next_line in lines[index + 1:]:
            if _line_is_any_footnote_heading(next_line):
                break
            section_lines.append(next_line)
        if len(section_lines) > 1:
            return "\n".join(section_lines).strip()
    return None


def _normalize_section_lines(page_text: str) -> str:
    text = html.unescape(str(page_text))
    text = text.replace("\u00a0", " ")
    text = re.sub(r"(?i)\b(footnotes?|provenance|literature|exhibited|exhibitions|condition report|saleroom notices)\s*:", r"\n\1\n", text)
    text = re.sub(r"(?i)(?<!\n)\b(footnotes?|provenance|literature|exhibited|exhibitions|condition report|saleroom notices)\b(?!\n)", r"\n\1\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text


def _strip_section_heading(section: str, heading_aliases: tuple[str, ...]) -> str:
    lines = _clean_lines(section)
    while lines and (_line_is_heading(lines[0], heading_aliases) or _line_is_heading(lines[0], ("footnotes", "footnote"))):
        lines.pop(0)
    return "\n".join(lines).strip()


def _line_is_any_footnote_heading(line: str) -> bool:
    normalized = _normalize_heading(line)
    return normalized in FOOTNOTE_SECTION_HEADINGS


def _line_is_heading(line: str, heading_aliases: tuple[str, ...]) -> bool:
    normalized = _normalize_heading(line)
    return normalized in {_normalize_heading(alias) for alias in heading_aliases}


def _normalize_heading(value: str) -> str:
    normalized = _normalize_text(value)
    normalized = re.sub(r"[:\s]+$", "", normalized)
    return normalized


def _extract_lot_number(url: str, page_text: str, labeled: dict) -> str | None:
    url_match = re.search(r"(?:/lot/|[?&]lot=)([A-Z0-9.-]+)", url, flags=re.I)
    if url_match:
        return f"Lot {url_match.group(1)}"
    labeled_lot = labeled.get("lot_number")
    if labeled_lot and re.search(r"\d", labeled_lot):
        return labeled_lot
    text_match = re.search(r"(?im)(?:^|\n)\s*lot\s*(?:no\.?|number)?\s*[:#-]?\s*([A-Z0-9.-]+)\s*(?:\n|$)", page_text)
    if text_match:
        return f"Lot {text_match.group(1)}"
    return None


def _extract_seller(product: dict):
    seller = product.get("seller") or product.get("brand") or product.get("manufacturer")
    if isinstance(seller, dict):
        return seller.get("name")
    return seller


def _nested_get(value: dict, path: tuple[str, ...]):
    current = value
    for key in path:
        if isinstance(current, list):
            current = current[0] if current else None
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _first_present(*values):
    for value in values:
        if value not in (None, ""):
            return value
    return None


def _to_decimal(value) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = re.sub(r"(?i)\b(?:usd|eur|gbp|cad|aud|chf|hkd)\b", "", text)
    text = re.sub(r"[$\u00a3\u20ac,]", "", text).strip()
    fraction_match = re.fullmatch(r"(-?\d+)\s+(\d+)/(\d+)", text)
    if fraction_match:
        whole, numerator, denominator = fraction_match.groups()
        try:
            return Decimal(whole) + (Decimal(numerator) / Decimal(denominator))
        except (InvalidOperation, ZeroDivisionError):
            return None
    text = re.sub(r"\s", "", text)
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _extract_sale_id(url: str) -> str | None:
    match = re.search(r"/auction/([A-Z0-9.-]+)(?:/|$)", url, flags=re.I)
    return match.group(1) if match else None


def _extract_auction_house(url: str, page_text: str) -> str | None:
    host = urlparse(url).netloc.lower()
    if "bonhams" in host or "bonhams" in _normalize_text(page_text):
        return "Bonhams"
    return None


def _extract_auction_title(page_text: str) -> str | None:
    for line in _clean_lines(page_text):
        normalized = _normalize_text(line)
        if normalized in {"prints & multiples", "prints and multiples"}:
            return line
        if normalized.startswith(("prints & multiples x ", "prints and multiples x ")):
            return re.split(r"\s+x\s+", line, maxsplit=1, flags=re.I)[0].strip()
    return None


def _extract_sale_date(page_text: str) -> str | None:
    patterns = [
        r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
        r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},\s+\d{4})\b",
        r"\b(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})\b",
        r"\b(\d{4}-\d{2}-\d{2})\b",
    ]
    date_pattern = re.compile("|".join(f"(?:{pattern})" for pattern in patterns), flags=re.I)
    lines = _clean_lines(page_text)
    for index, line in enumerate(lines):
        if not re.search(r"\b(?:sale date|auction date|date of sale|sale takes place|auction takes place)\b", line, flags=re.I):
            continue
        context = " ".join(lines[index : index + 3])
        match = date_pattern.search(context)
        if match:
            return match.group(1) or next((group for group in match.groups() if group), None)
    # Auction lot headers (Bonhams) show the sale without a label: a line holding only the date
    # and session time ("13 April 2026, 12:00 EDT"), then the sale location or the result. That
    # layout is sale context; a bare date anywhere else (creation, provenance) still is not.
    for index, line in enumerate(lines):
        header = SALE_SESSION_HEADER.fullmatch(line.strip())
        if not header:
            continue
        following = [candidate.strip() for candidate in lines[index + 1 : index + 4]]
        if any(_line_location(candidate) or SALE_RESULT_LINE.match(candidate) for candidate in following):
            return header.group("date")
    return None


SALE_SESSION_HEADER = re.compile(
    r"(?P<date>\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})"
    r",?\s+\d{1,2}:\d{2}(?:\s*[ap]\.?m\.?)?(?:\s+[A-Z]{2,5})?",
    flags=re.I,
)
SALE_RESULT_LINE = re.compile(r"(?:sold for|estimate|starting bid|current bid)\b", flags=re.I)


def _extract_location(page_text: str) -> str | None:
    lines = _clean_lines(page_text)
    for index, line in enumerate(lines):
        if not _contains_sale_date(line):
            continue
        for candidate in lines[index + 1 : index + 4]:
            location = _line_location(candidate)
            if location:
                return location

    compact_text = re.sub(r"\s+", " ", page_text)
    location_pattern = "|".join(re.escape(location) for location in KNOWN_AUCTION_LOCATIONS)
    date_then_location = (
        r"\b\d{1,2}\s+"
        r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+\d{4}"
        r"(?:,\s*\d{1,2}:\d{2}\s*[A-Z]{2,4})?"
        rf"\s+({location_pattern})\b"
    )
    match = re.search(date_then_location, compact_text, flags=re.I)
    if match:
        return _canonical_location(match.group(1))
    return None


def _contains_sale_date(text: str) -> bool:
    return bool(
        re.search(
            r"\b\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4}\b",
            text,
            flags=re.I,
        )
        or re.search(r"\b\d{4}-\d{2}-\d{2}\b", text)
    )


def _line_location(text: str) -> str | None:
    normalized = _normalize_text(text)
    for location in KNOWN_AUCTION_LOCATIONS:
        if normalized == _normalize_text(location):
            return location
    return None


def _canonical_location(text: str) -> str:
    normalized = _normalize_text(text)
    for location in KNOWN_AUCTION_LOCATIONS:
        if normalized == _normalize_text(location):
            return location
    return text.strip()


def _extract_currency(page_text: str) -> str | None:
    if re.search(r"\bUS\$|\bUSD\b", page_text, flags=re.I):
        return "USD"
    if re.search(r"\bGBP\b|\u00a3", page_text, flags=re.I):
        return "GBP"
    if re.search(r"\bEUR\b|\u20ac", page_text, flags=re.I):
        return "EUR"
    return None


def _extract_visible_price(page_text: str) -> Decimal | None:
    match = re.search(r"(?:US\$|\$)\s*([\d,]+(?:\.\d{1,2})?)", page_text, flags=re.I)
    return _to_decimal(match.group(1)) if match else None


def _extract_price_evidence(page_text: str, expected_price: Decimal) -> str | None:
    for match in re.finditer(r"(?:US\$|\$)\s*[\d,]+(?:\.\d{1,2})?", page_text, flags=re.I):
        if _to_decimal(match.group(0)) == expected_price:
            return match.group(0).replace(" ", "")
    return None


def _extract_square_feet_info(page_text: str) -> tuple[Decimal | None, str]:
    missing = re.search(r"(?:^|\s)(-+|—|–)\s*(?:sq\.?\s*ft\.?|sqft|square\s+feet)\b", page_text, flags=re.I)
    if missing:
        return None, f"Website square-footage field shows '{missing.group(1)} Sq Ft'."
    match = re.search(
        r"\b([\d,]+(?:\.\d+)?)\s*(?:sq\.?\s*ft\.?|sqft|square\s+feet)\b",
        page_text,
        flags=re.I,
    )
    if match:
        return _to_decimal(match.group(1)), f"Website explicitly shows {match.group(0).strip()}."
    return None, "No square-footage value is shown on the listing page."


def _extract_lot_size_info(page_text: str) -> dict:
    """Extract area only when it is explicitly labeled as the property's lot size."""
    unit_pattern = r"(?:sq\.?\s*ft\.?|sqft|square\s+(?:foot|feet)|acres?|ac)"
    patterns = (
        rf"\blot\s*(?:size|area)\b\s*[:\-]?\s*([\d,]+(?:\.\d+)?)\s*({unit_pattern})\b",
        rf"\b([\d,]+(?:\.\d+)?)\s*({unit_pattern})\s+lot\s*(?:size|area)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, page_text, flags=re.I)
        if not match:
            continue
        value = _to_decimal(match.group(1))
        if value is None:
            continue
        normalized_unit = _normalize_area_unit(match.group(2))
        units = "sq. ft." if normalized_unit == "sq ft" else "Acres" if normalized_unit == "acres" else match.group(2).strip()
        number_text = match.group(1).strip()
        return {
            "value": value,
            "units": units,
            "display": f"{number_text} {units}",
            "evidence": re.sub(r"\s+", " ", match.group(0)).strip(),
        }
    return {}


def _extract_explicit_price_per_sqft(page_text: str, product: dict) -> tuple[Decimal | None, str | None]:
    offers = product.get("offers") if isinstance(product.get("offers"), dict) else {}
    for container in (product, offers):
        for key in ("pricePerSquareFoot", "price_per_sqft", "pricePerSqFt"):
            value = container.get(key)
            if value is not None:
                amount = _to_decimal(value)
                if amount is not None:
                    return amount, f"Structured listing data explicitly gives {amount} per sq ft."

    patterns = (
        r"(?:price|cost)\s+per\s+(?:sq\.?\s*ft\.?|sqft|square\s+foot)\s*[:\-]?\s*\$?\s*([\d,]+(?:\.\d{1,2})?)",
        r"\$?\s*([\d,]+(?:\.\d{1,2})?)\s*(?:/|per\s+)(?:sq\.?\s*ft\.?|sqft|square\s+foot)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, page_text, flags=re.I)
        if match:
            amount = _to_decimal(match.group(1))
            if amount is not None:
                return amount, f"Website explicitly shows {match.group(0).strip()}."
    return None, None


def _extract_sold_price_fields(page_text: str) -> dict:
    patterns = [
        r"(?i)(sold\s+for\s+(?:[A-Z]{3}|US\$|HK\$|USD|[$\u00a3\u20ac])?\s*([\d,]+(?:\.\d+)?)(?:\s+inc\.?\s+premium)?)",
        r"(?i)(price\s+reali[sz]ed\s+(?:[A-Z]{3}|US\$|HK\$|USD|[$\u00a3\u20ac])?\s*([\d,]+(?:\.\d+)?))",
    ]
    for pattern in patterns:
        match = re.search(pattern, page_text)
        if match:
            return {"sold_price": match.group(2), "sold_price_evidence": match.group(1)}
    return {}


def _extract_artist_name(text: str, url: str | None = None) -> str | None:
    url_artist = _extract_artist_name_from_url(url)
    lines = _clean_lines(text)
    for index, line in enumerate(lines):
        if _looks_like_non_artist_ui_text(line):
            continue
        match = re.match(r"^([^\W\d_][^\d_]+?)\s*\((?:born|b\.|\d{4})", line, flags=re.UNICODE)
        if match and not _looks_like_non_artist_ui_text(match.group(1)):
            return _clean_artist_candidate(match.group(1))
        if index + 1 < len(lines) and _looks_like_artist_life_dates_line(lines[index + 1]):
            if _looks_like_artist_name_line(line):
                return _clean_artist_candidate(line)
    return url_artist


def _extract_artist_name_from_url(url: str | None) -> str | None:
    if not url:
        return None
    path = urlparse(url).path
    match = re.search(r"/lot/[^/]+/([^/]+)", path, flags=re.I)
    if not match:
        return None
    slug = match.group(1)
    slug = re.split(r"-(?:american|british|french|spanish|italian|german|dutch|new-zealand|chinese|japanese|born|b)-|\-\d{4}(?:-\d{4})?-", slug, maxsplit=1, flags=re.I)[0]
    words = [word for word in slug.split("-") if word and not word.isdigit()]
    if not words:
        return None
    return " ".join(word.capitalize() for word in words)


def _clean_artist_candidate(value: str) -> str:
    candidate = value.strip()
    if "/" in candidate:
        candidate = candidate.rsplit("/", 1)[-1].strip()
    return candidate


def _extract_artist_birth(text: str, artist_name: str | None = None, url: str | None = None) -> str | None:
    years = _extract_artist_life_years(text, artist_name, url)
    return years[0] if years else None


def _extract_artist_death(text: str, artist_name: str | None = None, url: str | None = None) -> str | None:
    years = _extract_artist_life_years(text, artist_name, url)
    return years[1] if years and years[1] else None


def _extract_artist_life_years(text: str, artist_name: str | None = None, url: str | None = None) -> tuple[str, str | None] | None:
    artist_name = artist_name or _extract_artist_name_from_url(url)
    artist_key = _normalize_compact_text(artist_name) if artist_name else ""
    lines = _clean_lines(text)
    for index, line in enumerate(lines):
        years = _life_years_from_text(line)
        if not years:
            continue
        line_key = _normalize_compact_text(_clean_artist_candidate(line))
        previous_key = _normalize_compact_text(_clean_artist_candidate(lines[index - 1])) if index else ""
        next_key = _normalize_compact_text(_clean_artist_candidate(lines[index + 1])) if index + 1 < len(lines) else ""
        if artist_key and (artist_key in line_key or line_key in artist_key or artist_key in previous_key or previous_key in artist_key or artist_key in next_key or next_key in artist_key):
            return years
        if not artist_key and re.search(r"(?i)\b(?:born|b\.)\b", line):
            return years
    return None


def _life_years_from_text(text: str) -> tuple[str, str | None] | None:
    match = re.search(
        r"(?i)\(\s*(?:[a-z][a-z .'-]+,\s*)?(?:born|b\.)?\s*(\d{4})\s*(?:[-\u2013\u2014]\s*(\d{4})?)?\s*\)",
        text,
    )
    if match:
        return match.group(1), match.group(2)
    return None


def _extract_artwork_title(text: str, product: dict, meta: dict, title: str | None, labeled: dict, url: str | None = None) -> tuple[str | None, str | None]:
    if labeled.get("artwork_title"):
        return labeled["artwork_title"], labeled["artwork_title"]
    meta_title = meta.get("title") or title
    if meta_title:
        bonhams_match = re.search(r"(?i)bonhams\s*:\s*[^;]+;\s*([^;|]+)", meta_title)
        if bonhams_match:
            candidate = bonhams_match.group(1).strip()
            return _strip_title_item_count(candidate), candidate
    lines = _clean_lines(text)
    for index, line in enumerate(lines[:-1]):
        if _life_years_from_text(line):
            candidate = re.sub(r"\s*,\s*\d{4}\b.*$", "", lines[index + 1]).strip()
            candidate = re.sub(r"\s*\([^)]*\)\s*$", "", candidate).strip()
            if candidate and not re.search(r"(?i)sold for|lot|auction|bonhams|follow", candidate):
                return _strip_title_item_count(candidate), candidate
        if index + 2 < len(lines) and _life_years_from_text(lines[index + 1]) and _looks_like_artist_name_line(line):
            candidate = re.sub(r"\s*,\s*\d{4}\b.*$", "", lines[index + 2]).strip()
            candidate = re.sub(r"\s*\([^)]*\)\s*$", "", candidate).strip()
            if candidate and not re.search(r"(?i)sold for|lot|auction|bonhams|follow", candidate):
                return _strip_title_item_count(candidate), candidate
    url_title = _extract_artwork_title_from_url(url)
    if url_title:
        return url_title, url_title
    product_name = product.get("name")
    if product_name and not re.search(r"\(\d{4}", product_name) and not _looks_like_non_artist_ui_text(product_name):
        return _strip_title_item_count(product_name), product_name
    if meta_title:
        parts = [part.strip() for part in re.split(r"\s+[|\u2013-]\s+", meta_title) if part.strip()]
        if parts:
            return _strip_title_item_count(parts[0]), parts[0]
    return None, None


def _extract_artwork_title_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = re.search(r"/lot/[^/]+/([^/]+)", urlparse(url).path, flags=re.I)
    if not match:
        return None
    slug = match.group(1)
    title_slug = re.sub(r"^.*?-\d{4}(?:-\d{4})?-", "", slug)
    title_slug = re.split(
        r"-(?:aquatint|etching|lithograph|screenprint|oil|bronze|watercolor|acrylic|gelatin|woodcut|engraving|signed|on|in)-",
        title_slug,
        maxsplit=1,
        flags=re.I,
    )[0]
    words = [word for word in title_slug.split("-") if word and not word.isdigit()]
    if not words:
        return None
    return " ".join(word.capitalize() for word in words)


def _strip_title_item_count(title: str | None) -> str | None:
    if not title:
        return title
    match = re.match(r"^(.*\D)\s+(\d{1,4})$", title.strip())
    return match.group(1).strip() if match else title.strip()


def _extract_item_count_from_title_evidence(evidence: str | None, artwork_title: str | None):
    if not evidence or not artwork_title:
        return None
    normalized_evidence = _normalize_compact_text(evidence)
    normalized_title = _normalize_compact_text(artwork_title)
    if not normalized_evidence.startswith(normalized_title):
        return None
    remainder = normalized_evidence[len(normalized_title):].strip()
    match = re.fullmatch(r"(\d{1,4})", remainder)
    return match.group(1) if match else None


def _extract_material(text: str) -> str | None:
    material_patterns = [
        r'(?i)\b(screenprint in colors on [^.,\n"]+)',
        r'(?i)\b(oil on [^.,\n"]+)',
        r'(?i)\b(acrylic on [^.,\n"]+)',
        r'(?i)\b(etchings? with [^.,\n"]+)',
        r'(?i)\b(etching [^.,\n"]*)',
        r'(?i)\b(lithograph [^.,\n"]*)',
    ]
    candidates = []
    for pattern in material_patterns:
        for match in re.finditer(pattern, text):
            candidates.append(match.group(1).strip())
    for candidate in candidates:
        if re.search(r"(?i)\b(paper|canvas|wove|laid|panel|board|linen)\b", candidate):
            return candidate
    if candidates:
        return candidates[-1]
    return None


def _extract_dimensions(text: str) -> dict:
    pattern = (
        r"(?i)\b(?:sheet|image|overall|size)?\s*"
        r"(\d+(?:\.\d+)?(?:\s+\d+/\d+)?)\s*x\s*"
        r"(\d+(?:\.\d+)?(?:\s+\d+/\d+)?)\s*"
        r"(?:x\s*(\d+(?:\.\d+)?(?:\s+\d+/\d+)?)\s*)?"
        r"(in|cm|mm)\b"
    )
    matches = list(re.finditer(pattern, text))
    if not matches:
        return {}
    height_values = []
    width_values = []
    length_values = []
    evidence = []
    unit = None
    for match in matches:
        height = _to_decimal(match.group(1))
        width = _to_decimal(match.group(2))
        length = _to_decimal(match.group(3))
        if height is None or width is None:
            continue
        height_values.append(height)
        width_values.append(width)
        if length is not None:
            length_values.append(length)
        unit = unit or match.group(4).lower()
        evidence.append(match.group(0).strip())
    if not height_values or not width_values:
        return {}
    return {
        "height": height_values[0],
        "width": width_values[0],
        "length": length_values[0] if length_values else None,
        "height_values": height_values,
        "width_values": width_values,
        "length_values": length_values,
        "unit": unit,
        "evidence": "\n".join(evidence),
    }


def _extract_evidence(field: str, normalized_text: str) -> str | None:
    if field == "signed":
        if re.search(r"\bunsigned\b", normalized_text):
            return "no"
        if re.search(r"\bsigned\b|\bsignature\b", normalized_text):
            return "yes"
    if field == "dated":
        if re.search(r"\bundated\b", normalized_text):
            return "no"
        if re.search(r"\bdated\b", normalized_text):
            return "yes"
    if field == "titled":
        if re.search(r"\buntitled\b", normalized_text):
            return None
        if re.search(r"\btitled\b|\btitle\b", normalized_text):
            return "yes"
    return None


def _missing_source_value_is_not_reportable(column_name: str, source_fields: dict) -> bool:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column == "hammer_price":
        return True
    if source_column in {"low_estimate", "high_estimate"} and source_fields.get("sold_price"):
        return True
    if source_column in {"signed", "dated", "titled"} and source_fields.get(source_column) in (None, ""):
        return True
    return False


def _normalize_lot_number(value) -> str:
    text = _normalize_text(str(value))
    match = re.search(r"\b(?:lot\s*)?([a-z0-9.-]+)\b", text)
    return match.group(1) if match else text


def _normalize_date(value) -> str | None:
    text = str(value).strip()
    text = re.sub(r"(?i)\bsept\b", "Sep", text)
    text = re.sub(r",\s*", ", ", text)
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    return match.group(1) if match else None


def _normalize_currency(value) -> str:
    text = _normalize_text(str(value))
    if text in {"usd", "us$", "$"} or "us$" in text:
        return "USD"
    if text in {"gbp", "\u00a3"} or "\u00a3" in text:
        return "GBP"
    if text in {"eur", "\u20ac"} or "\u20ac" in text:
        return "EUR"
    return text.upper()


def _normalize_yes_no(value) -> str:
    text = _normalize_text(str(value))
    if text in {"yes", "true", "1"}:
        return "yes"
    if text in {"no", "false", "0"}:
        return "no"
    if re.search(r"\bsigned\b|\bdated\b|\btitled\b", text):
        return "yes"
    return text


def _normalize_compact_text(value) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _normalize_text(str(value))).strip()


def _normalize_description_text(value) -> str:
    cleaned = _strip_artist_heading_from_description(str(value)) or ""
    return _normalize_compact_text(cleaned)


def _medium_matches(actual, expected) -> bool:
    actual_text = _normalize_text(str(actual))
    expected_text = _normalize_text(str(expected))
    if actual_text == expected_text:
        return True
    equivalents = MEDIUM_CATEGORY_EQUIVALENTS.get(actual_text, set())
    return expected_text in equivalents


def _empty_actual_is_not_failure(column_name: str, expected, source_fields: dict) -> bool:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column in OPTIONAL_STRING_SOURCE_COLUMNS:
        return True
    if source_column in NULL_NOT_FAILURE_COLUMNS:
        return True
    if source_column == "creation_year_start" and source_fields.get("creation_years"):
        years = source_fields["creation_years"]
        return years[0] == years[-1]
    if source_column == "hammer_price":
        return True
    return False


def _empty_actual_should_report_not_verifiable(column_name: str, expected) -> bool:
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    return source_column in {"edition", "hammer_price"}


def _clean_lines(text: str) -> list[str]:
    return [line.strip() for line in re.split(r"[\r\n]+", text) if line.strip()]


def _website_status(page_result: dict | None) -> str:
    if not page_result:
        return "WEBSITE_UNAVAILABLE"
    return page_result.get("error_type") or "WEBSITE_UNAVAILABLE"


def _website_fetch_severity_key(status: str) -> str:
    if status == "WEBSITE_RATE_LIMITED":
        return "source_verification_not_verifiable_info"
    return "source_verification_unreachable"


def _website_fetch_expected_value(status: str) -> str:
    if status == "WEBSITE_RATE_LIMITED":
        return "automated fetch allowed by source website"
    return "reachable source lot page"


def _website_fetch_message(table_name: str, column_name: str, status: str, error: str) -> str:
    if status == "WEBSITE_RATE_LIMITED":
        return f"{table_name}.{column_name} could not be fetched by automated source verification because the website rate-limited the request ({error}); the URL may still open normally in a browser."
    if status == "WEBSITE_ACCESS_RESTRICTED":
        return f"{table_name}.{column_name} could not be fetched by automated source verification because the website restricted automated access ({error}); the URL may still open normally in a browser."
    if status == "LISTING_UNAVAILABLE":
        return f"{table_name}.{column_name} opened an unavailable or removed listing page ({error}); its values require review instead of mismatch failures."
    return f"{table_name}.{column_name} could not be fetched for source verification: {error}"


def _make_source_issue(qa_run_id, rules, table, column, record_id, rule_id, rule_name, severity_key, status, actual, expected, message, comparison=None):
    if status == "NOT_VERIFIABLE":
        status = "FAIL"
        severity_key = "source_verification_mismatch"
    issue = make_issue(
        qa_run_id, rules, table, column, record_id, rule_id, rule_name,
        "SOURCE_VERIFICATION", severity_key, actual, expected, message,
    )
    issue.status = status
    source_evidence = comparison.source_evidence if comparison else expected
    source_value = comparison.source_value if comparison else expected
    issue.database_value = actual
    issue.source_value = source_value
    issue.source_evidence = source_evidence
    issue.source_text = None if _looks_like_missing_source_placeholder(source_evidence) else source_evidence
    issue.raw_source_text = issue.source_text
    issue.source_section = comparison.source_section if comparison and comparison.source_section else "exact_lot"
    issue.source_location = comparison.source_location if comparison and comparison.source_location else "lot_url"
    issue.normalized_database_value = _normalized_for_report(column, actual)
    issue.normalized_website_value = None if _looks_like_missing_source_placeholder(source_value) else _normalized_for_report(column, source_value)
    issue.normalized_source_text = issue.normalized_website_value
    issue.comparison_method = comparison.comparison_method if comparison else "FIELD_SPECIFIC_SOURCE_MAPPING"
    issue.confidence = comparison.confidence if comparison else ("HIGH" if status == "FAIL" else "LOW")
    return issue


def _looks_like_missing_source_placeholder(value) -> bool:
    return isinstance(value, str) and value.startswith("field exposed on ")


def _normalized_for_report(column_name: str, value):
    if value is None:
        return None
    source_column = FIELD_SOURCE_ALIASES.get(column_name, column_name)
    if source_column == "sale_date":
        return _normalize_date(value)
    if source_column == "currency":
        return _normalize_currency(value)
    if source_column in {"signed", "dated", "titled"}:
        return _normalize_yes_no(value)
    number = _to_decimal(value)
    if number is not None:
        return str(number)
    return _normalize_compact_text(value)
