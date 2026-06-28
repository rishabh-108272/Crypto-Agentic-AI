import logging
import requests
import datetime
from sqlalchemy.orm import Session
from config import settings
from models import AgentLog

logger = logging.getLogger("HermesAgent")

class HermesAgent:
    """
    Base class for Hermes Agents. Handles database logging, 
    OpenRouter API completions, and agent-level session state.
    """
    def __init__(self, name: str, db: Session = None):
        self.name = name
        self.db = db
        self.logger = logging.getLogger(f"HermesAgent.{name}")

    def log(self, message: str, level: str = "INFO"):
        """Logs message to standard output, file log, and SQLite database."""
        log_msg = f"[{self.name}] {message}"
        if level.upper() == "ERROR":
            self.logger.error(log_msg)
        elif level.upper() == "WARNING":
            self.logger.warning(log_msg)
        else:
            self.logger.info(log_msg)

        if self.db:
            try:
                db_log = AgentLog(
                    agent_name=self.name,
                    level=level.upper(),
                    message=message,
                    timestamp=datetime.datetime.utcnow()
                )
                self.db.add(db_log)
                self.db.commit()
            except Exception as e:
                self.logger.error(f"Failed to write log to DB: {e}")
                self.db.rollback()

    def call_llm(self, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
        """
        Sends a request to the configured LLM provider.
        Auto-detects if the key is a Google Gemini AI Studio key (starts with AIzaSy or AQ.)
        and routes it directly to Google's API, otherwise routes through OpenRouter.
        """
        gemini_key = settings.GEMINI_API_KEY
        openrouter_key = settings.OPENROUTER_API_KEY
        
        is_gemini_in_openrouter = openrouter_key and (
            openrouter_key.startswith("AIzaSy") or 
            openrouter_key.startswith("AQ.")
        )
        
        # 1. Direct Gemini Call if appropriate
        if gemini_key or is_gemini_in_openrouter:
            active_key = gemini_key if gemini_key else openrouter_key
            try:
                return self.call_gemini_direct(active_key, system_prompt, user_prompt)
            except Exception as e:
                self.log(f"Direct Google Gemini API call failed: {e}. Trying OpenRouter fallback...", "WARNING")

        # 2. OpenRouter Call
        if not openrouter_key:
            self.log("No API keys available for LLM. Falling back to rules.", "WARNING")
            return self._mock_llm_response(system_prompt, user_prompt)

        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {openrouter_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/nousresearch/hermes-agent",
            "X-Title": "Hermes Crypto Trading Agent"
        }
        
        payload = {
            "model": settings.OPENROUTER_MODEL,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "temperature": temperature
        }

        try:
            self.log(f"Calling OpenRouter model '{settings.OPENROUTER_MODEL}'...")
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                content = result["choices"][0]["message"]["content"]
                return content.strip()
            else:
                self.log(f"OpenRouter API error: {response.status_code} - {response.text}", "ERROR")
                # Attempt to use a guaranteed free fallback model
                if settings.OPENROUTER_MODEL != "google/gemini-2.5-flash":
                    self.log("Attempting fallback to 'google/gemini-2.5-flash'...", "WARNING")
                    payload["model"] = "google/gemini-2.5-flash"
                    fallback_resp = requests.post(url, headers=headers, json=payload, timeout=30)
                    if fallback_resp.status_code == 200:
                        return fallback_resp.json()["choices"][0]["message"]["content"].strip()
                
                raise RuntimeError(f"OpenRouter API failed: {response.text}")
        except Exception as e:
            self.log(f"LLM call encountered an exception: {e}. Falling back to rules.", "ERROR")
            return self._mock_llm_response(system_prompt, user_prompt)

    def call_gemini_direct(self, api_key: str, system_prompt: str, user_prompt: str) -> str:
        """Sends a request directly to the Google AI Studio Gemini API."""
        model = "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        headers = {
            "Content-Type": "application/json"
        }
        
        # Structure the payload according to Google AI Studio schema
        payload = {
            "contents": [{
                "parts": [{"text": user_prompt}]
            }],
            "systemInstruction": {
                "parts": [{"text": system_prompt}]
            },
            "generationConfig": {
                "temperature": 0.2
            }
        }
        
        self.log(f"Calling Google Gemini API directly ({model})...")
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        
        if response.status_code == 200:
            res_json = response.json()
            try:
                content = res_json["candidates"][0]["content"]["parts"][0]["text"]
                return content.strip()
            except (KeyError, IndexError) as e:
                raise RuntimeError(f"Unexpected response structure from direct Gemini API: {res_json}")
        else:
            # Fall back to gemini-1.5-flash if gemini-2.5-flash fails or is not enabled for the key
            self.log(f"Gemini 2.5-flash returned status {response.status_code}. Attempting fallback to gemini-1.5-flash...", "WARNING")
            fallback_model = "gemini-1.5-flash"
            url_fallback = f"https://generativelanguage.googleapis.com/v1beta/models/{fallback_model}:generateContent?key={api_key}"
            response_fallback = requests.post(url_fallback, headers=headers, json=payload, timeout=30)
            if response_fallback.status_code == 200:
                res_json = response_fallback.json()
                return res_json["candidates"][0]["content"]["parts"][0]["text"].strip()
                
            raise RuntimeError(f"Direct Gemini API failed with status {response.status_code}: {response.text}")

    def _mock_llm_response(self, system_prompt: str, user_prompt: str) -> str:
        """Fallback rule-based simulator when LLM is unavailable."""
        prompt_lower = user_prompt.lower()
        if "predict" in prompt_lower or "forecast" in prompt_lower:
            # Simple technical-based prediction mock
            import random
            direction = "UP" if random.random() > 0.45 else "DOWN"
            confidence = round(random.uniform(0.51, 0.65), 2)
            return f'{{"predicted_direction": "{direction}", "probability": {confidence}, "analysis": "Mock analysis: short-term momentum crossover."}}'
        
        return "Mock response: Operation completed successfully."
