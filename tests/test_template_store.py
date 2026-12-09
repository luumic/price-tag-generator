"""Template discovery and upload (rules 6, 18, 22, 23, 26)."""

import json
import threading
from pathlib import Path

import pytest

from app.services.template_validation import TemplateValidationError
from app.services.templates import (
    FileTemplateStore,
    TemplateAlreadyExistsError,
    TemplateNotFoundError,
)
from tests.conftest import write_template


@pytest.fixture
def store(templates_dir: Path, assets_dir: Path) -> FileTemplateStore:
    return FileTemplateStore(templates_dir, assets_dir)


# --- discovery ----------------------------------------------------------------------------


def test_scan_of_empty_or_missing_folder(tmp_path, assets_dir):
    assert FileTemplateStore(tmp_path / "nope", assets_dir).scan() == []


def test_scan_finds_valid_templates(store, templates_dir, template_data):
    write_template(templates_dir, template_data)
    write_template(templates_dir, {**template_data, "id": "second"})
    entries = store.scan()
    assert [e.filename for e in entries] == ["minimal.json", "second.json"]
    assert all(e.available for e in entries)


def test_invalid_file_is_unavailable_but_others_still_load(store, templates_dir, template_data):
    write_template(templates_dir, template_data)
    write_template(templates_dir, {**template_data, "id": "broken", "unit": "in"})
    (templates_dir / "garbage.json").write_text("{not json", encoding="utf-8")

    entries = {e.filename: e for e in store.scan()}
    assert entries["minimal.json"].available
    assert not entries["broken.json"].available
    assert entries["broken.json"].error.errors[0].field == "unit"
    assert "invalid JSON" in entries["garbage.json"].error.errors[0].message
    assert store.get("minimal").id == "minimal"


def test_filename_must_match_id(store, templates_dir, template_data):
    write_template(templates_dir, template_data, filename="renamed.json")
    (entry,) = store.scan()
    assert not entry.available
    assert entry.error.errors[0].field == "id"


def test_scan_ignores_non_json_hidden_and_temporary_files(store, templates_dir, template_data):
    write_template(templates_dir, template_data)
    (templates_dir / "README.md").write_text("notes", encoding="utf-8")
    (templates_dir / ".upload-abc.tmp").write_text("{}", encoding="utf-8")
    (templates_dir / ".hidden.json").write_text("{}", encoding="utf-8")
    assert [e.filename for e in store.scan()] == ["minimal.json"]


def test_file_with_bom_is_accepted(store, templates_dir, template_data):
    (templates_dir / "minimal.json").write_text(json.dumps(template_data), encoding="utf-8-sig")
    assert store.get("minimal").id == "minimal"


def test_new_and_edited_files_are_picked_up_without_restart(store, templates_dir, template_data):
    with pytest.raises(TemplateNotFoundError):
        store.get("minimal")
    write_template(templates_dir, template_data)
    assert store.get("minimal").name == "Minimal"
    write_template(templates_dir, {**template_data, "name": "Edited"})
    assert store.get("minimal").name == "Edited"


def test_get_invalid_template_raises_its_errors(store, templates_dir, template_data):
    write_template(templates_dir, {**template_data, "unit": "in"})
    with pytest.raises(TemplateValidationError) as exc_info:
        store.get("minimal")
    assert exc_info.value.template_id == "minimal"
    assert exc_info.value.filename == "minimal.json"


@pytest.mark.parametrize("template_id", ["../minimal", "Minimal", "con", ""])
def test_get_never_opens_files_for_invalid_ids(store, templates_dir, template_data, template_id):
    write_template(templates_dir, template_data)
    with pytest.raises(TemplateNotFoundError):
        store.get(template_id)


def test_get_requires_exact_case_filename(store, templates_dir, template_data):
    # On case-insensitive filesystems this file could otherwise answer for "minimal".
    write_template(templates_dir, template_data, filename="Minimal.json")
    with pytest.raises(TemplateNotFoundError):
        store.get("minimal")


# --- upload -------------------------------------------------------------------------------


def test_create_saves_file_and_makes_it_available(store, templates_dir, template_data):
    created = store.create(template_data)
    assert created.id == "minimal"
    saved = json.loads((templates_dir / "minimal.json").read_text(encoding="utf-8"))
    assert saved == template_data
    assert store.get("minimal").id == "minimal"


def test_create_preserves_non_ascii_text(store, templates_dir, template_data):
    template_data["name"] = "Рассрочка ₸ / Бөліп төлеу"
    store.create(template_data)
    assert "Рассрочка ₸ / Бөліп төлеу" in (templates_dir / "minimal.json").read_text(encoding="utf-8")


def test_create_rejects_invalid_template_without_writing(store, templates_dir, template_data):
    template_data["unit"] = "in"
    with pytest.raises(TemplateValidationError):
        store.create(template_data)
    assert list(templates_dir.iterdir()) == []


def test_create_conflict_keeps_existing_template(store, templates_dir, template_data):
    store.create(template_data)
    with pytest.raises(TemplateAlreadyExistsError):
        store.create({**template_data, "name": "Replacement"})
    assert store.get("minimal").name == "Minimal"


def test_create_conflicts_with_a_file_added_by_hand(store, templates_dir, template_data):
    write_template(templates_dir, template_data)
    with pytest.raises(TemplateAlreadyExistsError):
        store.create(template_data)


def test_create_leaves_no_temporary_files(store, templates_dir, template_data):
    store.create(template_data)
    with pytest.raises(TemplateAlreadyExistsError):
        store.create(template_data)
    assert [p.name for p in templates_dir.iterdir()] == ["minimal.json"]


def test_create_makes_the_folder_if_missing(tmp_path, assets_dir, template_data):
    store = FileTemplateStore(tmp_path / "new" / "templates", assets_dir)
    store.create(template_data)
    assert (tmp_path / "new" / "templates" / "minimal.json").is_file()


def test_concurrent_uploads_with_the_same_id_have_exactly_one_winner(store, templates_dir, template_data):
    attempts = 16
    barrier = threading.Barrier(attempts)
    results: list[str] = []
    lock = threading.Lock()

    def upload(n: int) -> None:
        barrier.wait()
        try:
            store.create({**template_data, "name": f"upload {n}"})
            outcome = "created"
        except TemplateAlreadyExistsError:
            outcome = "conflict"
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=upload, args=(n,)) for n in range(attempts)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("created") == 1
    assert results.count("conflict") == attempts - 1
    assert [p.name for p in templates_dir.iterdir()] == ["minimal.json"]
    assert store.get("minimal").name.startswith("upload ")


def test_fallback_publish_without_hard_links(store, templates_dir, template_data, monkeypatch):
    def no_links(*_args, **_kwargs):
        raise OSError("hard links not supported")

    monkeypatch.setattr("app.services.templates.os.link", no_links)
    store.create(template_data)
    assert store.get("minimal").id == "minimal"
    with pytest.raises(TemplateAlreadyExistsError):
        store.create(template_data)
    assert [p.name for p in templates_dir.iterdir()] == ["minimal.json"]
