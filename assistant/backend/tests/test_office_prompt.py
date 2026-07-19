import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import _test_environment  # noqa: F401,E402

from app.db import session as db_session
from app.db.models import Base, ModelProfile
from app.services import office_prompt
from app.services.model_service import create_model_profile, update_model_profile
from app.services.office_prompt import (
    DEFAULT_OFFICE_SYSTEM_PROMPT,
    LEGACY_OFFICE_SYSTEM_PROMPT_SHA256,
    MANAGED_OFFICE_SYSTEM_PROMPT_SHA256,
    normalize_office_system_prompt,
    resolve_office_system_prompt,
)


class OfficePromptTests(unittest.TestCase):
    def test_default_identity_is_only_a_desktop_office_assistant(self) -> None:
        self.assertIn("desktop office assistant", DEFAULT_OFFICE_SYSTEM_PROMPT.lower())
        legacy_terms = (
            "desktop " + "".join(chr(value) for value in (112, 101, 116)),
            "\u5ba0\u7269",
            "\u684c\u5ba0",
        )
        for legacy_term in legacy_terms:
            self.assertNotIn(legacy_term, DEFAULT_OFFICE_SYSTEM_PROMPT.lower())

    def test_normalize_collapses_managed_defaults_and_preserves_custom_text(self) -> None:
        self.assertIsNone(normalize_office_system_prompt(None))
        self.assertIsNone(normalize_office_system_prompt(" \n\t"))
        self.assertIsNone(normalize_office_system_prompt(DEFAULT_OFFICE_SYSTEM_PROMPT))
        self.assertIn(
            LEGACY_OFFICE_SYSTEM_PROMPT_SHA256,
            MANAGED_OFFICE_SYSTEM_PROMPT_SHA256,
        )

        historical_managed_prompt = "Historical managed office prompt."
        historical_hash = hashlib.sha256(historical_managed_prompt.encode("utf-8")).hexdigest()
        with patch.object(
            office_prompt,
            "MANAGED_OFFICE_SYSTEM_PROMPT_SHA256",
            frozenset({historical_hash}),
        ):
            self.assertIsNone(normalize_office_system_prompt(historical_managed_prompt))

        custom = "  Keep this custom office prompt exactly.  "
        self.assertEqual(normalize_office_system_prompt(custom), custom)
        self.assertEqual(resolve_office_system_prompt(custom), custom.strip())

    def test_model_profile_storage_uses_normalized_office_prompt(self) -> None:
        engine = create_engine("sqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        try:
            with Session(engine) as db:
                profile = create_model_profile(
                    db,
                    name="test",
                    base_url=None,
                    model_name="model-a",
                    api_key=None,
                    system_prompt="User supplemental prompt.",
                    office_system_prompt=DEFAULT_OFFICE_SYSTEM_PROMPT,
                    supports_stream=True,
                    supports_vision=False,
                )
                self.assertIsNone(profile.office_system_prompt)
                self.assertEqual(profile.system_prompt, "User supplemental prompt.")

                custom = "  Exact custom office prompt.  "
                profile = update_model_profile(
                    db,
                    profile.id,
                    {"office_system_prompt": custom},
                )
                self.assertEqual(profile.office_system_prompt, custom)

                historical_managed_prompt = "Historical managed office prompt."
                historical_hash = hashlib.sha256(
                    historical_managed_prompt.encode("utf-8")
                ).hexdigest()
                with patch.object(
                    office_prompt,
                    "MANAGED_OFFICE_SYSTEM_PROMPT_SHA256",
                    frozenset({historical_hash}),
                ):
                    profile = update_model_profile(
                        db,
                        profile.id,
                        {"office_system_prompt": historical_managed_prompt},
                    )
                self.assertIsNone(profile.office_system_prompt)
                self.assertEqual(profile.system_prompt, "User supplemental prompt.")
        finally:
            engine.dispose()


class OfficePromptMigrationTests(unittest.TestCase):
    def test_migration_only_clears_blank_and_managed_defaults(self) -> None:
        engine = create_engine("sqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        historical_managed_prompt = "Historical managed office prompt."
        historical_hash = hashlib.sha256(historical_managed_prompt.encode("utf-8")).hexdigest()
        custom_office_prompt = historical_managed_prompt + "\nCustom override."
        custom_supplement = historical_managed_prompt
        try:
            with Session(engine) as db:
                db.add_all(
                    [
                        ModelProfile(
                            id="legacy",
                            name="Legacy",
                            office_system_prompt=historical_managed_prompt,
                            system_prompt=custom_supplement,
                        ),
                        ModelProfile(
                            id="blank",
                            name="Blank",
                            office_system_prompt=" \n\t ",
                        ),
                        ModelProfile(
                            id="custom",
                            name="Custom",
                            office_system_prompt=custom_office_prompt,
                        ),
                        ModelProfile(
                            id="current-default",
                            name="Current default",
                            office_system_prompt=DEFAULT_OFFICE_SYSTEM_PROMPT,
                        ),
                    ]
                )
                db.commit()

            with (
                patch.object(db_session, "engine", engine),
                patch.object(
                    office_prompt,
                    "MANAGED_OFFICE_SYSTEM_PROMPT_SHA256",
                    frozenset(
                        {
                            historical_hash,
                            hashlib.sha256(
                                DEFAULT_OFFICE_SYSTEM_PROMPT.encode("utf-8")
                            ).hexdigest(),
                        }
                    ),
                ),
                patch.object(
                    db_session,
                    "settings",
                    SimpleNamespace(database_url="sqlite:///:memory:"),
                ),
            ):
                db_session.migrate_legacy_office_system_prompts()

            with Session(engine) as db:
                profiles = {
                    profile.id: profile
                    for profile in db.scalars(select(ModelProfile)).all()
                }
                self.assertIsNone(profiles["legacy"].office_system_prompt)
                self.assertEqual(profiles["legacy"].system_prompt, custom_supplement)
                self.assertIsNone(profiles["blank"].office_system_prompt)
                self.assertEqual(profiles["custom"].office_system_prompt, custom_office_prompt)
                self.assertIsNone(profiles["current-default"].office_system_prompt)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
