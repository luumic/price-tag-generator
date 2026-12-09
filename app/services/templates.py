"""File-based template storage: one `templates/<id>.json` per template (rules 6, 18, 22, 23, 26).

Templates are created (never replacing one) or updated (only an existing one, atomically).
"""

import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.errors import FieldError
from app.models.template import Template, is_valid_template_id
from app.services.template_validation import TemplateValidationError, validate_template

logger = logging.getLogger(__name__)

# Serialises replacements, and creation on filesystems without hard links (see _publish).
_publish_lock = threading.Lock()


class TemplateNotFoundError(Exception):
    def __init__(self, template_id: str) -> None:
        super().__init__(f"template '{template_id}' not found")
        self.template_id = template_id


class TemplateAlreadyExistsError(Exception):
    def __init__(self, template_id: str) -> None:
        super().__init__(f"template '{template_id}' already exists")
        self.template_id = template_id


@dataclass(frozen=True)
class TemplateEntry:
    """Result of discovering one file: either a valid template or the reasons it is unavailable."""

    filename: str
    template: Template | None = None
    error: TemplateValidationError | None = None

    @property
    def available(self) -> bool:
        return self.template is not None


class FileTemplateStore:
    def __init__(self, templates_dir: Path, assets_dir: Path) -> None:
        self.templates_dir = templates_dir
        self.assets_dir = assets_dir

    # --- discovery ----------------------------------------------------------------------

    def scan(self) -> list[TemplateEntry]:
        """Validate every template file. Invalid files are reported, never fatal (rule 18)."""
        return [self._load_entry(path) for path in self._template_files()]

    def log_unavailable(self) -> None:
        for entry in self.scan():
            if entry.error is not None:
                logger.warning("Template file %s is unavailable: %s", entry.filename, entry.error)

    def get(self, template_id: str) -> Template:
        """Load and validate one template. Each call reads the file again (rule 23)."""
        # Exact, case-sensitive match on the directory listing, so `Installment.json`
        # on a case-insensitive filesystem never answers for `installment`.
        entry = self._load_entry(self._existing_path(template_id))
        if entry.error is not None:
            raise entry.error
        assert entry.template is not None
        return entry.template

    # --- upload -------------------------------------------------------------------------

    def create(self, data: Any) -> Template:
        """Validate and save a new template. Never replaces an existing one (rule 26)."""
        template = validate_template(data, assets_dir=self.assets_dir)
        self.templates_dir.mkdir(parents=True, exist_ok=True)
        final = self.templates_dir / f"{template.id}.json"
        if final.exists():
            raise TemplateAlreadyExistsError(template.id)

        # Write the complete file under a temporary name that discovery ignores,
        # then publish it in one atomic step.
        fd, tmp_name = tempfile.mkstemp(dir=self.templates_dir, prefix=".upload-", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            self._write_json(fd, data)
            self._publish(tmp, final, template.id)
        finally:
            tmp.unlink(missing_ok=True)
        return template

    @staticmethod
    def _publish(tmp: Path, final: Path, template_id: str) -> None:
        """Make `tmp` visible as `final` only if `final` does not exist yet.

        A hard link is atomic and fails if the target exists, so of two concurrent uploads
        with the same ID exactly one wins, even across processes. Filesystems without hard
        links fall back to a check-and-rename under a process-wide lock.
        """
        try:
            os.link(tmp, final)
        except FileExistsError:
            raise TemplateAlreadyExistsError(template_id) from None
        except OSError:
            with _publish_lock:
                if final.exists():
                    raise TemplateAlreadyExistsError(template_id) from None
                os.replace(tmp, final)

    # --- update -------------------------------------------------------------------------

    def update(self, template_id: str, data: Any) -> Template:
        """Validate a complete template and replace the saved one with the same ID.

        The file is replaced in one atomic step only after validation passes, so a failed
        update leaves the previous template in place and printable. The ID cannot change.
        """
        final = self._existing_path(template_id)
        errors: list[FieldError] = []
        template: Template | None = None
        try:
            template = validate_template(data, assets_dir=self.assets_dir)
        except TemplateValidationError as exc:
            errors.extend(exc.errors)
        if isinstance(data, dict) and data.get("id") != template_id:
            errors.append(FieldError("id", f"must stay '{template_id}': the id cannot be changed when updating"))
        if errors or template is None:
            raise TemplateValidationError(template_id, errors, final.name)

        fd, tmp_name = tempfile.mkstemp(dir=self.templates_dir, prefix=".upload-", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            self._write_json(fd, data)
            with _publish_lock:
                os.replace(tmp, final)
        finally:
            tmp.unlink(missing_ok=True)
        return template

    def _existing_path(self, template_id: str) -> Path:
        if not is_valid_template_id(template_id):
            raise TemplateNotFoundError(template_id)
        filename = f"{template_id}.json"
        path = next((p for p in self._template_files() if p.name == filename), None)
        if path is None:
            raise TemplateNotFoundError(template_id)
        return path

    @staticmethod
    def _write_json(fd: int, data: Any) -> None:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())

    # --- helpers ------------------------------------------------------------------------

    def _template_files(self) -> list[Path]:
        if not self.templates_dir.is_dir():
            return []
        return sorted(
            p
            for p in self.templates_dir.iterdir()
            if p.suffix.lower() == ".json" and not p.name.startswith(".") and p.is_file()
        )

    def _load_entry(self, path: Path) -> TemplateEntry:
        try:
            # utf-8-sig tolerates a BOM, which Windows editors like to add.
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError) as exc:
            return self._unreadable(path, f"cannot read file: {exc}")
        except json.JSONDecodeError as exc:
            return self._unreadable(path, f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}")
        try:
            template = validate_template(data, assets_dir=self.assets_dir, filename=path.name)
        except TemplateValidationError as exc:
            return TemplateEntry(path.name, error=exc)
        return TemplateEntry(path.name, template=template)

    @staticmethod
    def _unreadable(path: Path, message: str) -> TemplateEntry:
        error = TemplateValidationError(path.stem, [FieldError("(file)", message)], path.name)
        return TemplateEntry(path.name, error=error)
