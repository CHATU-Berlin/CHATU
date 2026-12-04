"""Shared HTTP client for the local generator and OpenAI-compatible chat endpoints."""

import os
import json
import time

import requests

from .config import Config


class LLMResponseError(ValueError):
    """The endpoint responded without a usable completion."""


def decode_object(text):
    """Read one JSON object, including output wrapped in prose or a code fence."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    if start >= 0:
        try:
            data, _ = decoder.raw_decode(text[start:])
            if isinstance(data, dict):
                return data
        except ValueError as error:
            raise LLMResponseError("The model returned an invalid JSON object") from error
    raise LLMResponseError("The model returned no JSON object")


def configured_model(config=None):
    config = Config() if config is None else config
    return config.get("qa_llm_model") or "meta-llama-3.1-8b-instruct"


def generation_payload(messages, max_tokens, temperature, do_sample=None):
    payload = {"messages": messages, "max_length": max_tokens}
    if temperature is not None:
        payload.update(temperature=temperature, do_sample=temperature > 0 if do_sample is None else do_sample)
    return payload


def complete(messages, *, config=None, endpoint=None, model=None, api_key=None,
             max_tokens=500, temperature=0, do_sample=None, attempts=1):
    if attempts < 1:
        raise ValueError("An LLM call requires at least one attempt")
    config = Config() if config is None else config
    url = (endpoint or config.get("qa_llm_url") or os.getenv("CHATU_QA_LLM_URL")
           or "http://127.0.0.1:5000/generate").rstrip("/")
    if url.startswith("http://0.0.0.0:"):
        url = url.replace("http://0.0.0.0:", "http://127.0.0.1:", 1)
    timeout = float(config.get("qa_llm_timeout_seconds", os.getenv("CHATU_QA_LLM_TIMEOUT_SECONDS", "20")))
    headers = {}
    chat_api = url.endswith("/v1") or "/v1/" in url or url.endswith("/chat/completions")
    if chat_api:
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        payload = {
            "model": model or configured_model(config),
            "messages": messages,
            "max_tokens": max_tokens,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        key = api_key or os.getenv("CHATU_QA_LLM_API_KEY")
        if key:
            headers["Authorization"] = f"Bearer {key}"
    else:
        payload = generation_payload(messages, max_tokens, temperature, do_sample)

    for attempt in range(attempts):
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=timeout)
            response.raise_for_status()
            break
        except requests.RequestException:
            if attempt + 1 == attempts:
                raise
            time.sleep(1)

    try:
        data = response.json()
        text = data["choices"][0]["message"]["content"] if chat_api else data["generate"]
        if isinstance(text, list) and text:
            text = text[0]
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise LLMResponseError("Missing completion in LLM response") from error
    if not isinstance(text, str) or not text.strip():
        raise LLMResponseError("Empty LLM completion")
    if any(fragment in text.lower() for fragment in (
        "if do_sample", "internal assert failed", "cudacachingallocator",
        "cuda driver error", "missing `messages`", "missing messages",
    )):
        raise LLMResponseError("Local generator returned an error")
    return text


def prompt_messages(system, user):
    return [{"role": "system", "content": str(system)}, {"role": "user", "content": str(user)}]
