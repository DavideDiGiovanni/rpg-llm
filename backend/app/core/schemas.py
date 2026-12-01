from typing import Literal

from pydantic import BaseModel


class MarkdownText(BaseModel):
    markdown: str


class ProposalReview(BaseModel):
    status: Literal["pending", "approved", "dismissed"]
