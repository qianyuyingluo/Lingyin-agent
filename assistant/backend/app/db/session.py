import json
from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.models import Base, Message, ModelProfile
from app.services.office_prompt import is_managed_office_system_prompt


settings = get_settings()
DEFAULT_MODEL_PROFILE_ID = "default-openai-compatible"


def _connect_args() -> dict[str, bool]:
    if settings.database_url.startswith("sqlite"):
        return {"check_same_thread": False}
    return {}


engine = create_engine(settings.database_url, connect_args=_connect_args(), future=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)


def get_session() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    settings.image_upload_dir.mkdir(parents=True, exist_ok=True)
    settings.file_upload_dir.mkdir(parents=True, exist_ok=True)
    settings.generated_file_dir.mkdir(parents=True, exist_ok=True)
    settings.sandbox_runs_dir.mkdir(parents=True, exist_ok=True)

    if settings.database_url.startswith("sqlite:///"):
        sqlite_path = Path(settings.database_url.removeprefix("sqlite:///"))
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    Base.metadata.create_all(bind=engine)
    ensure_schema_compatibility()
    migrate_legacy_office_system_prompts()
    mark_orphaned_streaming_messages()
    seed_default_model_profile()


def ensure_schema_compatibility() -> None:
    if not settings.database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        table_names = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "model_profiles" in table_names:
            existing_columns = {
                row[1]
                for row in connection.exec_driver_sql("PRAGMA table_info(model_profiles)")
            }
            if "api_key_secret" not in existing_columns:
                connection.exec_driver_sql("ALTER TABLE model_profiles ADD COLUMN api_key_secret TEXT")
            if "system_prompt" not in existing_columns:
                connection.exec_driver_sql("ALTER TABLE model_profiles ADD COLUMN system_prompt TEXT")
            if "office_system_prompt" not in existing_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE model_profiles ADD COLUMN office_system_prompt TEXT"
                )
            if "supports_tools" not in existing_columns:
                connection.exec_driver_sql(
                    "ALTER TABLE model_profiles ADD COLUMN supports_tools BOOLEAN NOT NULL DEFAULT 1"
                )

        if "messages" not in table_names:
            return

        message_columns = {
            row[1]
            for row in connection.exec_driver_sql("PRAGMA table_info(messages)")
        }
        if "message_type" not in message_columns:
            connection.exec_driver_sql(
                "ALTER TABLE messages ADD COLUMN message_type TEXT NOT NULL DEFAULT 'text'"
            )
        if "metadata_json" not in message_columns:
            connection.exec_driver_sql("ALTER TABLE messages ADD COLUMN metadata_json TEXT")


def migrate_legacy_office_system_prompts() -> None:
    if not settings.database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        table_names = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "model_profiles" not in table_names:
            return

        existing_columns = {
            row[1]
            for row in connection.exec_driver_sql("PRAGMA table_info(model_profiles)")
        }
        if "office_system_prompt" not in existing_columns:
            return

        rows = connection.exec_driver_sql(
            """
            SELECT id, office_system_prompt
            FROM model_profiles
            WHERE office_system_prompt IS NOT NULL
            """
        )
        profile_ids = [
            row[0]
            for row in rows
            if not row[1].strip()
            or is_managed_office_system_prompt(row[1])
        ]
        for profile_id in profile_ids:
            connection.exec_driver_sql(
                "UPDATE model_profiles SET office_system_prompt = NULL WHERE id = ?",
                (profile_id,),
            )


def mark_orphaned_streaming_messages() -> None:
    with SessionLocal() as db:
        messages = list(db.scalars(select(Message).where(Message.status == "streaming")).all())
        for message in messages:
            message.status = "error"
            if not message.metadata_json:
                continue
            try:
                metadata = json.loads(message.metadata_json)
            except json.JSONDecodeError:
                continue
            if not isinstance(metadata, dict):
                continue
            metadata["officeAgent"] = {
                "status": "failed",
                "detail": "The previous assistant run was interrupted.",
            }
            python_state = metadata.get("pythonSandbox")
            if isinstance(python_state, dict) and python_state.get("status") == "running":
                python_state["status"] = "failed"
                python_state["error"] = "The previous assistant run was interrupted."
            message.metadata_json = json.dumps(metadata, ensure_ascii=False)
        db.commit()


def seed_default_model_profile() -> None:
    with SessionLocal() as db:
        profile = db.scalar(select(ModelProfile).where(ModelProfile.id == DEFAULT_MODEL_PROFILE_ID))
        if profile is not None:
            return

        default_model_name = settings.openai_compat_default_model or None
        display_name = (
            "DeepSeek V4 Flash"
            if (default_model_name or "").strip().lower() == "deepseek-v4-flash"
            else "OpenAI Compatible Default"
        )
        profile = ModelProfile(
            id=DEFAULT_MODEL_PROFILE_ID,
            name=display_name,
            provider="openai_compat",
            api_key_env="OPENAI_COMPAT_API_KEY",
            base_url=settings.openai_compat_base_url or None,
            model_name=default_model_name,
            office_system_prompt=None,
            supports_stream=settings.openai_compat_supports_stream,
            supports_vision=settings.openai_compat_supports_vision,
            supports_tools=True,
        )
        db.add(profile)
        db.commit()
