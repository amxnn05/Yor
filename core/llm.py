"""
core/llm.py — Ollama LLM integration for YOR.

Provides two main capabilities:
  1. query(): Converts natural language → structured command via constrained prompting.
              Uses local Ollama.
  2. chat():  General conversational Q&A when a command isn't matched.
"""

import json
import time
import logging
from typing import Optional

logger = logging.getLogger("yor.llm")

# Try to import requests; if unavailable, LLM is disabled
try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False


class LLMResponseCache:
    """Simple TTL cache for LLM responses to avoid repeated queries."""

    def __init__(self, max_size: int = 64, ttl: int = 3600):
        self.max_size = max_size
        self.ttl = ttl
        self._cache: dict = {}  # key → (result, timestamp)

    def get(self, key: str) -> Optional[dict]:
        if key in self._cache:
            result, ts = self._cache[key]
            if time.time() - ts < self.ttl:
                return result
            else:
                del self._cache[key]
        return None

    def put(self, key: str, value: dict):
        if len(self._cache) >= self.max_size:
            # Evict oldest
            oldest = min(self._cache, key=lambda k: self._cache[k][1])
            del self._cache[oldest]
        self._cache[key] = (value, time.time())


class OllamaLLM:
    """Interface to Ollama for structured command extraction and chat."""

    def __init__(self, settings: dict):
        llm_cfg = settings.get("llm", {})
        self.enabled = llm_cfg.get("enabled", True) and HAS_REQUESTS
        self.base_url = llm_cfg.get("base_url", "http://localhost:11434")
        self.model = llm_cfg.get("model", "phi3")
        self.fallback_model = llm_cfg.get("fallback_model", "mistral")
        self.timeout = llm_cfg.get("timeout", 30)
        self.max_tokens = llm_cfg.get("max_tokens", 256)
        self.temperature = llm_cfg.get("temperature", 0.1)

        perf_cfg = settings.get("performance", {})
        self.cache = LLMResponseCache(
            max_size=perf_cfg.get("llm_cache_size", 64),
            ttl=perf_cfg.get("llm_cache_ttl", 3600),
        )

        self._available: Optional[bool] = None
        self._valid_actions: set = set()

    def set_valid_actions(self, actions: list):
        """Set the whitelist of valid action names that LLM output must match."""
        self._valid_actions = set(actions)

    def is_available(self) -> bool:
        """Check if Ollama server is running."""
        if not self.enabled:
            return False
        if self._available is not None:
            return self._available
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=3)
            self._available = resp.status_code == 200
        except Exception:
            self._available = False
        return self._available

    def query(self, user_input: str, context: dict = None) -> Optional[dict]:
        """Convert natural language to structured command.

        Returns dict like {"action": "wifi_off", "params": {}} or None.
        """
        if not self.is_available():
            return None

        # Check cache
        cache_key = f"cmd:{user_input.strip().lower()}"
        cached = self.cache.get(cache_key)
        if cached:
            logger.debug(f"LLM cache hit: {cache_key}")
            return cached

        # Build prompt
        prompt = self._build_prompt(user_input, context)

        # Try Ollama directly
        for model in [self.model, self.fallback_model]:
            result = self._call_ollama(prompt, model)
            if self._validate_action(result):
                self.cache.put(cache_key, result)
                return result

        return None

    def _validate_action(self, result: Optional[dict]) -> bool:
        """Ensure the LLM returned a permitted action."""
        if not result:
            return False
        action = result.get("action", "")
        if action in self._valid_actions:
            return True
        logger.warning(f"LLM returned invalid action: {action}")
        return False

    def chat(self, user_input: str, context: dict = None) -> Optional[str]:
        """General conversational Q&A using the LLM via Ollama."""
        if not self.is_available():
            return None
            
        cache_key = f"chat:{user_input.strip().lower()}"
        cached = self.cache.get(cache_key)
        if cached:
            logger.debug("LLM chat cache hit")
            return cached
            
        ctx_str = f"Context: {context}\n" if context else ""
        prompt = f"You are YOR, a helpful Linux AI assistant. Answer the user clearly and concisely.\n{ctx_str}User: {user_input}"
        
        reply = None
        
        # Try Ollama 
        result = self._call_ollama(prompt, self.model, extract_json=False)
        if isinstance(result, str):
            reply = result
                
        if reply:
            self.cache.put(cache_key, reply)
            return reply
            
        return None

    def _build_prompt(self, user_input: str, context: dict = None) -> str:
        """Build the structured prompt for command extraction."""
        actions_list = sorted(self._valid_actions) if self._valid_actions else ["unknown"]

        ctx_str = ""
        if context:
            if context.get("last_module"):
                ctx_str = (f"\nContext: The user's last action was '{context.get('last_action')}' "
                           f"on module '{context.get('last_module')}'.")

        prompt = f"""You are a command parser for a Linux system assistant. Convert the user's natural language input into a structured JSON command.

RULES:
1. Output ONLY valid JSON, no other text
2. The "action" field MUST be one of these valid actions: {json.dumps(actions_list)}
3. The "params" field should contain any extracted parameters
4. If the input doesn't match any action, output: {{"action": "unknown", "params": {{}}}}
{ctx_str}
User input: "{user_input}"

Output JSON:"""
        return prompt

    def _call_ollama(self, prompt: str, model: str, extract_json: bool = True):
        """Make an API call to Ollama."""
        try:
            resp = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": self.temperature,
                        "num_predict": self.max_tokens,
                    },
                },
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                logger.warning(f"Ollama returned {resp.status_code}")
                return None

            raw = resp.json().get("response", "").strip()
            if extract_json:
                return self._parse_json(raw)
            return raw

        except requests.exceptions.ConnectionError:
            self._available = False
            logger.debug(f"Ollama not reachable (model={model})")
            return None
        except Exception as e:
            logger.error(f"Ollama error: {e}")
            return None

    @staticmethod
    def _parse_json(raw: str) -> Optional[dict]:
        """Extract valid JSON object from LLM response string."""
        # Try direct parse
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass

        # Try to find JSON in the response
        for start_char, end_char in [("{", "}"), ("[", "]")]:
            start = raw.find(start_char)
            end = raw.rfind(end_char)
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(raw[start:end + 1])
                except json.JSONDecodeError:
                    continue

        return None
