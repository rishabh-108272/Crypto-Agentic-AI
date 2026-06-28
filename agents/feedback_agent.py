import datetime
import logging
from typing import Dict, Any, List
from sqlalchemy.orm import Session
from sqlalchemy import desc
from agents.base import HermesAgent
from models import PredictionRecord
from config import settings

class FeedbackAgent(HermesAgent):
    """
    FeedbackAgent maintains the closed-loop feedback mechanism.
    It:
    1. Fetches pending predictions.
    2. Resolves outcomes by comparing predicted movement against subsequent closing prices.
    3. Computes accuracy, Brier score, and profit/loss.
    4. Evaluates model performance and adjusts trading parameters dynamically.
    """
    def __init__(self, db: Session = None):
        super().__init__(name="FeedbackAgent", db=db)

    def execute(self, recent_candles_map: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
        """
        Scans database for unresolved prediction records and resolves them.
        Args:
            recent_candles_map: Dict mapping assets (e.g., "BTC", "ETH") to lists of recent candles
                                fetched from DataCollectionAgent.
        """
        self.log("Running feedback and performance evaluation loop...")
        
        # 1. Fetch all pending predictions
        if not self.db:
            self.log("No database session available for feedback loop.", "WARNING")
            return {"resolved_count": 0}

        pending_records = self.db.query(PredictionRecord).filter(
            PredictionRecord.status == "PENDING"
        ).all()

        self.log(f"Found {len(pending_records)} pending prediction records.")
        resolved_count = 0

        for record in pending_records:
            asset = record.asset
            candles = recent_candles_map.get(asset, [])
            if not candles:
                continue

            # We need to find the closing price of the candle matching the prediction's resolution time.
            # Since these are 5-minute prediction intervals, if a prediction is made at time T,
            # the outcome is determined by the closing price of the candle that starts at time T.
            # Let's locate the candle whose open_time matches the record's timestamp.
            # Since timestamps might differ by a few seconds, we find the candle where open_time <= record.timestamp < close_time.
            record_ms = int(record.timestamp.replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
            
            matching_candle = None
            for c in candles:
                c_open = c["open_time"]
                c_close = c["close_time"]
                if c_open <= record_ms <= c_close:
                    matching_candle = c
                    break

            if not matching_candle:
                # If we can't find a matching candle in the recent list, it might be because the prediction is too new.
                # Check if the prediction age is greater than 5 minutes (300 seconds)
                age = (datetime.datetime.utcnow() - record.timestamp).total_seconds()
                if age < 300:
                    self.log(f"Prediction ID {record.id} is only {age:.0f}s old. Waiting for candle to close.")
                    continue
                else:
                    # If it's old but not in the recent candles, use the latest candle close price as a resolution fallback
                    matching_candle = candles[-1]
                    self.log(f"Prediction ID {record.id} is old but candle not found in list. Resolving with latest close.", "WARNING")

            # Check if the candle has fully closed (i.e. current time is past the candle's close time)
            current_ms = int(datetime.datetime.utcnow().replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
            if current_ms < matching_candle["close_time"]:
                self.log(f"Candle for prediction ID {record.id} has not fully closed yet. Skipping.")
                continue

            # Resolve the record
            self._resolve_prediction(record, matching_candle)
            resolved_count += 1

        # 2. Run continuous performance evaluation
        metrics = self.evaluate_performance()
        
        # 3. Dynamic adjustment (Hermes feedback loop)
        adjusted_multiplier = self._adjust_risk_parameters(metrics)
        
        return {
            "resolved_count": resolved_count,
            "metrics": metrics,
            "adjusted_kelly_multiplier": adjusted_multiplier
        }

    def _resolve_prediction(self, record: PredictionRecord, candle: Dict[str, Any]):
        """Compares prediction to actual close, updates DB record."""
        current_price = record.current_price
        actual_close = float(candle["close"])
        
        if actual_close > current_price:
            actual_dir = "UP"
        elif actual_close < current_price:
            actual_dir = "DOWN"
        else:
            actual_dir = "FLAT"

        is_correct = (actual_dir == record.predicted_direction)
        
        # Extract payout odds from technical indicators json
        payout_odds = 1.0
        if record.technical_indicators and isinstance(record.technical_indicators, dict):
            payout_odds = record.technical_indicators.get("payout_odds", 1.0)

        if is_correct:
            pnl = record.bet_size * payout_odds if record.bet_size > 0 else 0.0
            status = "RESOLVED"
        else:
            pnl = -record.bet_size if record.bet_size > 0 else 0.0
            status = "RESOLVED"
            
        if actual_dir == "FLAT":
            pnl = 0.0
            status = "RESOLVED"

        # Calculate Brier score
        # True probability of UP is 1 if UP, 0 if DOWN
        # We predicted UP with probability p. If true is UP, Brier score = (p - 1.0)^2
        # If true is DOWN, Brier score = (p - 0.0)^2
        # Standard formulation for binary outcomes:
        p_predicted = record.probability
        if record.predicted_direction == "UP":
            y_true = 1.0 if actual_dir == "UP" else 0.0
        else:
            y_true = 1.0 if actual_dir == "DOWN" else 0.0
            
        brier_score = (p_predicted - y_true) ** 2

        record.actual_close = actual_close
        record.actual_direction = actual_dir
        record.profit_loss = round(pnl, 4)
        record.status = status
        record.resolved_at = datetime.datetime.utcnow()
        record.technical_indicators = {
            **(record.technical_indicators or {}),
            "brier_score": round(brier_score, 4)
        }

        self.db.add(record)
        self.db.commit()

        self.log(
            f"Resolved prediction ID {record.id} ({record.asset}): Predicted {record.predicted_direction} "
            f"at ${current_price:,.2f}. Actual close: ${actual_close:,.2f} ({actual_dir}). "
            f"Outcome: {'CORRECT' if is_correct else 'INCORRECT'}. PnL: {pnl:+.4f}. Brier Score: {brier_score:.4f}"
        )

    def evaluate_performance(self) -> Dict[str, Any]:
        """Calculates global and per-asset performance metrics."""
        resolved = self.db.query(PredictionRecord).filter(
            PredictionRecord.status == "RESOLVED"
        ).all()

        total = len(resolved)
        if total == 0:
            return {
                "total_resolved": 0,
                "win_rate": 0.50,
                "cumulative_pnl": 0.0,
                "avg_brier_score": 0.0
            }

        correct = 0
        total_pnl = 0.0
        brier_scores = []
        
        # Per asset counts
        assets = {}

        for r in resolved:
            is_correct = (r.actual_direction == r.predicted_direction)
            if is_correct:
                correct += 1
            total_pnl += (r.profit_loss or 0.0)
            
            # Fetch Brier Score
            if r.technical_indicators and "brier_score" in r.technical_indicators:
                brier_scores.append(r.technical_indicators["brier_score"])

            # Per asset count
            if r.asset not in assets:
                assets[r.asset] = {"total": 0, "correct": 0}
            assets[r.asset]["total"] += 1
            if is_correct:
                assets[r.asset]["correct"] += 1

        win_rate = correct / total
        avg_brier = sum(brier_scores) / len(brier_scores) if brier_scores else 0.25

        asset_win_rates = {}
        for a, counts in assets.items():
            asset_win_rates[a] = counts["correct"] / counts["total"]

        return {
            "total_resolved": total,
            "correct_predictions": correct,
            "win_rate": round(win_rate, 4),
            "cumulative_pnl": round(total_pnl, 4),
            "avg_brier_score": round(avg_brier, 4),
            "asset_win_rates": asset_win_rates
        }

    def _adjust_risk_parameters(self, metrics: Dict[str, Any]) -> float:
        """
        Dynamically adjusts the kelly multiplier based on recent performance.
        Simulates Hermes' self-evolving behavior.
        """
        # Fetch the last 5 resolved predictions to see recent performance
        recent_resolved = self.db.query(PredictionRecord).filter(
            PredictionRecord.status == "RESOLVED"
        ).order_by(desc(PredictionRecord.resolved_at)).limit(5).all()

        if len(recent_resolved) < 3:
            # Not enough data for adaptive adjustment, keep configuration default
            return settings.KELLY_FRACTION

        recent_correct = sum(
            1 for r in recent_resolved if r.actual_direction == r.predicted_direction
        )
        recent_win_rate = recent_correct / len(recent_resolved)

        original_multiplier = settings.KELLY_FRACTION
        adjusted_multiplier = original_multiplier

        # Adaptivity rules:
        # If win rate is less than 40%, we reduce risk by half
        if recent_win_rate < 0.40:
            adjusted_multiplier = original_multiplier * 0.5
            self.log(
                f"Recent win rate is low ({recent_win_rate:.0%}). "
                f"Reducing Kelly multiplier from {original_multiplier} to {adjusted_multiplier:.3f} for capital safety.",
                "WARNING"
            )
        # If win rate is outstanding (e.g. >= 80%), we can scale up slightly (up to 1.5x)
        elif recent_win_rate >= 0.80:
            adjusted_multiplier = min(original_multiplier * 1.5, settings.MAX_POSITION_SIZE)
            self.log(
                f"Recent win rate is excellent ({recent_win_rate:.0%}). "
                f"Increasing Kelly multiplier from {original_multiplier} to {adjusted_multiplier:.3f}.",
                "INFO"
            )
        else:
            self.log(f"Recent win rate is stable ({recent_win_rate:.0%}). Kelly multiplier maintained at {adjusted_multiplier:.3f}.")

        # In a fully stateful agent, we could write this adjustment to a config table or settings object.
        # Here we return it to be dynamically used by the Orchestrator for the next runs.
        return adjusted_multiplier
