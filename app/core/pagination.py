"""Industry-standard pagination helpers.

All list endpoints return {data: [...], meta: {total, page, page_size, pages}}
as per docs/05_REST_API_SPEC.md. This module provides the reusable types and
query param dependencies so every router stays consistent.
"""

from __future__ import annotations

import math
from typing import Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel

T = TypeVar("T")


class PaginationParams(BaseModel):
    page: int = 1
    page_size: int = 20

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    @property
    def limit(self) -> int:
        return self.page_size


def pagination_params(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page, max 100"),
) -> PaginationParams:
    return PaginationParams(page=page, page_size=page_size)


class PaginatedResponse(BaseModel, Generic[T]):
    data: list[T]
    meta: dict

    @classmethod
    def create(
        cls,
        items: list[T],
        total: int,
        params: PaginationParams,
    ) -> "PaginatedResponse[T]":
        pages = math.ceil(total / params.page_size) if params.page_size else 0
        return cls(
            data=items,
            meta={
                "total": total,
                "page": params.page,
                "page_size": params.page_size,
                "pages": pages,
            },
        )
