from typing import Dict, Any
from agents.base import HermesAgent
from config import settings
from sqlalchemy.orm import Session

class RiskManagementAgent(HermesAgent):
    """
    RiskManagementAgent calculates position size using the Kelly Criterion.
    Uses prediction market prices to determine payout odds 'b', integrates
    with Kronos predicted probability 'p', and applies fractional Kelly sizing.
    """
    def __init__(self, db: Session = None):
        super().__init__(name="RiskManagementAgent", db=db)

    def execute(self, predicted_dir: str, probability: float, market_search_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Calculates position sizing for the trade.
        Args:
            predicted_dir: "UP" or "DOWN"
            probability: Prediction confidence (0.50 - 1.00)
            market_search_data: Output of SearchAgent containing contract prices.
        Returns:
            - kelly_fraction: float (optimal unscaled size)
            - bet_size: float (scaled sized position)
            - payout_odds: float
            - status: str (e.g., "BET", "NO_BET")
        """
        # Fetch the synthesized market YES price (representing market implied probability of UP)
        market_up_prob = market_search_data.get("synthesized_probability", 0.50)
        
        self.log(f"Calculating Kelly size. Predicted: {predicted_dir} (p={probability:.2f}). Market implied UP prob: {market_up_prob:.2f}")

        # Determine the price of the contract we are buying
        # If we predict UP, we buy YES contracts. Contract price = market_up_prob
        # If we predict DOWN, we buy NO contracts. Contract price = 1 - market_up_prob
        if predicted_dir == "UP":
            contract_price = market_up_prob
        else:
            contract_price = 1.0 - market_up_prob

        # Avoid divide-by-zero or boundary prices
        contract_price = max(0.01, min(0.99, contract_price))

        # Net odds 'b' is the net payout on winning a $1 contract:
        # Net profit if we win is (1.0 - contract_price). Our risk is contract_price.
        # b = Profit / Risk
        payout_odds = (1.0 - contract_price) / contract_price

        # Standard Kelly Formula: f* = p - (1 - p) / b
        p = probability
        q = 1.0 - p
        
        # Calculate raw Kelly fraction
        if payout_odds > 0:
            kelly_fraction = p - (q / payout_odds)
        else:
            kelly_fraction = 0.0

        # Apply Kelly fraction multiplier (e.g. Quarter Kelly = 0.25)
        fractional_multiplier = settings.KELLY_FRACTION
        sized_bet = kelly_fraction * fractional_multiplier

        # Enforce Risk limits
        # Capping max exposure
        max_limit = settings.MAX_POSITION_SIZE
        if sized_bet > max_limit:
            self.log(f"Sized bet {sized_bet:.4f} exceeds max position size {max_limit:.2f}. Capping.", "WARNING")
            sized_bet = max_limit

        status = "BET"
        if kelly_fraction <= 0:
            self.log("Kelly fraction is negative or zero (odds are unfavorable). Recommendation: NO BET.", "WARNING")
            sized_bet = 0.0
            kelly_fraction = 0.0
            status = "NO_BET"

        self.log(
            f"Kelly calculation: Contract Price = {contract_price:.2f}, Odds = {payout_odds:.2f}, "
            f"Raw Kelly = {kelly_fraction:.4f}, Sized Bet ({fractional_multiplier:.2f} Kelly) = {sized_bet:.4f}, Status = {status}"
        )

        return {
            "payout_odds": round(payout_odds, 4),
            "contract_price": round(contract_price, 4),
            "kelly_fraction": round(kelly_fraction, 4),
            "bet_size": round(sized_bet, 4),
            "status": status
        }
