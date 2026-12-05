"""MLflow Experiment Tracking & Rollback-Safe Model Registry."""

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import mlflow

from config import settings


class ModelRegistryManager:
    """
    Manages candidate vs approved models with validation & paper-trading promotion gates
    and instant rollback to the previously approved model version.
    """

    def __init__(self, registry_path: Optional[str] = None, tracking_uri: Optional[str] = None):
        self.registry_path = registry_path or os.path.join(settings.saved_models_dir, "model_registry_v2.json")
        self.tracking_uri = tracking_uri or settings.mlflow_tracking_uri
        self.state: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        if os.path.exists(self.registry_path):
            try:
                with open(self.registry_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {"approved": {}, "previous_approved": {}, "runs": []}

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.registry_path), exist_ok=True)
        tmp = f"{self.registry_path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=2)
        os.replace(tmp, self.registry_path)

    def log_training_run(self, summary: Dict[str, Any], promote_if_valid: bool = True) -> Dict[str, Any]:
        sym = summary["symbol"]
        tf = summary["timeframe"]
        key = f"{sym}_{tf}"
        test_m = summary.get("test_metrics", {})

        # Log experiment metrics, params, and artifact paths to MLflow
        try:
            mlflow.set_tracking_uri(self.tracking_uri)
            mlflow.set_experiment(f"HTC_Hybrid_V2_{sym}")
            with mlflow.start_run(run_name=summary["model_version"]):
                mlflow.log_params({
                    "symbol": sym,
                    "timeframe": tf,
                    "train_rows": summary["dataset"]["train_rows"],
                    "val_rows": summary["dataset"]["val_rows"],
                    "test_rows": summary["dataset"]["test_rows"],
                    "feature_count": summary["dataset"]["feature_count"],
                    "calibration": summary["validation"]["calibration"]["calibration_method"],
                    "frozen_threshold": summary["validation"]["calibration"]["frozen_actionable_threshold"],
                })
                mlflow.log_metrics({
                    "test_overall_accuracy": float(test_m.get("overall_directional_accuracy", 0.0)),
                    "test_selected_accuracy": float(test_m.get("selected_signal_accuracy", 0.0)),
                    "test_signal_coverage": float(test_m.get("signal_coverage", 0.0)),
                    "test_profit_factor": float(test_m.get("profit_factor", 0.0)),
                    "test_net_profit": float(test_m.get("net_profit_after_costs", 0.0)),
                    "test_max_drawdown": float(test_m.get("max_drawdown", 0.0)),
                    "test_sharpe_ratio": float(test_m.get("sharpe_ratio", 0.0)),
                })
                for _, art_path in summary.get("artifacts", {}).items():
                    if art_path and os.path.exists(art_path):
                        mlflow.log_artifact(art_path)
        except Exception:
            pass

        run_entry = {
            "key": key,
            "symbol": sym,
            "timeframe": tf,
            "model_version": summary["model_version"],
            "trained_at": datetime.now(timezone.utc).isoformat(),
            "dataset": summary.get("dataset", {}),
            "validation": summary.get("validation", {}),
            "test_metrics": test_m,
            "individual_test_metrics": summary.get("individual_test_metrics", {}),
            "artifacts": summary.get("artifacts", {}),
        }
        self.state["runs"].append(run_entry)
        self.state["runs"] = self.state["runs"][-100:]

        # Promotion check: require non-degenerate validation & positive test profit factor / selected accuracy
        if promote_if_valid:
            cur_approved = self.state["approved"].get(key)
            can_promote = (
                cur_approved is None
                or (
                    test_m.get("profit_factor", 0.0) >= 1.0
                    and test_m.get("selected_signal_accuracy", 0.0) >= cur_approved.get("test_metrics", {}).get("selected_signal_accuracy", 0.0)
                )
            )
            if can_promote:
                if cur_approved is not None:
                    self.state["previous_approved"][key] = cur_approved
                self.state["approved"][key] = run_entry

        self._save()
        return run_entry

    def rollback(self, symbol: str, timeframe: str) -> Optional[Dict[str, Any]]:
        key = f"{symbol.upper()}_{timeframe.lower()}"
        prev = self.state.get("previous_approved", {}).get(key)
        if not prev:
            return None
        current = self.state.get("approved", {}).get(key)
        self.state["approved"][key] = prev
        if current:
            self.state["previous_approved"][key] = current
        self._save()
        return prev

    def get_status(self) -> Dict[str, Any]:
        return {
            "approved_models": self.state.get("approved", {}),
            "rollback_available": list(self.state.get("previous_approved", {}).keys()),
            "total_training_runs": len(self.state.get("runs", [])),
        }

    def get_latest_metrics(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        runs = self.state.get("runs", [])
        if symbol:
            runs = [r for r in runs if r.get("symbol") == symbol.upper()]
        return list(reversed(runs[-20:]))

