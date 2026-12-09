import io
import tempfile
import unittest
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image
from starlette.datastructures import UploadFile

from app.main import app
from app.models.user import UserRole
from app.rate_limit import limiter
from app.routers import receipts
from app.services import receipt_storage
from app.services.receipt_storage import ReceiptValidationError, process_image, sniff_image_type


def _image_bytes(fmt: str, size=(64, 48), mode="RGB", **save_kwargs) -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size, (200, 30, 30) if mode == "RGB" else (200, 30, 30, 0)).save(
        buffer, format=fmt, **save_kwargs
    )
    return buffer.getvalue()


def _jpeg_with_exif(orientation: int | None = None) -> bytes:
    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMaker"  # Make
    exif[0x8825] = {1: "N", 2: (37.0, 46.0, 30.0)}  # GPS IFD
    if orientation is not None:
        exif[0x0112] = orientation
    return _image_bytes("JPEG", size=(80, 40), exif=exif)


class SniffTests(unittest.TestCase):
    def test_recognises_supported_images(self):
        self.assertEqual(sniff_image_type(_image_bytes("JPEG")), "image/jpeg")
        self.assertEqual(sniff_image_type(_image_bytes("PNG")), "image/png")
        self.assertEqual(sniff_image_type(_image_bytes("WEBP")), "image/webp")
        self.assertEqual(sniff_image_type(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00"), "image/heic")

    def test_rejects_everything_else(self):
        for payload in (
            b"",
            b"%PDF-1.7\n",
            b"GIF89a" + b"\x00" * 20,
            b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
            b"<html><body>hi</body></html>",
            b"MZ\x90\x00",
            b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00",  # MP4 video, not HEIC
        ):
            with self.subTest(payload=payload[:12]):
                self.assertIsNone(sniff_image_type(payload))


class ProcessImageTests(unittest.TestCase):
    def assertRejected(self, status_code: int, data: bytes, **kwargs):
        with self.assertRaises(ReceiptValidationError) as caught:
            process_image(data, **kwargs)
        self.assertEqual(caught.exception.status_code, status_code)

    def test_output_is_always_jpeg(self):
        for fmt in ("JPEG", "PNG", "WEBP"):
            with self.subTest(fmt=fmt):
                processed = process_image(_image_bytes(fmt))
                self.assertEqual(sniff_image_type(processed.data), "image/jpeg")
                self.assertEqual((processed.width, processed.height), (64, 48))

    def test_content_type_is_decided_by_bytes_not_by_the_client(self):
        # An HTML page uploaded as "receipt.jpg" / image/jpeg never reaches disk.
        self.assertRejected(415, b"<html><script>alert(1)</script></html>")
        self.assertRejected(415, b"%PDF-1.7\n%...")

    def test_empty_and_oversized_uploads(self):
        self.assertRejected(400, b"")
        self.assertRejected(413, _image_bytes("PNG"), max_bytes=10)

    def test_truncated_or_fake_image_is_rejected(self):
        self.assertRejected(400, _image_bytes("JPEG")[:40])
        self.assertRejected(400, b"\x89PNG\r\n\x1a\n" + b"not really a png")

    def test_exif_and_gps_are_stripped(self):
        original = _jpeg_with_exif()
        self.assertIn(b"SecretCameraMaker", original)
        processed = process_image(original)
        self.assertNotIn(b"SecretCameraMaker", processed.data)
        with Image.open(io.BytesIO(processed.data)) as image:
            self.assertEqual(len(image.getexif()), 0)

    def test_camera_orientation_is_applied_before_exif_is_dropped(self):
        # Orientation 6 = rotate 90 degrees: an 80x40 sensor image is a 40x80 photo.
        processed = process_image(_jpeg_with_exif(orientation=6))
        self.assertEqual((processed.width, processed.height), (40, 80))

    def test_large_images_are_downscaled(self):
        processed = process_image(_image_bytes("JPEG", size=(5000, 2500)))
        self.assertEqual((processed.width, processed.height), (2000, 1000))

    def test_transparency_is_flattened_onto_white(self):
        processed = process_image(_image_bytes("PNG", mode="RGBA"))
        with Image.open(io.BytesIO(processed.data)) as image:
            self.assertEqual(image.mode, "RGB")
            self.assertGreater(min(image.getpixel((5, 5))), 240)

    def test_decompression_bomb_is_rejected(self):
        with mock.patch.object(receipt_storage, "MAX_PIXELS", 100):
            self.assertRejected(413, _image_bytes("PNG", size=(64, 48)))

    def test_heic_without_decoder_support_is_rejected_cleanly(self):
        with mock.patch.object(receipt_storage, "HEIC_SUPPORTED", False):
            self.assertRejected(415, b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00" + b"\x00" * 64)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = mock.patch.object(
            receipt_storage, "receipts_dir", return_value=Path(self.directory.name) / "receipts"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stored_names_are_generated_by_the_server(self):
        first, second = receipt_storage.new_stored_filename(), receipt_storage.new_stored_filename()
        self.assertNotEqual(first, second)
        self.assertRegex(first, r"^[0-9a-f]{32}\.jpg$")

    def test_save_and_delete_round_trip(self):
        name = receipt_storage.new_stored_filename()
        receipt_storage.save_file(name, b"data")
        path = receipt_storage.stored_path(name)
        self.assertEqual(path.read_bytes(), b"data")
        self.assertEqual([p.name for p in path.parent.iterdir()], [name])
        receipt_storage.delete_file(name)
        self.assertFalse(path.exists())
        receipt_storage.delete_file(name)  # already gone: no error

    def test_path_traversal_is_refused(self):
        for name in ("../secrets.env", "a/b.jpg", "..\\x.jpg", "/etc/passwd", "", ".."):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    receipt_storage.stored_path(name)


class OcrFallbackTests(unittest.TestCase):
    def test_missing_tesseract_returns_none_instead_of_failing_the_upload(self):
        fake = SimpleNamespace(image_to_string=mock.Mock(side_effect=RuntimeError("tesseract is not installed")))
        with mock.patch.dict("sys.modules", {"pytesseract": fake}):
            with self.assertLogs(receipt_storage.logger, level="WARNING"):
                self.assertIsNone(receipt_storage.run_ocr(_image_bytes("JPEG")))

    def test_ocr_uses_the_configured_languages(self):
        fake = SimpleNamespace(image_to_string=mock.Mock(return_value="TOTAL 1.00"))
        with mock.patch.dict("sys.modules", {"pytesseract": fake}):
            self.assertEqual(receipt_storage.run_ocr(_image_bytes("JPEG")), "TOTAL 1.00")
        self.assertEqual(fake.image_to_string.call_args.kwargs["lang"], "eng")


class ReadLimitedTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_a_file_within_the_limit(self):
        upload = UploadFile(io.BytesIO(b"x" * 1000))
        self.assertEqual(len(await receipts.read_limited(upload, 1000)), 1000)

    async def test_stops_when_the_limit_is_exceeded(self):
        upload = UploadFile(io.BytesIO(b"x" * 1001))
        with self.assertRaises(ReceiptValidationError) as caught:
            await receipts.read_limited(upload, 1000)
        self.assertEqual(caught.exception.status_code, 413)


class AccessRuleTests(unittest.TestCase):
    def setUp(self):
        self.owner = SimpleNamespace(id=uuid.uuid4(), role=UserRole.member)
        self.other = SimpleNamespace(id=uuid.uuid4(), role=UserRole.member)
        self.admin = SimpleNamespace(id=uuid.uuid4(), role=UserRole.admin)

    def attachment(self, attached: bool):
        return SimpleNamespace(
            user_id=self.owner.id, transaction_id=uuid.uuid4() if attached else None
        )

    def test_pending_scan_is_private_to_its_uploader(self):
        pending = self.attachment(attached=False)
        self.assertTrue(receipts.can_view(pending, self.owner))
        self.assertFalse(receipts.can_view(pending, self.other))
        self.assertTrue(receipts.can_view(pending, self.admin))

    def test_attached_receipt_is_visible_like_its_transaction(self):
        attached = self.attachment(attached=True)
        self.assertTrue(receipts.can_view(attached, self.other))

    def test_only_uploader_or_admin_can_modify(self):
        attached = self.attachment(attached=True)
        self.assertTrue(receipts.can_modify(attached, self.owner))
        self.assertTrue(receipts.can_modify(attached, self.admin))
        self.assertFalse(receipts.can_modify(attached, self.other))


class RouteTests(unittest.TestCase):
    def test_original_filename_is_sanitised_for_display_only(self):
        self.assertEqual(receipts.safe_original_filename("../../etc/passwd"), "passwd")
        self.assertEqual(receipts.safe_original_filename("C:\\Users\\me\\IMG_0001.HEIC"), "IMG_0001.HEIC")
        self.assertEqual(receipts.safe_original_filename("a\x00b\r\n.jpg"), "ab.jpg")
        self.assertIsNone(receipts.safe_original_filename(""))
        self.assertIsNone(receipts.safe_original_filename(None))
        self.assertEqual(len(receipts.safe_original_filename("x" * 400)), 255)

    def test_every_receipt_route_requires_authentication(self):
        from app.dependencies import get_current_user

        routes = [r for r in app.routes if getattr(r, "path", "").startswith("/api/v1/receipts")]
        self.assertEqual(
            sorted((sorted(r.methods)[0], r.path) for r in routes),
            [
                ("DELETE", "/api/v1/receipts/{attachment_id}"),
                ("GET", "/api/v1/receipts/{attachment_id}"),
                ("GET", "/api/v1/receipts/{attachment_id}/image"),
                ("POST", "/api/v1/receipts/lookup"),
                ("POST", "/api/v1/receipts/scan"),
                ("PUT", "/api/v1/receipts/{attachment_id}/transaction"),
            ],
        )
        for route in routes:
            with self.subTest(path=route.path):
                dependencies = {d.call for d in route.dependant.dependencies}
                self.assertIn(get_current_user, dependencies)


class _FakeSession:
    """Stands in for AsyncSession: nothing pending to purge, commits succeed."""

    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def execute(self, *_args, **_kwargs):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    async def commit(self):
        pass

    async def refresh(self, obj):
        obj.id = uuid.uuid4()
        obj.created_at = datetime.now(timezone.utc)


class ScanEndpointTests(unittest.TestCase):
    def setUp(self):
        from app.dependencies import get_current_user, get_db

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.receipts_path = Path(self.directory.name) / "receipts"
        self.session = _FakeSession()
        self.user = SimpleNamespace(id=uuid.uuid4(), role=UserRole.member)

        async def fake_db():
            yield self.session

        app.dependency_overrides[get_db] = fake_db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.addCleanup(app.dependency_overrides.clear)
        for patcher in (
            mock.patch.object(receipt_storage, "receipts_dir", return_value=self.receipts_path),
            mock.patch.object(receipts, "get_app_date", mock.AsyncMock(return_value=date(2026, 12, 9))),
            mock.patch.object(
                receipt_storage, "run_ocr", return_value="ACME MARKET\n12/08/2026\nTOTAL $42.17\n"
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        limiter.reset()
        self.client = TestClient(app)

    def scan(self, data: bytes, filename="receipt.jpg", content_type="image/jpeg"):
        return self.client.post(
            "/api/v1/receipts/scan", files={"file": (filename, data, content_type)}
        )

    def stored_files(self):
        return sorted(p.name for p in self.receipts_path.iterdir()) if self.receipts_path.exists() else []

    def test_scan_stores_a_clean_jpeg_and_returns_suggestions(self):
        response = self.scan(_jpeg_with_exif(), filename="../IMG 0042.JPG")
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["suggestion"]["amount"], "42.17")
        self.assertEqual(body["suggestion"]["date"], "2026-12-08")
        self.assertEqual(body["suggestion"]["merchant"], "Acme Market")
        self.assertTrue(body["suggestion"]["ocr_available"])
        self.assertIn("TOTAL $42.17", body["suggestion"]["raw_text"])
        self.assertEqual(body["attachment"]["original_filename"], "IMG 0042.JPG")
        self.assertEqual(body["attachment"]["content_type"], "image/jpeg")
        self.assertIsNone(body["attachment"]["transaction_id"])
        # The stored name never leaves the server.
        self.assertNotIn("stored_filename", body["attachment"])

        (attachment,) = self.session.added
        self.assertEqual(attachment.user_id, self.user.id)
        self.assertEqual(self.stored_files(), [attachment.stored_filename])
        stored = (self.receipts_path / attachment.stored_filename).read_bytes()
        self.assertEqual(len(stored), attachment.size_bytes)
        self.assertNotIn(b"SecretCameraMaker", stored)

    def test_scan_still_succeeds_when_ocr_is_unavailable(self):
        with mock.patch.object(receipt_storage, "run_ocr", return_value=None):
            response = self.scan(_image_bytes("PNG"), filename="shot.png", content_type="image/png")
        self.assertEqual(response.status_code, 201, response.text)
        suggestion = response.json()["suggestion"]
        self.assertFalse(suggestion["ocr_available"])
        self.assertIsNone(suggestion["amount"])
        self.assertEqual(len(self.stored_files()), 1)

    def test_non_image_with_image_content_type_is_rejected_and_not_stored(self):
        response = self.scan(b"<html><script>alert(1)</script></html>")
        self.assertEqual(response.status_code, 415)
        response = self.scan(b"%PDF-1.7\n", filename="receipt.pdf", content_type="application/pdf")
        self.assertEqual(response.status_code, 415)
        self.assertEqual(self.stored_files(), [])
        self.assertEqual(self.session.added, [])

    def test_oversized_upload_is_rejected_and_not_stored(self):
        with mock.patch.object(receipts, "max_upload_bytes", return_value=100):
            response = self.scan(_image_bytes("PNG", size=(400, 400)))
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.stored_files(), [])

    def test_scan_requires_a_signed_in_user(self):
        app.dependency_overrides.clear()
        response = self.scan(_image_bytes("JPEG"))
        self.assertIn(response.status_code, (401, 403))
        self.assertEqual(self.stored_files(), [])


if __name__ == "__main__":
    unittest.main()
