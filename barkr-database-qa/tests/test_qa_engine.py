from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from src.models import new_issue
from src.file_qa_engine import run_file_qa
from src.file_source import load_json_input
from src.notification import write_notification_summary
from src.qa_engine import QAExecution, VALIDATORS, build_summary, determine_status, run_qa
from src.report_generator import write_report
from src.rule_loader import load_rules
from src.sot_validator import SOTMapping, validate_db_value, validate_source_value
from src.validators.common import column_rule_config, configured_required_fields
from src.validators.source_url import _candidate_source_urls, _compare_source_value, _extract_century21_listing_status, _extract_source_fields, _fetch_jamesedition_capture, _field_check_details, _has_browser_challenge, _http_error_type, _jamesedition_capture_path, _listing_unavailable_reason, _requires_visible_listing_browser, _website_report_value, expected_value_from_source, value_appears_in_page, validate


RULES = {
    "status_policy": {
        "critical_if_any_critical": True,
        "fail_if_any_error": True,
        "warning_if_any_warning": True,
    },
    "table_rules": {
        "artist": {
            "artist_name": {
                "rules": ["required"]
            }
        }
    },
}


def test_status_pass():
    assert determine_status(0, 0, 0, RULES) == "PASS"


def test_status_warning():
    assert determine_status(0, 0, 1, RULES) == "WARNING"


def test_status_fail():
    assert determine_status(0, 1, 0, RULES) == "FAIL"


def test_status_critical():
    assert determine_status(1, 1, 1, RULES) == "CRITICAL"


def test_usd_pair_validator_is_registered():
    assert VALIDATORS["usd_pair_validation"] == ("usd_pair", "usd_pair_validation")


def test_source_url_validator_is_registered():
    assert VALIDATORS["source_url_validation"] == ("source_url", "source_url_validation")


def test_jamesedition_uses_manual_capture_instead_of_controlled_browser(tmp_path: Path):
    url = "https://www.jamesedition.com/real_estate/palm-cove-australia/example-17955341"
    assert not _requires_visible_listing_browser(url)
    assert not _requires_visible_listing_browser(
        "https://www.jamesedition.com.example.org/real_estate/example"
    )
    assert _jamesedition_capture_path(url).name == "17955341.html"

    missing = _fetch_jamesedition_capture(url, tmp_path / "17955341.html")
    assert missing["error_type"] == "WEBSITE_ACCESS_RESTRICTED"

    capture = tmp_path / "17955341.html"
    capture.write_text(
        "<html><head><title>Example Palm Cove Home</title></head>"
        "<body>Example Palm Cove Home AUD 2,500,000 For Sale</body></html>",
        encoding="utf-8",
    )
    fetched = _fetch_jamesedition_capture(url, capture)
    assert fetched["error"] is None
    assert "Example Palm Cove Home" in fetched["text"]
    assert _has_browser_challenge(
        "Just a moment... Verifying you are human. This may take a few seconds."
    )


def test_source_url_value_matching_handles_text_and_numbers():
    page_text = "Bonhams lot page: Lot 239, low estimate US$6,000, artist Pablo Picasso."
    assert value_appears_in_page("Pablo Picasso", page_text)
    assert value_appears_in_page(6000.0, page_text)
    assert not value_appears_in_page("Vincent van Gogh", page_text)


def test_source_url_expected_value_finds_creation_year():
    page_text = "Speaker Still Life (Gagosian pp.23-24), 2019 Screenprint in colors on wove paper."
    assert expected_value_from_source("creation_year_start", page_text) == 2019
    assert expected_value_from_source("creation_year_end", page_text) == 2019
    assert expected_value_from_source("artist_name", page_text) is None


def test_century21_status_allows_omitted_direction_in_displayed_address():
    page_text = """
    855 Main Street, Wytheville, VA 24382
    $75,000
    3 Beds
    1 Baths
    1,348 sq. ft.
    Single family
    Pending
    Listed by: Christopher Fox
    """
    url = "https://www.century21.com/va/wytheville/855-w-main-st/lid-P00800000HEA00X9YAnKDPprxbmnpFVWMoJ3F8lH"

    assert _extract_century21_listing_status(page_text, url) == "Pending"


def test_century21_status_allows_expanded_view_suffix_and_reports_evidence():
    page_text = """
    1085 High Lake View, Colorado Springs, CO 80906
    $1,000,000
    4 Beds
    4 Baths
    4,864 sq. ft.
    Single family
    Pending
    Listed by: Tony Casados, David A. Salgado
    """
    url = (
        "https://www.century21.com/co/colorado-springs/1085-high-lake-vw/"
        "lid-P00800000HApLVNHwQF8vGc8b5UDvSsjHjPXyRYe"
    )

    fields = _extract_source_fields(f"<html><body>{page_text}</body></html>", url)
    details = _field_check_details(
        {"availability_text": "Pending"}, [], page_text, fields, url
    )

    assert fields["availability_text"] == "Pending"
    assert fields["availability_text_evidence"]
    assert details[0]["status"] == "PASS"
    assert details[0]["website_value"] == "Pending"
    assert "Pending" in details[0]["website_evidence"]


def test_century21_status_uses_rendered_summary_after_earlier_seo_address():
    page_text = """
    88 Dunes Circle - A trusted home listing for sale in Cathedral City, CA featured on CENTURY 21
    """ + ("SEO marketing copy " * 100) + """
    88 Dunes Circle, Cathedral City, CA 92234
    $129,999
    3 Beds
    2 Baths
    1,440 sq. ft.
    Mobile / Manufactured
    Pending
    Listed by: Viridiana Mayorga
    """
    url = "https://www.century21.com/ca/cathedral-city/88-dunes-cir/lid-example"

    assert _extract_century21_listing_status(page_text, url) == "Pending"


def test_century21_status_recognizes_pending_land_listing():
    url = (
        "https://www.century21.com/va/rhoadesville/black-walnut-run-rd-lot-a/"
        "lid-P00800000H9SEN0jwO7MzshDjSBaAcZzftwkfayV"
    )
    page_text = """
    Black Walnut Run Rd Lot A, Rhoadesville, VA 22542
    $99,000
    2.1 Acres
    Lots / Land
    Pending
    Listed by: Teresa Stanley
    Office: Cowan Realty
    """

    assert _extract_century21_listing_status(page_text, url) == "Pending"

    fields = _extract_source_fields(f"<html><body><h1>Black Walnut Run Rd Lot A, Rhoadesville, VA 22542</h1>{page_text}</body></html>", url)
    details = _field_check_details(
        {"availability_text": "Pending"}, [], fields["search_text"], fields, url
    )

    assert fields["availability_text"] == "Pending"
    assert details[0]["status"] == "PASS"
    assert details[0]["website_value"] == "Pending"
    assert "Pending" in details[0]["website_evidence"]


def test_century21_status_prefers_structured_status_value_element():
    url = (
        "https://www.century21.com/homes/detail/me/wells/102-patriot-pl-lot-102/"
        "lid-P00800000H7ipJaa0Wcqmwo0pXGZYS1zP3hKWxA1"
    )
    page_html = """
    <html><body>
      <h1 class="title">41 Patriot Place #102, Wells, ME 04090</h1>
      <div>Unrelated recommendation marked Pending</div>
      <section class="property-detail-facets">
        <ul class="property-facets">
          <li>Condominium</li>
          <li class="any-listing-status-indicator">
            <span class="status-circle CLOSED"></span>
            <span class="status-value CLOSED DETAIL">Closed</span>
          </li>
        </ul>
      </section>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {
            "availability_text": "Closed",
            "listing_status": "closed",
            "listingstatus": "CLOSED",
        },
        [],
        fields["search_text"],
        fields,
        url,
    )

    assert fields["availability_text"] == "Closed"
    assert {detail["status"] for detail in details} == {"PASS"}
    assert {detail["website_value"] for detail in details} == {"Closed"}
    assert all("Closed" in detail["website_evidence"] for detail in details)


def test_century21_mls_number_uses_detail_listed_by_html():
    url = "https://www.century21.com/ga/example/123-example-rd/lid-example"
    page_html = """
    <html><body>
      <section class="detail-listed-by">
        <section class="attributions-module"></section>
        <div class="lb-row">
          <div><span class="label">Listed by</span><span class="divider">:</span><span class="data">Robin Milton, Rick Sleeper</span></div>
          <div><span class="label">Office</span><span class="divider">:</span><span class="data">Example Realty</span></div>
          <div>
            <span class="label">MLS#</span>
            <span class="divider">:</span>
            <span class="data">5191410</span>
          </div>
          <div><span class="label">Source</span><span class="divider">:</span><span class="data">GDAR</span></div>
        </div>
      </section>
      <section class="property-detail-price-summary"></section>
      <img src="/images/9999999_P00.jpg">
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {
            "mls_number": "5191410",
            "mlsnumber": "5191410",
            "listing_office_name": "Example Realty",
            "listingofficename": "Example Realty",
            "seller_text": "Example Realty",
            "agent_name": "Robin Milton",
            "agentname": "Robin Milton",
            "mlssource": "GDAR",
        },
        [],
        fields["search_text"],
        fields,
        url,
    )

    assert fields["mls_number"] == "5191410"
    assert fields["mls_number_evidence"] == "MLS#: 5191410"
    assert fields["listing_office_name"] == "Example Realty"
    assert fields["listing_office_name_evidence"] == "Office: Example Realty"
    assert fields["agent_name"] == "Robin Milton, Rick Sleeper"
    assert fields["agent_name_evidence"] == "Listed by: Robin Milton, Rick Sleeper"
    assert fields["mls_source"] == "GDAR"
    assert fields["mls_source_evidence"] == "Source: GDAR"
    assert {detail["status"] for detail in details} == {"PASS"}
    by_column = {detail["column"]: detail for detail in details}
    assert by_column["listingofficename"]["website_value"] == "Example Realty"
    assert by_column["listingofficename"]["website_evidence"] == "Office: Example Realty"
    assert by_column["agentname"]["website_value"] == "Robin Milton, Rick Sleeper"
    assert by_column["agentname"]["website_evidence"] == "Listed by: Robin Milton, Rick Sleeper"
    assert by_column["mlsnumber"]["website_value"] == "5191410"
    assert by_column["mlsnumber"]["website_evidence"] == "MLS#: 5191410"


def test_zero_photo_count_with_no_website_value_passes(monkeypatch):
    lot_url = (
        "https://www.century21.com/va/rhoadesville/black-walnut-run-rd-lot-a/"
        "lid-P00800000H9SEN0jwO7MzshDjSBaAcZzftwkfayV"
    )
    page_html = """
    <html><body>
      <h1 class="title">Black Walnut Run Rd Lot A, Rhoadesville, VA 22542</h1>
      <div>$99,000</div><div>2.1 Acres</div><div>Lots / Land</div><div>Pending</div>
      <div>Listed by: Teresa Stanley</div>
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", lot_url, 0)]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="real_estate",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "photo_count": SimpleNamespace(data_type="integer"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": fields["search_text"],
                "fields": fields,
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"real_estate": table},
        {"source_url_validation": {"source_backed_columns": ["photo_count"], "fail_on_unmatched_values": True}},
        "run-1",
    )
    details = _field_check_details(
        {"photo_count": 0}, result.issues, fields["search_text"], fields, lot_url
    )

    assert result.issues == []
    assert details[0]["status"] == "PASS"
    assert details[0]["website_value"] is None
    assert details[0]["website_evidence"] is None

    explicit_zero = _field_check_details(
        {"photo_count": 0}, [], "0 photos", {"photo_count": 0}, lot_url
    )[0]
    assert explicit_zero["status"] == "PASS"
    assert explicit_zero["website_value"] == 0


def test_century21_photo_count_uses_view_photo_total():
    url = (
        "https://www.century21.com/ut/heber-city/1270-w-stillwater-dr/"
        "lid-P00800000HCEmfKlTVeglxUzT8eBSM9oY4xrCeD2"
    )
    page_html = """
    <html><body>
      <section class="property-detail-photos">
        <div class="gallery">
          <button class="any-button-wrap image-button" aria-label="View main photo">
            <img class="full-image" src="photo-1.jpg">
          </button>
          <button class="any-button-wrap image-button" aria-label="View photo 2 of 52"></button>
          <button class="any-button-wrap image-button" aria-label="View photo 3 of 52"></button>
        </div>
      </section>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)
    comparison = _compare_source_value(
        "photo_count", 65, fields["photo_count"], fields, fields["search_text"], url
    )
    issue = SimpleNamespace(
        column_name="photo_count",
        status="FAIL",
        source_value=comparison.source_value,
        source_evidence=comparison.source_evidence,
        source_text=None,
        expected_value=fields["photo_count"],
        message=comparison.message,
    )
    detail = _field_check_details(
        {"photo_count": 65}, [issue], fields["search_text"], fields, url
    )[0]

    assert fields["photo_count"] == 52
    assert fields["photo_count_evidence"] == "View photo 2 of 52"
    assert comparison.status == "FAIL"
    assert comparison.source_value == 52
    assert detail["status"] == "FAIL"
    assert detail["website_value"] == 52
    assert detail["website_evidence"] == "View photo 2 of 52"


def test_century21_title_uses_visible_property_heading_not_seo_title():
    url = (
        "https://www.century21.com/homes/detail/tx/dickinson/3217-bolt-rope-dr/"
        "lid-P00800000H6u6F9Am6EIKuJ2aTIG45boyLtSqBL1"
    )
    visible_title = "3217 Bolt Rope Drive, Dickinson, TX 77539"
    seo_title = (
        "3217 Bolt Rope Drive - A trusted home listing marked as sold "
        "in Texas City, TX featured on CENTURY 21"
    )
    page_html = f"""
    <html>
      <head><title>{seo_title}</title></head>
      <body>
        <nav>CENTURY 21 Real Estate &gt; Texas &gt; Dickinson &gt; 3217 Bolt Rope Drive</nav>
        <h1>{visible_title}</h1>
        <div>3217 Bolt Rope Drive, Texas City, TX 77539</div>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)
    comparison = _compare_source_value(
        "title",
        "lid P00800000 H6 u6 F9 Am6 EIKu J2 a TIG45 boy Lt Sq BL1",
        fields["listing_title"],
        fields,
        fields["search_text"],
        url,
    )
    issue = SimpleNamespace(
        column_name="title",
        status="FAIL",
        source_value=comparison.source_value,
        source_evidence=comparison.source_evidence,
        source_text=None,
        expected_value=fields["listing_title"],
        message=comparison.message,
    )
    details = _field_check_details(
        {"title": "lid P00800000 H6 u6 F9 Am6 EIKu J2 a TIG45 boy Lt Sq BL1"},
        [issue],
        fields["search_text"],
        fields,
        url,
    )

    assert fields["title"] == seo_title
    assert fields["listing_title"] == visible_title
    assert comparison.status == "FAIL"
    assert details[0]["website_value"] == visible_title
    assert details[0]["website_evidence"] == visible_title


def test_century21_title_handles_double_hyphen_detail_slug():
    url = (
        "https://www.century21.com/homes/detail/md/olney/17805-buehler-rd--3/"
        "lid-P00800000H7Dxhwz7ckcdMtZlaG7TgDCdejFrgN7"
    )
    visible_title = "17805 Buehler Rd #119, Olney, MD 20832"
    seo_title = (
        "17805 Buehler Rd #119 - A trusted home listing marked as sold "
        "in OLNEY, MD featured on CENTURY 21"
    )
    page_html = f"""
    <html>
      <head><title>{seo_title}</title></head>
      <body>
        <nav>CENTURY 21 Real Estate &gt; Maryland &gt; Olney &gt; 17805 Buehler Rd #119</nav>
        <h1>{visible_title}</h1>
        <div><strong>17805 Buehler Rd #119</strong>, Olney, MD 20832</div>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)

    assert fields["title"] == seo_title
    assert fields["listing_title"] == visible_title


def test_century21_title_prefers_explicit_h1_when_url_starts_with_unit_number():
    url = (
        "https://www.century21.com/homes/detail/me/wells/102-patriot-pl-lot-102/"
        "lid-P00800000H7ipJaa0Wcqmwo0pXGZYS1zP3hKWxA1"
    )
    visible_title = "41 Patriot Place #102, Wells, ME 04090"
    seo_title = (
        "41 Patriot Place #102 - A trusted home listing for sale "
        "in Wells, ME featured on CENTURY 21"
    )
    page_html = f"""
    <html>
      <head><title>{seo_title}</title></head>
      <body>
        <nav>CENTURY 21 Real Estate &gt; Maine &gt; Wells &gt; 41 Patriot Place #102</nav>
        <h1 class="title" title="{visible_title}">{visible_title}</h1>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)

    assert fields["title"] == seo_title
    assert fields["listing_title"] == visible_title


def test_century21_zero_structured_price_is_null_when_no_price_is_visible():
    url = (
        "https://www.century21.com/homes/detail/tx/dickinson/3217-bolt-rope-dr/"
        "lid-P00800000H6u6F9Am6EIKuJ2aTIG45boyLtSqBL1"
    )
    page_html = """
    <html>
      <head>
        <script type="application/ld+json">
          {"@context":"https://schema.org","@type":"Product","offers":{"price":0}}
        </script>
      </head>
      <body>
        <h1>3217 Bolt Rope Drive, Dickinson, TX 77539</h1>
        <div>3217 Bolt Rope Drive, Texas City, TX 77539</div>
        <div>4 Beds</div><div>2 Baths</div><div>- sq. ft.</div>
        <div>Single family</div><div>Sold</div>
        <div>Listed by: Jared Turner</div>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {"price_text": None}, [], fields["search_text"], fields, url
    )

    assert fields.get("price") is None
    assert fields.get("price_display_value") is None
    assert fields.get("price_evidence") is None
    assert details[0]["status"] == "PASS"
    assert details[0]["website_value"] is None
    assert details[0]["website_evidence"] is None


def test_century21_visible_summary_price_overrides_zero_structured_price():
    url = "https://www.century21.com/ms/bay-springs/26-lakeview-dr/lid-example"
    page_html = """
    <html>
      <head>
        <script type="application/ld+json">
          {"@context":"https://schema.org","@type":"Product","offers":{"price":0}}
        </script>
      </head>
      <body>
        <h1>26 Lakeview Dr, Bay Springs, MS 39422</h1>
        <div>$55,000</div><div>3 Beds</div><div>2 Baths</div>
        <div>- sq. ft.</div><div>Single family</div><div>Pending</div>
        <div>Listed by: Courtney Edwards</div>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)

    assert fields["price"] == 55000
    assert fields["price_display_value"] == "$55,000"
    assert fields["price_evidence"] == "$55,000"


def test_century21_price_uses_property_detail_summary_html():
    url = "https://www.century21.com/va/ashby/example-home/lid-example"
    page_html = """
    <html>
      <head>
        <script type="application/ld+json">
          {"@context":"https://schema.org","@type":"Product","offers":{"price":0}}
        </script>
      </head>
      <body>
        <section class="property-detail-summary">
          <div class="summary-row"></div>
          <div class="price">$324,900</div>
          <div class="detail-media-stuff"></div>
        </section>
        <div>Recommended listing $999,999</div>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {"price_text": "$324,900"}, [], fields["search_text"], fields, url
    )

    assert fields["price"] == 324900
    assert fields["price_display_value"] == "$324,900"
    assert fields["price_evidence"] == "$324,900"
    assert details[0]["status"] == "PASS"
    assert details[0]["website_value"] == "$324,900"


def test_century21_missing_summary_price_does_not_use_recommendation_price():
    url = "https://www.century21.com/tx/dickinson/example-home/lid-example"
    page_html = """
    <html><body>
      <section class="property-detail-summary">
        <div class="summary-row"></div>
        <div class="detail-media-stuff"></div>
      </section>
      <div>Recommended listing $999,999</div>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {"price_text": None}, [], fields["search_text"], fields, url
    )

    assert fields.get("price") is None
    assert fields.get("price_display_value") is None
    assert fields.get("price_evidence") is None
    assert details[0]["status"] == "PASS"
    assert details[0]["website_value"] is None


def test_century21_summary_square_feet_is_not_mapped_to_lot_size():
    url = "https://www.century21.com/nj/bellmawr/444-colonial-rd/lid-example"
    page_html = """
    <html><body>
      <h1>444 Colonial Rd, Bellmawr, NJ 08031</h1>
      <div>$289,000</div><div>3 Beds</div><div>1 Baths</div>
      <div>912 sq. ft.</div><div>Single family</div><div>Pending</div>
      <div>Listed by: Yehuda Neustadt</div>
      <h2>New listings near 444 Colonial Rd</h2>
      <div>$179,500 Pending 32.82 Acres 63 Dogwood Hills Drive</div>
      <div>Listed by: Woodland Realty</div>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)

    assert fields["availability_text"] == "Pending"
    assert fields["listing_area"] == 912
    assert fields["listing_area_units"] == "sq. ft."
    assert fields["listing_area_display"] == "912 sq. ft."
    assert fields.get("lot_size") is None
    assert fields.get("lot_size_value") is None
    assert fields.get("lot_size_units") is None


def test_century21_listing_area_uses_property_facets_html():
    url = "https://www.century21.com/va/ashby/4861-s-valley-pike/lid-example"
    page_html = """
    <html>
      <head>
        <script type="application/ld+json">
          {
            "@context":"https://schema.org",
            "@type":"Product",
            "floorSize":{"@type":"QuantitativeValue","value":2500,"unitCode":"sq. ft."}
          }
        </script>
      </head>
      <body>
        <h1 class="title">4861 S Valley Pike, Ashby, VA 22801</h1>
        <section class="property-detail-facets">
          <ul class="property-facets">
            <li><b>3</b> Beds</li>
            <li><b>2</b> Baths</li>
            <li><b>2,535</b> sq. ft.</li>
            <li>Single family</li>
          </ul>
        </section>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {
            "listing_area": 2535,
            "listing_area_units": "sq. ft.",
            "listingarea": 2535,
            "listingareaunits": "sq. ft.",
        },
        [],
        fields["search_text"],
        fields,
        url,
    )

    assert fields["listing_area"] == 2535
    assert fields["listing_area_units"] == "sq. ft."
    assert fields["listing_area_display"] == "2,535 sq. ft."
    assert fields["listing_area_evidence"] == "2,535 sq. ft."
    assert {detail["status"] for detail in details} == {"PASS"}


def test_century21_listing_area_uses_structured_floor_size_when_card_is_absent():
    url = "https://www.century21.com/me/mexico/558-roxbury-rd/lid-example"
    page_html = """
    <html>
      <head>
        <script type="application/ld+json">
          {
            "@context":"https://schema.org",
            "@type":"Product",
            "name":"558 Roxbury Rd",
            "floorSize":{"@type":"QuantitativeValue","value":960,"unitCode":"sq. ft."}
          }
        </script>
      </head>
      <body>
        <h1 class="title">558 Roxbury Rd, Mexico, ME 04257</h1>
        <div>$175,000</div><div>3 Beds</div><div>1 Baths</div>
        <div>Single family</div><div>Active</div>
        <div>Listed by: Example Agent</div>
      </body>
    </html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {
            "listing_area": 960,
            "listing_area_units": "sq. ft.",
            "listingarea": 960,
            "listingareaunits": "sq. ft.",
        },
        [],
        fields["search_text"],
        fields,
        url,
    )

    assert fields["listing_area"] == 960
    assert fields["listing_area_units"] == "sq. ft."
    assert fields["listing_area_evidence"] == "Structured listing floorSize: 960 sq. ft."
    assert {detail["status"] for detail in details} == {"PASS"}
    assert all(detail["website_evidence"] == fields["listing_area_evidence"] for detail in details)


def test_century21_blank_square_feet_maps_only_to_listing_area_columns():
    url = "https://www.century21.com/ms/bay-springs/26-lakeview-dr/lid-example"
    page_html = """
    <html><body>
      <h1>26 Lakeview Dr, Bay Springs, MS 39422</h1>
      <div>$55,000</div><div>3 Beds</div><div>2 Baths</div>
      <div>- sq. ft.</div><div>Single family</div><div>Pending</div>
      <div>Listed by: Courtney Edwards</div>
      <section>Structure and exterior</section>
      <div>Lot area: 0.5 acres</div>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)
    details = _field_check_details(
        {
            "listing_area": None,
            "listing_area_units": "sq. ft.",
            "listingarea": None,
            "listingareaunits": "sq. ft.",
            "lotsize": 0.5,
            "lotsizeunits": "Acres",
        },
        [],
        fields["search_text"],
        fields,
        url,
    )
    by_column = {detail["column"]: detail for detail in details}

    assert fields.get("listing_area") is None
    assert fields.get("listing_area_units") is None
    assert fields["listing_area_evidence"].startswith("- sq. ft")
    assert fields["lot_size_value"] == 0.5
    assert fields["lot_size_units"] == "Acres"
    for column in ("listing_area", "listingarea", "listing_area_units", "listingareaunits"):
        assert by_column[column]["status"] == "PASS"
        assert by_column[column]["website_value"] is None
        assert by_column[column]["website_evidence"].startswith("- sq. ft")
    for column in ("lotsize", "lotsizeunits"):
        assert by_column[column]["status"] == "PASS"
        assert by_column[column]["website_evidence"].lower() == "lot area: 0.5 acres"

def test_century21_lotsize_aliases_use_labeled_lot_area_not_living_area():
    url = "https://www.century21.com/ms/bay-springs/26-lakeview-dr/lid-example"
    page_html = """
    <html><body>
      <h1>26 Lakeview Drive, Bay Springs, MS 39422</h1>
      <div>$55,000</div><div>3 Beds</div><div>2 Baths</div>
      <div>1,384 sq. ft.</div><div>Single family</div><div>Active</div>
      <div>Listed by: Example Realty</div>
      <section>Structure and exterior</section>
      <div>Lot area: 0.5 acres</div>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)
    lot_value = fields["lot_size_value"]
    lot_units = fields["lot_size_units"]

    assert lot_value == 0.5
    assert lot_units == "Acres"
    assert _compare_source_value(
        "lotsize", 0.5, lot_value, fields, fields["search_text"], url
    ).status == "PASS"
    assert _compare_source_value(
        "lotsizeunits", "Acres", lot_units, fields, fields["search_text"], url
    ).status == "PASS"
    assert _compare_source_value(
        "lotsize", 0.75, lot_value, fields, fields["search_text"], url
    ).status == "FAIL"
    assert _website_report_value("lotsize", lot_value, fields) == 0.5
    assert _website_report_value("lotsizeunits", lot_units, fields) == "Acres"
    assert fields["lot_size_evidence"].lower() == "lot area: 0.5 acres"

    details = _field_check_details(
        {
            "listing_area": 1384,
            "listing_area_units": "sq. ft.",
            "listingarea": 1384,
            "listingareaunits": "sq. ft.",
            "lot_size": "0.5 Acres",
            "lot_size_value": 0.5,
            "lot_size_units": "Acres",
            "lotsize": 0.5,
            "lotsizeunits": "Acres",
        },
        [],
        fields["search_text"],
        fields,
        url,
    )
    by_column = {detail["column"]: detail for detail in details}
    for column in ("listing_area", "listing_area_units", "listingarea", "listingareaunits"):
        assert by_column[column]["status"] == "PASS"
        assert by_column[column]["website_evidence"].startswith("1,384 sq. ft")
    for column in ("lot_size", "lot_size_value", "lot_size_units", "lotsize", "lotsizeunits"):
        assert by_column[column]["status"] == "PASS"
        assert by_column[column]["website_evidence"].lower() == "lot area: 0.5 acres"

    unavailable = _field_check_details(
        {"lotsize": 0.5, "lotsizeunits": "Acres"},
        [],
        None,
        {},
        url,
        "Cannot check values because the page could not be fetched: HTTP 404",
    )
    assert {detail["status"] for detail in unavailable} == {"REVIEW"}


def test_century21_does_not_read_living_area_before_lot_label_as_lot_size():
    url = "https://www.century21.com/ca/cathedral-city/88-dunes-cir/lid-example"
    page_html = """
    <html><body>
      <h1>88 Dunes Circle, Cathedral City, CA 92234</h1>
      <div>$129,999</div><div>3 Beds</div><div>2 Baths</div>
      <div>1,440 sq. ft.</div><div>Mobile / Manufactured</div><div>Pending</div>
      <div>Listed by: Viridiana Mayorga</div>
      <section>Rooms and interior</section>
      <div>Living area: 1,440 sq. ft.</div>
      <section>Structure and exterior</section>
      <div>Lot area: 0 Acres</div>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)

    assert fields["listing_area"] == 1440
    assert fields["listing_area_units"] == "sq. ft."
    assert fields["lot_size"] == "0 Acres"
    assert fields["lot_size_value"] == 0
    assert fields["lot_size_units"] == "Acres"
    assert fields["lot_size_evidence"].lower() == "lot area: 0 acres"
    assert _compare_source_value(
        "lot_size_value", 0, fields["lot_size_value"], fields, fields["search_text"], url
    ).status == "PASS"
    assert _compare_source_value(
        "lotsize", 0, fields["lot_size_value"], fields, fields["search_text"], url
    ).status == "PASS"


def test_century21_ignores_listing_area_from_new_listing_cards():
    url = "https://www.century21.com/va/galax/63-starview-ln/lid-example"
    page_text = """
    63 Starview Lane, Galax, VA 24333
    $27,000
    Land
    Active
    Listed by: Example Realty
    Home facts
    Lot area: 0.18 acres
    New listings near 63 Starview Lane
    $185,000 Active 2 beds 2 baths 1,161 sq. ft.
    1320 Martha Knob, Galax, VA 24333
    Listed by: Fancy Gap Mountain Realty LLC
    """

    fields = _extract_source_fields(f"<html><body>{page_text}</body></html>", url)
    details = _field_check_details(
        {
            "listing_area": None,
            "listing_area_units": "sq. ft.",
            "listingarea": None,
            "listingareaunits": "sq. ft.",
        },
        [],
        fields["search_text"],
        fields,
        url,
    )

    assert fields.get("listing_area") is None
    assert "1,161 sq. ft." not in fields["search_text"]
    assert {detail["status"] for detail in details} == {"PASS"}
    assert {detail["website_value"] for detail in details} == {None}


def test_missing_website_listing_area_unit_reports_null_website_value():
    issue = SimpleNamespace(
        column_name="listing_area_units",
        status="FAIL",
        source_value=None,
        source_evidence=None,
        source_text=None,
        expected_value="value present in the fetched page text or structured data",
        message="listing_area_units value was not found on the fetched lot page.",
    )

    details = _field_check_details(
        {"listing_area_units": "sq. ft."},
        [issue],
        "63 Starview Lane 0.18 Acres Lots / Land Pending",
        {},
        "https://www.century21.com/va/galax/63-starview-ln/lid-example",
    )

    assert details[0]["status"] == "FAIL"
    assert details[0]["website_value"] is None
    assert details[0]["website_evidence"] is None


def test_unavailable_page_marks_null_columns_review():
    details = _field_check_details(
        {"listing_area": None, "listing_area_units": None},
        [],
        None,
        {},
        "https://www.century21.com/404",
        "Cannot check values because the listing page is unavailable.",
    )

    assert {detail["status"] for detail in details} == {"REVIEW"}
    assert {detail["website_value"] for detail in details} == {None}


def test_century21_report_uses_status_chip_and_marks_missing_lot_size_unlisted():
    url = "https://www.century21.com/nj/bellmawr/444-colonial-rd/lid-example"
    page_text = """
    444 Colonial Rd, Bellmawr, NJ 08031
    $289,000 3 Beds 1 Baths 912 sq. ft. Single family Pending
    Listed by: Yehuda Neustadt
    New listings near 444 Colonial Rd
    $179,500 Pending 32.82 Acres 63 Dogwood Hills Drive
    """
    fields = _extract_source_fields(f"<html><body>{page_text}</body></html>", url)
    details = _field_check_details(
        {
            "listing_status": "pending",
            "lot_size": "0 Acres",
            "lot_size_value": 0,
            "lot_size_units": "Acres",
        },
        [],
        page_text,
        fields,
        url,
    )
    by_column = {detail["column"]: detail for detail in details}

    assert by_column["listing_status"]["website_value"] == "Pending"
    assert by_column["listing_status"]["status"] == "PASS"
    for column in ("lot_size", "lot_size_value", "lot_size_units"):
        assert by_column[column]["website_value"] is None
        assert by_column[column]["website_evidence"] == "Lot size is not listed on the Century 21 page."


def test_lot_size_value_matches_unit_bearing_website_lot_size():
    url = "https://www.century21.com/va/example/10-main-st/lid-example"
    page_html = """
    <html><body>
      <h1>10 Main Street</h1>
      <div>1,850 sq. ft.</div>
      <section>Property details</section>
      <div>Lot Size: 912 sq. ft.</div>
    </body></html>
    """

    fields = _extract_source_fields(page_html, url)

    assert fields["lot_size_value"] == 912
    assert fields["lot_size"] == "912 sq. ft."
    assert fields["lot_size_units"] == "sq. ft."
    assert _compare_source_value(
        "lot_size_value", 912, fields["lot_size_value"], fields, fields["search_text"], url
    ).status == "PASS"
    assert _compare_source_value(
        "lot_size", "912 sq.ft", fields["lot_size"], fields, fields["search_text"], url
    ).status == "PASS"


def test_loaded_page_without_matching_value_is_fail(monkeypatch):
    lot_url = "https://example.com/listing/1"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", lot_url, "Expected seller")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="real_estate",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "seller_text": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "The listing page loaded successfully, but shows a different seller.",
                "fields": {"search_text": "The listing page loaded successfully, but shows a different seller."},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"real_estate": table},
        {"source_url_validation": {"source_backed_columns": ["seller_text"]}},
        "run-1",
    )

    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"


def test_removed_listing_screen_is_review_instead_of_field_failures(monkeypatch):
    lot_url = "https://www.century21.com/ut/salt-lake-city/1222-e-900-s/lid-example"
    unavailable_text = """
    Sorry, we couldn't find this property
    This property may have been sold or taken off the market.
    """
    progress = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", lot_url, "$625,000")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="real_estate",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "price_text": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": None,
                "error": _listing_unavailable_reason(unavailable_text),
                "error_type": "LISTING_UNAVAILABLE",
            }
        },
    )

    result = validate(
        FakeConn(),
        {"real_estate": table},
        {
            "source_url_validation": {
                "source_backed_columns": ["price_text"],
                "record_progress_callback": lambda *args: progress.append(args),
            }
        },
        "run-1",
    )

    assert _listing_unavailable_reason(unavailable_text)
    assert result.issues[0].status == "REVIEW"
    assert result.issues[0].rule_id == "SRC-VERIFY-LISTING_UNAVAILABLE"
    assert progress[0][3] == "REVIEW"
    assert progress[0][5][0]["status"] == "REVIEW"


def test_content_not_found_and_redirected_404_are_unavailable_pages():
    page_text = """
    CENTURY 21 Real Estate > Content not found
    Content not found
    The url was not found.
    """

    assert _listing_unavailable_reason(page_text) == (
        "The website loaded an unavailable-listing page: content not found."
    )
    assert _listing_unavailable_reason("CENTURY 21", "https://www.century21.com/404") == (
        "The website redirected the listing to its /404 page."
    )


def test_source_url_creation_year_handles_ranges_and_single_years():
    range_text = "Untitled, 1950 - 1974 oil on canvas."
    assert expected_value_from_source("creation_year_start", range_text) == 1950
    assert expected_value_from_source("creation_year_end", range_text) == 1974

    single_text = "Untitled, 1950 oil on canvas."
    assert expected_value_from_source("creation_year_start", single_text) == 1950
    assert expected_value_from_source("creation_year_end", single_text) == 1950

    artist_life_dates = "Rembrandt Harmensz van Rijn (1606-1669)\nSelf-Portrait Etching at a Window, 1648 Etching on paper."
    assert expected_value_from_source("creation_year_start", artist_life_dates) == 1648
    assert expected_value_from_source("creation_year_end", artist_life_dates) == 1648


def test_source_url_artist_life_dates_split_birth_and_death():
    lot_url = "https://www.bonhams.com/auction/31873/lot/81/francis-bacon-1909-1992-metropolitan-museum-of-art/"
    page_html = """
    <html><body>
      LOT 81
      Francis Bacon
      (1909-1992)
      Metropolitan Museum of Art
      Lithograph in colors on Arches paper.
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    assert fields["artist_name"] == "Francis Bacon"
    assert fields["artist_birth"] == "1909"
    assert fields["artist_death"] == "1992"
    assert fields.get("creation_years") is None


def test_source_url_creation_year_compares_expected_value(monkeypatch):
    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [
                (
                    "record-1",
                    "https://example.com/lot-215",
                    "Lot 215",
                    "Property header. Speaker Still Life, 2019 Screenprint in colors on wove paper.",
                    None,
                    2018,
                )
            ]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "lot_number": SimpleNamespace(data_type="text"),
            "description_block": SimpleNamespace(data_type="text"),
            "creation_year_start": SimpleNamespace(data_type="integer"),
            "creation_year_end": SimpleNamespace(data_type="integer"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            "https://example.com/lot-215": {
                "text": "Speaker Still Life, 2019 Screenprint in colors on wove paper.",
                "fields": {
                    "lot_number": "Lot 215",
                    "description": "Speaker Still Life, 2019 Screenprint in colors on wove paper.",
                    "creation_year": 2019,
                    "search_text": "Speaker Still Life, 2019 Screenprint in colors on wove paper.",
                },
                "error": None,
            }
        },
    )
    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_mismatch": "ERROR"}}, "run-1")
    creation_issues = [issue for issue in result.issues if issue.column_name in {"creation_year_start", "creation_year_end"}]
    assert [issue.rule_id for issue in creation_issues] == ["SRC-VERIFY-MISMATCH", "SRC-VERIFY-MISMATCH"]
    assert all(issue.expected_value == 2019 for issue in creation_issues)
    assert all(issue.category == "SOURCE_VERIFICATION" for issue in creation_issues)


def test_source_url_requires_exact_lot_url(monkeypatch):
    class FakeConn:
        def cursor(self):
            raise AssertionError("validator should not query tables without lot_url")

    table = SimpleNamespace(
        name="auction_only_table",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "auction_url": SimpleNamespace(data_type="text"),
            "artist_name": SimpleNamespace(data_type="text"),
        },
    )
    result = validate(FakeConn(), {"auction_only_table": table}, {}, "run-1")
    assert result.checks == 0
    assert result.issues == []


def test_source_url_reports_missing_evidence_as_not_found_without_forcing_mismatch(monkeypatch):
    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", "https://example.com/lot/10", "Not On Page")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "artist_name": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            "https://example.com/lot/10": {
                "text": "Lot 10\nTitle: Untitled",
                "fields": {"lot_number": "Lot 10", "search_text": "Lot 10\nTitle: Untitled"},
                "error": None,
            }
        },
    )
    result = validate(FakeConn(), {"artwork": table}, {"severities": {"source_verification_not_verifiable": "WARNING"}}, "run-1")
    # Binary PASS/FAIL report policy: a field the page gives no evidence for is a FAIL
    # (SRC-VERIFY-NOT-FOUND), not a contradiction (SRC-VERIFY-MISMATCH) and not a PASS.
    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"
    assert result.issues[0].rule_id == "SRC-VERIFY-NOT-FOUND"
    assert result.issues[0].comparison_method == "NO_FIELD_SPECIFIC_EVIDENCE"


def test_source_url_reports_website_blocked_status(monkeypatch):
    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", "https://example.com/lot/10", "Lot 10")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "lot_number": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            "https://example.com/lot/10": {"text": None, "error": "HTTP 403", "error_type": "WEBSITE_BLOCKED"}
        },
    )
    result = validate(FakeConn(), {"artwork": table}, {"severities": {"source_verification_unreachable": "WARNING"}}, "run-1")
    assert len(result.issues) == 1
    assert result.issues[0].status == "REVIEW"
    assert result.issues[0].rule_id == "SRC-VERIFY-WEBSITE_BLOCKED"
    assert result.issues[0].category == "SOURCE_VERIFICATION"


def test_source_url_classifies_rate_limit_and_hindman_freemans_alias():
    assert _http_error_type(429) == "WEBSITE_RATE_LIMITED"
    assert _http_error_type(403) == "WEBSITE_ACCESS_RESTRICTED"
    assert _candidate_source_urls("https://hindmanauctions.com/auctions/2061-western-and-contemporary-native-american-art-online/lot/459") == [
        "https://hindmanauctions.com/auctions/2061-western-and-contemporary-native-american-art-online/lot/459",
        "https://freemansauction.com/auction/2061-western-and-contemporary-native-american-art-online/lot/459",
    ]


def test_source_url_bypasses_ai_generated_subject_matter(monkeypatch):
    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            raise AssertionError("subject_matter should not be queried for source verification")

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "subject_matter": SimpleNamespace(data_type="text"),
        },
    )

    result = validate(
        FakeConn(),
        {"bonhams_artwork": table},
        {
            "source_url_validation": {"source_backed_columns": ["subject_matter"]},
            "severities": {"source_verification_not_verifiable_info": "INFO"},
        },
        "run-1",
    )

    assert result.checks == 0
    assert result.issues == []
    assert result.errors == []


def test_source_url_verifies_bonhams_artwork_semantic_fields(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/215/jonas-wood-born-1977-speaker-still-life/"
    page_html = """
    <html><head><title>Jonas Wood (born 1977) | Bonhams</title></head>
    <body>
      LOT 215
      Jonas Wood
      (born 1977)
      Speaker Still Life
      PRINTS & MULTIPLES
      13 April 2026, 12:00 EDT
      New York
      Sold for US$5,120 inc. premium
      Property from the Collections of Master Printer Jean Milant and Cirrus Editions
      Jonas Wood (born 1977)
      Speaker Still Life (Gagosian pp.23-24), 2019
      Screenprint in colors on wove paper, signed in pencil, dated and numbered 7/80,
      co-published by WKS Editions, Los Angeles, with the blindstamp of the co-publisher/printer,
      Cirrus Editions, Los Angeles, the full sheet.
      sheet 39 1/2 x 29 5/8in (100.3 x 75.2cm)
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [
                (
                    "record-215",
                    lot_url,
                    "Lot 215",
                    "Bonhams",
                    "31873",
                    "Prints & Multiples",
                    "2026-04-13",
                    "New York",
                    "USD",
                    5120.0,
                    "Jonas Wood",
                    "1977",
                    "Speaker Still Life",
                    "prints",
                    "Screenprint in colors on wove paper",
                    None,
                    "29.625",
                    "39.5",
                    "in",
                    "yes",
                    "yes",
                    None,
                    2019,
                    None,
                )
            ]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "lot_number": SimpleNamespace(data_type="text"),
            "auction_house": SimpleNamespace(data_type="text"),
            "sale_id": SimpleNamespace(data_type="text"),
            "auction_title": SimpleNamespace(data_type="text"),
            "sale_date": SimpleNamespace(data_type="date"),
            "location": SimpleNamespace(data_type="text"),
            "currency": SimpleNamespace(data_type="text"),
            "ah_bp_price": SimpleNamespace(data_type="numeric"),
            "artist_name": SimpleNamespace(data_type="text"),
            "artist_birth": SimpleNamespace(data_type="text"),
            "artwork_title": SimpleNamespace(data_type="text"),
            "medium": SimpleNamespace(data_type="text"),
            "material": SimpleNamespace(data_type="text"),
            "length": SimpleNamespace(data_type="numeric"),
            "width": SimpleNamespace(data_type="numeric"),
            "height": SimpleNamespace(data_type="numeric"),
            "unit": SimpleNamespace(data_type="text"),
            "signed": SimpleNamespace(data_type="text"),
            "dated": SimpleNamespace(data_type="text"),
            "creation_year_start": SimpleNamespace(data_type="integer"),
            "creation_year_end": SimpleNamespace(data_type="integer"),
            "edition": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )
    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_not_verifiable": "WARNING", "source_verification_mismatch": "ERROR"}}, "run-1")

    assert [issue.column_name for issue in result.issues] == []
    assert result.checks == 19


def test_source_url_location_uses_sale_context_not_unrelated_city():
    lot_url = "https://www.bonhams.com/auction/30843/lot/83/mark-rossi-born-1951-reclining-rabbit-14-in-high/"
    page_html = """
    <html><body>
      <h1>Mark Rossi</h1>
      <p>Reclining Rabbit 14 in. high</p>
      <aside>Our specialists are also available in New York.</aside>
      <section>
        <h2>CALIFORNIA &amp; WESTERN ART</h2>
        <p>16 April 2025, 13:00 PDT</p>
        <p>Los Angeles</p>
      </section>
      <h3>Provenance</h3>
      <p>Private collection, Oregon.</p>
    </body></html>
    """

    fields = _extract_source_fields(page_html, lot_url)

    assert fields["location"] == "Los Angeles"


def test_source_url_bonhams_artist_ignores_follow_recommendation(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31103/lot/332/man-ray-american-1890-1976-julie-aquatint-in-colours-1970-on-japon-paper/"
    page_html = """
    <html><body>
      <nav>Prints &amp; Multiples x L.S. Lowry / Man Ray (American, 1890-1976)</nav>
      <main>
        <div>LOT 332</div>
        <h1>Man Ray</h1>
        <p>(American, 1890-1976)</p>
        <h2>Julie (Anselmino 9)</h2>
        <p>Aquatint in colours, 1970, on Arches wove paper, signed and numbered.</p>
      </main>
      <aside>Follow&nbsp; Vivienne Westwood</aside>
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-332", lot_url, "Prints & Multiples x L.S. Lowry", "Man Ray")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "auction_title": SimpleNamespace(data_type="text"),
            "artist_name": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    result = validate(
        FakeConn(),
        {"bonhams_artwork": table},
        {"severities": {"source_verification_mismatch": "ERROR"}},
        "run-1",
    )

    assert fields["artist_name"] == "Man Ray"
    assert fields["auction_title"] == "Prints & Multiples"
    assert result.issues == []


def test_source_url_artist_life_dates_use_artist_context_not_recommendation():
    lot_url = "https://www.bonhams.com/auction/31103/lot/332/man-ray-american-1890-1976-julie-aquatint-in-colours-1970-on-japon-paper/"
    page_html = """
    <html><body>
      <nav>Prints &amp; Multiples x L.S. Lowry / Man Ray (American, 1890-1976)</nav>
      <main>
        <div>LOT 332</div>
        <h1>Man Ray</h1>
        <p>(American, 1890-1976)</p>
        <h2>Julie (Anselmino 9)</h2>
      </main>
      <aside>Follow&nbsp; Vivienne Westwood (1941-2022)</aside>
    </body></html>
    """

    fields = _extract_source_fields(page_html, lot_url)

    assert fields["artist_name"] == "Man Ray"
    assert fields["artist_birth"] == "1890"
    assert fields["artist_death"] == "1976"
    assert fields["artwork_title"] == "Julie"


def test_source_url_allows_material_supported_by_page_text(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31103/lot/332/man-ray-american-1890-1976-julie-aquatint-in-colours-1970-on-japon-paper/"
    page_html = """
    <html><body>
      <main>
        <div>LOT 332</div>
        <h1>Man Ray</h1>
        <p>(American, 1890-1976)</p>
        <h2>Julie (Anselmino 9)</h2>
        <p>Aquatint in colours, 1970, on Arches wove paper, signed and numbered 73/90 in pencil.</p>
      </main>
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-332", lot_url, "Aquatint in colours, Arches wove paper")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "material": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    result = validate(
        FakeConn(),
        {"bonhams_artwork": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_avoids_bonhams_parser_artifact_mismatches(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/1/rembrandt-harmensz-van-rijn-1606-1669-self-portrait-etching-at-a-window/"
    page_html = """
    <html><head>
      <title>Bonhams : Rembrandt Harmensz van Rijn (1606-1669); Self-Portrait Etching at a Window;</title>
    </head>
    <body>
      LOT 1
      Rembrandt Harmensz van Rijn
      (1606-1669)
      Self-Portrait Etching at a Window
      PRINTS & MULTIPLES
      Sold for US$3,200 inc. premium
      Etching and drypoint laid paper with partial indecipherable watermark (Bartsch 22)
      sheet 6 x 5in
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [
                (
                    "record-1",
                    lot_url,
                    "Self-Portrait Etching at a Window",
                    "Etching and drypoint laid paper with partial indecipherable watermark",
                    "no",
                    2500.0,
                )
            ]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "artwork_title": SimpleNamespace(data_type="text"),
            "material": SimpleNamespace(data_type="text"),
            "signed": SimpleNamespace(data_type="text"),
            "ah_price": SimpleNamespace(data_type="numeric"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )
    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_not_verifiable": "WARNING", "source_verification_mismatch": "ERROR"}}, "run-1")

    assert fields["artwork_title"] == "Self-Portrait Etching at a Window"
    assert [issue.column_name for issue in result.issues] == []


def test_source_url_does_not_use_unrelated_signed_keyword(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/1/rembrandt-harmensz-van-rijn-1606-1669-self-portrait-etching-at-a-window/"
    page_html = """
    <html><head>
      <title>Bonhams : Rembrandt Harmensz van Rijn (1606-1669); Self-Portrait Etching at a Window;</title>
    </head>
    <body>
      LOT 1
      Rembrandt Harmensz van Rijn
      (1606-1669)
      Self-Portrait Etching at a Window (Bartsch, Hollstein 22, Hind 229, New Hollstein 240), 1648
      Etching and drypoint laid paper with partial indecipherable watermark, New Hollstein's eighth state (of 9), with diagonal lines added to the chin and upper lip, with margins.
      plate 6 3/8 x 5 1/8in (16 x 13cm)
      sheet 6 9/16 x 5 5/16in (16.7 x 13.5cm)

      LOT 2
      Unrelated work
      Screenprint in colors on wove paper, signed in pencil, dated and numbered 7/80.
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", lot_url, "no")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "signed": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )
    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_not_verifiable": "WARNING", "source_verification_mismatch": "ERROR"}}, "run-1")

    assert fields.get("signed") is None
    assert result.issues == []


def test_source_url_accepts_dimension_value_from_any_dimension_row(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/3/rembrandt-dimensions/"
    page_html = """
    <html><body>
      LOT 3
      Rembrandt Harmensz van Rijn
      (1606-1669)
      The Small Lion Hunt with Two Lions
      Etching and drypoint on laid paper.
      plate 6 5/8 x 9 1/4in
      image 8 x 24 1/2in
      sheet 10 1/8 x 13 1/2in
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-3", lot_url, "13.5", "10.125")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "width": SimpleNamespace(data_type="numeric"),
            "height": SimpleNamespace(data_type="numeric"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_mismatch": "ERROR"}}, "run-1")

    assert str(fields["width"]) == "9.25"
    assert "13.5" in {str(value) for value in fields["width_values"]}
    assert "10.125" in {str(value) for value in fields["height_values"]}
    assert result.issues == []


def test_source_url_description_excludes_artist_heading(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/999/jeff-koons-born-1955-balloon-dog-blue/"
    source_description = (
        "Jeff Koons (born 1955)\n"
        "Balloon Dog (Blue), 2021\n"
        "Metallic porcelain multiple in blue, stamp signed, titled, dated and numbered on the underside 432/799 "
        "(there were also 50 artist's proofs), published by Bernardaud, Limoges, France, contained in original box "
        "and accompanied by plexiglass case.\n"
        "overall 15 3/4 x 18 7/8 x 6 3/16in (40 x 47.9 x 15.7cm)"
    )
    database_description = (
        "Balloon Dog (Blue), 2021\r\n"
        "Metallic porcelain multiple in blue, stamp signed, titled, dated and numbered on the underside 432/799 "
        "(there were also 50 artist's proofs), published by Bernardaud, Limoges, France, contained in original box "
        "and accompanied by plexiglass case.\t"
        "overall 15 3/4 x 18 7/8 x 6 3/16in (40 x 47.9 x 15.7cm)"
    )
    page_html = f"""
    <html><head>
      <script type="application/ld+json">
        {{"@context":"https://schema.org","@type":"Product","description":{source_description!r}}}
      </script>
    </head><body>
      LOT 999
      {source_description}
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-999", lot_url, database_description)]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "description_block": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )
    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_mismatch": "ERROR"}}, "run-1")

    assert fields["description_block"].startswith("Balloon Dog (Blue), 2021")
    assert "Jeff Koons" not in fields["description_block"]
    assert result.issues == []


def test_source_url_extracts_bonhams_footnotes_provenance(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/1/rembrandt-harmensz-van-rijn-1606-1669-self-portrait-etching-at-a-window/"
    database_provenance = (
        "Rudolf Peltzer, Cologne (Lugt 2231)\n"
        "Ketterer Kunst GmbH & Co. KG, Munich, Old Master and Art of 19th Century, 14 May 2011, Lot 58\n"
        "Acquired directly from the above by the present owner"
    )
    source_biography = (
        "Rudolf Peltzer (1825-1910) began collecting in 1860 and was an avid Old Master painting, "
        "prints and drawings collector. His prints included the works of Rembrandt, Dürer and French "
        "portraitists. Peltzer strove to include all schools and all major engravers in his collection."
    )
    page_html = f"""
    <html><body>
      <main>
        <h1>LOT 1</h1>
        <div>Rembrandt Harmensz van Rijn</div>
        <div>(1606-1669)</div>
        <div>Self-Portrait Etching at a Window</div>
        <p>Etching and drypoint laid paper with partial indecipherable watermark.</p>
      </main>
      <section>
        <h2>Footnotes</h2>
        <h3>Provenance</h3>
        <p>Rudolf Peltzer, Cologne (Lugt 2231)</p>
        <p>Ketterer Kunst GmbH &amp; Co. KG, Munich, Old Master and Art of 19th Century, 14 May 2011, Lot 58</p>
        <p>Acquired directly from the above by the present owner</p>
        <p>{source_biography}</p>
        <h3>Literature</h3>
        <p>New Hollstein 240.</p>
      </section>
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", lot_url, database_provenance)]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "provenance": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_mismatch": "ERROR"}}, "run-1")

    assert fields["provenance"].startswith("Rudolf Peltzer, Cologne")
    assert "Ketterer Kunst GmbH & Co. KG" in fields["provenance"]
    assert source_biography in fields["provenance"]
    assert fields["provenance_evidence"].startswith("Provenance\n")
    assert "Literature" not in fields["provenance"]
    assert result.issues == []


def test_source_url_allows_supported_title_edition_and_item_count(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/6/francisco-jose-de-goya-y-lucientes-1746-1828-los-desastres-de-la-guerra-80/"
    page_html = """
    <html><head>
      <title>Bonhams : Francisco José de Goya y Lucientes (1746-1828); Los Desastres de la Guerra 80;</title>
    </head><body>
      Lot 6
      Francisco José de Goya y Lucientes
      (1746-1828)
      Los Desastres de la Guerra 80
      Prints & Multiples
      13 April 2026, 12:00 EDT
      New York
      Sold for US$17,920 inc. premium
      Los Desastres de la Guerra (Harris 121-200, Delteil 120-199), 1812
      The complete set, comprising 80 etchings with burnished aquatint, drypoint and engraving on laid wove paper,
      the Fourth Edition of 1906.
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-6", lot_url, "Los Desastres de la Guerra (Fourth Edition)", 80, 17920.0, None)]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "artwork_title": SimpleNamespace(data_type="text"),
            "item_count": SimpleNamespace(data_type="integer"),
            "ah_bp_price": SimpleNamespace(data_type="numeric"),
            "ah_price": SimpleNamespace(data_type="numeric"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_mismatch": "ERROR"}}, "run-1")

    assert fields["artwork_title"] == "Los Desastres de la Guerra"
    assert fields["item_count"] == "80"
    assert fields["sold_price"] == "17,920"
    assert result.issues == []


def test_source_url_allows_supported_catalogue_reference(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/20/marc-chagall-1887-1985-le-bouquet-du-peintre/"
    page_html = """
    <html><body>
      Lot 20
      Marc Chagall
      (1887-1985)
      Le Bouquet du Peintre
      Lithograph in colors on wove paper (Mourlot 483), signed in pencil.
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-20", lot_url, "Le Bouquet du Peintre (Mourlot 483)")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "artwork_title": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_mismatch": "ERROR"}}, "run-1")

    assert result.issues == []


def test_sale_date_comes_from_a_bonhams_session_header_only_with_sale_context():
    url = "https://www.bonhams.com/auction/31873/lot/215/example/"
    header = "LOT 215\nJonas Wood\n13 April 2026, 12:00 EDT\nNew York\nSold for US$5,120 inc. premium"
    assert _extract_source_fields(f"<html><body>{header}</body></html>", url)["sale_date"] == "13 April 2026"

    # The same date line without a sale location or result after it is not sale context.
    lonely = "LOT 215\nJonas Wood\n13 April 2026, 12:00 EDT\nSpeaker Still Life\nScreenprint in colors"
    assert _extract_source_fields(f"<html><body>{lonely}</body></html>", url).get("sale_date") is None

    # A date inside the lot description or provenance is never taken as the sale date.
    described = "LOT 215\nJonas Wood\nPrinted 13 April 2019 in Los Angeles\nNew York\nSold for US$5,120"
    assert _extract_source_fields(f"<html><body>{described}</body></html>", url).get("sale_date") is None


def test_source_url_flags_genuine_spelling_difference(monkeypatch):
    lot_url = "https://www.bonhams.com/auction/31873/lot/6/francisco-jose-de-goya-y-lucientes/"
    page_html = """
    <html><body>
      Lot 6
      Francisco José de Goya y Lucientes
      (1746-1828)
      Los Desastres de la Guerra
      Etching with aquatint on laid paper.
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-6", lot_url, "Francisco José de Goya y Luciente")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "artist_name": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    result = validate(FakeConn(), {"bonhams_artwork": table}, {"severities": {"source_verification_mismatch": "ERROR"}}, "run-1")

    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"
    assert result.issues[0].comparison_method == "FUZZY_TEXT_MATCH"
    assert result.issues[0].database_value == "Francisco José de Goya y Luciente"
    assert result.issues[0].source_value == "Francisco José de Goya y Lucientes"


def test_source_url_allows_actual_value_present_on_page_when_mapping_differs(monkeypatch):
    lot_url = "https://example.com/lot/1"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", lot_url, "New York")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "location": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "Lot 1\nSale location: London\nPreview and collection: New York",
                "fields": {
                    "location": "London",
                    "search_text": "Lot 1\nSale location: London\nPreview and collection: New York",
                },
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"bonhams_artwork": table},
        {"severities": {"source_verification_mismatch": "ERROR"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_allows_iso_sale_date_when_display_date_is_on_page(monkeypatch):
    lot_url = "https://onlineonly.christies.com/s/20th-21st-century-online-sale/kohei-nawa-b-1975-34/238436"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "2024-11-12")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "sale_date": SimpleNamespace(data_type="date"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "KOHEI NAWA (B.1975)\nPixCell [Shoe#5(L)]\nClosed: 12 Nov 2024",
                "fields": {
                    "search_text": "KOHEI NAWA (B.1975)\nPixCell [Shoe#5(L)]\nClosed: 12 Nov 2024",
                },
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_allows_month_name_sale_date_without_space_after_comma(monkeypatch):
    lot_url = "https://example.com/lot/9"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-9", lot_url, "2004-06-09")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "sale_date": SimpleNamespace(data_type="date"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "Online Auction\nClosed: June 9,2004",
                "fields": {"search_text": "Online Auction\nClosed: June 9,2004"},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_allows_christies_sale_range_end_date(monkeypatch):
    lot_url = "https://onlineonly.christies.com/s/20th-21st-century-online-sale/kohei-nawa-b-1975-34/238436?ldp_breadcrumb=back"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "2024-11-12")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "sale_date": SimpleNamespace(data_type="date"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "ONLINE AUCTION 21244\n5–12 NOV 2024 | Online\n20TH/21ST CENTURY ONLINE SALE\nLOT 34",
                "fields": {
                    "search_text": "ONLINE AUCTION 21244\n5–12 NOV 2024 | Online\n20TH/21ST CENTURY ONLINE SALE\nLOT 34",
                },
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_allows_christies_estimate_and_realised_price_text(monkeypatch):
    lot_url = "https://onlineonly.christies.com/s/20th-21st-century-online-sale/kohei-nawa-b-1975-34/238436?ldp_breadcrumb=back"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, 80000, 160000, 44100.0)]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "ah_low_estimate": SimpleNamespace(data_type="numeric"),
            "ah_high_estimate": SimpleNamespace(data_type="numeric"),
            "ah_bp_price": SimpleNamespace(data_type="numeric"),
        },
    )
    page_text = "Price Realised\nHKD 44,100\nEstimate\nHKD 80,000 - HKD 160,000"
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": page_text,
                "fields": {"search_text": page_text},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_skips_derived_usd_values_when_source_shows_non_usd_currency(monkeypatch):
    lot_url = "https://onlineonly.christies.com/s/20th-21st-century-online-sale/kohei-nawa-b-1975-34/238436?ldp_breadcrumb=back"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, 10245.99, 20491.98, 5648.1)]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "ah_low_estimate_usd": SimpleNamespace(data_type="numeric"),
            "ah_high_estimate_usd": SimpleNamespace(data_type="numeric"),
            "ah_bp_price_usd": SimpleNamespace(data_type="numeric"),
        },
    )
    page_text = "Price Realised\nHKD 44,100\nEstimate\nHKD 80,000 - HKD 160,000"
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": page_text,
                "fields": {
                    "currency": "HKD",
                    "low_estimate": "80,000",
                    "high_estimate": "160,000",
                    "sold_price": "44,100",
                    "search_text": page_text,
                },
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_mismatch": "ERROR"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_allows_lot_number_from_page_or_url(monkeypatch):
    lot_url = "https://onlineonly.christies.com/s/20th-21st-century-online-sale/kohei-nawa-b-1975-34/238436"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "Lot 34")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "lot_number": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "KOHEI NAWA (B.1975)\nPixCell [Shoe#5(L)]",
                "fields": {
                    "search_text": "KOHEI NAWA (B.1975)\nPixCell [Shoe#5(L)]",
                },
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_allows_lot_number_from_page_heading(monkeypatch):
    lot_url = "https://example.com/source/238436"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "Lot 34")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "lot_number": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "20TH/21ST CENTURY ONLINE SALE\nLOT 34\nKOHEI NAWA (B.1975)",
                "fields": {"search_text": "20TH/21ST CENTURY ONLINE SALE\nLOT 34\nKOHEI NAWA (B.1975)"},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    assert result.issues == []


def test_source_url_flags_contradictory_sale_date(monkeypatch):
    lot_url = "https://example.com/lot/34"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "2024-11-12")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "sale_date": SimpleNamespace(data_type="date"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "Sale Date: 15 November 2024",
                "fields": {"sale_date": "15 November 2024", "search_text": "Sale Date: 15 November 2024"},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_mismatch": "ERROR"}},
        "run-1",
    )

    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"
    assert result.issues[0].source_value == "15 November 2024"


def test_source_url_does_not_treat_provenance_date_as_sale_date(monkeypatch):
    lot_url = "https://example.com/lot/34"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "2024-11-12")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "sale_date": SimpleNamespace(data_type="date"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "Provenance\nAcquired on 12 November 2024 from a private collection.",
                "fields": {"search_text": "Provenance\nAcquired on 12 November 2024 from a private collection."},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    # Binary PASS/FAIL report policy: a field the page gives no evidence for is a FAIL
    # (SRC-VERIFY-NOT-FOUND), not a contradiction (SRC-VERIFY-MISMATCH) and not a PASS.
    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"
    assert result.issues[0].rule_id == "SRC-VERIFY-NOT-FOUND"
    assert result.issues[0].comparison_method == "NO_FIELD_SPECIFIC_EVIDENCE"


def test_source_url_reports_not_found_when_sale_date_absent(monkeypatch):
    lot_url = "https://example.com/lot/34"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "2024-11-12")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "sale_date": SimpleNamespace(data_type="date"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "KOHEI NAWA (B.1975)\nPixCell [Shoe#5(L)]",
                "fields": {"search_text": "KOHEI NAWA (B.1975)\nPixCell [Shoe#5(L)]"},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    # Binary PASS/FAIL report policy: a field the page gives no evidence for is a FAIL
    # (SRC-VERIFY-NOT-FOUND), not a contradiction (SRC-VERIFY-MISMATCH) and not a PASS.
    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"
    assert result.issues[0].rule_id == "SRC-VERIFY-NOT-FOUND"
    assert result.issues[0].comparison_method == "NO_FIELD_SPECIFIC_EVIDENCE"


def test_source_url_does_not_treat_unrelated_number_as_lot_number(monkeypatch):
    lot_url = "https://example.com/source/238436"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-34", lot_url, "Lot 34")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="artwork_remapped_version_vm_50",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "lot_number": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "Dimensions: 34 x 20 x 12 cm\nCatalogue reference 34",
                "fields": {"search_text": "Dimensions: 34 x 20 x 12 cm\nCatalogue reference 34"},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"artwork_remapped_version_vm_50": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    # Binary PASS/FAIL report policy: a field the page gives no evidence for is a FAIL
    # (SRC-VERIFY-NOT-FOUND), not a contradiction (SRC-VERIFY-MISMATCH) and not a PASS.
    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"
    assert result.issues[0].rule_id == "SRC-VERIFY-NOT-FOUND"
    assert result.issues[0].comparison_method == "NO_FIELD_SPECIFIC_EVIDENCE"


def test_source_url_missing_field_evidence_fails_at_mismatch_severity(monkeypatch):
    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", "https://example.com/lot/1", "original")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "authorship": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            "https://example.com/lot/1": {
                "text": "Lot 1\nUntitled\nEtching on paper.",
                "fields": {"search_text": "Lot 1\nUntitled\nEtching on paper."},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"bonhams_artwork": table},
        {"severities": {"source_verification_not_verifiable_info": "INFO"}},
        "run-1",
    )

    # Binary PASS/FAIL report policy: a field the page gives no evidence for is a FAIL
    # (SRC-VERIFY-NOT-FOUND), not a contradiction (SRC-VERIFY-MISMATCH) and not a PASS.
    assert len(result.issues) == 1
    assert result.issues[0].status == "FAIL"
    assert result.issues[0].rule_id == "SRC-VERIFY-NOT-FOUND"
    assert result.issues[0].comparison_method == "NO_FIELD_SPECIFIC_EVIDENCE"
    # The not-verifiable INFO severity no longer applies: it is reported at mismatch severity.
    assert result.issues[0].severity == "ERROR"


def test_source_url_allows_missing_string_value_when_source_has_evidence(monkeypatch):
    lot_url = "https://example.com/lot/1"

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", lot_url, None)]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    table = SimpleNamespace(
        name="bonhams_artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "unit": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {
                "text": "Lot 1\nUntitled\nsheet 10 x 12in",
                "fields": {"unit": "in", "search_text": "Lot 1\nUntitled\nsheet 10 x 12in"},
                "error": None,
            }
        },
    )

    result = validate(
        FakeConn(),
        {"bonhams_artwork": table},
        {"severities": {"source_verification_mismatch": "ERROR"}},
        "run-1",
    )

    assert result.issues == []


def test_json_input_folder_loads_file_as_table(tmp_path: Path):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    (input_dir / "bonhams_artwork.json").write_text(
        """
        [
          {
            "ID": "record-1",
            "lot_url": "https://example.com/lot/1",
            "artwork_title": "Self-Portrait",
            "ah_bp_price": 3200
          }
        ]
        """,
        encoding="utf-8",
    )

    data_source = load_json_input(input_dir)

    assert sorted(data_source.schema) == ["bonhams_artwork"]
    assert data_source.schema["bonhams_artwork"].row_count == 1
    assert "id" in data_source.schema["bonhams_artwork"].columns
    assert data_source.records_for("bonhams_artwork")[0]["id"] == "record-1"


def test_file_qa_uses_input_records_for_source_verification(tmp_path: Path, monkeypatch):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    lot_url = "https://www.bonhams.com/auction/31873/lot/20/marc-chagall-1887-1985-le-bouquet-du-peintre/"
    (input_dir / "bonhams_artwork.json").write_text(
        f"""
        [
          {{
            "id": "record-20",
            "lot_url": "{lot_url}",
            "artwork_title": "Le Bouquet du Peintre (Mourlot 483)"
          }}
        ]
        """,
        encoding="utf-8",
    )
    page_html = """
    <html><body>
      Lot 20
      Marc Chagall
      (1887-1985)
      Le Bouquet du Peintre
      Lithograph in colors on wove paper (Mourlot 483), signed in pencil.
    </body></html>
    """
    fields = _extract_source_fields(page_html, lot_url)
    monkeypatch.setattr(
        "src.validators.source_url._fetch_pages_parallel",
        lambda urls, max_workers, timeout_seconds, **kwargs: {
            lot_url: {"text": fields["search_text"], "fields": fields, "error": None}
        },
    )

    data_source = load_json_input(input_dir)
    execution = run_file_qa(
        data_source,
        {"global_rules": {"source_url_validation": True}, "severities": {"source_verification_mismatch": "ERROR"}},
        rule_filter="source_url_validation",
    )

    assert execution.schema["bonhams_artwork"].row_count == 1
    assert execution.issues == []
    assert execution.checks_executed == 1


def test_explicit_rule_filter_runs_disabled_validator(monkeypatch):
    class FakeModule:
        @staticmethod
        def validate(conn, schema, rules, qa_run_id, table_filter):
            from src.validators.common import empty_result

            return empty_result()

    monkeypatch.setattr("src.qa_engine.inspect_schema", lambda conn: {})
    monkeypatch.setattr("src.qa_engine.import_module", lambda name: FakeModule)
    execution = run_qa(
        conn=None,
        rules={"global_rules": {"source_url_validation": False}},
        rule_filter="source_url_validation",
    )
    assert execution.validators_run == ["source_url_validation"]


def test_run_qa_attaches_lot_url_to_issues(monkeypatch):
    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            pass

        def fetchall(self):
            return [("record-1", "https://example.com/lot/1")]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

    class FakeModule:
        @staticmethod
        def validate(conn, schema, rules, qa_run_id, table_filter):
            from src.validators.common import ValidatorResult

            issue = new_issue(
                qa_run_id,
                "artwork",
                "artist_name",
                "record-1",
                "TEST-001",
                "Test issue",
                "TEST",
                "ERROR",
                "Actual",
                "Expected",
                "Mismatch",
            )
            return ValidatorResult([issue], 1, [])

    table = SimpleNamespace(
        name="artwork",
        row_count=1,
        primary_keys=["id"],
        columns={
            "id": SimpleNamespace(data_type="uuid"),
            "lot_url": SimpleNamespace(data_type="text"),
            "artist_name": SimpleNamespace(data_type="text"),
        },
    )
    monkeypatch.setattr("src.qa_engine.inspect_schema", lambda conn: {"artwork": table})
    monkeypatch.setattr("src.qa_engine.import_module", lambda name: FakeModule)

    execution = run_qa(FakeConn(), {"global_rules": {"source_url_validation": True}})

    assert execution.issues[0].lot_url == "https://example.com/lot/1"
    assert execution.issues[0].to_dict()["lot_url"] == "https://example.com/lot/1"


def test_configured_required_fields():
    assert configured_required_fields(RULES, "artist") == {"artist_name"}


def test_load_rules_merges_sot_feature_rule_files(tmp_path: Path):
    config_dir = tmp_path / "config"
    sot_dir = config_dir / "sot_feature_rules"
    sot_dir.mkdir(parents=True)
    rules_path = config_dir / "qa_rules.json"
    rules_path.write_text('{"global_rules": {}}', encoding="utf-8")
    (sot_dir / "artwork.json").write_text(
        """
        {
          "asset_type": "Artwork",
          "features": {
            "artist_name": {
              "data_type": "string",
              "rules": ["source_fidelity", "trimmed"]
            }
          }
        }
        """,
        encoding="utf-8",
    )
    rules = load_rules(rules_path)
    assert rules["sot_feature_rules"]["Artwork"]["features"]["artist_name"]["data_type"] == "string"


def test_sot_column_rules_match_json_key():
    rules = {
        "sot_feature_rules": {
            "Artwork": {
                "features": {
                    "length": {
                        "db_column": "depth",
                        "json_key": "length",
                        "json_key_normalized": "length",
                        "json_data_type": "float",
                        "rules": ["source_fidelity", "numeric", "float"],
                    }
                }
            }
        }
    }

    config = column_rule_config(rules, "any_input_table", "length")

    assert config["json_data_type"] == "float"
    assert "numeric" in config["rules"]


def test_file_qa_accepts_sot_parseable_numeric_strings(tmp_path: Path):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    (input_dir / "artwork.json").write_text('[{"length": "120.5"}]', encoding="utf-8")
    rules = {
        "global_rules": {"datatype_validation": True},
        "severities": {"datatype": "ERROR"},
        "sot_feature_rules": {
            "Artwork": {
                "features": {
                    "length": {
                        "json_key": "length",
                        "json_key_normalized": "length",
                        "json_data_type": "float",
                        "rules": ["numeric", "float"],
                    }
                }
            }
        },
    }

    execution = run_file_qa(load_json_input(input_dir), rules)

    assert execution.issues == []


def test_file_qa_reports_unparseable_sot_datatype_values(tmp_path: Path):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    (input_dir / "artwork.json").write_text('[{"artist_birth": "not-a-year"}]', encoding="utf-8")
    rules = {
        "global_rules": {"datatype_validation": True},
        "severities": {"datatype": "ERROR"},
        "sot_feature_rules": {
            "Artwork": {
                "features": {
                    "artist_birth": {
                        "json_key": "artist_birth",
                        "json_key_normalized": "artist_birth",
                        "json_data_type": "integer",
                        "rules": ["numeric", "integer"],
                    }
                }
            }
        },
    }

    execution = run_file_qa(load_json_input(input_dir), rules)

    assert execution.issues
    assert execution.issues[0].rule_id == "TYPE-001"
    assert execution.issues[0].expected_value == "integer-compatible value"


def test_sot_validator_representative_datatypes():
    integer_mapping = SOTMapping("Artwork", "Artist", "artist_birth", "integer", "artist_birth", "integer", "Validate as whole number; cast to Python int / PostgreSQL integer; reject non-integral or out-of-range values.")
    assert validate_source_value("1911", integer_mapping).ok
    assert validate_db_value(1911, integer_mapping).ok
    assert not validate_source_value("nineteen eleven", integer_mapping).ok
    assert not validate_source_value(1911.5, integer_mapping).ok
    assert not validate_db_value("1911", integer_mapping).ok

    assert validate_source_value(25, SOTMapping("Watch", "WatchFeatures", "power_reserve_hours", "bigint", "power_reserve_hours", "integer", "Validate as whole number.")).ok
    assert validate_source_value("123.45", SOTMapping("Artwork", "AuctionLot", "ah_price", "numeric", "ah_price", "float", "Validate numeric JSON value; pass as numeric parameter.")).ok
    assert validate_source_value("12.5", SOTMapping("Artwork", "ArtworkFeatures", "height", "double precision", "height", "float", "Validate numeric; cast to Python float/PostgreSQL double precision; reject NaN/Infinity.")).ok
    assert not validate_source_value("NaN", SOTMapping("Artwork", "ArtworkFeatures", "height", "double precision", "height", "float", "Validate numeric; reject NaN/Infinity.")).ok

    assert validate_source_value("yes", SOTMapping("Artwork", "ArtworkFeatures", "signed", "boolean", "signed", "string", "Normalize trimmed lowercase string to boolean: yes/true/1 -> TRUE; no/false/0 -> FALSE.")).ok
    assert validate_source_value(1, SOTMapping("Watch", "WatchFeatures", "limited_edition", "boolean", "limited_edition", "integer (1 or 0)", "0 -> FALSE; 1 -> TRUE.")).ok
    assert not validate_source_value(2, SOTMapping("Watch", "WatchFeatures", "limited_edition", "boolean", "limited_edition", "integer (1 or 0)", "0 -> FALSE; 1 -> TRUE.")).ok
    assert validate_source_value(True, SOTMapping("Card", "CardFeatures", "rookie_card", "boolean", "rookie_card", "boolean", "Require native boolean.")).ok

    assert validate_source_value("A" * 255, SOTMapping("Artwork", "Artist", "artist_name", "character varying(255)", "artist_name", "string", "Convert to string; trim surrounding whitespace; validate <=255.")).ok
    assert not validate_source_value("A" * 256, SOTMapping("Artwork", "Artist", "artist_name", "character varying(255)", "artist_name", "string", "Convert to string; trim surrounding whitespace; validate <=255.")).ok
    assert validate_source_value("long text", SOTMapping("Artwork", "AuctionLot", "description_block", "text", "description_block", "string", "Convert to string; preserve Unicode; store as TEXT.")).ok
    assert validate_source_value("69fcc82c-dc55-4fc9-b86a-8159de42d40a", SOTMapping("Artwork", "LotProcessing", "json_id", "uuid", "ID", "uuid", "Parse/validate JSON ID as RFC 4122 UUID.")).ok
    assert validate_source_value("2026-09-16", SOTMapping("Artwork", "AuctionSale", "sale_date", "timestamp without time zone", "sale_date", "string (YYYY-MM-DD)", "Parse strict ISO date YYYY-MM-DD; convert to PostgreSQL timestamp without time zone.")).ok


def test_sot_validator_null_handling_respects_process_rule():
    required = SOTMapping("Artwork", "ArtworkFeatures", "signed", "boolean", "signed", "string", "DB column is NOT NULL.")
    optional = SOTMapping("Artwork", "ArtworkFeatures", "edition", "character varying(255)", "edition", "string", "map JSON null/missing to SQL NULL where DB column permits NULL.")
    unit = SOTMapping("Artwork", "ArtworkUnit", "unit", "character varying(255)", "unit", "string", "Convert to string; trim whitespace; validate <=255; required by DB.")

    assert not validate_source_value(None, required).ok
    assert validate_source_value(None, optional).ok
    assert validate_source_value(None, unit).ok


def test_summary_counts_issue_severities():
    issue = new_issue("run-1", "artist", "artist_name", "1", "REQ-001", "Required", "REQUIRED_FIELD", "ERROR", "", "value", "Missing")
    table = SimpleNamespace(name="artist", row_count=3, columns={}, primary_keys=[], foreign_keys=[], unique_constraints=[])
    execution = QAExecution(
        qa_run_id="run-1",
        started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
        schema={"artist": table},
        issues=[issue],
        checks_executed=10,
        validator_errors=[],
        validators_run=["required_fields"],
    )
    summary = build_summary(execution, RULES)
    assert summary["status"] == "FAIL"
    assert summary["records_scanned"] == 3
    assert summary["passed"] == 9
    assert summary["failed"] == 1
    assert summary["errors"] == 1


def test_report_and_notification_files(tmp_path: Path):
    table = SimpleNamespace(name="artist", row_count=1, columns={}, primary_keys=["artist_id"], foreign_keys=[], unique_constraints=[["artist_id"]])
    execution = QAExecution(
        qa_run_id="run-1",
        started_at=datetime(2026, 9, 9, 12, 0, tzinfo=timezone.utc),
        completed_at=datetime(2026, 9, 9, 12, 1, tzinfo=timezone.utc),
        schema={"artist": table},
        issues=[],
        checks_executed=1,
        validator_errors=[],
        validators_run=[],
    )
    summary = build_summary(execution, RULES)
    report_path = write_report(tmp_path / "reports", execution, summary)
    notification_path = write_notification_summary(tmp_path / "notifications", summary, report_path)
    assert report_path.exists()
    assert notification_path.exists()
    assert "detailed_report.json" == report_path.name
    assert "2026-09-09" == report_path.parent.parent.name
    assert "2026-09-09_12-00-00" == report_path.parent.name
    assert "2026-09-09" == notification_path.parent.name
    assert (report_path.parent / "summary_report.json").exists()
    assert (report_path.parent / "schema.json").exists()
    assert '"table_names": [' in (report_path.parent / "summary_report.json").read_text(encoding="utf-8")
    assert '"schema":' not in report_path.read_text(encoding="utf-8")


def test_severity_reference_created_when_issues_exist(tmp_path: Path):
    issue = new_issue("run-1", "artist", "artist_name", "1", "REQ-001", "Required", "REQUIRED_FIELD", "ERROR", "", "value", "Missing")
    table = SimpleNamespace(name="artist", row_count=1, columns={}, primary_keys=["artist_id"], foreign_keys=[], unique_constraints=[["artist_id"]])
    execution = QAExecution(
        qa_run_id="run-1",
        started_at=datetime(2026, 9, 9, 12, 2, tzinfo=timezone.utc),
        completed_at=datetime(2026, 9, 9, 12, 3, tzinfo=timezone.utc),
        schema={"artist": table},
        issues=[issue],
        checks_executed=1,
        validator_errors=[],
        validators_run=[],
    )
    summary = build_summary(execution, RULES)
    report_path = write_report(tmp_path / "reports", execution, summary)
    severity_reference = report_path.parent / "severity_reference.json"
    assert severity_reference.exists()
    assert "Database integrity problem" in severity_reference.read_text(encoding="utf-8")
