import os
import unittest
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(
    os.environ.get(
        "LINGYIN_TEST_FIXTURES_DIR",
        Path(__file__).resolve().parent / "fixtures" / "documents",
    )
)
IMAGE_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "image.png"

from fastapi.testclient import TestClient  # noqa: E402

import _test_environment  # noqa: F401,E402

from app.application import app  # noqa: E402


class FileConverterUploadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.__exit__(None, None, None)

    def test_supported_office_files_upload_parse_and_download(self) -> None:
        cases = [
            ("*.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "spreadsheet"),
            ("*.pdf", "application/pdf", "document"),
            ("*.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "document"),
            ("*.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "presentation"),
        ]

        for pattern, mime_type, expected_type in cases:
            path = self._first_fixture(pattern)
            with self.subTest(path=path.name):
                payload = self._upload(path, mime_type)
                self.assertEqual(payload["file_type"], expected_type)
                self.assertGreater(payload["size"], 0)
                self.assertIn("Extracted preview:", payload["summary"])
                self.assertNotIn("Content extraction failed", payload["summary"])
                self._assert_download(payload["file_id"], payload["size"])

    def test_image_upload_remains_compatible(self) -> None:
        payload = self._upload(IMAGE_FIXTURE, "image/png")

        self.assertEqual(payload["file_type"], "image")
        self.assertIn("Image file.", payload["summary"])
        self._assert_download(payload["file_id"], payload["size"])

        response = self.client.get(f"/api/files/images/{payload['file_id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.content), payload["size"])

    def _upload(self, path: Path, mime_type: str) -> dict[str, object]:
        with path.open("rb") as handle:
            response = self.client.post(
                "/api/files/upload",
                files={"file": (path.name, handle, mime_type)},
            )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _assert_download(self, file_id: object, expected_size: object) -> None:
        response = self.client.get(f"/api/files/{file_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.content), expected_size)

    @staticmethod
    def _first_fixture(pattern: str) -> Path:
        try:
            return next(FIXTURES_DIR.glob(pattern))
        except StopIteration as exc:
            raise AssertionError(f"No test fixture matching {pattern} in {FIXTURES_DIR}") from exc


if __name__ == "__main__":
    unittest.main()
