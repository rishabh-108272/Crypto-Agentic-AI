import datetime
import logging
from sqlalchemy.orm import Session
from config import settings
from models import PredictionRecord
from agents.search_agent import SearchAgent
from agents.data_collection_agent import DataCollectionAgent
from agents.prediction_agent import PredictionAgent
from agents.risk_management_agent import RiskManagementAgent
from agents.feedback_agent import FeedbackAgent

logger = logging.getLogger("Orchestrator")

class Orchestrator:
    """
    Coordinates the execution of all Hermes Agents sequentially:
    1. Search prediction markets (Polymarket, Kalshi)
    2. Fetch historical candle data & indicators (Apify / Binance API)
    3. Predict direction and probability (Kronos Predictor)
    4. Size the trade (Kelly Criterion risk agent)
    5. Resolve past predictions & evaluate model performance (Feedback Loop)
    """
    def __init__(self, db: Session):
        self.db = db
        self.search_agent = SearchAgent(db=db)
        self.data_agent = DataCollectionAgent(db=db)
        self.predict_agent = PredictionAgent(db=db)
        self.risk_agent = RiskManagementAgent(db=db)
        self.feedback_agent = FeedbackAgent(db=db)

    def run_pipeline(self, asset: str, timeframe: str = "5m") -> PredictionRecord:
        """
        Executes the entire multi-agent prediction pipeline.
        Saves the results to the database and resolves older pending predictions.
        """
        asset = asset.upper()
        logger.info(f"--- STARTING ORCHESTRATION PIPELINE FOR {asset} ({timeframe}) ---")

        # Step 1: Search Prediction Markets (Polymarket & Kalshi)
        market_data = self.search_agent.execute(asset)

        # Step 2: Collect candlestick data and compute technical indicators
        market_candles = self.data_agent.execute(asset, timeframe)

        # Step 3: Run the Kronos Predictor (probabilistic direction forecasting)
        prediction = self.predict_agent.execute(asset, market_candles)

        # Step 4: Calculate trade size using Kelly Criterion
        risk_profile = self.risk_agent.execute(
            predicted_dir=prediction["predicted_direction"],
            probability=prediction["probability"],
            market_search_data=market_data
        )

        # Step 5: Save the new prediction record in the SQLite Database as PENDING
        db_record = PredictionRecord(
            asset=asset,
            timestamp=datetime.datetime.utcnow(),
            current_price=market_candles["current_price"],
            polymarket_info=market_data["polymarket"],
            kalshi_info=market_data["kalshi"],
            technical_indicators=market_candles["indicators"],
            predicted_direction=prediction["predicted_direction"],
            probability=prediction["probability"],
            kelly_fraction=risk_profile["kelly_fraction"],
            bet_size=risk_profile["bet_size"],
            status="PENDING"
        )
        
        # Add custom resolution attributes for tracking
        # Payout odds and contract price are saved inside indicators JSON for simplicity and compactness
        db_record.technical_indicators = {
            **(db_record.technical_indicators or {}),
            "payout_odds": risk_profile["payout_odds"],
            "contract_price": risk_profile["contract_price"],
            "analysis": prediction["analysis"]
        }

        self.db.add(db_record)
        self.db.commit()
        self.db.refresh(db_record)
        logger.info(f"Saved new pending prediction ID: {db_record.id} for {asset}.")

        # Step 6: Execute the Feedback Loop to resolve old predictions
        # Pass a mapping of recent candles to let the feedback agent find outcomes
        recent_candles_map = {
            asset: market_candles["recent_candles"]
        }
        
        try:
            feedback_results = self.feedback_agent.execute(recent_candles_map)
            logger.info(f"Feedback loop run completed. Resolved {feedback_results.get('resolved_count', 0)} predictions.")
        except Exception as e:
            logger.error(f"Error in Feedback Agent: {e}", exc_info=True)

        logger.info(f"--- PIPELINE RUN COMPLETED FOR {asset} (ID: {db_record.id}) ---")
        return db_record
