"""Milestone 4 recipe retrieval, search/filtering, and memory preservation service."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.aws.s3_service import (
    S3StorageError,
    S3StorageService,
    build_corrected_transcript_s3_key,
    build_recipe_s3_key,
    build_transcript_s3_key,
    format_user_friendly_s3_error,
    infer_content_type,
)
from src.config import AppConfig
from src.logger import get_logger
from src.models import Recipe, RecipeValidationError, normalize_photo_category

RECIPES_PREFIX = "recipes/"
DEFAULT_PRESIGNED_TTL_SECONDS = 900


@dataclass(frozen=True)
class RecipeProvenance:
    """Provenance metadata recorded alongside a saved structured recipe."""

    provider: str | None = None
    model: str | None = None
    created_at_utc: str | None = None
    audio_s3_key: str | None = None
    raw_transcript_s3_key: str | None = None
    corrected_transcript_s3_key: str | None = None
    photo_s3_keys: tuple[str, ...] = ()
    photo_categories: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RecipePhotoAsset:
    """Short-lived private presigned URL and state for one attached recipe photo."""

    s3_key: str
    presigned_url: str | None
    content_type: str | None
    error: str | None = None
    category: str | None = None


@dataclass(frozen=True)
class RecipeLibraryEntry:
    """Validated family recipe loaded from private S3 along with key and provenance."""

    recipe: Recipe
    s3_key: str
    provenance: RecipeProvenance


@dataclass(frozen=True)
class RecipeLibraryLoadError:
    """Non-fatal error record when a single S3 recipe JSON fails parsing or validation."""

    s3_key: str
    recipe_id: str | None
    reason: str


@dataclass(frozen=True)
class RecipeLibraryResult:
    """Combined result returned when listing saved recipes from S3."""

    entries: list[RecipeLibraryEntry]
    errors: list[RecipeLibraryLoadError]


@dataclass(frozen=True)
class RecipeMemoryAssets:
    """Preserved original audio link and separate raw/corrected transcripts for a recipe."""

    audio_s3_key: str | None
    presigned_audio_url: str | None
    audio_content_type: str | None
    audio_error: str | None
    raw_transcript_text: str | None
    raw_transcript_s3_key: str | None
    raw_transcript_payload: dict[str, Any] | None
    raw_transcript_error: str | None
    corrected_transcript_text: str | None
    corrected_transcript_s3_key: str | None
    corrected_transcript_payload: dict[str, Any] | None
    corrected_transcript_error: str | None
    photos: tuple[RecipePhotoAsset, ...] = ()


@dataclass(frozen=True)
class RecipeDeleteFailedItem:
    """Details for a single S3 object that failed to delete during recipe removal."""

    s3_key: str
    reason: str
    user_message: str


@dataclass(frozen=True)
class RecipeDeleteResult:
    """Structured outcome of deleting one recipe and its associated S3 assets."""

    recipe_id: str
    recipe_title: str
    deleted_keys: tuple[str, ...]
    skipped_missing_keys: tuple[str, ...]
    remaining_keys: tuple[str, ...]
    failed_items: tuple[RecipeDeleteFailedItem, ...]

    @property
    def succeeded(self) -> bool:
        """Return True only when no deletion errors occurred and nothing remains."""
        return len(self.failed_items) == 0 and len(self.remaining_keys) == 0


def _opt_str(value: Any) -> str | None:
    """Normalize optional metadata strings cleanly."""
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def infer_recipe_id_from_key(s3_key: str) -> str | None:
    """Extract `recipe_id` from `recipes/<id>/recipe.json` or `recipes/<id>.json`."""
    parts = [part for part in s3_key.strip().split("/") if part]
    if len(parts) >= 3 and parts[0] == "recipes":
        return parts[1].strip() or None
    if len(parts) == 2 and parts[0] == "recipes" and parts[1].endswith(".json"):
        stem = parts[1][:-5].strip()
        return stem or None
    return None


def _extract_provenance(payload: dict[str, Any]) -> RecipeProvenance:
    """Parse the optional `metadata` dictionary from a saved recipe JSON."""
    raw_meta = payload.get("metadata")
    if not isinstance(raw_meta, dict):
        return RecipeProvenance()
    raw_photos = raw_meta.get("photo_s3_keys")
    photo_keys: tuple[str, ...] = ()
    if isinstance(raw_photos, list):
        photo_keys = tuple(
            dict.fromkeys(str(item).strip() for item in raw_photos if item and str(item).strip())
        )
    raw_categories = raw_meta.get("photo_categories")
    if not isinstance(raw_categories, dict):
        raw_categories = raw_meta.get("photo_labels")
    photo_categories: dict[str, str] = {}
    if isinstance(raw_categories, dict):
        allowed_keys = set(photo_keys)
        for raw_key, raw_cat in raw_categories.items():
            key_str = str(raw_key).strip()
            normalized_cat = normalize_photo_category(raw_cat)
            if key_str in allowed_keys and normalized_cat is not None:
                photo_categories[key_str] = normalized_cat

    return RecipeProvenance(
        provider=_opt_str(raw_meta.get("provider")),
        model=_opt_str(raw_meta.get("model")),
        created_at_utc=_opt_str(raw_meta.get("created_at_utc")),
        audio_s3_key=_opt_str(raw_meta.get("audio_s3_key")),
        raw_transcript_s3_key=_opt_str(raw_meta.get("raw_transcript_s3_key")),
        corrected_transcript_s3_key=_opt_str(raw_meta.get("corrected_transcript_s3_key")),
        photo_s3_keys=photo_keys,
        photo_categories=photo_categories,
    )


def collect_filter_options(entries: list[RecipeLibraryEntry]) -> tuple[list[str], list[str]]:
    """Return sorted `(['All', ...], ['All', ...])` cuisine and category filter lists."""
    cuisines = sorted({entry.recipe.cuisine for entry in entries if entry.recipe.cuisine})
    categories = sorted({entry.recipe.category for entry in entries if entry.recipe.category})
    return (["All", *cuisines], ["All", *categories])


def filter_recipes(
    entries: list[RecipeLibraryEntry],
    *,
    search_query: str = "",
    cuisine: str = "All",
    category: str = "All",
) -> list[RecipeLibraryEntry]:
    """Filter recipe entries by title/contributor search and optional cuisine/category."""
    query = search_query.strip().lower()
    selected_cuisine = cuisine.strip() or "All"
    selected_category = category.strip() or "All"

    filtered: list[RecipeLibraryEntry] = []
    for entry in entries:
        recipe = entry.recipe
        if selected_cuisine != "All" and (recipe.cuisine or "") != selected_cuisine:
            continue
        if selected_category != "All" and (recipe.category or "") != selected_category:
            continue
        if query:
            title_match = query in recipe.recipe_title.lower()
            contributor_match = query in (recipe.contributor_name or "").lower()
            if not (title_match or contributor_match):
                continue
        filtered.append(entry)
    return filtered


class RecipeLibraryService:
    """Retrieves structured family recipes and preserved memory assets from private S3."""

    def __init__(self, s3_service: S3StorageService) -> None:
        self._s3 = s3_service
        self._logger = get_logger(__name__)

    @classmethod
    def from_config(cls, config: AppConfig) -> RecipeLibraryService:
        """Create a RecipeLibraryService backed by the configured private S3 bucket."""
        return cls(S3StorageService.from_config(config))

    def list_recipe_keys(self) -> list[str]:
        """List JSON recipe keys under `recipes/` without reading or downloading audio files."""
        all_keys = self._s3.list_object_keys(prefix=RECIPES_PREFIX)
        return sorted(key for key in all_keys if key.lower().endswith(".json"))

    def load_recipe_entry(self, s3_key: str) -> RecipeLibraryEntry:
        """Download and validate a single recipe JSON object from S3."""
        clean_key = s3_key.strip()
        if not clean_key:
            raise ValueError("s3_key cannot be empty.")

        payload = self._s3.download_json_object(clean_key)
        inferred_id = infer_recipe_id_from_key(clean_key)
        raw_id = _opt_str(payload.get("recipe_id"))
        recipe = Recipe.from_dict(payload, recipe_id=raw_id or inferred_id)
        provenance = _extract_provenance(payload)
        return RecipeLibraryEntry(recipe=recipe, s3_key=clean_key, provenance=provenance)

    def list_recipes(self) -> RecipeLibraryResult:
        """Retrieve all valid saved recipes from `recipes/` while isolating malformed JSON errors."""
        keys = self.list_recipe_keys()
        entries: list[RecipeLibraryEntry] = []
        errors: list[RecipeLibraryLoadError] = []

        for key in keys:
            try:
                entries.append(self.load_recipe_entry(key))
            except (ValueError, RecipeValidationError, FileNotFoundError) as exc:
                self._logger.warning("Skipping invalid or incomplete recipe '%s': %s", key, exc)
                errors.append(
                    RecipeLibraryLoadError(
                        s3_key=key,
                        recipe_id=infer_recipe_id_from_key(key),
                        reason=str(exc),
                    )
                )

        entries.sort(
            key=lambda item: (
                item.provenance.created_at_utc or "",
                item.recipe.recipe_title.lower(),
            ),
            reverse=True,
        )
        self._logger.info(
            "Loaded %d recipe(s) from S3 (%d skipped due to invalid/malformed JSON).",
            len(entries),
            len(errors),
        )
        return RecipeLibraryResult(entries=entries, errors=errors)

    def get_recipe(self, recipe_id_or_key: str) -> RecipeLibraryEntry:
        """Retrieve a single saved recipe by recipe_id or full S3 key."""
        clean = recipe_id_or_key.strip()
        if not clean:
            raise ValueError("recipe_id_or_key cannot be empty.")
        key = clean if clean.startswith(RECIPES_PREFIX) else build_recipe_s3_key(clean)
        return self.load_recipe_entry(key)

    def _resolve_audio_key(self, entry: RecipeLibraryEntry) -> str | None:
        """Resolve private audio S3 key without downloading audio bytes."""
        if entry.provenance.audio_s3_key:
            return entry.provenance.audio_s3_key
        prefix = f"audio/{entry.recipe.recipe_id}/"
        try:
            candidates = self._s3.list_object_keys(prefix=prefix)
        except RuntimeError:
            return None
        return candidates[0] if candidates else None

    def _load_optional_transcript(
        self,
        *,
        s3_key: str,
        text_field: str,
    ) -> tuple[str | None, str | None, dict[str, Any] | None, str | None]:
        """Load an optional raw or corrected transcript JSON from S3 gracefully."""
        try:
            payload = self._s3.download_json_object(s3_key)
        except FileNotFoundError:
            return None, None, None, None
        except (ValueError, RuntimeError) as exc:
            self._logger.warning("Could not load transcript '%s': %s", s3_key, exc)
            return None, s3_key, None, str(exc)

        text_value = _opt_str(payload.get(text_field))
        return text_value, s3_key, payload, None

    def load_memory_assets(
        self,
        entry: RecipeLibraryEntry,
        *,
        expires_in_seconds: int = DEFAULT_PRESIGNED_TTL_SECONDS,
    ) -> RecipeMemoryAssets:
        """Load presigned private audio URL and separate raw/corrected transcripts."""
        recipe_id = entry.recipe.recipe_id
        audio_key = self._resolve_audio_key(entry)
        presigned_url: str | None = None
        audio_content_type: str | None = None
        audio_error: str | None = None

        if audio_key:
            ext = Path(audio_key).suffix.lower()
            audio_content_type = infer_content_type(ext) if ext else None
            try:
                presigned_url = self._s3.generate_presigned_audio_url(
                    audio_key,
                    expires_in_seconds=expires_in_seconds,
                )
            except (ValueError, RuntimeError) as exc:
                self._logger.warning("Could not create presigned URL for '%s': %s", audio_key, exc)
                audio_error = str(exc)

        raw_candidate = entry.provenance.raw_transcript_s3_key or build_transcript_s3_key(recipe_id)
        raw_text, raw_key, raw_payload, raw_error = self._load_optional_transcript(
            s3_key=raw_candidate,
            text_field="text",
        )

        corr_candidate = entry.provenance.corrected_transcript_s3_key or build_corrected_transcript_s3_key(recipe_id)
        corr_text, corr_key, corr_payload, corr_error = self._load_optional_transcript(
            s3_key=corr_candidate,
            text_field="corrected_text",
        )

        photo_assets = tuple(
            self._load_single_photo_asset(
                photo_key,
                expires_in_seconds=expires_in_seconds,
                category=entry.provenance.photo_categories.get(photo_key),
            )
            for photo_key in entry.provenance.photo_s3_keys
        )

        return RecipeMemoryAssets(
            audio_s3_key=audio_key,
            presigned_audio_url=presigned_url,
            audio_content_type=audio_content_type,
            audio_error=audio_error,
            raw_transcript_text=raw_text,
            raw_transcript_s3_key=raw_key,
            raw_transcript_payload=raw_payload,
            raw_transcript_error=raw_error,
            corrected_transcript_text=corr_text,
            corrected_transcript_s3_key=corr_key,
            corrected_transcript_payload=corr_payload,
            corrected_transcript_error=corr_error,
            photos=photo_assets,
        )

    def remove_recipe_photo(
        self,
        entry: RecipeLibraryEntry,
        photo_s3_key: str,
    ) -> RecipeLibraryEntry:
        """Remove a single photo owned by this recipe from metadata and S3 without touching other objects."""
        clean_photo_key = (photo_s3_key or "").strip()
        expected_prefix = f"photos/{entry.recipe.recipe_id}/"
        if (
            not clean_photo_key
            or clean_photo_key not in entry.provenance.photo_s3_keys
            or not clean_photo_key.startswith(expected_prefix)
        ):
            raise ValueError(
                "Refused to remove photo: the selected S3 key does not belong to this recipe's photos."
            )

        payload = self._s3.download_json_object(entry.s3_key)
        raw_meta = payload.get("metadata")
        metadata = dict(raw_meta) if isinstance(raw_meta, dict) else {}

        remaining_keys = [
            key
            for key in entry.provenance.photo_s3_keys
            if key != clean_photo_key
        ]
        remaining_categories = {
            key: category
            for key, category in entry.provenance.photo_categories.items()
            if key != clean_photo_key and key in remaining_keys
        }
        metadata["photo_s3_keys"] = remaining_keys
        metadata.pop("photo_labels", None)
        if remaining_categories:
            metadata["photo_categories"] = remaining_categories
        else:
            metadata.pop("photo_categories", None)
        payload["metadata"] = metadata

        self._s3.upload_json_object(
            recipe_id=entry.recipe.recipe_id,
            s3_key=entry.s3_key,
            payload=payload,
        )
        self._s3.delete_object(clean_photo_key)

        updated_provenance = RecipeProvenance(
            provider=entry.provenance.provider,
            model=entry.provenance.model,
            created_at_utc=entry.provenance.created_at_utc,
            audio_s3_key=entry.provenance.audio_s3_key,
            raw_transcript_s3_key=entry.provenance.raw_transcript_s3_key,
            corrected_transcript_s3_key=entry.provenance.corrected_transcript_s3_key,
            photo_s3_keys=tuple(remaining_keys),
            photo_categories=remaining_categories,
        )
        return RecipeLibraryEntry(
            recipe=entry.recipe,
            s3_key=entry.s3_key,
            provenance=updated_provenance,
        )

    @staticmethod
    def _validate_recipe_id_for_delete(recipe_id: str) -> str:
        clean_id = (recipe_id or "").strip()
        if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
            raise ValueError("Refused to delete recipe: invalid recipe identifier.")
        return clean_id

    @staticmethod
    def _assert_owned_key(s3_key: str, *, recipe_id: str, kind: str) -> str:
        clean_key = (s3_key or "").strip()
        if not clean_key or clean_key.startswith("/") or ".." in clean_key.split("/"):
            raise ValueError(f"Refused to delete {kind}: unsafe object key '{s3_key}'.")

        if kind == "recipe":
            allowed = {build_recipe_s3_key(recipe_id), f"recipes/{recipe_id}.json"}
            if clean_key not in allowed:
                raise ValueError(
                    f"Refused to delete recipe: key '{clean_key}' does not belong to recipe '{recipe_id}'."
                )
            return clean_key

        prefix_by_kind = {
            "audio": f"audio/{recipe_id}/",
            "transcript": f"transcripts/{recipe_id}/",
            "photo": f"photos/{recipe_id}/",
        }
        expected_prefix = prefix_by_kind[kind]
        if not clean_key.startswith(expected_prefix) or len(clean_key) <= len(expected_prefix):
            raise ValueError(
                f"Refused to delete {kind}: key '{clean_key}' does not belong to recipe '{recipe_id}'."
            )
        return clean_key

    def collect_recipe_deletion_keys(
        self,
        entry: RecipeLibraryEntry,
        *,
        assets: RecipeMemoryAssets | None = None,
    ) -> list[str]:
        """Discover and verify all S3 keys owned exclusively by `entry` in safe deletion order."""
        recipe_id = self._validate_recipe_id_for_delete(entry.recipe.recipe_id)
        inferred_id = infer_recipe_id_from_key(entry.s3_key)
        if inferred_id is not None and inferred_id != recipe_id:
            raise ValueError(
                f"Refused to delete recipe: S3 key '{entry.s3_key}' belongs to '{inferred_id}', not '{recipe_id}'."
            )

        recipe_json_key = self._assert_owned_key(entry.s3_key, recipe_id=recipe_id, kind="recipe")

        photo_candidates: list[str] = list(entry.provenance.photo_s3_keys)
        if assets is not None:
            photo_candidates.extend(photo.s3_key for photo in assets.photos if photo.s3_key)
        photo_keys = list(
            dict.fromkeys(
                self._assert_owned_key(key, recipe_id=recipe_id, kind="photo")
                for key in photo_candidates
                if str(key).strip()
            )
        )

        transcript_candidates: list[str] = [
            build_transcript_s3_key(recipe_id),
            build_corrected_transcript_s3_key(recipe_id),
        ]
        if entry.provenance.raw_transcript_s3_key:
            transcript_candidates.append(entry.provenance.raw_transcript_s3_key)
        if entry.provenance.corrected_transcript_s3_key:
            transcript_candidates.append(entry.provenance.corrected_transcript_s3_key)
        if assets is not None:
            if assets.raw_transcript_s3_key:
                transcript_candidates.append(assets.raw_transcript_s3_key)
            if assets.corrected_transcript_s3_key:
                transcript_candidates.append(assets.corrected_transcript_s3_key)
        transcript_keys = list(
            dict.fromkeys(
                self._assert_owned_key(key, recipe_id=recipe_id, kind="transcript")
                for key in transcript_candidates
                if str(key).strip()
            )
        )

        audio_candidates: list[str] = []
        if entry.provenance.audio_s3_key:
            audio_candidates.append(entry.provenance.audio_s3_key)
        if assets is not None and assets.audio_s3_key:
            audio_candidates.append(assets.audio_s3_key)
        if not audio_candidates:
            resolved_audio = self._resolve_audio_key(entry)
            if resolved_audio:
                audio_candidates.append(resolved_audio)
        audio_keys = list(
            dict.fromkeys(
                self._assert_owned_key(key, recipe_id=recipe_id, kind="audio")
                for key in audio_candidates
                if str(key).strip()
            )
        )

        # Delete supporting memories first and recipe JSON last so partial failures keep the recipe discoverable.
        return [*photo_keys, *transcript_keys, *audio_keys, recipe_json_key]

    def delete_recipe(
        self,
        entry: RecipeLibraryEntry,
        *,
        assets: RecipeMemoryAssets | None = None,
    ) -> RecipeDeleteResult:
        """Delete a recipe JSON and all verified associated S3 assets safely with partial-failure reporting."""
        recipe_id = self._validate_recipe_id_for_delete(entry.recipe.recipe_id)
        ordered_keys = self.collect_recipe_deletion_keys(entry, assets=assets)
        supporting_keys = ordered_keys[:-1]
        recipe_json_key = ordered_keys[-1]

        deleted_keys: list[str] = []
        skipped_missing_keys: list[str] = []
        remaining_keys: list[str] = []
        failed_items: list[RecipeDeleteFailedItem] = []

        for key in supporting_keys:
            try:
                if not self._s3.object_exists(key):
                    skipped_missing_keys.append(key)
                    continue
                self._s3.delete_object(key)
                deleted_keys.append(key)
            except (S3StorageError, RuntimeError) as exc:
                self._logger.warning("Failed deleting recipe asset '%s' for '%s': %s", key, recipe_id, exc)
                remaining_keys.append(key)
                failed_items.append(
                    RecipeDeleteFailedItem(
                        s3_key=key,
                        reason=str(exc),
                        user_message=format_user_friendly_s3_error(
                            exc,
                            "We couldn't delete one of this recipe's saved files right now.",
                        ),
                    )
                )

        if failed_items:
            # Keep recipe.json intact if any supporting file failed to delete so nothing becomes orphaned.
            try:
                if self._s3.object_exists(recipe_json_key):
                    remaining_keys.append(recipe_json_key)
                else:
                    skipped_missing_keys.append(recipe_json_key)
            except (S3StorageError, RuntimeError):
                remaining_keys.append(recipe_json_key)
        else:
            try:
                if not self._s3.object_exists(recipe_json_key):
                    skipped_missing_keys.append(recipe_json_key)
                else:
                    self._s3.delete_object(recipe_json_key)
                    deleted_keys.append(recipe_json_key)
            except (S3StorageError, RuntimeError) as exc:
                self._logger.warning("Failed deleting recipe JSON '%s': %s", recipe_json_key, exc)
                remaining_keys.append(recipe_json_key)
                failed_items.append(
                    RecipeDeleteFailedItem(
                        s3_key=recipe_json_key,
                        reason=str(exc),
                        user_message=format_user_friendly_s3_error(
                            exc,
                            "We couldn't delete this recipe right now.",
                        ),
                    )
                )

        self._logger.info(
            "Recipe delete outcome for '%s': deleted=%d missing=%d remaining=%d",
            recipe_id,
            len(deleted_keys),
            len(skipped_missing_keys),
            len(remaining_keys),
        )
        return RecipeDeleteResult(
            recipe_id=recipe_id,
            recipe_title=entry.recipe.recipe_title,
            deleted_keys=tuple(deleted_keys),
            skipped_missing_keys=tuple(skipped_missing_keys),
            remaining_keys=tuple(remaining_keys),
            failed_items=tuple(failed_items),
        )

    def _load_single_photo_asset(
        self,
        photo_key: str,
        *,
        expires_in_seconds: int,
        category: str | None = None,
    ) -> RecipePhotoAsset:
        """Check availability and generate a short-lived presigned URL for one private photo."""
        ext = Path(photo_key).suffix.lower()
        content_type = infer_content_type(ext) if ext else None
        try:
            if not self._s3.object_exists(photo_key):
                return RecipePhotoAsset(
                    s3_key=photo_key,
                    presigned_url=None,
                    content_type=content_type,
                    error="Photo file could not be found in private S3.",
                    category=category,
                )
            url = self._s3.generate_presigned_image_url(
                photo_key,
                expires_in_seconds=expires_in_seconds,
            )
            return RecipePhotoAsset(
                s3_key=photo_key,
                presigned_url=url,
                content_type=content_type,
                error=None,
                category=category,
            )
        except (ValueError, RuntimeError) as exc:
            self._logger.warning("Could not prepare private photo '%s': %s", photo_key, exc)
            return RecipePhotoAsset(
                s3_key=photo_key,
                presigned_url=None,
                content_type=content_type,
                error=str(exc),
                category=category,
            )
