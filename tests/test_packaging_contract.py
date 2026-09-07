import json

import pytest

from green.errors import InvalidInput
from green.schemas import read_table_payload, write_table_payload


def test_new_artifacts_are_real_parquet_and_legacy_json_remains_readable(tmp_path):
    path = tmp_path / "responses.parquet"
    rows = [
        {
            "respondent_id": "r1",
            "version": 1,
            "task_id": 1,
            "alternative_id": 1,
            "choice": True,
        }
    ]
    write_table_payload(path, rows, artifact_kind="data", project={"id": "fixture"})
    assert path.read_bytes()[:4] == b"PAR1"
    assert read_table_payload(path)["responses"] == rows
    legacy = tmp_path / "legacy.parquet"
    legacy.write_text(json.dumps({"responses": rows}))
    assert read_table_payload(legacy)["responses"] == rows


def test_missing_parquet_dependency_fails_before_writing(tmp_path, monkeypatch):
    monkeypatch.setattr("green.schemas.pa", None)
    path = tmp_path / "responses.parquet"
    with pytest.raises(InvalidInput, match="PyArrow"):
        write_table_payload(path, [], artifact_kind="data", project={})
    assert not path.exists()
