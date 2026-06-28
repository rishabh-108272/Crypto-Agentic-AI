import os
import sys
import unittest
import datetime

# Add project root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database
import models
from orchestrator import Orchestrator
from agents.risk_management_agent import RiskManagementAgent
from agents.data_collection_agent import DataCollectionAgent

class TestCryptoAgentSystem(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # Use an in-memory SQLite database for testing
        os.environ["DATABASE_URL"] = "sqlite:///:memory:"
        models.Base.metadata.create_all(bind=database.engine)
        cls.db = database.SessionLocal()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def test_kelly_criterion_math(self):
        """Tests the mathematical accuracy of the Kelly Criterion agent."""
        risk_agent = RiskManagementAgent(db=self.db)
        
        # Test Case 1: Neutral market price (0.50), prediction confidence (0.60), direction UP
        # YES price = 0.50 => odds 'b' = (1-0.5)/0.5 = 1.0
        # Kelly: f* = p - (1-p)/b = 0.60 - (0.40)/1.0 = 0.20
        # Sized Bet (Quarter Kelly): 0.20 * 0.25 = 0.05
        market_search = {"synthesized_probability": 0.50}
        res = risk_agent.execute("UP", 0.60, market_search)
        
        self.assertEqual(res["payout_odds"], 1.0)
        self.assertEqual(res["kelly_fraction"], 0.20)
        self.assertEqual(res["bet_size"], 0.05)
        self.assertEqual(res["status"], "BET")

        # Test Case 2: Odds are unfavorable (predicted p < market implied price)
        # YES price = 0.60, prediction confidence = 0.55
        # NO contract price = 0.40, we predict UP, so YES contract costs 0.60 => odds = 0.4 / 0.6 = 0.667
        # Kelly: f* = 0.55 - (0.45 / 0.667) = 0.55 - 0.675 = -0.125
        # Should return zero bet size and status NO_BET
        market_search_2 = {"synthesized_probability": 0.60}
        res_2 = risk_agent.execute("UP", 0.55, market_search_2)
        
        self.assertEqual(res_2["kelly_fraction"], 0.0)
        self.assertEqual(res_2["bet_size"], 0.0)
        self.assertEqual(res_2["status"], "NO_BET")

    def test_binance_candlestick_preprocessing(self):
        """Tests that the Data Collection Agent processes candlesticks properly."""
        collector = DataCollectionAgent(db=self.db)
        
        # Mock 10 raw candles (open, high, low, close, volume)
        mock_raw = []
        base_time = int(datetime.datetime.utcnow().timestamp() * 1000)
        for i in range(10):
            mock_raw.append([
                base_time + (i * 300000), # open_time
                100.0 + i,                 # open
                105.0 + i,                 # high
                98.0 + i,                  # low
                102.0 + i,                 # close
                1000.0 + (i * 100),        # volume
                base_time + (i * 300000) + 299999 # close_time
            ])
            
        df = collector._preprocess_candles(mock_raw)
        
        self.assertEqual(len(df), 10)
        self.assertEqual(df["close"].iloc[-1], 111.0)
        self.assertEqual(df["open_time"].iloc[0], base_time)

    def test_end_to_end_orchestration_mocked(self):
        """Runs the orchestrator pipeline on BTC using rules fallbacks to verify database integrations."""
        orchestrator = Orchestrator(db=self.db)
        
        # Execute pipeline for BTC
        record = orchestrator.run_pipeline(asset="BTC", timeframe="5m")
        
        self.assertIsNotNone(record.id)
        self.assertEqual(record.asset, "BTC")
        self.assertEqual(record.status, "PENDING")
        self.assertIn(record.predicted_direction, ["UP", "DOWN"])
        self.assertGreaterEqual(record.probability, 0.50)
        
        # Verify the record exists in the DB
        db_record = self.db.query(models.PredictionRecord).filter(
            models.PredictionRecord.id == record.id
        ).first()
        self.assertIsNotNone(db_record)
        self.assertEqual(db_record.current_price, record.current_price)

if __name__ == "__main__":
    unittest.main()
