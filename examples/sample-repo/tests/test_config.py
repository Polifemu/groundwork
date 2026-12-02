from src.config import load_config


def test_load_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"name": "test"}', encoding="utf-8")
    assert load_config(path)["name"] == "test"
