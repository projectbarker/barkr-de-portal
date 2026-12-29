# SOT Feature Rules Reference

Source folder: `config/sot_feature_rules`
Source workbooks: `Artwork.xlsx`, `Watch.xlsx`, `Jewelry (1).xlsx`, `DM-QA SOT Features of All Assets  - Card.csv`, `jet.xlsx`, `DM-QA SOT Features of All Assets  - Memorabilia.csv`

This document summarizes the feature-level QA rules generated from the SOT workbook.

## Artwork

Feature count: 41

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `id` | string | A generated unique identifier for each lot item. | 0f29d414-8f83-47c6-9be7-a6f666fa8a21 | required_key, required_value, source_fidelity, uuid, unique, string, trimmed, no_placeholder | ERROR |
| `asset_type` | string | The class of asset where the item belongs | Artwork | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, allowed_values, asset_type_match | ERROR |
| `auction_house` | string | The auction house or marketplace where item was sold | Bonhams | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `sale_id` | string | The ID that identifies the sale | NY080325 | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `sale_date` | string (YYYY-MM-DD) | The date when the auction or sale concluded | 2023-08-03T00:00:00 | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, date_yyyy_mm_dd | ERROR |
| `location` | string | The city (country if city not available) where the asset was sold | New York | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `auction_title` | string | The title of the auction sale | Painteger or nullings, furniture and varia | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `auction_url` | string | The link or URL to the main auction sale | https://www.bonhams.com/auction/31934/lot/35/qi-baishi-1864-1957-peony/ | source_fidelity, string, trimmed, no_placeholder, url | ERROR |
| `lot_number` | string | The lot number, e.g., 'Lot 20', 'Lot 57A'. | Lot 57A | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `currency` | string | The three-letter currency code of the currency used, e.g., USD, GBP, EUR. | USD | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, currency_code, normalize_uppercase | ERROR |
| `ah_low_estimate` | float or null | The low estimate of the lot. Exclude the currency. | 6000.0 | source_fidelity, numeric, float, non_negative, no_currency_symbol | ERROR |
| `ah_high_estimate` | float or null | The high estimate of the lot. Exclude the currency. | 12000.0 | source_fidelity, numeric, float, non_negative, no_currency_symbol | ERROR |
| `ah_bp_price` | float or null | The final price at which the lot was sold. Exclude the currency. | 10000.0 | source_fidelity, numeric, float, non_negative, no_currency_symbol | ERROR |
| `ah_price` | float or null | The original hammer price as transformed from the scraped sale price using the Hammer Price Transform. | 6500.50 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_low_estimate_usd` | float or null | The scraped low estimate converted to USD using the Currency Conversion function. | 6000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate_usd` | float or null | The scraped  high estimate converted to USD using the Currency Conversion function. | 12000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price_usd` | float or null | The scraped  sale price converted to USD using the Currency Conversion function. | 10000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price_usd` | float or null | The original hammer price converted to USD using the Currency Conversion function. | 6500.50 | source_fidelity, numeric, float, non_negative | ERROR |
| `artist_name` | string | The name of the artist. | Pablo Picasso | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `artist_birth` | integer or null | The year of the artist's birth. | 1881.0 | source_fidelity, numeric, integer, realistic_year | ERROR |
| `artist_death` | integer or null | The year of the artist's death. | 1973.0 | source_fidelity, numeric, integer, realistic_year | ERROR |
| `artwork_title` | string | The title of the artwork. | Les Demoiselles d'Avignon | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `medium` | string | Classify the artwork as one of the following: 'painteger or nulling', 'drawing', 'printeger or nulls', 'photographs', 'sculpture', 'ceramics', 'furniture', 'decorative arts', or 'mixed media'. | painteger or nulling | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, allowed_values | ERROR |
| `material` | string | Identify all the materials and techniques used in the creation of the artwork. Ignore details about signatures/initials, dates, or framing. If the retrieved material is in another language, translate it back to English. | oil on canvas | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `length` | float or null | The length of the artwork. Exclude the unit of measurement. | 120.5 | source_fidelity, numeric, float, non_negative | ERROR |
| `width` | float or null | The width of the artwork. Exclude the unit of measurement. | 80.3 | source_fidelity, numeric, float, non_negative | ERROR |
| `height` | float or null | The height of the artwork. Exclude the unit of measurement. | 45.5 | source_fidelity, numeric, float, non_negative | ERROR |
| `unit` | string | The unit of measurement for the artwork's dimension. Classify as: mm, cm, in. | cm | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, allowed_values | ERROR |
| `creation_year_start` | integer or null | The earliest year in which the artwork is known or believed to have been created, used when the creation date is approximate or spans a range of years. | 1993.0 | source_fidelity, numeric, integer, realistic_year | ERROR |
| `creation_year_end` | integer or null | The latest year in which the artwork is believed or known to have been created, used when the creation date is approximate or spans a range of years. | 1994.0 | source_fidelity, numeric, integer, realistic_year | ERROR |
| `signed` | string | Indicates whether the artwork is signed. Default to "no" if no given details about signature. | yes | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, allowed_values, default_when_missing_source | ERROR |
| `dated` | string | Indicates whether the artwork is dated. Default to "no" if no given details. | yes | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, allowed_values, default_when_missing_source | ERROR |
| `titled` | string | Indicates whether the artwork has a title inscription. Default to "no" if no given details. | no | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, allowed_values, default_when_missing_source | ERROR |
| `provenance` | string or null | The provenance of the lot. | Private collection, Paris | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `subject_matter` | string | List of subject tags on the artwork image | dog, animal, line, sketch, fur, ears, tail, stance, expression, simplicity, black, white, playful, movement, character | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `item_count` | integer or null | The number of items/piece in the artwork, e.g., 2 panels | 2 | source_fidelity, numeric, integer, non_negative | ERROR |
| `edition` | string or null | The complete edition information if present (e.g., "5/50", "AP", "Edition of 75") | Edition of 75 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `authorship` | srting |  |  | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `description_block` | string | The complete lot details or lot description as shown on the page. | Full description of the lot | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `image_url` | string | The URL or link to the image of the lot with the highest definition or largest size. | https://example.com | source_fidelity, string, trimmed, no_placeholder, url | ERROR |
| `lot_url` | string | The URL of the lot. | https://example.com | source_fidelity, string, trimmed, no_placeholder, url | ERROR |

## Car

Feature count: 80

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `auction_house_id` | bigint | DB-generated identity BIGINT; upsert/lookup AuctionHouse and use returned ID as AuctionSale FK. |  | source_fidelity | WARNING |
| `auction_house` | string | Trim string; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `location_id` | bigint | DB-generated identity BIGINT; upsert/lookup Location and use returned ID as AuctionSale FK. |  | source_fidelity | WARNING |
| `location` | string | Trim string; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `currency_id` | bigint | DB-generated identity BIGINT; upsert/lookup Currency and use returned ID as AuctionSale FK. |  | source_fidelity, currency_code | ERROR |
| `currency` | string | Trim; uppercase canonical currency code; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder, currency_code | ERROR |
| `asset_type_id` | bigint | DB-generated identity BIGINT; upsert/lookup AssetType and use returned ID as AuctionSale FK. |  | source_fidelity | WARNING |
| `asset_type` | string | Trim; validate canonical asset type is 'Car'; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `auction_sale_id` | uuid | Generate UUID PK during push. Do not place JSON sale_id here. |  | source_fidelity, required, uuid, unique | WARNING |
| `sale_id` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `sale_date` | string (YYYY-MM-DD) | Parse strict YYYY-MM-DD; store 00:00:00 timestamp without timezone; reject invalid dates. |  | source_fidelity, trimmed, no_placeholder, date_yyyy_mm_dd | ERROR |
| `auction_title` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `auction_url` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `auction_lot_id` | uuid | Generate UUID PK during push; retain for CarFeatures and LotProcessing FKs. JSON ID maps to LotProcessing.json_id. |  | source_fidelity, required, uuid, unique | WARNING |
| `lot_number` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `ah_low_estimate` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `description_block` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `image_url` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `lot_url` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `lot_process_id` | bigint | DB-generated identity BIGINT; omit from INSERT/use DEFAULT. |  | source_fidelity | WARNING |
| `id` | string (uuid) | Parse/validate UUID; bind as PostgreSQL UUID; reject malformed value. |  | source_fidelity, required, uuid, unique, trimmed, no_placeholder | CRITICAL |
| `ah_low_estimate_usd` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate_usd` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price_usd` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price_usd` | float | Validate finite numeric value; convert with Decimal for PostgreSQL NUMERIC; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `push_date` | timestamp without time zone | Generate transaction push timestamp; store without timezone; never source from JSON. |  | source_fidelity, date_yyyy_mm_dd | ERROR |
| `manufacturer_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned manufacturer_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `manufacturer` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `model` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `engine_type_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned engine_type_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `engine_type` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `transmission_type_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned transmission_type_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `transmission_type` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `car_body_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned car_body_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `body_style` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `plate_type` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `color_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned color_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `color_exterior` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `color_interior` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `condition_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned condition_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `condition_exterior` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `condition_interior` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `condition_mechanical` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `coach_builder_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned coach_builder_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `coach_builder` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `wheel_tire_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned wheel_tire_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `wheel_type` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `wheel_material` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `car_tire_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup tuple and use returned car_tire_id as CarFeatures FK. |  | source_fidelity | WARNING |
| `tire_brand` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `tire_type` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `car_id` | bigint | DB-generated identity BIGINT; primary key is identity-generated; omit from INSERT/use DEFAULT. |  | source_fidelity | WARNING |
| `year_of_manufacture` | string | Trim; parse base-10 integer; validate BIGINT range; reject non-numeric/non-integral values. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `chassis_number` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `engine_number` | string | Cast to string; trim whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `body_number` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `engine_displacement` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `drivetrain` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `suspension` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `brake` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `mileage` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder, non_negative | ERROR |
| `restoration_history` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `maintenance_records` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `provenance` | string | Cast to string; trim whitespace; preserve Unicode; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `production_number` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `notable_awards` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `race_history` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `factory_options` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `tools_and_accessories` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `documentation` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `current_status` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `historical_significance` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `cultural_reference` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; reject missing/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `wheel_size` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `tire_size` | string | Cast to string; trim whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `matching_numbers` | boolean | Require JSON true/false; bind directly as PostgreSQL BOOLEAN; reject non-boolean or null because DB column is NOT NULL. |  | source_fidelity, boolean, required | WARNING |
| `spare_wheel` | boolean | Require JSON true/false; bind directly as PostgreSQL BOOLEAN; reject non-boolean or null because DB column is NOT NULL. |  | source_fidelity, boolean, required | WARNING |

## Card

Feature count: 46

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `id` | string | A generated unique identifier for each lot item. | 0f29d414-8f83-47c6-9be7-a6f666fa8a21 | source_fidelity, required, uuid, unique, trimmed, no_placeholder | ERROR |
| `asset_type` | string (options) | The class of asset where the item belongs | Card | source_fidelity, trimmed, no_placeholder | ERROR |
| `source_name` | string (options) | The name of the auction house or marketplace where item was sold | Phillips | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `data_source` | string (options) | The classification of domain source where data originated | auction | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_id` | string | The ID that identifies the sale | NY080325 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_date` | string (YYYY-MM-DD) | The date when the auction or sale concluded | 2023-08-03 | source_fidelity, trimmed, no_placeholder, date_yyyy_mm_dd | ERROR |
| `location` | string | The city (country if city not available) where the asset was sold | New York | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_title` | string | The title of the sale event | Pokemon Card Collection | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_url` | string | The link or URL to the main sale or auction event | https://example.com | source_fidelity, trimmed, no_placeholder, url, missing text: null or N/A | ERROR |
| `asset_number` | string | The lot number, e.g., 'Lot 20', 'Lot 57A'. | Lot 57A | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `asset_price` | list of dictionaries | The main key that contains all price metadata keys (pricing_type, currency, effective_date, amount, amount_usd) |  | source_fidelity, non_negative |  |
| `asset_price_pricing_type` | string | Classification of the price value based on its market or transaction context. | low_estimate | source_fidelity, trimmed, no_placeholder, non_negative, missing text: null or N/A | ERROR |
| `asset_price_currency` | string | The three-letter currency code of the currency used, e.g., USD, GBP, EUR. | USD | source_fidelity, trimmed, no_placeholder, currency_code, non_negative, missing text: null or N/A | ERROR |
| `asset_price_effective_date` | string (YYYY-MM-DD) | The associated date for the asset price in YYYY-MM-DD format. | 2026-12-25 | source_fidelity, trimmed, no_placeholder, date_yyyy_mm_dd, non_negative | ERROR |
| `asset_price_amount` | float | The price amount expressed in the original specified currency. | 50000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `asset_price_amount_usd` | float | The price amount converted to U.S. dollars (USD). | 50000.1 | source_fidelity, numeric, float, non_negative | ERROR |
| `description_block` | string | The complete lot details or lot description as shown on the page. | Full description of the lot | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `image_url` | string | The URL or link to the image of the lot with the highest definition or largest size. | https://example.com | source_fidelity, trimmed, no_placeholder, url, missing text: null or N/A | ERROR |
| `asset_url` | string | The URL of the lot. | https://example.com | source_fidelity, trimmed, no_placeholder, url, missing text: null or N/A | ERROR |
| `player` | string or list of strings | The athlete(s) featured on the card. May include multiple players in dual or team cards. | Michael Jordan | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `team` | string or list of strings | The professional team(s) the player(s) represented when the card was issued. | Chicago Bulls | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sport` | string | The sport featured on the card (e.g., Basketball, Baseball, Football). | Basketball | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `league` | string | The professional sports league (e.g., NBA, MLB, NFL) the player(s) participated in. | NBA | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `event` | string | Any notable event referenced by the card (e.g., Super Bowl). | NBA Finals 1998 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `card_name` | string | The specific name/title of the card, often describing its content or theme. | 1998 Finals MVP | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `series` | string | The card product line or collection it belongs to, usually released annually (e.g., Topps Chrome, Panini Prizm). | Topps Chrome | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `year_of_issuance` | integer or null | The year the card was officially released by the manufacturer. | 1998 | source_fidelity, numeric, integer | ERROR |
| `card_number` | string | The number assigned to the card within its set, typically found on the back. | 45 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `manufacturer` | string | The company that produced the card (e.g., Topps, Panini, Upper Deck). | Upper Deck | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `manufacture_country` | string | The country where the card was manufactured (e.g., USA, Germany). | USA | source_fidelity, trimmed, no_placeholder, non_negative, missing text: null or N/A | ERROR |
| `rookie_card` | bool | A player's first officially licensed card; often highly valued. | true | source_fidelity, boolean | ERROR |
| `autograph` | bool | Indicates whether the card has a signature by the player, either on-card or via sticker. | true | source_fidelity, boolean | ERROR |
| `autograph_grade` | string | The condition or quality of the signature as graded by an authority (e.g., PSA/DNA, Beckett). | PSA/DNA 10 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `autograph_type` | string | Whether the autograph was pack-pulled (from manufacturer) or after-market (signed later by the player). | pack-pulled | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `grading_company` | string | The third-party organization (e.g., PSA, BGS, SGC) that evaluated the card's condition. | PSA | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `certification_number` | string | A unique identifier assigned to a card by a grading or authentication company to verify the card’s authenticity | PSA 12345678 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `grading_score` | integer or float or null | A numerical score (1–10) representing the card's condition (e.g., PSA 10 = Gem Minteger or null). | 10 | source_fidelity, numeric, integer, float | ERROR |
| `grading_description` | string | The descriptive condition grade equivalent to the numerical score (e.g., 'Gem Minteger or null', 'Near Minteger or null', 'Excellent', 'Very Good', 'Good', 'Fair', 'Poor'). | Gem Minteger or null | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `game_memorabilia` | bool | Whether the card includes a physical piece of game-used material (e.g., jersey, bat). | true | source_fidelity, boolean | ERROR |
| `serial_number` | string | Indicates a limited printeger or null run (e.g., 1/25 means it's card #1 out of 25 printeger or nulled). | 1/25 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `insert` | bool | A variation or special version of the base card with unique designs or materials. | false | source_fidelity, boolean | ERROR |
| `short_print` | bool | A card produced in significantly lower quantities than others in the same set. | true | source_fidelity, boolean | ERROR |
| `hall_of_famer` | bool | Indicates if the player is inducted integer or nullo a Hall of Fame or is a stringong candidate. | true | source_fidelity, boolean | ERROR |
| `cert_of_authenticity` | bool | A statement (usually on the back) certifying the authenticity of the autograph or memorabilia. | true | source_fidelity, boolean | ERROR |
| `condition_note` | string | Subjective commentary or grading notes on the card's appearance or rarity. | Minor corner wear | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `special_note` | string | Additional notable attributes such as historical significance, unique design, or market appeal. | Limited edition holographic | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |

## GPU

Feature count: 65

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `auction_house_id` | bigint | DB-generated identity BIGINT; upsert/lookup AuctionHouse and use returned ID as AuctionSale FK. |  | source_fidelity | WARNING |
| `auction_house` | string | Require string; trim; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `location_id` | bigint | DB-generated identity BIGINT; upsert/lookup Location and use returned ID as AuctionSale FK. |  | source_fidelity | WARNING |
| `location` | string | Require string; trim; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `currency_id` | bigint | DB-generated identity BIGINT; upsert/lookup Currency and use returned ID as AuctionSale FK. |  | source_fidelity, currency_code | ERROR |
| `currency` | string | Require string; trim; uppercase canonical currency code; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder, currency_code | ERROR |
| `asset_type_id` | bigint | DB-generated identity BIGINT; upsert/lookup AssetType and use returned ID as AuctionSale FK. |  | source_fidelity | WARNING |
| `asset_type` | string | Require string; trim; validate canonical value is exactly 'GPU'; validate <=255; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `auction_sale_id` | uuid | Generate UUID PK during push. JSON sale_id maps to json_sale_id, not this PK. |  | source_fidelity, required, uuid, unique | WARNING |
| `sale_id` | string | Require string; trim surrounding whitespace; preserve Unicode; validate length <=255; reject absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `sale_date` | string (YYYY-MM-DD) | Parse strict YYYY-MM-DD; store midnight timestamp without timezone; reject invalid date. |  | source_fidelity, trimmed, no_placeholder, date_yyyy_mm_dd | ERROR |
| `auction_title` | string | Require string; trim surrounding whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `auction_url` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `auction_lot_id` | uuid | Generate UUID PK during push. JSON ID maps to LotProcessing.json_id. |  | source_fidelity, required, uuid, unique | WARNING |
| `lot_number` | string | Require string; trim surrounding whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `ah_low_estimate` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `description_block` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `image_url` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `lot_url` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `lot_process_id` | bigint | DB-generated identity BIGINT; omit from INSERT/use DEFAULT. |  | source_fidelity | WARNING |
| `id` | string (uuid) | Parse/validate UUID; bind as PostgreSQL UUID; reject malformed value. |  | source_fidelity, required, uuid, unique, trimmed, no_placeholder | CRITICAL |
| `ah_low_estimate_usd` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate_usd` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price_usd` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price_usd` | float | Require finite numeric; convert via Decimal from string representation; reject NaN/Infinity/non-numeric. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `push_date` | timestamp without time zone | Generate transaction push timestamp during load; store timestamp without timezone; never source from JSON. |  | source_fidelity, date_yyyy_mm_dd | ERROR |
| `gpu_name_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup value/tuple and use returned gpu_name_id as GPUFeatures FK. |  | source_fidelity | WARNING |
| `brand` | string | Require string; trim surrounding whitespace; preserve Unicode; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `rack_name` | string | Require string; trim surrounding whitespace; preserve Unicode; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `server_name` | string | Require string; trim surrounding whitespace; preserve Unicode; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `gpu_manufacturer_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup value/tuple and use returned gpu_manufacturer_id as GPUFeatures FK. |  | source_fidelity | WARNING |
| `gpu_manufacturer` | string | Require string; trim surrounding whitespace; preserve Unicode; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `gpu_model_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup value/tuple and use returned gpu_model_id as GPUFeatures FK. |  | source_fidelity | WARNING |
| `gpu_model` | string | Require string; trim surrounding whitespace; preserve Unicode; upsert/lookup. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `system_type_id` | bigint | DB-generated identity BIGINT; upsert/lookup the complete lookup value/tuple and use returned system_type_id as GPUFeatures FK. |  | source_fidelity | WARNING |
| `system_type` | string | Require string; trim surrounding whitespace; preserve Unicode; upsert/lookup. Validate allowed SOT value is 'rack' or 'server'; reject other values. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `gpu_id` | bigint | DB-generated identity BIGINT PK; omit from INSERT/use DEFAULT. |  | source_fidelity | WARNING |
| `rack_count` | string | If string, trim and parse base-10 integer; if numeric, require integral value; validate PostgreSQL INTEGER range; load NULL if SOT N/A/null; reject fractional/non-numeric values. |  | source_fidelity, trimmed, no_placeholder, non_negative | ERROR |
| `server_per_rack` | integer | If string, trim and parse base-10 integer; if numeric, require integral value; validate PostgreSQL INTEGER range; load NULL if SOT N/A/null; reject fractional/non-numeric values. |  | source_fidelity, numeric, integer | ERROR |
| `server_count` | string | If string, trim and parse base-10 integer; if numeric, require integral value; validate PostgreSQL INTEGER range; load NULL if SOT N/A/null; reject fractional/non-numeric values. |  | source_fidelity, trimmed, no_placeholder, non_negative | ERROR |
| `gpu_per_rack` | integer | If string, trim and parse base-10 integer; if numeric, require integral value; validate PostgreSQL INTEGER range; load NULL if SOT N/A/null; reject fractional/non-numeric values. |  | source_fidelity, numeric, integer | ERROR |
| `gpu_per_server` | integer | If string, trim and parse base-10 integer; if numeric, require integral value; validate PostgreSQL INTEGER range; load NULL if SOT N/A/null; reject fractional/non-numeric values. |  | source_fidelity, numeric, integer | ERROR |
| `gpu_count` | float | Require finite numeric; convert via Decimal from string representation to avoid binary-float artifacts; load SQL NULL only where SOT permits N/A; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | WARNING |
| `rack_price` | float | Require finite numeric; convert via Decimal from string representation to avoid binary-float artifacts; load SQL NULL only where SOT permits N/A; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `server_price` | float | Require finite numeric; convert via Decimal from string representation to avoid binary-float artifacts; load SQL NULL only where SOT permits N/A; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `gpu_price` | float | Require finite numeric; convert via Decimal from string representation to avoid binary-float artifacts; load SQL NULL only where SOT permits N/A; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `total_price` | float | Require finite numeric; convert via Decimal from string representation to avoid binary-float artifacts; load SQL NULL only where SOT permits N/A; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ancillary_rate` | float | Require finite numeric; convert via Decimal from string representation to avoid binary-float artifacts; load SQL NULL only where SOT permits N/A; reject NaN/Infinity. |  | source_fidelity, numeric, float | WARNING |
| `gpu_memory` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `performance` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `gpu_interconnect` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `system_power_usage` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `cpu` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `system_memory` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `networking` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `management_network` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `storage` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `software` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `rack_units` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `system_dimensions` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `operating_temperature` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `enterprise_support` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |

## Jet

Feature count: 54

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `make` | string | Brand or manufacturer of the aircraft (e.g., Gulfstream, Bombardier, Cessna). | LAKE TURBO RENEGADE LA-270 | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `model` | string | Primary model designation assigned by the manufacturer (e.g., CitationJet 525). | LA-270 TURBO RENEGADE | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `sub_model` | string | Specific variant or version within the model line (e.g., CJ1, CJ3+, CJ4). | Turbo Renegade | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `type` | string | General category or class of aircraft (e.g., Light Jet, Turboprop, Piston). | Amphibian | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `manufacture_year` | integer | Year the aircraft was built at the factory. | 1987 | source_fidelity, numeric, integer, realistic_year | ERROR |
| `age` | integer | Number of full years since the manufacture year. | 36 | required_key, required_value, source_fidelity, numeric, integer | ERROR |
| `delivery_year` | integer | Year the aircraft was first delivered to an owner/operator. | 1987 | source_fidelity, numeric, integer, realistic_year | ERROR |
| `serial_number` | string | Manufacturer's unique production identifier for the airframe. | 4355-4363 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `production_range` | string | Years the model was produced (start–end). (E.g. "1993–2000") | 1993–2000 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `total_aircraft_built` | integer | Total number of units manufactured for the model or series. | 20 | required_key, required_value, source_fidelity, numeric, integer | ERROR |
| `current_operational_aircraft` | integer | Estimated number of aircraft currently active or airworthy. | 10 | required_key, required_value, source_fidelity, numeric, integer | ERROR |
| `specifications_and_parts` | string | Physical dimensions, weight limits, and capacity details of the aircraft. (E.g. 'Height: 13.9 ft; Wingspan: 43.5 ft; MTOW: 16,100 lb; Useful Load: 8,848 lb'). | Height: 13.9 ft; Wingspan: 43.5 ft; MTOW: 16,100 lb | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `capability_specifications` | string | Operational performance metrics describing speed, range, climb rate, seating, and runway requirements. (E.g. 'Max Speed: 465 ktas; Range: 2,418 nm; Takeoff Distance: 5,450 ft'). | Max Speed: 465 ktas; Range: 2,418 nm | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `engine_model_and_manufacturer` | string | Engine type and manufacturer designation (e.g., Williams FJ44-3A, Pratt & Whitney PT6A-60A). | PW307A | required_key, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `engine_maintenance_and_programs` | string | Current engine maintenance coverage and programs (e.g., MSP Gold, JSSI). | ESP-G | required_key, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `engine_time` | string | Total run hours or cycles accumulated on each engine. (E.g. "Engine 1: 3,420 hrs; Engine 2: 3,415 hrs") | Engine 1: 5,950 hrs | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `airframe_time` | float | Total flight hours accumulated on the airframe since new (AFTT). (E.g. "5,810 hrs") | 8450.0 | source_fidelity, numeric, float | ERROR |
| `apu_time` | float | Total operating hours accumulated on the auxiliary power unit. (E.g. "1,150 hrs") | 1150.0 | required_key, required_value, source_fidelity, numeric, float | ERROR |
| `equipment` | string | List or description of installed optional or upgraded systems (e.g., Wi-Fi, weather radar). | HEAD UP DISPLAY HUD, SYNTHETIC VISION SYS SVS, CONFERENCE GROUP, DUAL AFT DIVANS, FOOTREST, GALLEY POCKET DOOR, MID CABIN DIVIDER, WOOD VENEER MEDIUM | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `certifications_and_inspections` | string | Regulatory approvals, airworthiness certificates, and inspection records. | FAR135 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `overhaul_records` | string | History of major component overhauls or replacements (e.g., engine, APU, landing gear). | Engine | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `modification_records` | string | Details of avionics or performance upgrades and modifications performed post-delivery. | RVSM certified in 2016 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `country_of_registration` | string | Country where the aircraft is registered (e.g., USA, Germany, UAE). | US | required_key, source_fidelity, string, trimmed, no_placeholder, non_negative | ERROR |
| `registration_documentation` | string | Legal identifiers and registration documents (e.g., tail number N123AB). | N56CL | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `airworthiness_directives` | string | List of applicable ADs with compliance status and completion dates. | AD 2020-06-01 (Wing Spar Inspection) — Complied on 2021-02-15 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `form_8130` | string | Certification showing FAA-approved installation of parts. | FAA Form 8130-3 provided for Garmin GTN 750 installation, dated 2021-06-22 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `log_book` | boolean | Indicates whether aircraft logbooks are complete and available (true/false). | false | required_key, required_value, source_fidelity, boolean | ERROR |
| `interior_configuration` | string | Cabin layout, seating capacity, and amenities. (E.g. "8-passenger executive layout with aft lavatory") | 12-passenger capacity | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `exterior_condition` | string | Paint scheme, livery, and general surface condition. (E.g. "White with blue striping, good condition") | White with blue striping, good condition | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `avionics_suite` | string | Installed avionics systems and configurations (e.g., Garmin G3000, Pro Line 21). | EASY II EPIC, DUAL HF COMM, THIRD VHF COMM, DUAL RADIO ALTIMETER, THIRD LASEREF | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `base_location` | string | Primary home base or storage airport (e.g., KDAL, Dallas Love Field). | Airport: HPN | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `vref_demand_rating` | string | Market demand indicator assigned by VREF (e.g., "Normal", "High Demand"). | B | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `usage` | string | Type of operation (e.g., Private, Corporate, Commercial). | Private | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `auction_house` | string | Trim; validate <=255; upsert/lookup. |  | required_key, required_value, source_fidelity, trimmed, no_placeholder | ERROR |
| `location` | string | Trim; validate <=255; upsert/lookup. |  | required_key, source_fidelity, trimmed, no_placeholder | ERROR |
| `currency` | string | Trim; uppercase canonical currency code; validate <=255; upsert/lookup. |  | required_key, required_value, source_fidelity, trimmed, no_placeholder, currency_code | ERROR |
| `asset_type` | string | Trim; validate canonical value exactly 'Jet'; validate <=255; upsert/lookup. |  | required_key, required_value, source_fidelity, trimmed, no_placeholder | ERROR |
| `sale_id` | string | Require string; trim surrounding whitespace; preserve Unicode; validate length <=255; reject absent/null. |  | required_key, source_fidelity, trimmed, no_placeholder | ERROR |
| `sale_date` | string (YYYY-MM-DD) | Parse strict YYYY-MM-DD; store midnight timestamp without timezone. |  | required_key, required_value, source_fidelity, trimmed, no_placeholder, date_yyyy_mm_dd | ERROR |
| `auction_title` | string | Require string; trim surrounding whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `auction_url` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `lot_number` | string | Require string; trim surrounding whitespace; preserve Unicode; validate length <=255; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | ERROR |
| `ah_low_estimate` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | required_key, required_value, source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | required_key, required_value, source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `description_block` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder | WARNING |
| `image_url` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `lot_url` | string | Require string; trim surrounding whitespace; preserve Unicode; load SQL NULL if absent/null. |  | source_fidelity, trimmed, no_placeholder, url | ERROR |
| `id` | string (uuid) | Parse/validate UUID; bind PostgreSQL UUID. |  | required_key, required_value, source_fidelity, required, uuid, unique, trimmed, no_placeholder | CRITICAL |
| `ah_low_estimate_usd` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | required_key, required_value, source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate_usd` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | required_key, required_value, source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price_usd` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price_usd` | float | Validate finite numeric; convert via Decimal; reject NaN/Infinity. |  | source_fidelity, numeric, float, non_negative | ERROR |

## Jewelry

Feature count: 78

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `id` | string | A generated unique identifier for each lot item. | 0f29d414-8f83-47c6-9be7-a6f666fa8a21 | required_key, required_value, source_fidelity, uuid, unique, string, trimmed, no_placeholder | ERROR |
| `asset_type` | string | The class of asset where the item belongs | Jewelryy | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, allowed_values, asset_type_match | ERROR |
| `auction_house` | string | The auction house or marketplace where item was sold | Bonhams | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `sale_id` | string | The ID that identifies the sale | NY080325 | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `sale_date` | string (YYYY-MM-DD) | The date when the auction or sale concluded | 2023-08-03T00:00:00 | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, date_yyyy_mm_dd | ERROR |
| `location` | string | The city (country if city not available) where the asset was sold | New York | required_key, required_value, source_fidelity, string, trimmed, no_placeholder | ERROR |
| `auction_title` | string | The title of the auction sale | Collections | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `auction_url` | string | The link or URL to the main auction sale | https://www.bonhams.com/auction/31934/lot/35/qi-baishi-1864-1957-peony/ | source_fidelity, string, trimmed, no_placeholder, url | ERROR |
| `lot_number` | string | The lot number, e.g., 'Lot 20', 'Lot 57A'. | Lot 57A | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `currency` | string | The three-letter currency code of the currency used, e.g., USD, GBP, EUR. | USD | required_key, required_value, source_fidelity, string, trimmed, no_placeholder, currency_code | ERROR |
| `ah_low_estimate` | float or null | The low estimate of the lot. Exclude the currency. | 6000.0 | source_fidelity, numeric, float, non_negative, no_currency_symbol | ERROR |
| `ah_high_estimate` | float or null | The high estimate of the lot. Exclude the currency. | 12000.0 | source_fidelity, numeric, float, non_negative, no_currency_symbol | ERROR |
| `ah_bp_price` | float or null | The final price at which the lot was sold. Exclude the currency. | 10000.0 | source_fidelity, numeric, float, non_negative, no_currency_symbol | ERROR |
| `ah_price` | float or null | The original hammer price as transformed from the scraped sale price using the Hammer Price Transform. | 6500.50 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_low_estimate_usd` | float or null | The scraped low estimate converted to USD using the Currency Conversion function. | 6000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_high_estimate_usd` | float or null | The scraped  high estimate converted to USD using the Currency Conversion function. | 12000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_bp_price_usd` | float or null | The scraped  sale price converted to USD using the Currency Conversion function. | 10000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `ah_price_usd` | float or null | The original hammer price converted to USD using the Currency Conversion function. | 6500.50 | source_fidelity, numeric, float, non_negative | ERROR |
| `product_name` | string | The commercial or descriptive name of the jewelry item | "Vinteger or nullage Art Deco Diamond Ring" | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `brand_identifier` | string | The jewelry brand, maison, designer, or manufacturer associated with the item. | Cartier | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `collection_identifier` | string | The named product collection or line to which the jewelry item belongs. | Love | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `model_identifier` | string | The model, style, or product-form identifier used by the brand for the jewelry item. | Bracelet | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `reference_identifier` | string | The manufacturer or brand reference number or code assigned to the jewelry item. | B6035517 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `maker_signatures_and_hallmarks` | string | Stamped signatures, hallmarks, assay marks, and metal fineness marks present on the piece | ["Cartier", "750", "French eagle head"] | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `primary_metal_type` | string | The main metal used in the jewelry item. | Gold | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `primary_purity` | string | The purity or fineness of the primary metal, expressed as karat, percentage, or fineness value. | 18K | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `primary_color` | string | The color or tone of the primary metal. | Yellow | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `total_item_weight_measurement` | float or null | Total weight of the complete item in grams (unit excluded) | 12.5 | source_fidelity, numeric, float, non_negative | ERROR |
| `ring_size_measurement` | string | The ring size with system notation | "US 6.5" / "EU 53" | source_fidelity, string, trimmed, no_placeholder, non_negative | ERROR |
| `jewelry_category_and_subtypes` | string | Primary jewelry category and subtypes/forms | ["Ring", "Three-stone"] | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `necklace_length_measurement` | float or null | Wearable necklace length in centimeters (unit excluded) | 45.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `bracelet_length_measurement` | float or null | Wearable inner circumference or flat bracelet length in centimeters | 17.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `earring_length_measurement` | float or null | Overall drop/length of the earring in centimeters | 3.2 | source_fidelity, numeric, float, non_negative | ERROR |
| `pendant_length_measurement` | float or null | Overall pendant length/height in cm (incl. bail if applicable) | 2.5 | source_fidelity, numeric, float, non_negative | ERROR |
| `chain_length_measurement` | float or null | Chain component length in centimeters | 40.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `gemstone_count` | integer or null | The number of individual gemstones present on the piece | 1.0 | source_fidelity, numeric, integer, non_negative | ERROR |
| `diamond_count` | integer or null | The number of individual diamonds present on the piece | 2.0 | source_fidelity, numeric, integer, non_negative | ERROR |
| `pearl_count` | integer or null | The number of individual pearls present on the piece | 3.0 | source_fidelity, numeric, integer, non_negative | ERROR |
| `gemstone_type` | string | The type or species of the primary gemstone. | Sapphire | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `gemstone_carat` | float or null | The weight of the primary gemstone in carats, excluding the unit. | 2.1 | source_fidelity, numeric, float, non_negative | ERROR |
| `gemstone_shape` | string | The shape or cutting outline of the primary gemstone. | Oval | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `gemstone_color` | string | The stated color or color grade of the primary gemstone. | Royal Blue | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `gemstone_clarity` | string | The stated clarity grade or visible-inclusion condition of the primary gemstone. | Eye-clean | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `gemstone_measurements` | string | The dimensions of the primary gemstone, typically length x width x depth in millimeters. | 8.2 x 6.4 x 4.1 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_carat` | float or null | The total or stated weight of the diamond or diamond set in carats, excluding the unit. | 200.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `diamond_color` | string | The standard diamond color grade, such as D, E, F, or another grading value. | D | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_fancy_color` | string | The stated fancy-color description or grade for a colored diamond, when applicable. | Fancy Pink | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_clarity` | string | The diamond clarity grade describing the presence and visibility of inclusions and blemishes. | VS2 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_cut_type` | string | The diamond shape and cutting style, such as pear brilliant-cut or round brilliant-cut. | Pear brilliant-cut | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_cut_grade` | string | The laboratory or catalog grade assigned to the quality of the diamond cut. | excellent | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_brand` | string | The brand, maison, or proprietary diamond brand associated with the diamond. | Cartier | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_certification` | string | The gemological laboratory or organization that graded or certified the diamond. | GIA | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_certificate` | integer or null | A binary indicator showing whether a diamond grading certificate is present: 1 for yes and 0 for no. | 1.0 | required_key, source_fidelity, numeric, integer, binary_integer | ERROR |
| `diamond_type` | string | The scientific diamond type classification, such as Type Ia, Type IIa, or Type IIb. | Type IIa | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_potential` | integer or null | A binary indicator showing whether the catalog notes special diamond potential or an additional potential attribute: 1 for yes and 0 for no. | 0.0 | required_key, source_fidelity, numeric, integer, binary_integer | ERROR |
| `diamond_source` | string | The stated origin of the diamond material, such as natural or laboratory-grown. | natural | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_mounted` | integer or null | A binary indicator showing whether the diamond is mounted in jewelry: 1 for mounted and 0 for unmounted. | 1.0 | source_fidelity, numeric, integer, binary_integer | ERROR |
| `diamond_mounting` | string | The type and material of the jewelry setting or mounting holding the diamond. | platinum ring | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_size` | float or null | The stated diamond size measurement or grading-related size value, excluding the unit. | 60.5 | source_fidelity, numeric, float, non_negative | ERROR |
| `diamond_polish` | string | The laboratory or catalog grade describing the quality of the diamond surface polish. | very good | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_symmetry` | string | The laboratory or catalog grade describing the precision and alignment of the diamond facets. | good | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `diamond_florescence` | string | The stated integer or nullensity of the diamond fluorescence under ultraviolet light. | medium | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `pearl_type` | string | The pearl variety or cultivation type, such as Akoya, South Sea, Tahitian, or freshwater. | Akoya | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `pearl_diameter` | float or null | The diameter of the pearl in millimeters, excluding the unit. | 7.5 | required_key, source_fidelity, numeric, float, non_negative | ERROR |
| `pearl_color` | string | The stated body color or overtone of the pearl. | white | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `pearl_luster` | string | The stated quality or integer or nullensity of light reflected from the pearl surface. | high | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `design_style` | string | The design period, movement, or stylistic classification of the jewelry item. | Art Deco | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `design_motif` | string | The decorative theme, pattern, or subject represented in the jewelry design. | Floral | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `enamel_primary_color` | string | The main or dominant enamel color used on the jewelry item. | Black | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `enamel_secondary_color` | string | An additional or secondary enamel color used on the jewelry item. | Emerald Green | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `lab` | string | The gemological laboratory or certification organization that issued the report. | GIA | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `report_number` | string | The unique identification number assigned to the gemological or grading report. | 1234567890.0 | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `inclusions_note` | string | A note describing identified inclusions, blemishes, or their location within the gemstone or diamond. | feather at 4 o'clock | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `country_of_origin` | string | Country where the item was manufactured or attributed | "Italy" | source_fidelity, string, trimmed, no_placeholder, non_negative | ERROR |
| `item_count` | integer or null | Number of physical items (e.g., pair = 2) | 2.0 | source_fidelity, numeric, integer, non_negative | ERROR |
| `description_block` | string | The complete lot details or lot description as shown on the page. | Full description of the lot | source_fidelity, string, trimmed, no_placeholder | ERROR |
| `image_url` | string | The URL or link to the image of the lot with the highest definition or largest size. | https://example.com | source_fidelity, string, trimmed, no_placeholder, url | ERROR |
| `lot_url` | string | The URL of the lot. | https://example.com | source_fidelity, string, trimmed, no_placeholder, url | ERROR |

## Memorabilia

Feature count: 58

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `id` | string | A generated unique identifier for each lot item. | 0f29d414-8f83-47c6-9be7-a6f666fa8a21 | source_fidelity, required, uuid, unique, trimmed, no_placeholder | ERROR |
| `asset_type` | string (options) | The class of asset where the item belongs | Memorabilia | source_fidelity, trimmed, no_placeholder | ERROR |
| `source_name` | string (options) | The name of the auction house or marketplace where item was sold | Bonhams | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `data_source` | string (options) | The classification of domain source where data originated | auction | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_id` | string | The ID that identifies the sale | NY080325 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_date` | string (YYYY-MM-DD) | The date when the auction or sale concluded | 2023-08-03 | source_fidelity, trimmed, no_placeholder, date_yyyy_mm_dd | ERROR |
| `location` | string | The city (country if city not available) where the asset was sold | New York | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_title` | string | The title of the sale event |  | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sale_url` | string | The link or URL to the main sale or auction event | https://example.com | source_fidelity, trimmed, no_placeholder, url, missing text: null or N/A | ERROR |
| `asset_number` | string | The lot number, e.g., 'Lot 20', 'Lot 57A'. | Lot 57A | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `asset_price` | list of dictionaries | The main key that contains all price metadata keys (pricing_type, currency, effective_date, amount, amount_usd) |  | source_fidelity, non_negative |  |
| `asset_price_pricing_type` | string | Classification of the price value based on its market or transaction context. | low_estimate | source_fidelity, trimmed, no_placeholder, non_negative, missing text: null or N/A | ERROR |
| `asset_price_currency` | string | The three-letter currency code of the currency used, e.g., USD, GBP, EUR. | USD | source_fidelity, trimmed, no_placeholder, currency_code, non_negative, missing text: null or N/A | ERROR |
| `asset_price_effective_date` | string (YYYY-MM-DD) | The associated date for the asset price in YYYY-MM-DD format. | 2026-12-25 | source_fidelity, trimmed, no_placeholder, date_yyyy_mm_dd, non_negative | ERROR |
| `asset_price_amount` | float | The price amount expressed in the original specified currency. | 50000.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `asset_price_amount_usd` | float | The price amount converted to U.S. dollars (USD). | 50000.1 | source_fidelity, numeric, float, non_negative | ERROR |
| `description_block` | string | The complete lot details or lot description as shown on the page. | Full description of the lot | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `image_url` | string | The URL or link to the image of the lot with the highest definition or largest size. | https://example.com | source_fidelity, trimmed, no_placeholder, url, missing text: null or N/A | ERROR |
| `asset_url` | string | The URL of the lot. | https://example.com | source_fidelity, trimmed, no_placeholder, url, missing text: null or N/A | ERROR |
| `title` | string | The main title or name of the item as displayed on the listing. | Charlie Watts Signed Photograph | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `memorabilia_type` | string | Identifies the type of memorabilia (Sports, Automotive, Pop Culture) | Pop Culture | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `personality` | string | Person linked to the item (athlete, driver, actor, creator, celebrity). | Charlie Watts | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `autographed` | boolean | Boolean (true/false): whether the item has an autograph. | true | source_fidelity, boolean | ERROR |
| `signed_by` | string | Name(s) of the person(s) who signed the item. | Charlie Watts | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `authentication` | string | Name of the authentication or grading company (e.g., PSA, JSA, Beckett). | PSA/DNA | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `certification_number` | string | A unique identifier assigned to a memorabilia by a grading or authentication company to verify the memorabilia's authenticity | PSA 12345678 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `year_of_issuance` | integer or null | The year the item was created, issued, released, or manufactured. | 2013 | source_fidelity, numeric, integer | ERROR |
| `condition` | string | The item's physical state or quality (e.g., minteger or null, excellent, worn). | fine | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `dimensions` | string | Physical size of the item with unit (e.g., height × width × depth or diameter). | 10 x 8 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `materials` | string | What the item is made of (e.g., fabric, paper, leather, metal). | fabric | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `limited_edition` | boolean | Boolean (true/false): whether the item is part of a limited edition. | false | source_fidelity, boolean | ERROR |
| `edition_number` | string | Edition information, e.g., “23/100” if part of a numbered release. | 15/20 | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `provenance` | string | Item’s history or ownership trail, if known. | From the personal collection of Jill Willis (former Executive Vice-president of Paisley Park) | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `manufacturer` | string | The company that made the item (e.g., Topps, Nike, Upper Deck). | MINI | source_fidelity, trimmed, no_placeholder, missing text: null or N/A | ERROR |
| `sport` | string | If memorabilia type is sports, The sport associated with the item (e.g., Baseball, Basketball). Otherwise, 'N/A' | Basketball | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `league` | string | If memorabilia type is sports, The official league or federation involved (e.g., NBA, NFL, MLB). Otherwise, 'N/A' | NBA | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `team` | string | If memorabilia type is sports, Team name (e.g., Chicago Bulls, Ferrari F1 Team). Otherwise, 'N/A' | Chicago Bulls | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `player` | string | If memorabilia type is sports, Name of the athlete linked to the item. Otherwise, 'N/A' | LeBron James | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `jersey_number` | string | If memorabilia type is sports, The jersey number worn by the player, if applicable. Otherwise, 'N/A' | 23 | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `game_used` | boolean | If memorabilia type is sports, Boolean (true/false): whether the item was used in an official game. Otherwise, 'N/A' | false | source_fidelity, boolean, conditional_na_allowed | ERROR |
| `rookie_item` | boolean | If memorabilia type is sports, Boolean (true/false): whether the item is from the athlete’s rookie year. Otherwise, 'N/A' | true | source_fidelity, boolean, conditional_na_allowed | ERROR |
| `match_event` | string | If memorabilia type is sports, The specific game or event the item relates to (e.g., World Series 1996). Otherwise, 'N/A' | Ohio High School D-III Championship | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `driver` | string | If memorabilia type is automotive, Name of the racing driver associated with the item. Otherwise, 'N/A' | Lewis Hamilton | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `series` | string | If memorabilia type is automotive, The racing series or competition (e.g., Formula 1, NASCAR). Otherwise, 'N/A' | Formula 1 | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `race_event` | string | If memorabilia type is automotive, Specific race or event (e.g., Monaco Grand Prix 2021). Otherwise, 'N/A' | Monaco Grand Prix 2021 | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `race_used` | boolean | If memorabilia type is automotive, Boolean: whether the item was used during a race. Otherwise, 'N/A' | true | source_fidelity, boolean, conditional_na_allowed | ERROR |
| `vehicle_model` | string | If memorabilia type is automotive, The vehicle make/model related to the item (e.g., Porsche 917K). Otherwise, 'N/A' | Mercedes-AMG F1 W12 | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `auto_memorabilia_type` | string | If memorabilia type is automotive, Type of automobile memorabilia (e.g. Helmet, Glove) Otherwise, 'N/A' | Racing Helmet | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `sponsor_logos` | string | If memorabilia type is automotive, Logos or brands visible on the item, often from team sponsors. Otherwise, 'N/A' | Petronas, Monster Energy, Tommy Hilfiger | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `franchise` | string | If memorabilia type is pop culture, Entertainment or media franchise (e.g., Marvel, Harry Potter). Otherwise, 'N/A' | Star Wars | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `character` | string | If memorabilia type is pop culture, Character the item is based on or related to (e.g., Darth Vader). Otherwise, 'N/A' | Darth Vader | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `actor_or_creator` | string | If memorabilia type is pop culture, Person involved in the creation or portrayal (e.g., Stan Lee, Tom Holland). Otherwise, 'N/A' | James Earl Jones | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `media_type` | string | If memorabilia type is pop culture, Type of media the item is from (e.g., Movie, TV Show, Comic Book). Otherwise, 'N/A' | Movie | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `publisher_or_studio` | string | If memorabilia type is pop culture, The studio or publisher that released the media (e.g., DC Comics, Lucasfilm). Otherwise, 'N/A' | Lucasfilm | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `issue_number` | string | If memorabilia type is pop culture, For comics, the specific issue number (e.g., #1, #181). Otherwise, 'N/A' | #181 | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |
| `prop_used` | boolean | If memorabilia type is pop culture, Boolean (true/false): whether the item was a screen-used or production-used prop. Otherwise, 'N/A' | true | source_fidelity, boolean, conditional_na_allowed | ERROR |
| `release_year` | integer or null | If memorabilia type is pop culture, Year the movie/show/comic was released. Otherwise, 'N/A' | 1977 | source_fidelity, numeric, integer, conditional_na_allowed | ERROR |
| `genre` | string | If memorabilia type is pop culture, Genre of the item’s media (e.g., sci-fi, horror, superhero). Otherwise, 'N/A' | Science Fiction | source_fidelity, trimmed, no_placeholder, conditional_na_allowed, missing text: null or N/A | ERROR |

## Watch

Process workbook: `Watch (1).xlsx`, `WatchV2!A1:D68` (67 mappings across 16 tables).

User-approved NULL policy overrides attribute requiredness: missing Watch groups use NULL references; partial brand/model data and missing boolean flags preserve NULL without sentinels or false defaults. Missing optional blank/nan/none/null strings normalize to NULL. See README for migration behavior and enum-list limits.

Feature count: 29

| Feature | Data Type | Definition | Sample | Rules | Severity |
|---|---|---|---|---|---|
| `source_name` | string | The auction house or marketplace where item was sold | Phillips | source_fidelity, string, no_placeholder, required | ERROR |
| `asset_type` | string | The class of asset where the item belongs | Watch | source_fidelity, string, no_placeholder, allowed_values, asset_type_match, required | ERROR |
| `location` | string | The city (country if city not available) where the asset was sold | New York | source_fidelity, string, no_placeholder, required | ERROR |
| `sale_id` | string | The ID that identifies the sale | NY080325 | source_fidelity, string, no_placeholder, required | ERROR |
| `sale_date` | string (YYYY-MM-DD) | The date when the auction or sale concluded | 2023-08-03T00:00:00 | source_fidelity, string, no_placeholder, date_yyyy_mm_dd | ERROR |
| `sale_title` | string | The title of the auction sale | Watches in New York | source_fidelity, string, no_placeholder | ERROR |
| `sale_url` | string | The link or URL to the main auction sale | https://www.phillips.com/auction/31934/lot/35/qi-baishi-1864-1957-peony/ | source_fidelity, string, no_placeholder, url | ERROR |
| `asset_number` | string | The lot number, e.g., 'Lot 20', 'Lot 57A'. | Lot 57A | source_fidelity, string, no_placeholder | ERROR |
| `description_block` | string | The complete lot details or lot description as shown on the page. | Full description of the lot | source_fidelity, string, no_placeholder | ERROR |
| `image_url` | string | The URL or link to the image of the lot with the highest definition or largest size. | https://example.com | source_fidelity, string, no_placeholder, url | ERROR |
| `asset_url` | string | The URL of the lot. | https://example.com | source_fidelity, string, no_placeholder, url | ERROR |
| `data_source` | string |  |  | string, required | ERROR |
| `id` | string |  |  | uuid, unique, source_fidelity, trimmed, required | ERROR |
| `brand` | string | The brand of the watch. | Rolex | source_fidelity, string, no_placeholder | ERROR |
| `model` | string | The full model name of the watch, including any specific edition or unique identifier, if available. | Submariner Date | source_fidelity, string, no_placeholder | ERROR |
| `case_material` | string | All materials used for the case, e.g., 'steel', 'stainless steel', 'gold', 'platinum', etc. | stainless steel | source_fidelity, string, no_placeholder | ERROR |
| `band_material` | string | Identify all materials used in the band or bracelet, e.g., 'stainless steel', 'gold', 'platinum', 'ceramic', etc. | stainless steel | source_fidelity, string, no_placeholder | ERROR |
| `dial_color` | string | Dial color or design of the watchface, e.g., 'skeletonized', 'off white', 'silvered blue', 'coin', 'diamond-set'. | black | source_fidelity, string, no_placeholder | ERROR |
| `gold_type` | string | The type of gold used in the watch, e.g., yellow gold, pink gold, rose gold, green gold, etc. | yellow gold | source_fidelity, string, no_placeholder | ERROR |
| `ref_no` | string | The alpha-numeric reference number for the watch. | 116610LN | source_fidelity, string, no_placeholder | ERROR |
| `year_manufactured` | integer or null | The year when the watch was manufactured. | 2020 | source_fidelity, numeric, integer, realistic_year | ERROR |
| `box` | integer or null (1 or 0) | 1 if the watch includes any document, such as a 'paper', 'document', 'certificate', 'booklet', 'receipt' or similar proof of authenticity, else 0. | 1 | source_fidelity, numeric, integer, binary_integer | ERROR |
| `papers` | integer or null (1 or 0) | 1 if the watch includes a box, container, case, or any similar packaging, else 0. | 1 | source_fidelity, numeric, integer, binary_integer | ERROR |
| `karats` | float or null | The karat value of the gold used in the watch. | 18.0 | source_fidelity, numeric, float, non_negative | ERROR |
| `gold_present` | integer or null (1 or 0) | 1 if the material gold are present in the watch, else 0. | 1 | source_fidelity, numeric, integer, binary_integer | ERROR |
| `diamonds_quantity` | integer or null | The quantity or number of diamonds used in the watch. | 12 | source_fidelity, numeric, integer, non_negative | ERROR |
| `diamonds` | integer or null (1 or 0) | 1 if diamonds are present in the watch, otherwise return 0. | 0 | source_fidelity, numeric, integer, binary_integer | ERROR |
| `case_size` | string | The watch's dimensions or case diameter in millimeters, removing the 'mm' unit and any trailing zeroes (e.g., '24 x 25') | 24 x 25 | source_fidelity, string, no_placeholder | ERROR |
| `condition` | string | The condition of the watch, classify as: 'excellent', 'very good', 'good', 'poor', 'very poor'. | excellent | source_fidelity, string, no_placeholder, allowed_values | ERROR |
