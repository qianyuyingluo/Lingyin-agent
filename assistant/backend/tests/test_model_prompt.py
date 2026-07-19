import unittest

import _test_environment  # noqa: F401,E402

from app.db.models import ModelProfile
from app.services.model_service import system_prompt_messages


class ModelPromptTests(unittest.TestCase):
    def test_default_profile_does_not_inject_a_legacy_prompt(self) -> None:
        profile = ModelProfile(name="test", provider="openai_compat")

        self.assertEqual(system_prompt_messages(profile), [])

    def test_custom_model_prompt_is_preserved(self) -> None:
        profile = ModelProfile(
            name="test",
            provider="openai_compat",
            system_prompt="Custom office behavior.",
        )

        self.assertEqual(
            system_prompt_messages(profile),
            [{"role": "system", "content": "Custom office behavior."}],
        )


if __name__ == "__main__":
    unittest.main()
