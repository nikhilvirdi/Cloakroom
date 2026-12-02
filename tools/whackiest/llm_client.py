"""Zero-dependency stdlib LLM client supporting Gemini, OpenAI-compatible, and Ollama."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from tools.whackiest.config import WhackiestConfig


def extract_json_object(raw: str) -> dict[str, Any] | None:
    """Strip markdown code fences and parse the outermost JSON object."""
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escaped = False
        for idx in range(start, len(text)):
            ch = text[idx]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidate = text[start : idx + 1]
                        try:
                            parsed = json.loads(candidate)
                            if isinstance(parsed, dict):
                                return parsed
                        except json.JSONDecodeError:
                            break
        start = text.find("{", start + 1)
    return None


class LLMClient:
    """Portable HTTP client with provider auto-detection and deterministic fallback."""

    def __init__(self, config: WhackiestConfig | None = None) -> None:
        self.config = config if config is not None else WhackiestConfig.load()
        self.last_provider: str = "heuristic"

    def resolve_provider(self) -> str:
        """Select the active provider according to configuration and environment."""
        mode = self.config.provider
        if mode == "heuristic":
            return "heuristic"
        if mode == "gemini":
            return "gemini" if os.environ.get("GEMINI_API_KEY", "").strip() else "heuristic"
        if mode == "openai":
            return "openai" if os.environ.get("OPENAI_API_KEY", "").strip() else "heuristic"
        if mode == "ollama":
            return "ollama" if self._probe_ollama() else "heuristic"

        # Auto chain: Gemini -> OpenAI-compatible -> local Ollama -> heuristic.
        if os.environ.get("GEMINI_API_KEY", "").strip():
            return "gemini"
        if os.environ.get("OPENAI_API_KEY", "").strip():
            return "openai"
        if self._probe_ollama():
            return "ollama"
        return "heuristic"

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        timeout: int,
        *,
        temperature: float = 0.2,
    ) -> dict[str, Any] | None:
        """Request a structured JSON object from the resolved LLM provider."""
        raw = self._complete(
            system_prompt,
            user_prompt,
            timeout=timeout,
            expect_json=True,
            temperature=temperature,
        )
        if raw is None:
            return None
        parsed = extract_json_object(raw)
        if parsed is None:
            self.last_provider = "heuristic"
        return parsed

    def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        timeout: int,
        *,
        temperature: float = 0.2,
    ) -> str | None:
        """Request plain or Markdown text from the resolved LLM provider."""
        return self._complete(
            system_prompt,
            user_prompt,
            timeout=timeout,
            expect_json=False,
            temperature=temperature,
        )

    def _complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout: int,
        expect_json: bool,
        temperature: float = 0.2,
    ) -> str | None:
        provider = self.resolve_provider()
        if provider == "heuristic":
            self.last_provider = "heuristic"
            return None

        effective_timeout = max(1, timeout)
        effective_temp = max(0.0, min(2.0, float(temperature)))
        try:
            if provider == "gemini":
                result = self._call_gemini(
                    system_prompt,
                    user_prompt,
                    timeout=effective_timeout,
                    expect_json=expect_json,
                    temperature=effective_temp,
                )
                if result is not None:
                    self.last_provider = f"gemini/{self.config.gemini_model}"
                    return result
            elif provider == "openai":
                result = self._call_openai(
                    system_prompt,
                    user_prompt,
                    timeout=effective_timeout,
                    expect_json=expect_json,
                    temperature=effective_temp,
                )
                if result is not None:
                    self.last_provider = f"openai/{self.config.openai_model}"
                    return result
            elif provider == "ollama":
                result = self._call_ollama(
                    system_prompt,
                    user_prompt,
                    timeout=effective_timeout,
                    expect_json=expect_json,
                    temperature=effective_temp,
                )
                if result is not None:
                    self.last_provider = f"ollama/{self.config.ollama_model}"
                    return result
        except (OSError, TimeoutError, urllib.error.URLError, ValueError, json.JSONDecodeError):
            pass

        self.last_provider = "heuristic"
        return None

    def _probe_ollama(self) -> bool:
        url = f"{self.config.ollama_base_url}/api/tags"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                return int(getattr(resp, "status", 200)) == 200
        except (OSError, TimeoutError, urllib.error.URLError, ValueError):
            return False

    def _post_json(
        self, url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int
    ) -> dict[str, Any] | None:
        body = json.dumps(payload).encode("utf-8")
        req_headers = {"Content-Type": "application/json", **headers}
        req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None

    def _call_gemini(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout: int,
        expect_json: bool,
        temperature: float = 0.2,
    ) -> str | None:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            return None
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.config.gemini_model}:generateContent"
        )
        gen_config: dict[str, Any] = {"temperature": temperature}
        if expect_json:
            gen_config["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_config,
        }
        data = self._post_json(url, payload, {"x-goog-api-key": api_key}, timeout)
        if not data:
            return None
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            return None
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list) or not parts:
            return None
        text = parts[0].get("text") if isinstance(parts[0], dict) else None
        return text if isinstance(text, str) and text.strip() else None

    def _call_openai(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout: int,
        expect_json: bool,
        temperature: float = 0.2,
    ) -> str | None:
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            return None
        url = f"{self.config.openai_base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.config.openai_model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if expect_json:
            payload["response_format"] = {"type": "json_object"}
        data = self._post_json(url, payload, {"Authorization": f"Bearer {api_key}"}, timeout)
        if not data:
            return None
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        return content if isinstance(content, str) and content.strip() else None

    def _call_ollama(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout: int,
        expect_json: bool,
        temperature: float = 0.2,
    ) -> str | None:
        url = f"{self.config.ollama_base_url}/api/chat"
        payload: dict[str, Any] = {
            "model": self.config.ollama_model,
            "stream": False,
            "keep_alive": "15m",
            "options": {"temperature": temperature},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if expect_json:
            payload["format"] = "json"
        data = self._post_json(url, payload, {}, timeout)
        if not data:
            return None
        message = data.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        return content if isinstance(content, str) and content.strip() else None
