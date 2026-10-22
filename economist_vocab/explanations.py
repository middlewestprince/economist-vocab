"""Persistent context explanations, independent of PDF selection geometry."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import unicodedata
from urllib.parse import urlparse

from .models import Card


def cache_text(text: str) -> str:
    # Keep case and punctuation: US/us and different sentences can mean different things.
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)
    return " ".join(text.split())


def explanation_key(text: str, quote: str) -> str:
    content = json.dumps([cache_text(text), cache_text(quote)], ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()


class Explanations:
    def __init__(self, db, tutor, paths):
        self.db, self.tutor, self.paths = db, tutor, paths
        self.inflight = {}

    async def get(self, text: str, quote: str):
        identity = explanation_key(text, quote)
        cached = self.db.explanation(identity)
        if cached:
            return cached, True
        task = self.inflight.get(identity)
        joined = task is not None
        if task is None:
            task = asyncio.create_task(self.generate(identity, text, quote))
            self.inflight[identity] = task
            task.add_done_callback(lambda done: self.finished(identity, done))
        # Closing an obsolete popup must not cancel work shared with another selection.
        return await asyncio.shield(task), joined

    async def generate(self, identity, text, quote):
        settings = self.paths.settings()
        card = Card.model_validate(await self.tutor.explain(text, quote)).model_dump()
        result = {"card": card, "ai_source": {
            "provider": urlparse(settings["base_url"]).hostname, "model": settings["model"]}}
        self.db.cache_explanation(identity, result)
        return result

    def finished(self, identity, task):
        if self.inflight.get(identity) is task:
            self.inflight.pop(identity)
        if not task.cancelled():
            task.exception()  # Observe failures even if all waiting popups were closed.

    async def close(self):
        tasks = list(self.inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
