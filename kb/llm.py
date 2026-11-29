"""LLM 客户端：DeepSeek（OpenAI 兼容协议），直接走 httpx。

不引 openai SDK 的原因：要自己控制重试、超时、token 记账，SDK 封得太多；
而且这层只用一个 POST，没必要为它多一个依赖。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import httpx

from . import config


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def add(self, other: Usage) -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.calls += other.calls


@dataclass
class Reply:
    content: str
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


def strip_fence(text: str) -> str:
    """去掉模型偶尔包的 ```json 围栏，返回纯 JSON 文本。"""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0]
    return text.strip()


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, model: str | None = None) -> None:
        self.model = model or config.MODEL
        self.total = Usage()

    @staticmethod
    def _headers() -> dict[str, str]:
        return {
            "Authorization": f"Bearer {config.API_KEY}",
            "Content-Type": "application/json",
        }

    def chat(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float | None = None,
        max_tokens: int = 2000,
        json_mode: bool = False,
    ) -> Reply:
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": config.TEMPERATURE if temperature is None else temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        url = f"{config.API_BASE.rstrip('/')}/chat/completions"
        last_err: Exception | None = None
        for attempt in range(config.MAX_RETRIES):
            try:
                with httpx.Client(timeout=config.REQUEST_TIMEOUT) as client:
                    resp = client.post(url, headers=self._headers(), json=payload)
                if resp.status_code == 200:
                    return self._parse(resp.json())
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                raise LLMError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            except (httpx.HTTPError, LLMError) as exc:
                last_err = exc
                if attempt < config.MAX_RETRIES - 1:
                    time.sleep(1.5 * (attempt + 1))
        raise LLMError(f"调用失败（重试 {config.MAX_RETRIES} 次）：{last_err}")

    def _parse(self, data: dict) -> Reply:
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        raw_usage = data.get("usage") or {}
        usage = Usage(
            prompt_tokens=int(raw_usage.get("prompt_tokens") or 0),
            completion_tokens=int(raw_usage.get("completion_tokens") or 0),
            calls=1,
        )
        self.total.add(usage)
        return Reply(
            content=message.get("content") or "",
            tool_calls=message.get("tool_calls") or [],
            usage=usage,
        )

    def chat_json(self, messages: list[dict], *, max_tokens: int = 2000) -> dict:
        """要一段 JSON 回来的场景（ingest 的计划）。解析失败直接抛，不猜。"""
        reply = self.chat(
            messages, temperature=0.1, max_tokens=max_tokens, json_mode=True
        )
        text = strip_fence(reply.content)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"模型没按 JSON 回：{text[:300]}") from exc
