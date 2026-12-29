"""Shared listing/price loading helpers; callers own record transactions."""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


def _text(value, field, required=False):
    if value is None:
        if required:
            raise ValueError(f"{field} is required")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    result = value.strip()
    if required and not result:
        raise ValueError(f"{field} is required")
    return result or None


def _number(value, field, integer=False):
    if value is None:
        return None
    try:
        if isinstance(value, bool):
            raise ValueError()
        result = Decimal(str(value))
        if not result.is_finite() or (integer and result != result.to_integral_value()):
            raise ValueError()
        return int(result) if integer else result
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"{field} must be a finite {'integer' if integer else 'number'}") from None


def _date(value, field):
    text = _text(value, field)
    if text is None:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError(f"{field} must use YYYY-MM-DD")
    return date.fromisoformat(text)


def _boolean(value, field):
    if isinstance(value, bool):
        return value
    text = _text(value, field, required=True).lower()
    if text not in {"yes", "no"}:
        raise ValueError(f"{field} must be yes/no or a boolean")
    return text == "yes"


def _one(cur, query, params=()):
    cur.execute(query, params)
    rows = cur.fetchall()
    if len(rows) > 1:
        raise ValueError("Ambiguous existing lookup; duplicate rows require reconciliation")
    return rows[0] if rows else None


def _lock(cur, key):
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))


def _lookup(cur, table, pk, values, *, uuid_pk=False):
    # Explicit deduplication policy: exact trimmed full tuple, preserving case.
    _lock(cur, table + ":" + json.dumps(values, sort_keys=True, default=str))
    where = " AND ".join(f'"{column}" IS NOT DISTINCT FROM %s' for column in values)
    row = _one(cur, f'SELECT "{pk}" FROM public."{table}" WHERE {where}', tuple(values.values()))
    if row:
        return row[0]
    data = {pk: str(uuid.uuid4()), **values} if uuid_pk else values
    columns = ", ".join(f'"{column}"' for column in data)
    placeholders = ", ".join("%s" for _ in data)
    cur.execute(f'INSERT INTO public."{table}" ({columns}) VALUES ({placeholders}) RETURNING "{pk}"', tuple(data.values()))
    return cur.fetchone()[0]


def load_listing(cur, record, asset_type, existing, *, preserve_text=False, legacy_price_pointer=True,
                 processing_unique_key=True):
    def text(value, field, required=False):
        normalized = _text(value, field, required)
        return value if preserve_text and value is not None else normalized

    json_id = str(uuid.UUID(_text(record.get("ID"), "ID", required=True)))
    source_id = _lookup(cur, "Source", "source_name_id", {"source_name": text(record.get("source_name"), "source_name", True)})
    type_id = _lookup(cur, "AssetType", "asset_type_id", {"asset_type": asset_type})
    location = text(record.get("location"), "location")
    location_id = _lookup(cur, "Location", "location_id", {"location": location}) if location else None
    sale_key = (source_id, type_id, text(record.get("sale_id"), "sale_id", True))
    _lock(cur, "SaleEvent:" + json.dumps(sale_key, default=str))
    sale = _one(cur, 'SELECT sale_event_id FROM public."SaleEvent" WHERE source_name_id=%s AND asset_type_id=%s AND sale_id=%s', sale_key)
    sale_event_id = sale[0] if sale else str(uuid.uuid4())
    cur.execute('''INSERT INTO public."SaleEvent"
        (sale_event_id, source_name_id, asset_type_id, sale_id, location_id, sale_date, sale_title, sale_url)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (sale_event_id) DO UPDATE SET location_id=EXCLUDED.location_id,
        sale_date=EXCLUDED.sale_date, sale_title=EXCLUDED.sale_title, sale_url=EXCLUDED.sale_url''',
        (sale_event_id, *sale_key, location_id, _date(record.get("sale_date"), "sale_date"),
         text(record.get("sale_title"), "sale_title"), text(record.get("sale_url"), "sale_url")))
    listing_id = existing[0] if existing else str(uuid.uuid4())
    price_column = ', asset_price_id' if legacy_price_pointer else ''
    price_value = ',NULL' if legacy_price_pointer else ''
    price_update = 'asset_price_id=NULL,' if legacy_price_pointer else ''
    cur.execute(f'''INSERT INTO public."AssetListing"
        (asset_listing_id, sale_event_id, asset_number{price_column}, description_block, image_url, asset_url)
        VALUES (%s,%s,%s{price_value},%s,%s,%s)
        ON CONFLICT (asset_listing_id) DO UPDATE SET sale_event_id=EXCLUDED.sale_event_id,
        asset_number=EXCLUDED.asset_number, {price_update} description_block=EXCLUDED.description_block,
        image_url=EXCLUDED.image_url, asset_url=EXCLUDED.asset_url''',
        (listing_id, sale_event_id, *(text(record.get(key), key) for key in ("asset_number", "description_block", "image_url", "asset_url"))))
    _prices(cur, listing_id, record.get("asset_price"))
    data_source_id = _lookup(cur, "DataSource", "data_source_id", {"data_source": text(record.get("data_source"), "data_source", True)})
    if processing_unique_key:
        cur.execute('''INSERT INTO public."AssetProcessing" (asset_listing_id, json_id, data_source_id, push_date)
            VALUES (%s,%s,%s,%s) ON CONFLICT (json_id) DO UPDATE SET
            asset_listing_id=EXCLUDED.asset_listing_id, data_source_id=EXCLUDED.data_source_id, push_date=EXCLUDED.push_date''',
            (listing_id, json_id, data_source_id, datetime.now()))
    elif existing:
        # The supplied unified development schema has no UNIQUE(json_id).
        # Its callers hold the same JSON-ID advisory lock as the portal loader,
        # and _one rejects ambiguous existing IDs before any record is written.
        cur.execute('''UPDATE public."AssetProcessing" SET asset_listing_id=%s,
            data_source_id=%s, push_date=%s WHERE json_id=%s''',
            (listing_id, data_source_id, datetime.now(), json_id))
    else:
        cur.execute('''INSERT INTO public."AssetProcessing" (asset_listing_id, json_id, data_source_id, push_date)
            VALUES (%s,%s,%s,%s)''', (listing_id, json_id, data_source_id, datetime.now()))

    return listing_id


def _prices(cur, listing_id, prices):
    if prices is None:
        prices = []
    if not isinstance(prices, list) or any(not isinstance(price, dict) for price in prices):
        raise ValueError("asset_price must be an array of objects")
    retained = []
    seen = set()
    for price in prices:
        kind = _text(price.get("pricing_type"), "asset_price.pricing_type", True)
        currency = _text(price.get("currency"), "asset_price.currency", True).upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("asset_price.currency must be a three-letter code")
        key = (re.sub(r"[^a-z0-9]", "", kind.lower()), currency)
        if key in seen:
            raise ValueError("Duplicate asset_price pricing_type/currency pair")
        seen.add(key)
        kind_id = _lookup(cur, "PricingType", "pricing_type_id", {"pricing_type": kind})
        currency_id = _lookup(cur, "Currency", "currency_id", {"currency_code": currency})
        old = _one(cur, 'SELECT asset_price_id FROM public."AssetPrice" WHERE asset_listing_id=%s AND pricing_type_id=%s AND currency_id=%s', (listing_id, kind_id, currency_id))
        price_id = old[0] if old else str(uuid.uuid4())
        cur.execute('''INSERT INTO public."AssetPrice"
            (asset_price_id, asset_listing_id, pricing_type_id, currency_id, effective_date, amount, amount_usd)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (asset_price_id) DO UPDATE SET
            effective_date=EXCLUDED.effective_date, amount=EXCLUDED.amount, amount_usd=EXCLUDED.amount_usd''',
            (price_id, listing_id, kind_id, currency_id, _date(price.get("effective_date"), "asset_price.effective_date"),
             _number(price.get("amount"), "asset_price.amount"), _number(price.get("amount_usd"), "asset_price.amount_usd")))
        retained.append(str(price_id))
    # This listing's array is an authoritative snapshot; remove obsolete entries.
    cur.execute('DELETE FROM public."AssetPrice" WHERE asset_listing_id=%s AND NOT (asset_price_id = ANY(%s::uuid[]))', (listing_id, retained))
