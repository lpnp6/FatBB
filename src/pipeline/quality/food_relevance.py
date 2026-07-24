from __future__ import annotations

from typing import Any, Mapping

from ..interfaces import ContentFilter


DEFAULT_KEYWORDS: Mapping[str, tuple[str, ...]] = {
    "en": ("ingredient", "recipe", "dish", "cuisine", "cooking", "sauté", "boil", "bake", "roast", "fry", "steam", "simmer", "grill", "seasoning", "spice", "sauce", "marinade", "dough", "batter"),
    "zh": ("食材", "食谱", "烹饪", "做法", "调料", "炒", "煮", "蒸", "炸", "烤", "炖", "焖", "拌", "酱汁", "腌", "面粉", "切", "火候", "步骤", "原料", "配料"),
    "ja": ("食材", "レシピ", "料理", "調理", "煮る", "焼く", "炒める", "蒸す", "揚げる", "調味料", "ソース", "漬ける", "切る", "火加減", "手順", "材料"),
}


class FoodRelevanceFilter(ContentFilter):
    def __init__(self, keywords_by_lang: Mapping[str, tuple[str, ...]] = DEFAULT_KEYWORDS, min_hits: int = 2) -> None:
        self._keywords = tuple(keyword.lower() for values in keywords_by_lang.values() for keyword in values)
        self._min_hits = min_hits

    def check(self, content: str, metadata: dict[str, Any]) -> bool:
        lower = content.lower()
        return sum(keyword in lower for keyword in self._keywords) >= self._min_hits
