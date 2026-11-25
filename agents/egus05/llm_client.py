"""모델 무관 멀티모달 LLM 클라이언트 (Claude / GPT / Gemini 공통 인터페이스)

저장소 루트의 .env 에서 아래 키를 자동으로 읽습니다:
  - ANTHROPIC_API_KEY
  - OPENAI_API_KEY
  - GEMINI_API_KEY
"""
from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _load_env() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    load_dotenv(repo_root / ".env")
    load_dotenv()


def _b64_image(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMClient:
    def __init__(
        self,
        provider: str,
        model: str,
        max_tokens: int = 16384,
        temperature: float = 0.0,
        thinking_level: str | None = None,
    ):
        _load_env()
        self.provider = provider.lower()
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.thinking_level = thinking_level.upper() if thinking_level else None
        if self.provider not in {"anthropic", "openai", "gemini"}:
            raise ValueError(f"지원하지 않는 provider: {provider} (anthropic | openai | gemini)")

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: list[Path] | None = None,
    ) -> LLMResponse:
        images = [Path(p) for p in (image_paths or []) if Path(p).is_file()]
        if self.provider == "anthropic":
            return self._call_anthropic(system_prompt, user_prompt, images)
        if self.provider == "openai":
            return self._call_openai(system_prompt, user_prompt, images)
        return self._call_gemini(system_prompt, user_prompt, images)

    def _call_anthropic(self, system_prompt: str, user_prompt: str, images: list[Path]) -> LLMResponse:
        import anthropic

        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY가 .env에 설정되지 않았습니다.")
        client = anthropic.Anthropic(api_key=api_key)

        content: list[dict] = []
        for img in images:
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": _b64_image(img)},
                }
            )
        content.append({"type": "text", "text": user_prompt})

        resp = client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            system=system_prompt,
            messages=[{"role": "user", "content": content}],
        )
        text = "".join(block.text for block in resp.content if getattr(block, "type", None) == "text")
        return LLMResponse(
            text=text,
            provider=self.provider,
            model=self.model,
            input_tokens=getattr(resp.usage, "input_tokens", None),
            output_tokens=getattr(resp.usage, "output_tokens", None),
        )

    def _call_openai(self, system_prompt: str, user_prompt: str, images: list[Path]) -> LLMResponse:
        from openai import OpenAI

        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY가 .env에 설정되지 않았습니다.")
        client = OpenAI(api_key=api_key)

        user_content: list[dict] = []
        for img in images:
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{_b64_image(img)}", "detail": "high"},
                }
            )
        user_content.append({"type": "text", "text": user_prompt})

        kwargs: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        # o-series / gpt-5 reasoning 모델 호환
        if any(self.model.startswith(p) for p in ("o1", "o3", "o4", "gpt-5")):
            kwargs["max_completion_tokens"] = self.max_tokens
        else:
            kwargs["max_tokens"] = self.max_tokens
            kwargs["temperature"] = self.temperature

        resp = client.chat.completions.create(**kwargs)
        text = resp.choices[0].message.content or ""
        usage = resp.usage
        return LLMResponse(
            text=text,
            provider=self.provider,
            model=self.model,
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
        )

    def _call_gemini(self, system_prompt: str, user_prompt: str, images: list[Path]) -> LLMResponse:
        from google import genai
        from google.genai import types
        from PIL import Image

        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY가 .env에 설정되지 않았습니다.")
        client = genai.Client(api_key=api_key)

        contents: list = [Image.open(img) for img in images]
        contents.append(user_prompt)

        cfg_kwargs: dict = {
            "system_instruction": system_prompt,
            "temperature": self.temperature,
            "max_output_tokens": self.max_tokens,
        }
        if self.thinking_level:
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=self.thinking_level)

        chunks: list[str] = []
        usage = None
        for chunk in client.models.generate_content_stream(
            model=self.model,
            contents=contents,
            config=types.GenerateContentConfig(**cfg_kwargs),
        ):
            if getattr(chunk, "text", None):
                chunks.append(chunk.text)
            if getattr(chunk, "usage_metadata", None):
                usage = chunk.usage_metadata
        return LLMResponse(
            text="".join(chunks),
            provider=self.provider,
            model=self.model,
            input_tokens=getattr(usage, "prompt_token_count", None),
            output_tokens=getattr(usage, "candidates_token_count", None),
        )
