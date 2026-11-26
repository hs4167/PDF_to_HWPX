"""Gemini 호출 래퍼. 저장소 맨 위 .env의 GEMINI_API_KEY를 읽는다.

세 실험(direct / cot / ocr)이 같은 모델·같은 설정으로 호출하도록 여기 한 곳에서만 API를 부른다.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

REPO = Path(__file__).resolve().parents[2]

# 유료 요금 (USD / 1M 토큰, 입력·출력). 무료 등급 키로 돌리면 실제 청구는 0이고 이 값은 "유료였다면" 추정치.
# gemini-4-hydrogen: 서드파티 집계. gemini-3.6-flash: 공식 요금표(2026-12-31까지 $0.75/$3.75, 이후 $1.50/$7.50)
PRICES_USD_PER_M = {
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-3.6-flash": (0.75, 3.75),
}


@dataclass
class Turn:
    """한 번의 대화 차례. parts: str(텍스트) 또는 (mime, bytes)."""

    role: str  # "user" | "model"
    parts: list = field(default_factory=list)


@dataclass
class LLMResult:
    text: str
    model: str
    seconds: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    finish_reason: str | None = None

    def cost_usd(self) -> float | None:
        price = PRICES_USD_PER_M.get(self.model)
        if not price or self.input_tokens is None:
            return None
        out = (self.output_tokens or 0) + (self.thinking_tokens or 0)
        return self.input_tokens * price[0] / 1e6 + out * price[1] / 1e6


class GeminiClient:
    def __init__(
        self,
        model: str = "gemini-4-hydrogen",
        thinking_level: str | None = "MEDIUM",
        temperature: float | None = None,
        max_output_tokens: int = 65536,
        attempts: int = 6,
        timeout_s: int = 900,
        deadline_s: int = 1200,
    ):
        load_dotenv(REPO / ".env")
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("저장소 맨 위 .env에 GEMINI_API_KEY가 없습니다")
        from google import genai
        from google.genai import types

        # 스트림이 멈춘 채 응답이 안 오면 timeout_s 뒤에 끊고 재시도 (기본 15분)
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_s * 1000))
        self.model = model
        self.thinking_level = thinking_level.upper() if thinking_level else None
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.attempts = attempts
        self.deadline_s = deadline_s  # 호출 하나의 벽시계 한도. 넘으면 버리고 재시도 (서버가 응답 없이 붙잡는 경우 대비)

    def _config(self, system_prompt: str):
        from google.genai import types

        kwargs: dict = {
            "system_instruction": system_prompt,
            "max_output_tokens": self.max_output_tokens,
        }
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if self.thinking_level:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=self.thinking_level)
        return types.GenerateContentConfig(**kwargs)

    def _contents(self, turns: list[Turn]):
        from google.genai import types

        contents = []
        for t in turns:
            parts = []
            for p in t.parts:
                if isinstance(p, str):
                    parts.append(types.Part.from_text(text=p))
                else:
                    mime, data = p
                    parts.append(types.Part.from_bytes(data=data, mime_type=mime))
            contents.append(types.Content(role=t.role, parts=parts))
        return contents

    def generate(self, system_prompt: str, turns: list[Turn]) -> LLMResult:
        """한 번에 받는다. 네트워크·서버 오류(503 혼잡 등)와 벽시계 한도 초과는 attempts만큼 점점 길게 기다리며 다시 시도."""
        last_err: Exception | None = None
        for attempt in range(1, self.attempts + 1):
            t0 = time.time()
            try:
                chunks: list[str] = []
                state: dict = {"usage": None, "finish": None, "error": None}

                def read_stream() -> None:
                    # 스트리밍(generate_content_stream)은 무료 등급에서 응답 없이 멈추는 일이 있어 한 번에 받는다
                    try:
                        resp = self.client.models.generate_content(
                            model=self.model,
                            contents=self._contents(turns),
                            config=self._config(system_prompt),
                        )
                        if getattr(resp, "text", None):
                            chunks.append(resp.text)
                        state["usage"] = getattr(resp, "usage_metadata", None)
                        cands = getattr(resp, "candidates", None) or []
                        if cands and getattr(cands[0], "finish_reason", None):
                            state["finish"] = str(cands[0].finish_reason)
                    except Exception as e:  # noqa: BLE001
                        state["error"] = e

                worker = threading.Thread(target=read_stream, daemon=True)
                worker.start()
                worker.join(self.deadline_s)
                if worker.is_alive():
                    raise TimeoutError(f"{self.deadline_s}s 안에 응답이 끝나지 않음 (받은 글자 {sum(map(len, chunks))}자)")
                if state["error"] is not None:
                    raise state["error"]
                usage, finish = state["usage"], state["finish"]
                return LLMResult(
                    text="".join(chunks),
                    model=self.model,
                    seconds=round(time.time() - t0, 1),
                    input_tokens=getattr(usage, "prompt_token_count", None),
                    output_tokens=getattr(usage, "candidates_token_count", None),
                    thinking_tokens=getattr(usage, "thoughts_token_count", None),
                    finish_reason=finish,
                )
            except Exception as e:  # noqa: BLE001 - 어떤 오류든 기록하고 재시도
                last_err = e
                wait = min(30 * 2 ** (attempt - 1), 300)  # 30s, 60s, 120s, 240s, 300s
                print(f"    [llm] 시도 {attempt}/{self.attempts} 실패: {type(e).__name__}: {e} → {wait}s 후 재시도")
                time.sleep(wait)
        raise RuntimeError(f"Gemini 호출 {self.attempts}번 모두 실패: {last_err}")
