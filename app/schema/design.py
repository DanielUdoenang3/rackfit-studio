from typing import Literal, Optional

from pydantic import Field

from app.schema.customer import Input


class ReportDesign(Input):
    reason: Literal["offensive", "copied", "spam", "other"]
    note: Optional[str] = Field(None, max_length=300)


class ReviewDesign(Input):
    action: Literal["publish", "hide"]
    reason: Optional[str] = Field(None, max_length=300, description="Shown to the designer when hiding")
