"""Monthly self-update pipeline for the GK2B AI Agent.

Runs on the 1st of every month (K8s CronJob: `0 2 1 * *`, Asia/Seoul).
The agent never replaces its model unconditionally: a candidate
(RAG index rebuild + LoRA adapter) must pass an evaluation gate and a
canary stage, otherwise the current model stays and the run is recorded
as rejected. This is the safe form of "self-updating" for a public service.
"""
from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path


def _registry_path() -> Path:
    """Registry location. Container root FS is read-only, so the default is the
    writable data volume (``data/``) and can be moved to a PVC via
    ``GK2B_MODEL_REGISTRY``."""
    value = os.environ.get("GK2B_MODEL_REGISTRY", "").strip()
    if value:
        return Path(value).expanduser()
    return Path(__file__).resolve().parent.parent / "data" / "model_registry.json"


REGISTRY_PATH = _registry_path()

# Evaluation gate thresholds (tune with the operator after baseline runs)
GATE = {
    "query_conversion_accuracy": 0.90,   # 질의 -> 산출물/기간/영역 변환
    "numeric_citation_accuracy": 0.98,   # 수치 인용 정확도
    "source_attribution_rate": 0.95,     # 출처 표기율
    "max_regression_vs_current": 0.01,   # 현 모델 대비 허용 하락폭
}


@dataclass
class ModelVersion:
    version: str
    released: str
    base_model: str
    lora_adapter: str | None
    rag_index: str
    eval_scores: dict
    status: str  # active | pending_approval | canary | rejected | superseded
    notes: str = ""


@dataclass
class Registry:
    active: str
    history: list[ModelVersion] = field(default_factory=list)

    def save(self, path: Path | None = None) -> None:
        """Atomic write (temp file + rename) so a killed job never leaves a torn registry."""
        path = path or _registry_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(
            {"active": self.active, "history": [asdict(h) for h in self.history]},
            ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path | None = None) -> "Registry":
        path = path or _registry_path()
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(raw["active"], [ModelVersion(**h) for h in raw["history"]])
        initial = ModelVersion(
            version="gk2b-agent-2026.12", released="2026-12-13",
            base_model="Qwen2.5-32B-Instruct (예정)", lora_adapter=None,
            rag_index="rag-2026.12", eval_scores={}, status="active",
            notes="초기 MVP")
        return cls(initial.version, [initial])


def next_update_date(today: date) -> date:
    """First day of next month."""
    if today.month == 12:
        return date(today.year + 1, 1, 1)
    return date(today.year, today.month + 1, 1)


def candidate_version(today: date) -> str:
    return f"gk2b-agent-{today.year}.{today.month:02d}"


def passes_gate(candidate: dict, current: dict) -> tuple[bool, list[str]]:
    reasons = []
    for metric in ("query_conversion_accuracy", "numeric_citation_accuracy",
                   "source_attribution_rate"):
        if candidate.get(metric, 0) < GATE[metric]:
            reasons.append(f"{metric} {candidate.get(metric, 0):.3f} < {GATE[metric]}")
        if current.get(metric) is not None and \
                candidate.get(metric, 0) < current[metric] - GATE["max_regression_vs_current"]:
            reasons.append(f"{metric} 현 모델 대비 회귀")
    return (not reasons), reasons


def run_monthly_update(today: date | None = None, eval_scores: dict | None = None,
                       registry: Registry | None = None,
                       operator_approved: bool = True) -> dict:
    """One monthly update cycle. In production each step calls real systems:
    feedback/metadata collection -> RAG rebuild (Qdrant) -> LoRA training job
    (GPU) -> evaluation harness -> canary (5% traffic) -> promote/rollback.
    Here the orchestration and gate logic are real; training/eval are injected.
    """
    today = today or date.today()
    registry = registry or Registry.load()
    steps = [
        "전월 질의·피드백·신규 산출물 메타데이터 수집",
        "RAG 색인 재구축 (테넌트 네임스페이스 분리)",
        "LoRA 미세조정 후보 학습",
        "평가셋 검증 게이트",
        "카나리 배포 (5%) 후 전체 전환 또는 롤백",
    ]
    current = next((h for h in registry.history if h.version == registry.active), None)
    scores = eval_scores or {}
    ok, reasons = passes_gate(scores, current.eval_scores if current else {})
    version = candidate_version(today)

    if not ok:
        status, promoted = "rejected", False
    elif not operator_approved:
        # Gate passed but a human has not signed off: keep the current model.
        status, promoted = "pending_approval", False
        reasons.append("평가 통과 · 운영자 승인 대기")
    else:
        status, promoted = "active", True

    entry = ModelVersion(
        version=version, released=today.isoformat(),
        base_model=current.base_model if current else "unknown",
        lora_adapter=f"lora-{today.year}.{today.month:02d}",
        rag_index=f"rag-{today.year}.{today.month:02d}",
        eval_scores=scores, status=status,
        notes="평가 게이트 통과" if promoted else "; ".join(reasons))
    if promoted and current:
        current.status = "superseded"
        registry.active = version
    registry.history.append(entry)
    return {"date": today.isoformat(), "candidate": version, "promoted": promoted,
            "active": registry.active, "reasons": reasons, "steps": steps,
            "next_update": next_update_date(today).isoformat()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="월간 모델 갱신 파이프라인(평가 게이트 포함)")
    parser.add_argument("--eval-json", help="후보 모델 평가 결과 JSON 경로. 없으면 게이트 실패로 기록")
    parser.add_argument("--approve", action="store_true",
                        help="운영자 승인. 지정하지 않으면 게이트를 통과해도 승격하지 않음")
    args = parser.parse_args(argv)
    scores = {}
    if args.eval_json and Path(args.eval_json).exists():
        scores = json.loads(Path(args.eval_json).read_text(encoding="utf-8"))
    elif args.eval_json:
        # No evaluation harness output yet: record a rejected candidate, never promote.
        print(f"경고: 평가 결과 파일이 없습니다({args.eval_json}) - 게이트 실패로 기록합니다.")
    reg = Registry.load()
    result = run_monthly_update(eval_scores=scores, registry=reg,
                                operator_approved=args.approve)
    reg.save()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
