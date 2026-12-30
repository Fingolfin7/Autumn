import os
import sys

import pytest

import autumn_cli.config as cfg
from autumn_cli.utils import shared_file
from autumn_cli.utils.shared_file import replace_file, shared_opener


def test_replace_file_overwrites_and_creates(tmp_path):
    target = tmp_path / "configuración.yaml"
    for text in ("first", "second"):
        source = tmp_path / "new.tmp"
        source.write_text(text)
        replace_file(source, target)
        assert target.read_text() == text
        assert not source.exists()


def test_config_saves_while_another_reader_has_it_open(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_FILE", tmp_path / "config.yaml")
    cfg.save_config({"value": "old"})

    with open(cfg.CONFIG_FILE, encoding="utf-8", opener=shared_opener) as reader:
        cfg.save_config({"value": "new"})
        assert reader.read() == "value: old\n"

    assert cfg.load_config()["value"] == "new"
    assert [path.name for path in tmp_path.iterdir()] == ["config.yaml"]


def test_config_load_does_not_block_a_save(tmp_path, monkeypatch):
    target = tmp_path / "config.yaml"
    target.write_text("value: old\n")
    monkeypatch.setattr(cfg, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CONFIG_FILE", target)
    real_load = cfg.yaml.load

    def replace_during_load(stream, Loader):
        source = tmp_path / "new.tmp"
        source.write_text("value: new\n")
        replace_file(source, target)
        return real_load(stream, Loader=Loader)

    monkeypatch.setattr(cfg.yaml, "load", replace_during_load)
    assert cfg.load_config()["value"] == "old"
    assert target.read_text() == "value: new\n"


def test_missing_files_raise_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        open(tmp_path / "missing", opener=shared_opener)
    with pytest.raises(FileNotFoundError):
        replace_file(tmp_path / "missing", tmp_path / "target")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows rename fallback")
def test_falls_back_where_posix_rename_is_unsupported(tmp_path, monkeypatch):
    def unsupported(source, target):
        raise OSError(None, "The parameter is incorrect.", target, 87)

    monkeypatch.setattr(shared_file, "_posix_rename", unsupported)
    source, target = tmp_path / "new.tmp", tmp_path / "config.yaml"
    source.write_text("new")
    target.write_text("old")
    replace_file(source, target)
    assert target.read_text() == "new"
    assert not os.path.exists(source)
