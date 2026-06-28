import sys
import os
import datetime
import random

# Add project root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database
import models

def seed():
    print("Seeding database...")
    models.Base.metadata.create_all(bind=database.engine)
    db = database.SessionLocal()

    try:
        # Clear existing records
        db.query(models.PredictionRecord).delete()
        db.query(models.AgentLog).delete()
        db.commit()
        print("Cleared existing prediction history and logs.")

        assets = ["BTC", "ETH"]
        directions = ["UP", "DOWN"]
        
        now = datetime.datetime.utcnow()

        # Seed 10 resolved predictions over the last few hours
        for i in range(10):
            asset = random.choice(assets)
            predicted_dir = random.choice(directions)
            
            # 70% chance of making a correct prediction for demo metrics
            actual_dir = predicted_dir if random.random() < 0.70 else ("DOWN" if predicted_dir == "UP" else "UP")
            
            base_price = 95000.0 if asset == "BTC" else 3300.0
            price_variation = random.uniform(-500.0, 500.0) if asset == "BTC" else random.uniform(-20.0, 20.0)
            current_price = base_price + price_variation
            
            close_variation = random.uniform(50.0, 200.0) if asset == "BTC" else random.uniform(2.0, 10.0)
            if actual_dir == "DOWN":
                actual_close = current_price - close_variation
            else:
                actual_close = current_price + close_variation
                
            probability = round(random.uniform(0.53, 0.68), 2)
            contract_price = round(random.uniform(0.48, 0.58), 2)
            payout_odds = round((1.0 - contract_price) / contract_price, 4)
            
            # Sizing calculations
            q = 1.0 - probability
            raw_kelly = probability - (q / payout_odds)
            raw_kelly = max(0.0, raw_kelly)
            bet_size = round(raw_kelly * 0.25, 4)  # Quarter Kelly
            
            is_correct = (predicted_dir == actual_dir)
            pnl = round(bet_size * payout_odds if is_correct else -bet_size, 4)
            
            # Brier score calculation
            y_true = 1.0 if is_correct else 0.0
            brier_score = round((probability - y_true) ** 2, 4)
            
            timestamp = now - datetime.timedelta(minutes=15 * (10 - i))
            
            record = models.PredictionRecord(
                asset=asset,
                timestamp=timestamp,
                current_price=round(current_price, 2),
                polymarket_info=[
                    {
                        "market_id": f"poly-{asset.lower()}-seed-{i}",
                        "title": f"Will {asset} close above ${int(current_price + 10):,}?",
                        "yes_price": contract_price,
                        "outcomes": ["Yes", "No"]
                    }
                ],
                kalshi_info=[
                    {
                        "ticker": f"KX-{asset}-SEED-{i}",
                        "title": f"Will {asset} exceed ${int(current_price + 10):,}?",
                        "yes_price": contract_price
                    }
                ],
                technical_indicators={
                    "ema12": round(current_price * 1.0001, 2),
                    "ema26": round(current_price * 0.9999, 2),
                    "macd": round(price_variation * 0.01, 2),
                    "macd_signal": round(price_variation * 0.009, 2),
                    "rsi14": round(random.uniform(40.0, 70.0), 1),
                    "volatility14": 0.00045,
                    "payout_odds": payout_odds,
                    "contract_price": contract_price,
                    "brier_score": brier_score,
                    "analysis": "Seeded historical trend confirmation."
                },
                predicted_direction=predicted_dir,
                probability=probability,
                kelly_fraction=round(raw_kelly, 4),
                bet_size=bet_size,
                status="RESOLVED",
                actual_direction=actual_dir,
                actual_close=round(actual_close, 2),
                profit_loss=pnl,
                resolved_at=timestamp + datetime.timedelta(minutes=5)
            )
            db.add(record)
            
        # Seed 2 pending predictions (unresolved)
        for asset in ["BTC", "ETH"]:
            current_price = 95200.0 if asset == "BTC" else 3310.0
            prob = round(random.uniform(0.55, 0.62), 2)
            contract_price = 0.52
            payout_odds = round((1.0 - contract_price) / contract_price, 4)
            q = 1.0 - prob
            raw_kelly = max(0.0, prob - (q / payout_odds))
            bet_size = round(raw_kelly * 0.25, 4)
            
            record = models.PredictionRecord(
                asset=asset,
                timestamp=now - datetime.timedelta(seconds=45),  # 45 seconds old (still pending)
                current_price=current_price,
                polymarket_info=[{"market_id": f"poly-{asset.lower()}-pending", "yes_price": contract_price}],
                kalshi_info=[{"ticker": f"KX-{asset}-PENDING", "yes_price": contract_price}],
                technical_indicators={
                    "rsi14": 55.0,
                    "payout_odds": payout_odds,
                    "contract_price": contract_price,
                    "analysis": "Pending trend forecast."
                },
                predicted_direction="UP",
                probability=prob,
                kelly_fraction=round(raw_kelly, 4),
                bet_size=bet_size,
                status="PENDING"
            )
            db.add(record)

        # Seed some agent logs
        logs = [
            ("SearchAgent", "Searching prediction markets for BTC... Found 2 markets on Polymarket, 1 on Kalshi."),
            ("DataCollectionAgent", "Fetched 1000 bars from Binance public REST API. Current price: $95,200.00."),
            ("PredictionAgent", "Kronos K-line sequence analyzer predicts UP movement (confidence = 58%)."),
            ("RiskManagementAgent", "Kelly sizing calculation. Sized bet = 0.024 (Quarter Kelly)."),
            ("FeedbackAgent", "Continuous evaluation: Win rate = 70.00%, Cumulative profit = +0.108 units.")
        ]
        for name, msg in logs:
            db_log = models.AgentLog(
                agent_name=name,
                level="INFO",
                message=msg,
                timestamp=now - datetime.timedelta(minutes=2)
            )
            db.add(db_log)

        db.commit()
        print("Successfully seeded 10 resolved predictions, 2 pending predictions, and initial logs!")
        
    except Exception as e:
        db.rollback()
        print(f"Error seeding DB: {e}")
    finally:
        db.close()

if __name__ == "__main__":
    seed()
