"""
Reproducible Evaluation Runner for the AI-Powered Document Intelligence System.

Usage:
    python eval/run_eval.py --mode pipeline   # Full pipeline against configured LLM + Tesseract
    python eval/run_eval.py --mode dry-run    # Extraction, OCR (if available), & failure check without LLM
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

import mongomock

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings  # noqa: E402
from app.models.collections import CollectionName, build_document_record  # noqa: E402
from eval.generate_dataset import DATASET_DIR, LABELS_PATH, generate_dataset  # noqa: E402
from workers.extractors.pdf_extractor import DocumentExtractionError  # noqa: E402
from workers.tasks import ai_extract_and_validate_sync, process_document_sync  # noqa: E402

SCALAR_FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
)
NUMERIC_FIELDS = {"subtotal", "tax", "total"}


def levenshtein_distance(seq_a: list[str] | str, seq_b: list[str] | str) -> int:
    n, m = len(seq_a), len(seq_b)
    if n == 0:
        return m
    if m == 0:
        return n
    prev = list(range(m + 1))
    for i, ca in enumerate(seq_a, start=1):
        curr = [i]
        for j, cb in enumerate(seq_b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[m]


def compute_cer(reference: str, hypothesis: str) -> float:
    ref = " ".join(reference.split())
    hyp = " ".join(hypothesis.split())
    if not ref:
        return 0.0 if not hyp else 1.0
    return round(levenshtein_distance(ref, hyp) / len(ref), 4)


def compute_wer(reference: str, hypothesis: str) -> float:
    ref_words = reference.split()
    hyp_words = hypothesis.split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0
    return round(levenshtein_distance(ref_words, hyp_words) / len(ref_words), 4)


def compare_field(field: str, expected: Any, actual: Any) -> bool:
    if expected is None and actual is None:
        return True
    if expected is None or actual is None:
        return False
    if field in NUMERIC_FIELDS:
        try:
            exp_f = float(expected)
            act_f = float(str(actual))
            return abs(exp_f - act_f) <= max(0.01, abs(exp_f) * 0.005)
        except (TypeError, ValueError):
            return False
    return " ".join(str(expected).strip().lower().split()) == " ".join(
        str(actual).strip().lower().split()
    )


def compute_line_item_f1(expected_items: list[dict[str, Any]], actual_items: list[dict[str, Any]]) -> float:
    if not expected_items and not actual_items:
        return 1.0
    if not expected_items or not actual_items:
        return 0.0

    matched_actual: set[int] = set()
    tp = 0
    for exp in expected_items:
        exp_desc = str(exp.get("description") or "").strip().lower()
        exp_amt = exp.get("amount")
        for idx, act in enumerate(actual_items):
            if idx in matched_actual:
                continue
            act_desc = str(act.get("description") or "").strip().lower()
            act_amt = act.get("amount")
            desc_ok = exp_desc == act_desc or (exp_desc and exp_desc in act_desc)
            amt_ok = compare_field("total", exp_amt, act_amt)
            if desc_ok and amt_ok:
                tp += 1
                matched_actual.add(idx)
                break

    precision = tp / len(actual_items)
    recall = tp / len(expected_items)
    if precision + recall == 0:
        return 0.0
    return round((2 * precision * recall) / (precision + recall), 4)


def compute_null_metrics(gt_vs_pred_pairs: list[tuple[Any, Any]]) -> dict[str, float]:
    """
    Evaluate null-handling where positive class = ground truth is null (missing).
    Hallucination rate = fraction of ground-truth null fields where model emitted a non-null value.
    """
    tp = fp = fn = 0
    gt_null_total = 0
    hallucinations = 0
    for gt, pred in gt_vs_pred_pairs:
        gt_is_null = gt is None
        pred_is_null = pred is None
        if gt_is_null:
            gt_null_total += 1
            if pred_is_null:
                tp += 1
            else:
                fn += 1
                hallucinations += 1
        elif pred_is_null:
            fp += 1

    precision = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    hallucination_rate = round(hallucinations / gt_null_total, 4) if gt_null_total else 0.0
    return {
        "null_precision": precision,
        "null_recall": recall,
        "hallucination_rate": hallucination_rate,
        "gt_null_count": gt_null_total,
        "hallucination_count": hallucinations,
    }


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(ordered[int(k)], 4)
    return round(ordered[f] + (ordered[c] - ordered[f]) * (k - f), 4)


def _bson_to_val(val: Any) -> Any:
    if val is None:
        return None
    if hasattr(val, "to_decimal"):
        return float(val.to_decimal())
    return val


def run_evaluation(mode: str = "pipeline", regenerate: bool = False) -> dict[str, Any]:
    if regenerate or not LABELS_PATH.exists() or not DATASET_DIR.exists():
        generate_dataset(DATASET_DIR, LABELS_PATH)

    labels_data = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    items: list[dict[str, Any]] = labels_data["documents"]

    tmp_root = Path(tempfile.mkdtemp(prefix="docintel_eval_"))
    uploads_dir = tmp_root / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    try:
        db = mongomock.MongoClient()["doc_intel_eval"]
        base_settings = Settings()
        eval_settings = base_settings.model_copy(
            update={
                "LOCAL_STORAGE_PATH": str(uploads_dir),
                "ENABLE_AI_PIPELINE": (mode == "pipeline"),
            }
        )

        field_correct: dict[str, int] = {f: 0 for f in SCALAR_FIELDS}
        field_total: dict[str, int] = {f: 0 for f in SCALAR_FIELDS}
        null_pairs: list[tuple[Any, Any]] = []
        line_f1_scores: list[float] = []
        latencies_by_type: dict[str, list[float]] = {}
        ocr_cers: list[float] = []
        ocr_wers: list[float] = []
        val_expected_total = 0
        val_caught_total = 0
        valid_docs_total = 0
        valid_docs_succeeded = 0
        corrupted_expected = 0
        corrupted_graceful = 0
        failures: list[dict[str, Any]] = []

        for entry in items:
            doc_id = entry["id"]
            src_file = DATASET_DIR / entry["file"]
            rel_storage = f"{doc_id}/{entry['file']}"
            dest_file = uploads_dir / rel_storage
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dest_file)

            db[CollectionName.DOCUMENTS].insert_one(
                build_document_record(
                    document_id=doc_id,
                    filename=entry["file"],
                    file_type=entry["file_type"],
                    size_bytes=dest_file.stat().st_size,
                    sha256=f"{doc_id:0<64}"[:64],
                    storage_path=rel_storage,
                    uploaded_by="eval@docintel.local",
                )
            )

            t0 = time.perf_counter()
            caught_error_code: Optional[str] = None
            try:
                process_document_sync(document_id=doc_id, db=db, settings=eval_settings)
                if mode == "pipeline":
                    ai_extract_and_validate_sync(document_id=doc_id, db=db, settings=eval_settings)
            except DocumentExtractionError as exc:
                caught_error_code = exc.code
            except Exception as exc:
                caught_error_code = type(exc).__name__
                failures.append({"id": doc_id, "stage": "pipeline", "error": str(exc)})
            elapsed = time.perf_counter() - t0
            latencies_by_type.setdefault(entry["file_type"], []).append(elapsed)

            if entry["expected_status"] == "failed":
                corrupted_expected += 1
                doc_rec = db[CollectionName.DOCUMENTS].find_one({"_id": doc_id})
                if doc_rec and doc_rec["status"] == "failed" and (
                    caught_error_code == entry.get("expected_error_code")
                    or (doc_rec.get("error") or {}).get("code") == entry.get("expected_error_code")
                ):
                    corrupted_graceful += 1
                else:
                    failures.append(
                        {
                            "id": doc_id,
                            "expected_error": entry.get("expected_error_code"),
                            "actual_error": caught_error_code,
                        }
                    )
                continue

            valid_docs_total += 1
            doc_rec = db[CollectionName.DOCUMENTS].find_one({"_id": doc_id})
            if doc_rec and doc_rec["status"] in {"completed", "needs_review"}:
                valid_docs_succeeded += 1
            else:
                failures.append({"id": doc_id, "status": (doc_rec or {}).get("status"), "error": caught_error_code})

            # OCR CER / WER on expected_ocr_text
            if "expected_ocr_text" in entry:
                pages = list(db[CollectionName.DOCUMENT_PAGES].find({"document_id": doc_id}).sort("page_no", 1))
                ocr_text = "\n".join(p.get("text", "") for p in pages if p.get("ocr_used"))
                if ocr_text:
                    ocr_cers.append(compute_cer(entry["expected_ocr_text"], ocr_text))
                    ocr_wers.append(compute_wer(entry["expected_ocr_text"], ocr_text))

            if mode == "pipeline" and entry.get("ground_truth"):
                ext = db[CollectionName.EXTRACTIONS].find_one({"document_id": doc_id, "is_current": True}) or {}
                gt = entry["ground_truth"]
                for f in SCALAR_FIELDS:
                    pred_val = _bson_to_val(ext.get(f))
                    gt_val = gt.get(f)
                    field_total[f] += 1
                    if compare_field(f, gt_val, pred_val):
                        field_correct[f] += 1
                    null_pairs.append((gt_val, pred_val))

                pred_items = [
                    {
                        "description": it.get("description"),
                        "amount": _bson_to_val(it.get("amount")),
                    }
                    for it in (ext.get("line_items") or [])
                ]
                line_f1_scores.append(compute_line_item_f1(gt.get("line_items") or [], pred_items))

                exp_rules = set(entry.get("expected_rules") or [])
                if exp_rules:
                    val_expected_total += len(exp_rules)
                    actual_rules = {
                        e["rule_id"]
                        for e in db[CollectionName.VALIDATION_ERRORS].find({"document_id": doc_id})
                    }
                    val_caught_total += len(exp_rules.intersection(actual_rules))

        latency_summary = {
            ftype: {
                "count": len(vals),
                "mean_s": round(statistics.mean(vals), 4),
                "median_s": round(statistics.median(vals), 4),
                "p95_s": percentile(vals, 95),
            }
            for ftype, vals in sorted(latencies_by_type.items())
        }

        field_accuracy = {
            f: round(field_correct[f] / field_total[f], 4) if field_total[f] else None
            for f in SCALAR_FIELDS
        }

        report_data = {
            "mode": mode,
            "total_documents": len(items),
            "valid_documents": valid_docs_total,
            "valid_document_failures": valid_docs_total - valid_docs_succeeded,
            "valid_success_rate": round(valid_docs_succeeded / valid_docs_total, 4) if valid_docs_total else 0.0,
            "valid_failure_rate": round((valid_docs_total - valid_docs_succeeded) / valid_docs_total, 4) if valid_docs_total else 0.0,
            "expected_invalid_documents": corrupted_expected,
            "invalid_graceful_rejections": corrupted_graceful,
            "corrupted_graceful_rate": round(corrupted_graceful / corrupted_expected, 4) if corrupted_expected else 0.0,
            "unexpected_failure_count": len(failures),
            "unexpected_failure_rate": round(len(failures) / len(items), 4) if items else 0.0,
            "field_accuracy": field_accuracy,
            "null_metrics": compute_null_metrics(null_pairs) if null_pairs else None,
            "line_item_f1_mean": round(statistics.mean(line_f1_scores), 4) if line_f1_scores else None,
            "validation_recall": round(val_caught_total / val_expected_total, 4) if val_expected_total else None,
            "ocr_cer_mean": round(statistics.mean(ocr_cers), 4) if ocr_cers else None,
            "ocr_wer_mean": round(statistics.mean(ocr_wers), 4) if ocr_wers else None,
            "latency_by_format": latency_summary,
            "failures": failures,
        }
        return report_data
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def render_markdown_report(data: dict[str, Any]) -> str:
    lines = [
        "# Evaluation Report — AI-Powered Document Intelligence System",
        "",
        f"- **Evaluation Mode:** `{data['mode']}`",
        f"- **Dataset Size:** {data['total_documents']} synthetic labeled documents (`eval/labels.json`)",
        f"- **Valid Document Success Rate:** {data['valid_success_rate'] * 100:.2f}% ({data['valid_documents']} docs)",
        f"- **Valid Document Failure Rate:** {data['valid_failure_rate'] * 100:.2f}% ({data['valid_document_failures']} docs)",
        f"- **Expected Invalid Documents Gracefully Rejected:** {data['corrupted_graceful_rate'] * 100:.2f}% ({data['invalid_graceful_rejections']}/{data['expected_invalid_documents']} docs)",
        f"- **Unexpected Pipeline Failure Rate:** {data['unexpected_failure_rate'] * 100:.2f}% ({data['unexpected_failure_count']}/{data['total_documents']} docs)",
        "",
        "## Per-Field Accuracy",
        "",
        "| Field | Accuracy |",
        "|---|---|",
    ]
    for f, acc in data["field_accuracy"].items():
        lines.append(f"| `{f}` | {f'{acc * 100:.2f}%' if acc is not None else 'N/A (dry-run)'} |")

    lines.extend(["", "## Null-Handling, Line-Item F1, Validation & OCR", ""])
    if data["null_metrics"]:
        nm = data["null_metrics"]
        lines.extend(
            [
                f"- **Null Precision:** {nm['null_precision']:.4f}",
                f"- **Null Recall:** {nm['null_recall']:.4f}",
                f"- **Hallucination Rate (on ground-truth null fields):** {nm['hallucination_rate'] * 100:.2f}% ({nm['hallucination_count']}/{nm['gt_null_count']})",
            ]
        )
    else:
        lines.append("- **Null-Handling & Extraction Metrics:** Run `--mode pipeline` with an active LLM endpoint.")

    lines.append(
        f"- **Line-Item F1 (mean):** {data['line_item_f1_mean'] if data['line_item_f1_mean'] is not None else 'N/A'}"
    )
    lines.append(
        f"- **Validation Rule Recall (injected V01/V03/V06/V08/V10):** {data['validation_recall'] if data['validation_recall'] is not None else 'N/A'}"
    )
    lines.append(
        f"- **OCR CER (mean):** {data['ocr_cer_mean'] if data['ocr_cer_mean'] is not None else 'N/A (Tesseract unavailable or dry-run)'}"
    )
    lines.append(
        f"- **OCR WER (mean):** {data['ocr_wer_mean'] if data['ocr_wer_mean'] is not None else 'N/A (Tesseract unavailable or dry-run)'}"
    )

    lines.extend(
        [
            "",
            "## Processing Latency by Format",
            "",
            "| Format | Count | Mean (s) | Median (s) | p95 (s) |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for ftype, stats in data["latency_by_format"].items():
        lines.append(
            f"| `{ftype}` | {stats['count']} | {stats['mean_s']:.4f} | {stats['median_s']:.4f} | {stats['p95_s']:.4f} |"
        )

    lines.extend(["", "## Failure Analysis", ""])
    if not data["failures"]:
        lines.append("- No unexpected pipeline failures.")
    else:
        for fail in data["failures"][:20]:
            lines.append(f"- `{fail}`")

    lines.extend(
        [
            "",
            "## Limitations",
            "",
            "- Dataset consists of synthetic multi-format documents generated by `eval/generate_dataset.py`.",
            "- Handwriting accuracy and scanned multi-column complex layouts are out of scope per PRD Non-Goals.",
            "- Results depend on the configured OpenAI-compatible/local LLM (`LLM_MODEL`) and local Tesseract OCR binary.",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run reproducible evaluation suite.")
    parser.add_argument("--mode", choices=["pipeline", "dry-run"], default="pipeline")
    parser.add_argument("--regenerate", action="store_true", help="Regenerate synthetic dataset before evaluation")
    args = parser.parse_args()

    results = run_evaluation(mode=args.mode, regenerate=args.regenerate)
    results_path = Path(__file__).resolve().parent / "results.json"
    report_path = Path(__file__).resolve().parent / "report.md"

    results_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    report_path.write_text(render_markdown_report(results), encoding="utf-8")
    print(f"Evaluation complete ({args.mode}). Report written to {report_path}")


if __name__ == "__main__":
    main()
