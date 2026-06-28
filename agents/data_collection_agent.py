import numpy as np
import pandas as pd
import requests
from typing import Dict, Any, List, Optional
from agents.base import HermesAgent
from config import settings
from sqlalchemy.orm import Session
from apify_client import ApifyClient

class DataCollectionAgent(HermesAgent):
    """
    DataCollectionAgent gathers historical crypto market candlestick data (last 1000 bars).
    It uses Apify client if a token is configured, and falls back to the public Binance API.
    Calculates technical indicators for forecasting.
    """
    def __init__(self, db: Session = None):
        super().__init__(name="DataCollectionAgent", db=db)
        self.apify_client = None
        if settings.APIFY_API_TOKEN and not settings.APIFY_API_TOKEN.startswith("your_"):
            self.apify_client = ApifyClient(settings.APIFY_API_TOKEN)

    def execute(self, asset: str, timeframe: str = "5m") -> Dict[str, Any]:
        """
        Fetches the last 1000 candles for the asset and preprocesses it to calculate
        technical indicators (EMA, RSI, MACD, etc.).
        """
        symbol = f"{asset.upper()}USDT"
        self.log(f"Collecting last 1000 bars for {symbol} on {timeframe} interval...")

        if not self.apify_client:
            raise ValueError("APIFY_API_TOKEN is not configured in the .env file. Apify scraping is required.")

        try:
            raw_data = self._fetch_via_apify(symbol, timeframe)
        except Exception as e:
            self.log(f"Apify scrape failed: {e}", "ERROR")
            raise RuntimeError(f"Apify data collection failed: {e}")

        # 3. Preprocess and compute indicators
        df = self._preprocess_candles(raw_data)
        indicators = self._calculate_indicators(df)
        
        current_price = float(df["close"].iloc[-1])
        self.log(f"Successfully collected {len(df)} candles. Current price of {asset}: ${current_price:,.2f}")

        # Return df to dict and key indicators
        return {
            "asset": asset,
            "timeframe": timeframe,
            "current_price": current_price,
            "indicators": indicators,
            "candles_summary": {
                "count": len(df),
                "open_time_first": int(df["open_time"].iloc[0]),
                "open_time_last": int(df["open_time"].iloc[-1]),
                "last_close": current_price,
                "last_volume": float(df["volume"].iloc[-1])
            },
            # Serialize last 5 candles for quick validation/display
            "recent_candles": df.tail(5).to_dict(orient="records")
        }

    def _fetch_via_apify(self, symbol: str, timeframe: str) -> List[List[Any]]:
        """Calls Apify's Binance Price Scraper actor to fetch candlesticks."""
        self.log("Invoking Apify 'crawlerbros/binance-price-scraper'...")
        # Map timeframe to Binance format
        interval = timeframe

        # Call Binance Price Scraper Actor
        import datetime
        # Calculate startDate as 4 days ago to cover 1000 5m candles safely (1000 * 5m = 5000m = ~3.5 days)
        start_date_str = (datetime.datetime.utcnow() - datetime.timedelta(days=4)).strftime("%Y-%m-%d")

        # Specifying input parameters
        run_input = {
            "symbols": [symbol],
            "interval": interval,
            "limit": 1000,
            "type": "spot",
            "startDate": start_date_str
        }
        
        dataset_id = None
        try:
            # 1. Attempt to start a new Actor run
            run = self.apify_client.actor("crawlerbros/binance-price-scraper").call(run_input=run_input)
            dataset_id = run.default_dataset_id
            self.log(f"Apify scraper run completed. Run ID: {run.id}. Dataset ID: {dataset_id}")
        except Exception as e:
            self.log(f"Failed to start a new Apify run: {e}. Attempting to fetch last known scraped data from previous runs...", "WARNING")
            
            # 2. Query previous runs to retrieve the last known successful dataset
            try:
                runs_list = self.apify_client.actor("crawlerbros/binance-price-scraper").runs().list(limit=20, desc=True)
                last_successful_run = None
                for r in getattr(runs_list, "items", []):
                    status = getattr(r, "status", "")
                    status_str = status.value if hasattr(status, "value") else str(status)
                    if status_str.upper() == "SUCCEEDED":
                        last_successful_run = r
                        break
                
                if last_successful_run:
                    dataset_id = last_successful_run.default_dataset_id
                    self.log(f"Found last known successful run ID: {last_successful_run.id}. Dataset ID: {dataset_id}", "INFO")
                else:
                    raise RuntimeError("No previous successful Apify runs found in history.")
            except Exception as history_error:
                self.log(f"Failed to retrieve run history: {history_error}", "ERROR")
                raise RuntimeError(f"Apify actor call failed, and no previous successful run datasets could be retrieved: {e}")

        # Fetch items from dataset
        dataset_items = self.apify_client.dataset(dataset_id).list_items().items
        
        # Convert dataset results into standardized candles list
        # Standard: [OpenTime, Open, High, Low, Close, Volume, CloseTime]
        standard_candles = []
        for item in dataset_items:
            # Apify actor usually returns structured JSON
            # E.g., {"symbol": "BTCUSDT", "openTime": ..., "open": ..., "high": ..., "low": ..., "close": ..., "volume": ...}
            if item.get("symbol") == symbol or not item.get("symbol"):
                standard_candles.append([
                    item.get("openTime", item.get("open_time")),
                    item.get("open"),
                    item.get("high"),
                    item.get("low"),
                    item.get("close"),
                    item.get("volume"),
                    item.get("closeTime", item.get("close_time"))
                ])
                
        if len(standard_candles) > 0:
            self.log(f"Retrieved {len(standard_candles)} items from Apify dataset.")
            # Sort by open time
            standard_candles.sort(key=lambda x: x[0])
            return standard_candles
        
        raise ValueError("Apify dataset empty or did not match the symbol.")

    # Binance fallback method removed as requested

    def _preprocess_candles(self, raw_data: List[List[Any]]) -> pd.DataFrame:
        """Standardizes raw candle data into a Pandas DataFrame."""
        processed = []
        for c in raw_data:
            open_time_val = c[0]
            close_time_val = c[6]
            
            # If they are ISO strings, convert them to millisecond timestamps
            if isinstance(open_time_val, str):
                try:
                    dt = pd.to_datetime(open_time_val)
                    open_time_val = int(dt.timestamp() * 1000)
                except Exception:
                    pass
            if isinstance(close_time_val, str):
                try:
                    dt = pd.to_datetime(close_time_val)
                    close_time_val = int(dt.timestamp() * 1000)
                except Exception:
                    pass

            processed.append({
                "open_time": int(open_time_val),
                "open": float(c[1]),
                "high": float(c[2]),
                "low": float(c[3]),
                "close": float(c[4]),
                "volume": float(c[5]),
                "close_time": int(close_time_val)
            })
            
        df = pd.DataFrame(processed)
        df = df.sort_values("open_time").reset_index(drop=True)
        return df

    def _calculate_indicators(self, df: pd.DataFrame) -> Dict[str, float]:
        """Calculates indicators on historical data (EMA, RSI, MACD, Volatility)."""
        close_prices = df["close"]
        
        # 1. EMA 12 & EMA 26
        ema12 = close_prices.ewm(span=12, adjust=False).mean()
        ema26 = close_prices.ewm(span=26, adjust=False).mean()
        
        # 2. MACD & Signal Line
        macd = ema12 - ema26
        macd_signal = macd.ewm(span=9, adjust=False).mean()
        macd_hist = macd - macd_signal
        
        # 3. RSI 14
        delta = close_prices.diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        rs = gain / (loss + 1e-9)
        rsi = 100 - (100 / (1 + rs))
        
        # 4. Standard Volatility (14 periods)
        returns = close_prices.pct_change()
        volatility = returns.rolling(window=14).std()
        
        # Get latest computed values
        latest_idx = df.index[-1]
        
        # Compute Simple Moving Averages for trend confirmation
        sma50 = close_prices.rolling(window=50).mean().iloc[latest_idx]
        sma200 = close_prices.rolling(window=200).mean().iloc[latest_idx]

        return {
            "ema12": float(ema12.iloc[latest_idx]),
            "ema26": float(ema26.iloc[latest_idx]),
            "macd": float(macd.iloc[latest_idx]),
            "macd_signal": float(macd_signal.iloc[latest_idx]),
            "macd_hist": float(macd_hist.iloc[latest_idx]),
            "rsi14": float(rsi.iloc[latest_idx]) if not np.isnan(rsi.iloc[latest_idx]) else 50.0,
            "volatility14": float(volatility.iloc[latest_idx]) if not np.isnan(volatility.iloc[latest_idx]) else 0.0,
            "sma50": float(sma50) if not np.isnan(sma50) else float(close_prices.iloc[-1]),
            "sma200": float(sma200) if not np.isnan(sma200) else float(close_prices.iloc[-1]),
        }
