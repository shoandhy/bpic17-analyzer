import json
from types import SimpleNamespace

from app.main_window import MainWindow
from export import csv_export


def test_evaluation_frame_and_csv_export(tmp_path):
    evaluations = [
        SimpleNamespace(
            model_name="Inductive Model",
            algorithm="inductive",
            fitness=0.95,
            precision=0.88,
            generalization=0.91,
            simplicity=0.84,
            is_sound=True,
            notes="baseline",
        ),
        {
            "model_name": "Heuristics Model",
            "algorithm": "heuristics",
            "metrics": {
                "fitness": 0.90,
                "precision": 0.82,
                "generalization": 0.87,
                "simplicity": 0.79,
                "is_sound": False,
            },
            "notes": "nested metrics",
        },
    ]

    df = csv_export.evaluation_frame(evaluations)
    assert list(df.columns) == csv_export.EVALUATION_COLUMNS
    assert len(df) == 2
    assert df.loc[0, "model_name"] == "Inductive Model"
    assert df.loc[0, "fitness"] == 0.95
    assert df.loc[1, "precision"] == 0.82
    assert df.loc[1, "notes"] == "nested metrics"

    out_csv = csv_export.export_evaluation_metrics(evaluations, tmp_path / "evaluasi.csv")
    assert out_csv.exists()
    content = out_csv.read_text(encoding="utf-8")
    assert "Inductive Model" in content
    assert "Heuristics Model" in content


def test_export_experiment_config_json(tmp_path):
    cfg = {
        "source": "xes",
        "discovery": {"algorithm": "inductive", "noise_threshold": 0.2},
        "evaluation_metrics": ["fitness", "precision", "generalization", "simplicity"],
    }

    out_json = csv_export.export_experiment_config(cfg, tmp_path / "config.json")
    assert out_json.exists()
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded == cfg


def test_main_window_stage2_export_helpers(qtbot, tmp_path):
    win = MainWindow()
    qtbot.addWidget(win)

    win.set_discovery_result("inductive_default", {"net": "dummy_net"})
    win.set_evaluation_result(
        "inductive_default",
        {
            "model_name": "Inductive Default",
            "algorithm": "inductive",
            "fitness": 0.93,
            "precision": 0.89,
            "generalization": 0.90,
            "simplicity": 0.85,
            "is_sound": True,
        },
    )

    cfg = win.build_experiment_config()
    assert cfg["discovery_keys"] == ["inductive_default"]
    assert cfg["evaluation_keys"] == ["inductive_default"]

    eval_path = tmp_path / "win_eval.csv"
    cfg_path = tmp_path / "win_cfg.json"

    win.export_evaluation_to(eval_path)
    qtbot.waitUntil(lambda: eval_path.exists(), timeout=5000)
    assert "Inductive Default" in eval_path.read_text(encoding="utf-8")

    win.export_config_to(cfg_path, config=cfg)
    qtbot.waitUntil(lambda: cfg_path.exists(), timeout=5000)
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["evaluation_keys"] == ["inductive_default"]