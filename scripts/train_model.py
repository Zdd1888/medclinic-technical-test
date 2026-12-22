"""Train the no-show model from the data in PostgreSQL and save it to models/.

Usage:
    python scripts/train_model.py
    python scripts/train_model.py --seed 7 --test-size 0.3
"""
import argparse
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so "import app" works

from app import ml  # noqa: E402
from app.config import connection_kwargs  # noqa: E402


def print_report(result: dict, path: Path) -> None:
    rows, metrics = result["rows"], result["metrics"]
    print(f"Finished appointments: {rows['total']} (no-show share {rows['no_show_share']:.1%}), "
          f"train {rows['train']} / test {rows['test']}")
    print("\nScores on the test part, for the no_show class:")
    print(f"{'model':<26}{'accuracy':>9}{'precision':>10}{'recall':>8}{'f1':>7}{'roc_auc':>9}")
    for label, name in (("balanced_model", "balanced (saved)"), ("without_class_weight", "no class weight")):
        m = metrics[label]
        print(f"{name:<26}{m['accuracy']:>9}{m['precision']:>10}{m['recall']:>8}{m['f1']:>7}{m['roc_auc']:>9}")
    b = metrics["baseline_always_attend"]
    print(f"{'always predict attend':<26}{b['accuracy']:>9}{b['precision']:>10}{b['recall']:>8}"
          f"{'-':>7}{'-':>9}")
    c = metrics["balanced_model"]["confusion"]
    print(f"\nConfusion matrix of the saved model: TN={c['true_negative']} FP={c['false_positive']} "
          f"FN={c['false_negative']} TP={c['true_positive']}")
    print(f"Model saved to {path}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Train the no-show model.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--test-size", type=float, default=0.25)
    args = parser.parse_args(argv)
    try:
        with psycopg.connect(**connection_kwargs(), row_factory=dict_row) as conn:
            result = ml.train(conn, test_size=args.test_size, seed=args.seed)
    except ml.NotEnoughDataError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except psycopg.errors.UndefinedTable:
        print("Error: the tables do not exist yet. Run scripts/load_data.py first.", file=sys.stderr)
        return 1
    except psycopg.OperationalError as error:
        print(f"Error: cannot connect to the database: {error}", file=sys.stderr)
        return 1
    print_report(result, ml.save_model(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
