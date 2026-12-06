import asyncio
import json
import logging
import unittest
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from PIL import Image

import logohunter.hunter as hunter_module
from logohunter import LogoCandidate, LogoHunter, LogoResult, get_scoring_engine


class TestAsyncLogoHunter(unittest.IsolatedAsyncioTestCase):
    """Test the async LogoHunter class."""

    def test_scoring_engine_loads_rules(self):
        """Test that the scoring engine loads rules correctly."""
        engine = get_scoring_engine()
        self.assertGreater(
            len(engine.rules), 0, "Should load at least some scoring rules"
        )

        # Check that rules have proper format
        for rule_func, rule_label, rule_value in engine.rules:
            self.assertTrue(callable(rule_func), "Rule should be callable")
            self.assertIsInstance(rule_label, str, "Rule label should be string")
            self.assertTrue(len(rule_label) > 0, "Rule label should not be empty")
            self.assertIsInstance(rule_value, int, "Rule value should be integer")

    def test_rule_based_scoring(self):
        """Test the new rule-based scoring system."""
        # Create a mock image for testing
        mock_image = Image.new("RGB", (100, 100), color="red")

        engine = get_scoring_engine()

        # Test with logo-friendly attributes
        score_good, details_good = engine.calculate_score(
            img=mock_image,
            width=100,
            height=100,
            url="https://example.com/logo.png",
            alt_text="Company logo",
            css_classes="logo site-logo",
            element_id="main-logo",
            parent_classes=["header", "navbar"],
        )

        # Test with non-logo attributes
        score_bad, details_bad = engine.calculate_score(
            img=mock_image,
            width=100,
            height=100,
            url="https://example.com/image123.jpg",
            alt_text="Random image",
            css_classes="content-image",
            element_id="img-123",
            parent_classes=["article", "content", "main", "body"],
        )

        # Logo-friendly attributes should score higher
        self.assertGreater(score_good, score_bad)
        self.assertGreater(len(details_good), 0, "Should have scoring details")
        self.assertGreater(len(details_bad), 0, "Should have scoring details")

    def test_aspect_ratio_scoring(self):
        """Test aspect ratio scoring rules."""
        engine = get_scoring_engine()

        # Square image (should get bonus)
        square_img = Image.new("RGB", (200, 200), color="red")
        square_score, _ = engine.calculate_score(
            img=square_img,
            width=200,
            height=200,
            url="https://example.com/square.png",
            alt_text="",
            css_classes="",
            element_id="",
            parent_classes=[],
        )

        # Very wide image (should get penalty)
        wide_img = Image.new("RGB", (800, 100), color="red")
        wide_score, _ = engine.calculate_score(
            img=wide_img,
            width=800,
            height=100,
            url="https://example.com/wide.png",
            alt_text="",
            css_classes="",
            element_id="",
            parent_classes=[],
        )

        # Square should score higher due to aspect ratio rules
        self.assertGreater(square_score, wide_score)

    @pytest.mark.asyncio
    async def test_check_manifest(self):
        """Test parsing Web App Manifest for icons."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value = mock_client

            # Mock manifest response
            manifest_data = {
                "icons": [
                    {
                        "src": "/icon-192.png",
                        "sizes": "192x192",
                        "type": "image/png",
                        "purpose": "any",
                    },
                    {
                        "src": "/icon-512.png",
                        "sizes": "512x512",
                        "type": "image/png",
                        "purpose": "maskable",
                    },
                ]
            }

            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.text = json.dumps(manifest_data)
            mock_response.raise_for_status = MagicMock()
            mock_client.get.return_value = mock_response

            result = await LogoHunter._check_manifest(
                "example.com", mock_client, "https://example.com/manifest.json"
            )

            self.assertIsInstance(result, list)
            self.assertEqual(len(result), 2)
            self.assertIsInstance(result[0], LogoCandidate)
            self.assertEqual(result[0].width, 192)
            self.assertEqual(result[0].height, 192)

    @pytest.mark.asyncio
    async def test_check_manifest_error(self):
        """Test manifest parsing with network error."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value = mock_client

            # Mock network error
            mock_client.get.side_effect = httpx.RequestError("Network error")

            result = await LogoHunter._check_manifest(
                "example.com", mock_client, "https://example.com/manifest.json"
            )

            self.assertIsInstance(result, list)
            self.assertEqual(len(result), 0)

    @pytest.mark.asyncio
    async def test_get_fallback_icons(self):
        """Test getting fallback icons from common locations."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value = mock_client

            # Mock successful responses for some fallbacks
            def mock_head(url, **kwargs):
                response = MagicMock()
                if "favicon.svg" in url:
                    response.status_code = 200
                    response.url = url
                elif "favicon.ico" in url:
                    response.status_code = 200
                    response.url = url
                else:
                    response.status_code = 404
                return response

            mock_client.head.side_effect = mock_head

            result = await LogoHunter._get_fallback_icons("example.com", mock_client)

            self.assertIsInstance(result, list)
            self.assertGreater(len(result), 0)

            # Should find favicon.svg and favicon.ico
            urls = [icon.url for icon in result]
            self.assertTrue(any("favicon.svg" in url for url in urls))
            self.assertTrue(any("favicon.ico" in url for url in urls))

    def test_extract_dimensions_from_sizes(self):
        """Test dimension extraction from sizes attribute."""
        element = MagicMock()
        element.attributes = {"sizes": "192x192 96x96 48x48"}

        width, height = LogoHunter._extract_dimensions(element)

        # Should return the largest size (192x192)
        self.assertEqual(width, 192)
        self.assertEqual(height, 192)

    def test_extract_dimensions_from_filename(self):
        """Test dimension extraction from filename."""
        element = MagicMock()
        element.attributes = {"href": "/favicon-256x256.png", "sizes": ""}

        width, height = LogoHunter._extract_dimensions(element)

        self.assertEqual(width, 256)
        self.assertEqual(height, 256)

    def test_extract_dimensions_no_info(self):
        """Test dimension extraction when no size info available."""
        element = MagicMock()
        element.attributes = {"href": "/favicon.png"}

        width, height = LogoHunter._extract_dimensions(element)

        self.assertEqual(width, 0)
        self.assertEqual(height, 0)

    async def test_find_icons_from_html(self):
        """Test HTML parsing for icons."""
        html_content = """
        <html>
            <head>
                <link rel="manifest" href="/manifest.json">
                <link rel="icon" type="image/svg+xml" href="/favicon.svg">
                <link rel="icon" href="/favicon.png" sizes="32x32">
                <link rel="apple-touch-icon" href="/apple-touch-icon.png" sizes="180x180">
                <meta property="og:image" content="https://example.com/og-image.png">
                <meta name="twitter:image" content="https://example.com/twitter-image.png">
            </head>
        </html>
        """

        with patch.object(LogoHunter, "_check_manifest", return_value=[]):
            mock_client = AsyncMock()

            icons = await LogoHunter._find_icons_from_html(
                "example.com", html_content, mock_client
            )

            self.assertGreater(len(icons), 0)

            # Check URLs were converted to absolute
            urls = [icon.url for icon in icons]
            self.assertIn("https://example.com/favicon.svg", urls)
            self.assertIn("https://example.com/favicon.png", urls)
            self.assertIn("https://example.com/apple-touch-icon.png", urls)

    def test_validate_icon(self):
        """Test icon validation logic."""
        # Create LogoHunter instance for validation
        hunter = LogoHunter()

        # Valid square logo
        valid_icon = LogoCandidate("https://example.com/logo.png", 200, 200, "png")
        test_image = Image.new("RGB", (200, 200), color="red")

        self.assertTrue(hunter._validate_icon(valid_icon, test_image))

        # Too small
        small_icon = LogoCandidate("https://example.com/tiny.png", 10, 10, "png")
        small_image = Image.new("RGB", (10, 10), color="red")

        self.assertFalse(hunter._validate_icon(small_icon, small_image))

        # Bad aspect ratio
        wide_icon = LogoCandidate("https://example.com/banner.png", 600, 100, "png")
        wide_image = Image.new("RGB", (600, 100), color="red")

        self.assertFalse(hunter._validate_icon(wide_icon, wide_image))

    @pytest.mark.asyncio
    async def test_find_logo_urls_integration(self):
        """Test the complete find_logo_urls method."""
        html_content = """
        <html>
            <head>
                <link rel="icon" href="/favicon.ico" sizes="16x16">
                <meta property="og:image" content="/logo-large.png">
                <link rel="apple-touch-icon" href="/apple-touch-icon.png">
            </head>
        </html>
        """

        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value.__aenter__.return_value = mock_client

            # Mock HTML GET request
            html_response = MagicMock()
            html_response.status_code = 200
            html_response.text = html_content
            html_response.raise_for_status = MagicMock()
            mock_client.get.return_value = html_response

            # Mock fallback HEAD requests (some succeed, some fail)
            def mock_head(url, **kwargs):
                response = MagicMock()
                if "favicon.ico" in url:
                    response.status_code = 200
                    response.url = url
                else:
                    response.status_code = 404
                return response

            mock_client.head.side_effect = mock_head

            # Mock the scoring method to return simple scores
            hunter = LogoHunter()
            with patch.object(hunter, "_calculate_score_with_rules") as mock_score:
                mock_score.return_value = (100, [])

                urls = await hunter.find_logo_urls("example.com")

                self.assertIsInstance(urls, list)
                self.assertGreater(len(urls), 0)

                # Should return absolute URLs
                for url in urls:
                    self.assertTrue(url.startswith("http"))

    @pytest.mark.asyncio
    async def test_fetch_best_logo(self):
        """Test fetching and validating the best logo."""
        logo_urls = ["https://example.com/small.png", "https://example.com/large.png"]

        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value.__aenter__.return_value = mock_client

            # Mock responses for different URLs
            def mock_get(url, **kwargs):
                response = MagicMock()
                response.status_code = 200
                response.headers = {"Content-Type": "image/png"}
                response.raise_for_status = MagicMock()

                if "large.png" in url:
                    # Create larger test image
                    img = Image.new("RGB", (256, 256), color="blue")
                    buf = BytesIO()
                    img.save(buf, format="PNG")
                    response.content = buf.getvalue()
                else:
                    # Create smaller test image
                    img = Image.new("RGB", (64, 64), color="red")
                    buf = BytesIO()
                    img.save(buf, format="PNG")
                    response.content = buf.getvalue()

                return response

            mock_client.get.side_effect = mock_get

            hunter = LogoHunter()
            best_logo = await hunter.fetch_best_logo(logo_urls)

            self.assertIsNotNone(best_logo)
            self.assertIsInstance(best_logo, Image.Image)

    @pytest.mark.asyncio
    async def test_fetch_best_logo_svg_skip(self):
        """Test that SVG images are processed correctly."""
        logo_urls = ["https://example.com/logo.svg"]

        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value.__aenter__.return_value = mock_client

            # Mock SVG response
            response = MagicMock()
            response.status_code = 200
            response.headers = {"Content-Type": "image/svg+xml"}
            response.raise_for_status = MagicMock()
            response.content.decode.return_value = '<svg><path d="M0,0"/></svg>'
            mock_client.get.return_value = response

            hunter = LogoHunter()
            best_logo = await hunter.fetch_best_logo(logo_urls)

            # Should return SVG content since SVG processing is now implemented
            self.assertIsNotNone(best_logo)
            self.assertIsInstance(best_logo, str)
            self.assertEqual(best_logo, '<svg><path d="M0,0"/></svg>')

    def test_process_image(self):
        """Test image processing."""
        # Create a test image
        test_image = Image.new("RGB", (100, 100), color="green")

        # Test PNG output
        hunter = LogoHunter()
        png_bytes = hunter.process_image(test_image, "PNG")
        self.assertIsInstance(png_bytes, bytes)
        self.assertGreater(len(png_bytes), 0)

        # Test JPEG output (should convert RGBA to RGB)
        rgba_image = Image.new("RGBA", (100, 100), color=(255, 0, 0, 128))
        jpeg_bytes = hunter.process_image(rgba_image, "JPEG")
        self.assertIsInstance(jpeg_bytes, bytes)
        self.assertGreater(len(jpeg_bytes), 0)

    def test_process_image_resize(self):
        """Test image resizing."""
        test_image = Image.new("RGB", (200, 200), color="blue")

        hunter = LogoHunter()
        resized_bytes = hunter.process_image(test_image, "PNG", resize_to=(50, 50))

        # Verify the resized image
        resized_image = Image.open(BytesIO(resized_bytes))
        self.assertEqual(resized_image.size, (50, 50))

    @pytest.mark.asyncio
    async def test_get_customer_logo_integration(self):
        """Test the main get_customer_logo method."""
        hunter = LogoHunter()
        candidate = LogoCandidate(
            "https://example.com/logo.png",
            100,
            100,
            "png",
            score=123,
            source_type="dom-img",
        )

        with patch.object(hunter, "find_logo_candidates") as mock_find:
            with patch.object(
                hunter, "_fetch_best_candidate_with_metadata"
            ) as mock_fetch:
                mock_find.return_value = [candidate]
                test_image = Image.new("RGB", (100, 100), color="red")
                mock_fetch.return_value = (test_image, candidate)

                result = await hunter.get_customer_logo("example.com")

                self.assertIsNotNone(result)
                self.assertIsInstance(result, LogoResult)
                self.assertIsInstance(result.content, bytes)
                self.assertGreater(len(result.content), 0)
                self.assertEqual(result.format, "PNG")
                self.assertEqual(result.media_type, "image/png")
                self.assertEqual(result.source_type, "dom-img")
                self.assertEqual(result.url, "https://example.com/logo.png")
                self.assertFalse(result.inline)
                self.assertEqual((result.width, result.height), (100, 100))
                self.assertEqual(
                    (result.original_width, result.original_height), (100, 100)
                )
                self.assertEqual(result.score, 123)
                self.assertIs(result.candidate, candidate)

    @pytest.mark.asyncio
    async def test_get_customer_logo_with_custom_logger(self):
        """Test get_customer_logo with custom logger."""
        custom_logger = logging.getLogger("test_logger")
        hunter = LogoHunter()
        candidate = LogoCandidate("https://example.com/logo.png", 100, 100, "png")

        with patch.object(hunter, "find_logo_candidates") as mock_find:
            with patch.object(
                hunter, "_fetch_best_candidate_with_metadata"
            ) as mock_fetch:
                mock_find.return_value = [candidate]
                test_image = Image.new("RGB", (100, 100), color="red")
                mock_fetch.return_value = (test_image, candidate)

                result = await hunter.get_customer_logo(
                    "example.com", logger=custom_logger
                )

                self.assertIsNotNone(result)
                self.assertIsInstance(result, LogoResult)
                self.assertGreater(len(result.content), 0)

    @pytest.mark.asyncio
    async def test_custom_logger_is_task_local_and_not_global_mutation(self) -> None:
        """Custom operation loggers receive internal logs without changing global state."""
        records = []

        class ListHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record.getMessage())

        custom_logger = logging.getLogger("test_operation_logger")
        custom_logger.handlers[:] = []
        custom_logger.propagate = False
        custom_logger.setLevel(logging.DEBUG)
        custom_logger.addHandler(ListHandler())

        hunter = LogoHunter()
        original_operation_logger = hunter_module._active_logger.get()
        original_module_logger = hunter_module.logger

        async def fake_find(domain: str) -> list[LogoCandidate]:
            hunter_module._log().info("internal operation log")
            return []

        with patch.object(hunter, "find_logo_candidates", side_effect=fake_find):
            result = await hunter.get_customer_logo("example.com", logger=custom_logger)

        self.assertIsNone(result)
        self.assertIn("internal operation log", records)
        self.assertIn("No logo candidates found", records)
        self.assertIs(hunter_module._active_logger.get(), original_operation_logger)
        self.assertIs(hunter_module.logger, original_module_logger)

    @pytest.mark.asyncio
    async def test_concurrent_custom_loggers_do_not_cross_contaminate(self) -> None:
        """Concurrent operations keep operation-specific loggers isolated."""
        first_records: list[str] = []
        second_records: list[str] = []

        class ListHandler(logging.Handler):
            def __init__(self, output: list[str]) -> None:
                super().__init__()
                self.output = output

            def emit(self, record: logging.LogRecord) -> None:
                self.output.append(record.getMessage())

        def make_logger(name: str, output: list[str]) -> logging.Logger:
            custom_logger = logging.getLogger(name)
            custom_logger.handlers[:] = []
            custom_logger.propagate = False
            custom_logger.setLevel(logging.DEBUG)
            custom_logger.addHandler(ListHandler(output))
            return custom_logger

        async def run(label: str, custom_logger: logging.Logger) -> None:
            hunter = LogoHunter()

            async def fake_find(domain: str) -> list[LogoCandidate]:
                hunter_module._log().info(label)
                await asyncio.sleep(0)
                return []

            with patch.object(hunter, "find_logo_candidates", side_effect=fake_find):
                await hunter.get_customer_logo("example.com", logger=custom_logger)

        first_logger = make_logger("first_operation_logger", first_records)
        second_logger = make_logger("second_operation_logger", second_records)
        await asyncio.gather(
            run("first internal log", first_logger),
            run("second internal log", second_logger),
        )

        self.assertIn("first internal log", first_records)
        self.assertNotIn("second internal log", first_records)
        self.assertIn("second internal log", second_records)
        self.assertNotIn("first internal log", second_records)

    @pytest.mark.asyncio
    async def test_get_customer_logo_svg_result_metadata(self):
        """Test that SVG results expose explicit format and source metadata."""
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="24">'
            '<path d="M0 0h10v10z"/></svg>'
        )
        candidate = LogoCandidate(
            "",
            200,
            24,
            "svg",
            score=400,
            source_type="inline-svg",
            inline_svg=svg,
        )
        hunter = LogoHunter()

        with patch.object(hunter, "find_logo_candidates") as mock_find:
            with patch.object(
                hunter, "_fetch_best_candidate_with_metadata"
            ) as mock_fetch:
                mock_find.return_value = [candidate]
                mock_fetch.return_value = (svg, candidate)

                result = await hunter.get_customer_logo("example.com")

        self.assertIsNotNone(result)
        self.assertEqual(result.content, svg.encode("utf-8"))
        self.assertEqual(result.format, "SVG")
        self.assertEqual(result.media_type, "image/svg+xml")
        self.assertTrue(result.inline)
        self.assertIsNone(result.url)
        self.assertEqual((result.width, result.height), (200, 24))
        self.assertEqual(result.score, 400)

    @pytest.mark.asyncio
    async def test_get_customer_logo_raster_resize_metadata(self):
        """Test that raster results expose output and original dimensions."""
        candidate = LogoCandidate("https://example.com/logo.png", 200, 100, "png")
        test_image = Image.new("RGB", (200, 100), color="red")
        hunter = LogoHunter()

        with patch.object(hunter, "find_logo_candidates") as mock_find:
            with patch.object(
                hunter, "_fetch_best_candidate_with_metadata"
            ) as mock_fetch:
                mock_find.return_value = [candidate]
                mock_fetch.return_value = (test_image, candidate)

                result = await hunter.get_customer_logo(
                    "example.com", output_format="JPEG", resize_to=(50, 25)
                )

        self.assertIsNotNone(result)
        self.assertEqual(result.format, "JPEG")
        self.assertEqual(result.media_type, "image/jpeg")
        self.assertEqual((result.width, result.height), (50, 25))
        self.assertEqual((result.original_width, result.original_height), (200, 100))

    @pytest.mark.asyncio
    async def test_get_customer_logo_no_urls(self):
        """Test get_customer_logo when no candidates are found."""
        hunter = LogoHunter()
        with patch.object(hunter, "find_logo_candidates") as mock_find:
            mock_find.return_value = []

            result = await hunter.get_customer_logo("example.com")

            self.assertIsNone(result)

    @pytest.mark.asyncio
    async def test_find_logo_images_by_class_id(self):
        """Test finding logo images by class and ID patterns."""
        html_content = """
        <html>
            <head>
                <title>Test</title>
            </head>
            <body>
                <div class="header-logo">
                    <a href="/">
                        <img src="/company-logo.png" alt="Company logo" width="200" height="100">
                    </a>
                </div>
                <div id="site-logo">
                    <img src="/site-brand.svg" alt="Site brand" width="150" height="75">
                </div>
                <div class="navbar-brand">
                    <img src="/navbar-logo.jpg" alt="Nav logo">
                </div>
                <div class="content">
                    <img src="/random-image.png" alt="Random content">
                </div>
            </body>
        </html>
        """

        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value = mock_client

            hunter = LogoHunter()
            icons = await hunter._find_icons_from_html(
                "example.com", html_content, mock_client
            )

            # Should have found some logo-related icons
            self.assertGreater(len(icons), 0)

            # Check that logo-related images were found
            logo_urls = [icon.url for icon in icons]
            self.assertTrue(any("logo" in url for url in logo_urls))

            # Check that specific logo images were found
            self.assertIn("https://example.com/company-logo.png", logo_urls)
            self.assertIn("https://example.com/navbar-logo.jpg", logo_urls)
            self.assertIn("https://example.com/site-brand.svg", logo_urls)

            # Verify that non-logo images are not included
            self.assertNotIn("https://example.com/random-image.png", logo_urls)

    def test_new_scoring_system(self):
        """Test that the new rule-based scoring system works correctly."""
        engine = get_scoring_engine()

        # Create test image
        test_image = Image.new("RGB", (200, 200), color="red")

        # Logo-friendly attributes should score higher than generic ones
        logo_score, _ = engine.calculate_score(
            img=test_image,
            width=200,
            height=200,
            url="https://example.com/logo.png",
            alt_text="Company logo",
            css_classes="header-logo",
            element_id="site-logo",
            parent_classes=["header", "navbar"],
        )

        generic_score, _ = engine.calculate_score(
            img=test_image,
            width=200,
            height=200,
            url="https://example.com/image.png",
            alt_text="Some image",
            css_classes="content-image",
            element_id="img-1",
            parent_classes=["article", "content", "main", "body", "html"],
        )

        self.assertGreater(logo_score, generic_score)

    @pytest.mark.asyncio
    async def test_find_inline_svg_logo_by_parent_class(self):
        """Test discovery of an inline SVG inside a site-logo container."""
        html_content = """
        <html>
            <body>
                <header>
                    <a href="/" title="Example" rel="home" class="site-logo">
                        <svg width="200" height="24" viewBox="0 0 200 24">
                            <path d="M0 0h10v10z" fill="#ff0000"/>
                            <use href="/icons.svg#logo"/>
                        </svg>
                    </a>
                </header>
            </body>
        </html>
        """

        mock_client = AsyncMock()
        icons = await LogoHunter._find_icons_from_html(
            "example.com", html_content, mock_client
        )

        inline_icons = [icon for icon in icons if icon.source_type == "inline-svg"]
        self.assertEqual(len(inline_icons), 1)

        icon = inline_icons[0]
        self.assertEqual(icon.url, "")
        self.assertEqual(icon.format, "svg")
        self.assertEqual(icon.width, 200)
        self.assertEqual(icon.height, 24)
        self.assertIn("site-logo", icon.parent_classes)
        self.assertTrue(icon.home_link)
        self.assertIn("<svg", icon.inline_svg)
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', icon.inline_svg)
        self.assertIn('href="https://example.com/icons.svg#logo"', icon.inline_svg)

    def test_extract_svg_dimensions_from_viewbox(self):
        """Test SVG dimension extraction from viewBox when width and height are absent."""
        element = MagicMock()
        element.attributes = {"viewBox": "0 0 309 70"}

        width, height = LogoHunter._extract_svg_dimensions(element)

        self.assertEqual(width, 309)
        self.assertEqual(height, 70)

    def test_extract_svg_content_dimensions_from_markup(self):
        """Test SVG dimension extraction from serialized markup."""
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 24"></svg>'

        width, height = LogoHunter._extract_svg_content_dimensions(svg)

        self.assertEqual((width, height), (200, 24))

    @pytest.mark.asyncio
    async def test_fetch_best_candidate_returns_inline_svg(self):
        """Test that an inline SVG candidate does not require an HTTP request."""
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h10v10z"/></svg>'
        icon = LogoCandidate(
            "",
            200,
            24,
            "svg",
            source_type="inline-svg",
            inline_svg=svg,
            content_hash="test-hash",
        )

        hunter = LogoHunter()
        result = await hunter.fetch_best_candidate([icon])

        self.assertEqual(result, svg)

    def test_inline_site_logo_scores_above_favicon(self):
        """Test that strong inline logo context outranks a favicon."""
        engine = get_scoring_engine()
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="#ff0000" d="M0 0h10v10z"/></svg>'

        inline_score, _ = engine.calculate_score(
            img=None,
            width=200,
            height=24,
            url="",
            alt_text="Example",
            css_classes="",
            element_id="",
            parent_classes=["site-logo", "region region-main-navigation"],
            parent_ids=["", "block-sitebranding"],
            parent_tags=["a", "div", "header", "body", "html"],
            home_link=True,
            source_type="inline-svg",
            svg_content=svg,
        )

        favicon_score, _ = engine.calculate_score(
            img=None,
            width=32,
            height=32,
            url="https://example.com/favicon.png",
            alt_text="",
            css_classes="",
            element_id="",
            parent_classes=[],
            parent_ids=[],
            parent_tags=[],
            home_link=False,
            source_type="favicon",
        )

        self.assertGreater(inline_score, favicon_score)

    def test_bem_logo_class_is_strong_context(self):
        """Test that BEM-style logo classes are recognized."""
        engine = get_scoring_engine()

        _, details = engine.calculate_score(
            img=None,
            width=226,
            height=88,
            url="",
            alt_text="Example",
            css_classes="kone-header__logo",
            element_id="",
            parent_classes=["kone-header__logo-link"],
            parent_ids=[],
            parent_tags=["a", "div", "header", "body", "html"],
            home_link=False,
            source_type="inline-svg",
        )

        self.assertIn(
            "html/bonus: Award strong bonus for exact site-logo or brand container tokens",
            [label for label, _ in details],
        )

    def test_main_navigation_is_not_content_context(self):
        """Test that main-navigation classes do not trigger the content penalty."""
        engine = get_scoring_engine()

        _, details = engine.calculate_score(
            img=None,
            width=200,
            height=24,
            url="",
            alt_text="Example",
            css_classes="",
            element_id="",
            parent_classes=["region region-main-navigation"],
            parent_ids=[],
            parent_tags=["div", "header", "body", "html"],
            home_link=False,
            source_type="inline-svg",
        )

        penalty_labels = [label for label, score in details if score < 0]
        self.assertNotIn(
            "html/penalty: Apply penalty for images in content areas", penalty_labels
        )

    @pytest.mark.asyncio
    async def test_identical_inline_svgs_are_deduplicated(self):
        """Test that identical inline SVG markup is returned only once."""
        svg = '<svg viewBox="0 0 10 10"><path d="M0 0h10v10z"/></svg>'
        html_content = f"""
        <html><body>
            <header><a href="/" class="site-logo">{svg}</a></header>
            <footer><a href="/" class="site-logo">{svg}</a></footer>
        </body></html>
        """

        icons = await LogoHunter._find_icons_from_html(
            "example.com", html_content, AsyncMock()
        )
        inline_icons = [icon for icon in icons if icon.source_type == "inline-svg"]

        self.assertEqual(len(inline_icons), 1)

    def test_wide_logo_allowed_in_strong_logo_context(self):
        """Test that wide wordmarks are valid in high-confidence logo containers."""
        hunter = LogoHunter()
        wide_image = Image.new("RGB", (600, 100), color="red")
        wide_logo = LogoCandidate(
            "https://example.com/wordmark.png",
            600,
            100,
            "png",
            parent_classes=["site-logo"],
        )

        self.assertTrue(hunter._validate_icon(wide_logo, wide_image))

    @pytest.mark.asyncio
    async def test_discovery_error_is_recorded(self):
        """Test that homepage HTTP failures are visible to callers."""
        with patch("httpx.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value.__aenter__.return_value = mock_client

            request = httpx.Request("GET", "https://example.com")
            response = httpx.Response(403, request=request)
            mock_client.get.side_effect = httpx.HTTPStatusError(
                "403 Forbidden", request=request, response=response
            )

            head_response = MagicMock()
            head_response.status_code = 404
            mock_client.head.return_value = head_response

            hunter = LogoHunter()
            candidates = await hunter.find_logo_candidates("example.com")

            self.assertEqual(candidates, [])
            self.assertIsNotNone(hunter.last_error)
            self.assertIn("403", hunter.last_error)


if __name__ == "__main__":
    unittest.main()
