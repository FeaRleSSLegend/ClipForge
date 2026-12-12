"""Optional second opinion from a language model (re-rank + punchier hook titles).

Works with: a local Ollama server (free, private), Anthropic API key, or OpenAI API key.
If nothing is configured or the call fails, the heuristic ranking is used unchanged.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

PROMPT = """You are a short-form video editor who knows what performs on TikTok, Reels and YouTube Shorts.
Below are candidate clips cut from one long video (transcripts only). For EACH clip, grade 0-10:
- hook: do the first seconds grab attention and make you need to keep watching?
- flow: is it a complete, self-contained moment that makes sense without context?
- value: is it funny, surprising, emotional, useful or controversial enough to share?
- trend: does the topic fit what people currently engage with?
Also write "title": a punchy on-screen hook of max 8 words (no hashtags, no emojis, no quotes).
Reply with ONLY a JSON array like [{"id":"c01","hook":7,"flow":8,"value":6,"trend":5,"title":"..."}].

Video title: {title}

{clips}"""


def _post(url, payload, headers, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def ollama_models(host="http://127.0.0.1:11434") -> list[str]:
    try:
        with urllib.request.urlopen(host + "/api/tags", timeout=2) as r:
            return [m["name"] for m in json.loads(r.read().decode()).get("models", [])]
    except Exception:
        return []


def _ask(cfg: dict, prompt: str) -> str:
    prov = cfg.get("provider", "none")
    if prov == "ollama":
        host = cfg.get("ollama_host") or "http://127.0.0.1:11434"
        model = cfg.get("model") or (ollama_models(host) or [""])[0]
        if not model:
            raise RuntimeError("No Ollama model installed")
        r = _post(host + "/api/generate", {"model": model, "prompt": prompt, "stream": False, "format": "json",
                                           "options": {"temperature": 0.2}}, {}, timeout=600)
        return r.get("response", "")
    if prov == "anthropic":
        key = cfg.get("anthropic_key") or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("No Anthropic API key")
        r = _post("https://api.anthropic.com/v1/messages",
                  {"model": cfg.get("model") or "claude-haiku-5-5", "max_tokens": 4000,
                   "messages": [{"role": "user", "content": prompt}]},
                  {"x-api-key": key, "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in r.get("content", []))
    if prov == "openai":
        key = cfg.get("openai_key") or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("No OpenAI API key")
        r = _post("https://api.openai.com/v1/chat/completions",
                  {"model": cfg.get("model") or "gpt-4o-mini", "temperature": 0.2,
                   "messages": [{"role": "user", "content": prompt}]},
                  {"Authorization": f"Bearer {key}"})
        return r["choices"][0]["message"]["content"]
    raise RuntimeError("LLM disabled")


def _parse(text: str) -> list[dict]:
    text = text.strip()
    try:
        d = json.loads(text)
    except Exception:
        m = re.search(r"\[.*\]", text, re.S)
        if not m:
            return []
        d = json.loads(m.group(0))
    if isinstance(d, dict):  # ollama json mode sometimes wraps the array
        for v in d.values():
            if isinstance(v, list):
                d = v
                break
        else:
            d = [d]
    return [x for x in d if isinstance(x, dict) and "id" in x]


def rerank(clips: list[dict], cfg: dict, title: str = "") -> tuple[list[dict], str | None]:
    """Blend LLM grades into clip scores. Returns (clips, error_or_None)."""
    if not cfg or cfg.get("provider", "none") == "none" or not clips:
        return clips, None
    blocks = []
    for c in clips:
        t = c.get("text", "")
        if len(t) > 1400:
            t = t[:1400] + "..."
        blocks.append(f'### {c["id"]} ({c["duration"]:.0f}s)\n{t}')
    try:
        res = _parse(_ask(cfg, PROMPT.replace("{title}", title or "").replace("{clips}", "\n\n".join(blocks))))
    except Exception as e:
        return clips, str(e)
    by_id = {r["id"]: r for r in res}
    for c in clips:
        r = by_id.get(c["id"])
        if not r:
            continue
        try:
            g = [float(r.get(k, 5)) for k in ("hook", "flow", "value", "trend")]
        except Exception:
            continue
        llm_score = (0.35 * g[0] + 0.15 * g[1] + 0.35 * g[2] + 0.15 * g[3]) * 9.9
        c["llm"] = {"hook": g[0], "flow": g[1], "value": g[2], "trend": g[3]}
        c["score"] = int(round(min(99, 0.5 * c["score"] + 0.5 * llm_score)))
        tt = str(r.get("title") or "").strip().strip('"')
        if tt:
            c["hook_suggestions"] = [tt] + [h for h in c.get("hook_suggestions", []) if h != tt]
            c["title"] = tt
        if "trend" not in c.get("grades", {}):
            c.setdefault("grades", {})["trend"] = "A" if g[3] >= 8 else "B" if g[3] >= 6 else "C" if g[3] >= 4 else "D"
    clips.sort(key=lambda c: c["score"], reverse=True)
    for k, c in enumerate(clips):
        c["rank"] = k + 1
    return clips, None
