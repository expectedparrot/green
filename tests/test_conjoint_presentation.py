from green.codegen.edsl import generate_edsl_script
from green.codegen.presentation import conjoint_presentation
from green.fielding import build_edsl_artifacts


def test_native_and_standalone_tables_preserve_answer_mapping(tmp_path):
    from edsl import Survey

    rows = [
        {"version": 1, "task_id": 1, "alternative_id": 7, "brand": "x", "price": 20},
        {"version": 1, "task_id": 1, "alternative_id": 9, "brand": "x", "price": 20},
        {"version": 1, "task_id": 1, "alternative_id": 10, "is_none": True},
    ]
    metadata = {
        "brand": {"label": "Brand", "level_labels": {"x": "Acme | Labs\nPlus"}},
        "price": {"label": "Monthly cost", "type": "continuous", "unit": "USD"},
    }
    design = {"rows": rows}
    built = build_edsl_artifacts(design_payload=design, dimension_meta=metadata,
                                 study_description="test", agents=None,
                                 directory=tmp_path, design_name="main")
    native = Survey.git.load(tmp_path / "survey.ep").questions[0]
    script = generate_edsl_script(
        project_root=tmp_path, generation_id="test", design_name="main",
        design_hash="test", design_payload_hash="test", design_payload=design,
        output_path=tmp_path / "results.json", model_name="test", dimension_meta=metadata,
    )
    namespace = {"__name__": "test_generated"}
    exec(compile(script, "generated.py", "exec"), namespace)
    generated = namespace["build_survey"]().questions[0]
    scenario = namespace["build_human_scenarios"]()[0]
    for text, options in [(native.question_text, native.question_options),
                          (generated.question_text, generated.question_options),
                          (scenario["question_text"], scenario["question_options"])]:
        assert options == ["A", "B", "None of these"]
        assert "| Attribute | A | B |" in text
        assert "| Brand | Acme &#124; Labs<br>Plus | Acme &#124; Labs<br>Plus |" in text
        assert "| Monthly cost | $20.00 | $20.00 |" in text
    assert scenario["label_to_alternative_id"] == {"A": 7, "B": 9, "None of these": 10}
    assert [(item["label"], item["alternative_id"]) for item in built["question_map"]["choice_v1_t1"]["options"]] == [("A", 7), ("B", 9), ("None of these", 10)]
    assert namespace["normalize_answer"]("B", scenario["question_options"], scenario["label_to_alternative_id"]) == 9


def test_labels_continue_after_z_and_missing_values_are_explicit():
    labels, table = conjoint_presentation([{} for _ in range(28)], ["feature"], {})
    assert labels[-3:] == ["Z", "AA", "AB"]
    assert "| feature | — |" in table
