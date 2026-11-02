from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Selection(Strict):
    source_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=600)
    page_index: int = Field(ge=0)
    rects: list[list[float]] = Field(min_length=1, max_length=100)
    next_page_rects: list[list[float]] = Field(default_factory=list, max_length=100)

    @field_validator("rects", "next_page_rects")
    @classmethod
    def valid_rects(cls, rectangles):
        for r in rectangles:
            if len(r) != 4 or not all(math.isfinite(n) and abs(n) < 100000 for n in r) or r[2] <= r[0] or r[3] <= r[1]:
                raise ValueError("无效的 PDF 选区坐标")
        return rectangles


class Analyze(Selection):
    candidate_id: str | None = Field(default=None, max_length=64)


class Card(Strict):
    dictionary_evidence: list[dict] = Field(default_factory=list)
    source_kind: Literal["legacy_ai", "longman", "ai_supplement"] = "legacy_ai"
    part_of_speech: str = Field(max_length=100)
    definition_en: str = Field(min_length=1, max_length=2000)
    definition_zh: str = Field(min_length=1, max_length=2000)
    example_en: str = Field(max_length=2000)
    example_zh: str = Field(max_length=2000)
    mini_note: str = Field(min_length=1, max_length=4000)
    category: Literal["常见表达", "陌生词", "熟词新用"]


KEY = r"^[A-Z0-9]{8}$"


class Prepare(Strict):
    operation_id: str = Field(pattern=r"^[A-Za-z0-9-]{8,80}$")
    analysis_id: str = Field(min_length=1, max_length=64)
    attachment_key: str = Field(pattern=KEY)
    annotation_key: str = Field(pattern=KEY)
    target_entry_id: str | None = None


class Edit(Strict):
    card: Card
    archived: bool = False


class Settings(Strict):
    base_url: str = Field(max_length=500)
    model: str = Field(min_length=1, max_length=100)
    api_key: str | None = Field(default=None, max_length=1000)

    @field_validator("base_url")
    @classmethod
    def secure_url(cls, url):
        from urllib.parse import urlparse
        p = urlparse(url)
        if p.username or p.password or p.query or p.fragment:
            raise ValueError("API 地址不能包含凭据、查询或片段")
        if p.scheme != "https" and not (p.scheme == "http" and p.hostname in {"localhost", "127.0.0.1"}):
            raise ValueError("远程 AI 接口必须使用 HTTPS")
        if not p.hostname:
            raise ValueError("无效的接口地址")
        return url.rstrip("/")

