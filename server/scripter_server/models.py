from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

Token = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]
Password = Annotated[str, StringConstraints(min_length=12, max_length=256)]
Role = Literal["author", "editor", "reader"]
Level = Literal["none", "read", "comment", "edit"]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
CHAPTER_HTML_LIMIT = 500000


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Registration(Input):
    email: EmailStr
    name: Title
    invitation: Token | None = None
    verification: Literal["link", "code"] = "link"


class Login(Input):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class TokenInput(Input):
    token: Token


class RegistrationFinish(TokenInput):
    email: EmailStr | None = None
    password: Password
    name: Title | None = None


class RegistrationCodeFinish(Input):
    email: EmailStr
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{8}$")]
    password: Password
    name: Title | None = None


class EmailInput(Input):
    email: EmailStr


class Reset(TokenInput):
    password: Password


class PasswordChange(Input):
    current: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    password: Password


class AccountDeletion(Input):
    current: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    confirmation: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class Successor(Input):
    account: Identifier | None
    confirmed: Literal[True]


class Invite(Input):
    email: EmailStr | None = None
    role: Role = "reader"
    send_email: bool = False
    successor: bool = False
    ttl_hours: int = Field(default=72, ge=1, le=168)
    uses: int = Field(default=1, ge=1, le=20)
    chapter_scope: Literal["none", "all", "selected"] = "none"
    chapters: dict[Identifier, Level] = Field(default_factory=dict, max_length=2000)
    initial_access: Level | None = None


class Member(Input):
    role: Role


class Right(Input):
    level: Level | None


class Project(Input):
    title: Title
    author: str = Field(default="", max_length=180)


class Chapter(Input):
    title: str = Field(max_length=180)
    html: str = Field(default="", max_length=CHAPTER_HTML_LIMIT)
    goal: int = Field(default=0, ge=0, le=10000000)
    intent: str = Field(default="", max_length=4000)


class Edit(Chapter):
    base_revision: int = Field(ge=1)
    operation: UUID


class CreateChapter(Chapter):
    id: UUID | None = None


class ChapterOrder(Input):
    base_revision: int = Field(ge=0)
    chapters: list[Identifier] = Field(max_length=2000)


class Restore(Input):
    base_revision: int = Field(ge=1)
    operation: UUID


class Comment(Input):
    body: str = Field(min_length=1, max_length=4000)
    quote: str = Field(default="", max_length=400)
    color: Literal["yellow", "blue", "rose", "green", "orange", "violet"] = "yellow"
    resolved: bool = False


class CommentCreate(Comment):
    id: UUID
    parent: UUID | None = None


class CommentEdit(Comment):
    base_revision: int = Field(ge=1)


class Sync(Input):
    known: dict[Identifier, tuple[int, int]] = Field(default_factory=dict, max_length=2000)
    generation: Identifier | None = None


class Note(Input):
    id: Identifier
    title: str = Field(default="", max_length=100)
    body: str = Field(default="", max_length=2000)
    when: str = Field(default="", max_length=80)
    order: int = Field(default=1, ge=1, le=99999)
    color: Literal["sand", "sage", "rose", "blue"] = "sand"
    x: int = Field(default=0, ge=0, le=100000)
    y: int = Field(default=0, ge=0, le=100000)
    chapters: list[Identifier] = Field(default_factory=list, max_length=500)


class Link(Input):
    id: Identifier
    source: Identifier = Field(alias="from")
    to: Identifier
    color: Literal["green", "blue", "red", "gold"] = "green"


class Board(Input):
    base_revision: int = Field(ge=0)
    notes: list[Note] = Field(default_factory=list, max_length=500)
    links: list[Link] = Field(default_factory=list, max_length=1500)


class MaterialScope(Input):
    chapters: list[Identifier] = Field(max_length=100)


class ChapterGrant(Input):
    level: Level | None


class BookSettings(Input):
    font: str | None = Field(default=None, max_length=100)
    lang: str | None = Field(default=None, max_length=16)
    trim: str | None = Field(default=None, max_length=40)
    margins: float | None = Field(default=None, ge=0, le=200)
    size: float | None = Field(default=None, gt=0, le=100)
    leading: float | None = Field(default=None, gt=0, le=10)
    pageNumbers: bool | None = None


class ProjectSettings(Input):
    base_revision: int = Field(ge=1)
    title: Title | None = None
    author: str | None = Field(default=None, max_length=180)
    category: str | None = Field(default=None, max_length=64)
    accent: str | None = Field(default=None, max_length=64)
    book: BookSettings | None = None


class ProjectArchive(Input):
    base_revision: int = Field(ge=1)
    archived: bool


class ProjectConfirm(Input):
    base_revision: int = Field(ge=1)
    confirm_title: Title
