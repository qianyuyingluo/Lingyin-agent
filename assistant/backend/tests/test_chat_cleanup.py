import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import _test_environment  # noqa: F401,E402

from app.api.chats import delete_chat
from app.core.config import get_settings
from app.db.models import Base, Chat, Message, UploadedFile


class GeneratedFileCleanupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lingyin-cleanup-test-"))
        self.settings = get_settings()
        self.original_storage = self.settings.backend_storage_dir
        self.settings.backend_storage_dir = self.temp_dir / "storage"
        engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        self.Session = sessionmaker(bind=engine, future=True)

    def tearDown(self) -> None:
        self.settings.backend_storage_dir = self.original_storage
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_chat_delete_commits_before_unlink_and_rejects_outside_path(self) -> None:
        generated = self.settings.generated_file_dir / "safe.txt"
        generated.parent.mkdir(parents=True, exist_ok=True)
        generated.write_text("safe", encoding="utf-8")
        outside = self.temp_dir / "outside.txt"
        outside.write_text("keep", encoding="utf-8")

        with self.Session() as db:
            chat = Chat(title="cleanup")
            safe_file = _uploaded_file(generated, "safe.txt")
            outside_file = _uploaded_file(outside, "outside.txt")
            db.add_all([chat, safe_file, outside_file])
            db.flush()
            safe_id = safe_file.id
            outside_id = outside_file.id
            db.add(
                Message(
                    chat_id=chat.id,
                    role="assistant",
                    content="files",
                    status="done",
                    metadata_json=json.dumps(
                        {"generatedFiles": [{"fileId": safe_id}, {"fileId": outside_id}]}
                    ),
                )
            )
            db.commit()
            chat_id = chat.id
            cleaned: list[Path] = []

            def cleanup_after_commit(paths: list[Path]) -> None:
                self.assertIsNone(db.get(UploadedFile, safe_id))
                self.assertIsNone(db.get(UploadedFile, outside_id))
                cleaned.extend(paths)
                for path in paths:
                    path.unlink(missing_ok=True)

            with patch("app.api.chats.unlink_managed_files", cleanup_after_commit):
                asyncio.run(delete_chat(chat_id, db))

            self.assertEqual(cleaned, [generated.resolve()])
            self.assertFalse(generated.exists())
            self.assertTrue(outside.exists())


def _uploaded_file(path: Path, name: str) -> UploadedFile:
    return UploadedFile(
        original_filename=name,
        stored_filename=f"stored-{name}",
        mime_type="text/plain",
        extension="txt",
        size=path.stat().st_size,
        sha256="0" * 64,
        local_path=str(path),
        file_type="data",
    )


if __name__ == "__main__":
    unittest.main()
