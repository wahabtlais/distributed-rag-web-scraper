"""The response envelope ARCHITECTURE.md §14 mandates for every endpoint:
``{data, meta, error}``, so the frontend has exactly one parsing path.
"""

from typing import Any

from pydantic import BaseModel


class Envelope[T](BaseModel):
    data: T
    meta: dict[str, Any] | None = None
    error: None = None
