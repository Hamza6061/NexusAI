"""Run the versioned NexusAI benchmark using real local models."""

import argparse
import json
import platform
from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from nexusai.application.services.rag_evaluation import (
    EvaluationCase,
    evaluate_case,
    summarise,
)
from nexusai.bootstrap import create_rag_service

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="NexusAI reproducible RAG evaluation")

    parser.add_argument(
        "--top-k",
        type=int,
        choices=range(1, 21),
        default=3,
    )

    parser.add_argument(
        "--hybrid",
        action="store_true",
        help="Enable hybrid candidate reranking",
    )

    args = parser.parse_args()

    dataset_path = ROOT / "experiments/rag_benchmark_v1.json"

    raw = dataset_path.read_bytes()
    dataset = json.loads(raw)

    print("=" * 65)
    print("NEXUSAI AI QUALITY AND PERFORMANCE EVALUATION")
    print("=" * 65)

    print("Dataset:", dataset["version"])
    print("Documents:", len(dataset["documents"]))
    print("Questions:", len(dataset["cases"]))
    print("Top-k:", args.top_k)
    print("Retrieval:", "hybrid" if args.hybrid else "semantic")

    with TemporaryDirectory() as directory:
        rag = create_rag_service(
            database_path=Path(directory) / "benchmark.sqlite3",
            device="cpu",
            hybrid_retrieval=args.hybrid,
        )

        document_names = {}

        for filename, text in dataset["documents"].items():
            indexed = rag.index_document(
                filename,
                text.encode(),
            )

            document_names[indexed.document.document_id] = filename

        results = []

        for entry in dataset["cases"]:
            case = EvaluationCase(
                case_id=entry["id"],
                question=entry["question"],
                relevant_documents=tuple(entry["relevant_documents"]),
                required_phrases=tuple(
                    tuple(group) for group in entry.get("required_phrases", [])
                ),
                forbidden_phrases=tuple(entry.get("forbidden_phrases", [])),
            )

            result = rag.ask(
                case.question,
                top_k=args.top_k,
            )

            evaluated = evaluate_case(
                case,
                result,
                document_names,
                top_k=args.top_k,
            )

            results.append(evaluated)

            print("\n" + "-" * 65)
            print("CASE:", case.case_id)
            print("QUESTION:", case.question)
            print("ANSWER:", result.answer)
            print("EXPECTED SOURCES:", case.relevant_documents)
            print("RETRIEVED:", evaluated.retrieved_documents)
            print("CITED:", evaluated.cited_documents)
            print("STATUS:", result.status)
            print(f"LATENCY: {result.elapsed_ms:.3f} ms")

            print(
                "RESULT:",
                "PASS" if evaluated.passed else "FAIL",
            )

        summary = summarise(tuple(results))

        report = {
            "schema_version": 1,
            "created_at": datetime.now(UTC).isoformat(),
            "dataset_version": dataset["version"],
            "dataset_sha256": sha256(raw).hexdigest(),
            "platform": platform.platform(),
            "top_k": args.top_k,
            "retrieval_strategy": "hybrid" if args.hybrid else "semantic",
            "generation_model": rag.model.model_key,
            "context_policy": asdict(rag.context_builder.policy),
            "summary": summary,
            "cases": [asdict(item) for item in results],
        }

    output_dir = ROOT / "data/evaluation"
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")

    output = output_dir / f"rag-benchmark-{timestamp}.json"

    with output.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
        file.write("\n")

    print("\n" + "=" * 65)
    print("NEXUSAI EVALUATION SUMMARY")
    print("=" * 65)

    for key, value in summary.items():
        formatted = f"{value:.4f}" if isinstance(value, float) else value

        print(f"{key:<28} {formatted}")

    print("\nReport saved:", output)
    print("SUCCESS: Evaluation completed.")


if __name__ == "__main__":
    main()
