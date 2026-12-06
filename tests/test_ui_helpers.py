"""Unit tests for ui.py's pure/near-pure helper functions.

ui.py is a Streamlit script: it calls st.set_page_config(), st.markdown(),
etc. at module scope, so `import ui` executes the whole page and fails
outside of a live `streamlit run` session (see conftest.extract_functions
docstring). These tests extract just the target functions' source and exec
them standalone with a fake `streamlit` module and real os/json/Path.
"""
import json
import os
import sys
from pathlib import Path

import pytest

from conftest import ROOT, extract_functions, make_fake_streamlit

UI_PY = ROOT / "ui.py"


def load(names, extra_globals=None):
    base_globals = {"os": os, "json": json, "Path": Path, "sys": sys}
    if extra_globals:
        base_globals.update(extra_globals)
    return extract_functions(UI_PY, names, base_globals)


class TestShouldKeepExisting:
    def test_keep_manual_false_always_false(self):
        fake_st = make_fake_streamlit(session_state={"leader": "Bob"})
        fn = load(["should_keep_existing"], {"st": fake_st})["should_keep_existing"]
        assert fn("leader", "Alice", keep_manual=False) is False

    def test_non_empty_string_is_kept(self):
        fake_st = make_fake_streamlit(session_state={"leader": "Bob"})
        fn = load(["should_keep_existing"], {"st": fake_st})["should_keep_existing"]
        assert fn("leader", "Alice", keep_manual=True) is True

    def test_blank_string_is_not_kept(self):
        fake_st = make_fake_streamlit(session_state={"leader": "   "})
        fn = load(["should_keep_existing"], {"st": fake_st})["should_keep_existing"]
        assert fn("leader", "Alice", keep_manual=True) is False

    def test_missing_key_is_not_kept(self):
        fake_st = make_fake_streamlit(session_state={})
        fn = load(["should_keep_existing"], {"st": fake_st})["should_keep_existing"]
        assert fn("leader", "Alice", keep_manual=True) is False

    def test_nonzero_number_differing_from_incoming_is_kept(self):
        fake_st = make_fake_streamlit(session_state={"reading": 3})
        fn = load(["should_keep_existing"], {"st": fake_st})["should_keep_existing"]
        assert fn("reading", 5, keep_manual=True) is True

    def test_number_equal_to_incoming_is_not_kept(self):
        fake_st = make_fake_streamlit(session_state={"reading": 5})
        fn = load(["should_keep_existing"], {"st": fake_st})["should_keep_existing"]
        assert fn("reading", 5, keep_manual=True) is False

    def test_zero_number_is_not_kept(self):
        fake_st = make_fake_streamlit(session_state={"reading": 0})
        fn = load(["should_keep_existing"], {"st": fake_st})["should_keep_existing"]
        assert fn("reading", 5, keep_manual=True) is False


class TestResolveResourceDir:
    """Regression coverage for the "processed a song but it's not in the
    ehsf folder next to the .exe" bug: when no ehsf/ exists anywhere yet,
    the fallback used to return a bare relative Path("ehsf"), which resolved
    against the process cwd -- the PyInstaller onedir _internal folder, not
    the folder containing the .exe a user actually checks.
    """

    def test_falls_back_to_exe_folder_when_frozen_and_nothing_found(self, tmp_path, monkeypatch):
        fns = load(
            ["_runtime_base_candidates", "_resolve_resource_dir"],
            {"__file__": str(tmp_path / "internal" / "ui.py")},
        )
        monkeypatch.setattr(Path, "cwd", lambda: tmp_path / "internal")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "dist" / "church-service-ui.exe"))
        result = fns["_resolve_resource_dir"]("ehsf")
        assert result == tmp_path / "dist" / "ehsf"

    def test_falls_back_to_source_folder_when_not_frozen_and_nothing_found(self, tmp_path, monkeypatch):
        fake_ui_py = tmp_path / "src" / "ui.py"
        fns = load(
            ["_runtime_base_candidates", "_resolve_resource_dir"],
            {"__file__": str(fake_ui_py)},
        )
        monkeypatch.setattr(Path, "cwd", lambda: tmp_path / "src")
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        result = fns["_resolve_resource_dir"]("ehsf")
        assert result == fake_ui_py.parent / "ehsf"

    def test_returns_existing_candidate_over_fallback(self, tmp_path, monkeypatch):
        (tmp_path / "dist" / "ehsf").mkdir(parents=True)
        fns = load(
            ["_runtime_base_candidates", "_resolve_resource_dir"],
            {"__file__": str(tmp_path / "internal" / "ui.py")},
        )
        monkeypatch.setattr(Path, "cwd", lambda: tmp_path / "internal")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "dist" / "church-service-ui.exe"))
        result = fns["_resolve_resource_dir"]("ehsf")
        assert result == tmp_path / "dist" / "ehsf"

    def test_frozen_never_reads_from_cwd_even_if_it_has_a_match(self, tmp_path, monkeypatch):
        # Regression: launching the packaged EXE from different working
        # directories used to resolve ehsf/ to a different folder each time,
        # because cwd was checked before the exe's own folder. Once frozen,
        # only the exe's folder should ever be consulted.
        (tmp_path / "cwd" / "ehsf").mkdir(parents=True)
        (tmp_path / "dist" / "ehsf").mkdir(parents=True)
        fns = load(
            ["_runtime_base_candidates", "_resolve_resource_dir"],
            {"__file__": str(tmp_path / "internal" / "ui.py")},
        )
        monkeypatch.setattr(Path, "cwd", lambda: tmp_path / "cwd")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "dist" / "church-service-ui.exe"))
        result = fns["_resolve_resource_dir"]("ehsf")
        assert result == tmp_path / "dist" / "ehsf"


class TestResolveBundledTemplatesDir:
    """Regression coverage for a permanent naming collision: the app writes
    generated services to exe_dir / "worship" (OUTPUT_WORSHIP_ROOT_PATH), the
    exact same folder name the bundled template library would need if it
    were looked up the same exists-nearby way ehsf/ is. Once a single
    service has ever been generated, that output folder exists, so a
    generic scan permanently matches it instead of the real template
    library inside _internal -- "No templates found in worship/templates"
    never goes away, even on a correct, freshly rebuilt app. The template
    library must resolve deterministically to the bundle location instead.
    """

    def test_frozen_resolves_to_internal_bundle(self, tmp_path, monkeypatch):
        fns = load(
            ["_resolve_bundled_templates_dir"],
            {"__file__": str(tmp_path / "dist" / "_internal" / "ui.py")},
        )
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "dist" / "church-service-ui.exe"))
        result = fns["_resolve_bundled_templates_dir"]()
        assert result == tmp_path / "dist" / "_internal" / "worship"

    def test_frozen_ignores_an_existing_output_worship_folder_next_to_exe(self, tmp_path, monkeypatch):
        # The output folder (exe_dir / "worship") already exists here, as it
        # would after generating any service -- it must NOT be picked up.
        (tmp_path / "dist" / "worship").mkdir(parents=True)
        fns = load(
            ["_resolve_bundled_templates_dir"],
            {"__file__": str(tmp_path / "dist" / "_internal" / "ui.py")},
        )
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "dist" / "church-service-ui.exe"))
        result = fns["_resolve_bundled_templates_dir"]()
        assert result == tmp_path / "dist" / "_internal" / "worship"

    def test_not_frozen_resolves_next_to_ui_py(self, tmp_path):
        fake_ui_py = tmp_path / "src" / "ui.py"
        fns = load(["_resolve_bundled_templates_dir"], {"__file__": str(fake_ui_py)})
        result = fns["_resolve_bundled_templates_dir"]()
        assert result == tmp_path / "src" / "worship"


class TestGetAvailableTemplates:
    def test_lists_json_files_sorted_without_extension(self, tmp_path):
        (tmp_path / "sunday-am.json").write_text("{}")
        (tmp_path / "wednesday.json").write_text("{}")
        (tmp_path / "notes.txt").write_text("ignore me")
        fn = load(["get_available_templates"], {"TEMPLATES_ROOT": str(tmp_path) + "/"})["get_available_templates"]
        assert fn() == ["sunday-am", "wednesday"]

    def test_missing_directory_returns_empty_list(self, tmp_path):
        fn = load(["get_available_templates"], {"TEMPLATES_ROOT": str(tmp_path / "nope") + "/"})["get_available_templates"]
        assert fn() == []


class TestLoadTemplate:
    def test_loads_order_list(self, tmp_path):
        (tmp_path / "sunday-am.json").write_text(json.dumps({"order": [{"type": "welcome"}]}))
        fn = load(["load_template"], {"TEMPLATES_ROOT": str(tmp_path) + "/"})["load_template"]
        assert fn("sunday-am") == [{"type": "welcome"}]

    def test_non_list_order_raises_valueerror(self, tmp_path):
        (tmp_path / "bad.json").write_text(json.dumps({"order": {"not": "a list"}}))
        fn = load(["load_template"], {"TEMPLATES_ROOT": str(tmp_path) + "/"})["load_template"]
        with pytest.raises(ValueError):
            fn("bad")

    def test_missing_order_key_defaults_to_empty_list(self, tmp_path):
        (tmp_path / "empty.json").write_text(json.dumps({}))
        fn = load(["load_template"], {"TEMPLATES_ROOT": str(tmp_path) + "/"})["load_template"]
        assert fn("empty") == []


class TestMakeCustomTemplateItem:
    """Position labels include `seq` (e.g. "Song Leader 2", not "Song Leader")
    so that adding several items of the same type each get their own distinct
    leader field in the Service Flow -- otherwise every item of that type
    shares one position name and silently overwrites the others' leader input
    down to whichever was typed last (see the "9 songs -> all get the same
    leader" bug).
    """

    def test_welcome(self):
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        item = fn("welcome", 1)
        assert item["id"] == "welcome-1"
        assert item["position"] == "Announcements 1"

    def test_song(self):
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        item = fn("song", 2)
        assert item == {"type": "song", "id": "song-2", "position": "Song Leader 2"}

    def test_ls_am_includes_reading_default(self):
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        item = fn("ls-am", 3)
        assert item["reading"] == 0
        assert item["id"] == "ls-3"

    @pytest.mark.parametrize("item_type", ["sermon", "lesson", "report"])
    def test_preach_types_use_distinct_positions(self, item_type):
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        item = fn(item_type, 4)
        assert item["position"] == "Preach 4"
        assert item["id"] == f"{item_type}-4"

    def test_announcements_title(self):
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        item = fn("announcements-title", 1)
        assert item == {
            "type": "announcements-title",
            "id": "announcements-title-1",
            "position": "Announcer 1",
        }

    def test_announcements_title_position_does_not_collide_with_welcome(self):
        # welcome's position is "Announcements {seq}" -- announcements-title
        # must use a genuinely different string, or a welcome item and an
        # announcements-title item with the same seq would silently share a
        # leader field (the exact bug distinct-position labels exist to avoid).
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        welcome_position = fn("welcome", 1)["position"]
        announcements_title_position = fn("announcements-title", 1)["position"]
        assert welcome_position != announcements_title_position

    def test_multiple_songs_get_distinct_positions(self):
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        items = [fn("song", seq) for seq in range(1, 4)]
        positions = [item["position"] for item in items]
        assert positions == ["Song Leader 1", "Song Leader 2", "Song Leader 3"]
        assert len(set(positions)) == 3

    def test_unknown_type_falls_back_to_minimal_item(self):
        fn = load(["make_custom_template_item"])["make_custom_template_item"]
        assert fn("mystery", 9) == {"type": "mystery", "id": "mystery-9"}


class TestGetReadingsIndexSection:
    """Backs the "View Index" popover next to the Lord's Supper/Collection
    reading-slide-index field, so a user can look up which index number
    matches which passage without leaving the form.
    """

    def load_fn(self):
        return load(["get_readings_index_section"], {"__file__": str(UI_PY)})["get_readings_index_section"]

    def test_ls_am_returns_lords_supper_section(self):
        fn = self.load_fn()
        section = fn("ls-am")
        assert section is not None
        assert section.startswith("## Lord's Supper Readings")
        assert "## Collection Readings" not in section

    def test_collection_returns_collection_section_only(self):
        fn = self.load_fn()
        section = fn("collection")
        assert section is not None
        assert section.startswith("## Collection Readings")

    def test_missing_file_returns_none(self, tmp_path):
        fn = load(
            ["get_readings_index_section"],
            {"__file__": str(tmp_path / "nowhere" / "ui.py")},
        )["get_readings_index_section"]
        assert fn("ls-am") is None


class TestGetSongPositions:
    def test_extracts_song_items_by_id(self):
        fn = load(["get_song_positions"])["get_song_positions"]
        items = [
            {"type": "song", "id": "song-1"},
            {"type": "song-music", "id": "song-2"},
            {"type": "welcome", "id": "welcome-1"},
            "not-a-dict",
        ]
        result = fn(items)
        assert set(result.keys()) == {"song-1", "song-2"}

    def test_empty_list(self):
        fn = load(["get_song_positions"])["get_song_positions"]
        assert fn([]) == {}


class TestGetLeaderPositions:
    def test_extracts_by_position_name(self):
        fn = load(["get_leader_positions"])["get_leader_positions"]
        items = [
            {"type": "song", "position": "Song Leader"},
            {"type": "welcome"},
            {"not": "a position field"},
        ]
        result = fn(items)
        assert list(result.keys()) == ["Song Leader"]

    def test_non_dict_items_are_skipped(self):
        fn = load(["get_leader_positions"])["get_leader_positions"]
        assert fn([None, 42, "x"]) == {}


class TestBuildDefaultReadings:
    def test_reading_type(self):
        fn = load(["build_default_readings"])["build_default_readings"]
        result = fn([{"type": "reading", "id": "reading-1"}])
        assert result == {"reading-1": {"lang": [{"passage": "", "pew": ""}, {"passage": ""}]}}

    @pytest.mark.parametrize("item_type", ["ls-am", "collection"])
    def test_ls_and_collection_types(self, item_type):
        fn = load(["build_default_readings"])["build_default_readings"]
        result = fn([{"type": item_type, "id": "x-1"}])
        assert result == {"x-1": {"reading": ""}}

    @pytest.mark.parametrize("item_type", ["sermon", "lesson", "report"])
    def test_title_types(self, item_type):
        fn = load(["build_default_readings"])["build_default_readings"]
        result = fn([{"type": item_type, "id": "x-1"}])
        assert result["x-1"]["title"] == ""

    def test_items_without_id_are_skipped(self):
        fn = load(["build_default_readings"])["build_default_readings"]
        assert fn([{"type": "reading"}]) == {}

    def test_unhandled_type_ignored(self):
        fn = load(["build_default_readings"])["build_default_readings"]
        assert fn([{"type": "prayer", "id": "prayer-1"}]) == {}


class TestSongSourceGroup:
    def test_blank_source_folder_defaults_to_ehsf(self):
        fn = load(["song_source_group"])["song_source_group"]
        assert fn({"source_folder": ""}) == "ehsf"

    def test_esp_prefixed_folder_keeps_two_levels(self):
        fn = load(["song_source_group"])["song_source_group"]
        assert fn({"source_folder": "esp/pftl/012"}) == "ehsf/esp/pftl"

    def test_plain_book_folder_keeps_one_level(self):
        fn = load(["song_source_group"])["song_source_group"]
        assert fn({"source_folder": "pftl/012"}) == "ehsf/pftl"


class TestGetSongCodas:
    """Names of a song's extra closing sections (Sanctus/Amen/Coda), which
    the Flow tab turns into an include/leave-out checkbox."""

    def _fn(self, meta=None, raises=None):
        from types import SimpleNamespace

        def load_meta(book, number, paths, source_folder=""):
            if raises:
                raise raises
            return meta

        fake_slides = SimpleNamespace(
            get_song_paths_new=lambda book, number: ("000", {}),
            load_song_meta_with_fallback=load_meta,
        )
        return load(["get_song_codas"], {"slides": fake_slides})["get_song_codas"]

    def test_lists_coda_names_in_order(self):
        fn = self._fn({"codas": {"Sanctus": [10, 11], "Amen": [12]}})
        assert fn("pftl", 515) == ["Sanctus", "Amen"]

    def test_song_without_codas_returns_empty(self):
        assert self._fn({"codas": {}})("pftl", 738) == []

    def test_missing_or_null_codas_key_returns_empty(self):
        assert self._fn({})("pftl", 738) == []
        assert self._fn({"codas": None})("pftl", 738) == []

    def test_unreadable_metadata_returns_empty_instead_of_raising(self):
        assert self._fn(raises=FileNotFoundError("nope"))("pftl", 999) == []

    def test_non_numeric_song_number_returns_empty(self):
        assert self._fn({"codas": {"Sanctus": [1]}})("pftl", "abc") == []
