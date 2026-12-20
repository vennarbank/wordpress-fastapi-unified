from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WPUser(Base):
    __tablename__ = "wp_users"

    id: Mapped[int] = mapped_column("ID", Integer, primary_key=True, autoincrement=True)
    user_login: Mapped[str] = mapped_column(String(60), unique=True, nullable=False, index=True)
    user_pass: Mapped[str] = mapped_column(String(255), nullable=False)
    user_nicename: Mapped[str] = mapped_column(String(50), nullable=False, default="", index=True)
    user_email: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    user_url: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    user_registered: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    user_activation_key: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    user_status: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    display_name: Mapped[str] = mapped_column(String(250), nullable=False, default="")


class WPUserMeta(Base):
    __tablename__ = "wp_usermeta"

    umeta_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("wp_users.ID", ondelete="CASCADE"), nullable=False, index=True)
    meta_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    meta_value: Mapped[str | None] = mapped_column(Text, nullable=True)


class WPPost(Base):
    __tablename__ = "wp_posts"

    id: Mapped[int] = mapped_column("ID", Integer, primary_key=True, autoincrement=True)
    post_author: Mapped[int] = mapped_column(ForeignKey("wp_users.ID", ondelete="SET NULL"), nullable=True, index=True)
    post_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    post_date_gmt: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    post_content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    post_title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    post_excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    post_status: Mapped[str] = mapped_column(String(20), nullable=False, default="publish", index=True)
    comment_status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    ping_status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    post_password: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    post_name: Mapped[str] = mapped_column(String(200), nullable=False, default="", index=True)
    post_modified: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    post_modified_gmt: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    post_content_filtered: Mapped[str] = mapped_column(Text, nullable=False, default="")
    post_parent: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    guid: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    menu_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    post_type: Mapped[str] = mapped_column(String(20), nullable=False, default="post", index=True)
    post_mime_type: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    comment_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        Index("idx_wp_posts_type_status_date", "post_type", "post_status", "post_date"),
    )


class WPPostMeta(Base):
    __tablename__ = "wp_postmeta"

    meta_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("wp_posts.ID", ondelete="CASCADE"), nullable=False, index=True)
    meta_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    meta_value: Mapped[str | None] = mapped_column(Text, nullable=True)


class WPComment(Base):
    __tablename__ = "wp_comments"

    comment_id: Mapped[int] = mapped_column("comment_ID", Integer, primary_key=True, autoincrement=True)
    comment_post_id: Mapped[int] = mapped_column(ForeignKey("wp_posts.ID", ondelete="CASCADE"), nullable=False, index=True)
    comment_author: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment_author_email: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    comment_author_url: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    comment_author_ip: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    comment_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    comment_date_gmt: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    comment_content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment_karma: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    comment_approved: Mapped[str] = mapped_column(String(20), nullable=False, default="1", index=True)
    comment_agent: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    comment_type: Mapped[str] = mapped_column(String(20), nullable=False, default="comment")
    comment_parent: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class WPCommentMeta(Base):
    __tablename__ = "wp_commentmeta"

    meta_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    comment_id: Mapped[int] = mapped_column(ForeignKey("wp_comments.comment_ID", ondelete="CASCADE"), nullable=False, index=True)
    meta_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    meta_value: Mapped[str | None] = mapped_column(Text, nullable=True)


class WPTerm(Base):
    __tablename__ = "wp_terms"

    term_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    slug: Mapped[str] = mapped_column(String(200), nullable=False, default="", index=True)
    term_group: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class WPTermTaxonomy(Base):
    __tablename__ = "wp_term_taxonomy"

    term_taxonomy_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("wp_terms.term_id", ondelete="CASCADE"), nullable=False, index=True)
    taxonomy: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    parent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("term_id", "taxonomy", name="uq_wp_term_taxonomy_term_tax"),
    )


class WPTermRelationship(Base):
    __tablename__ = "wp_term_relationships"

    object_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_taxonomy_id: Mapped[int] = mapped_column(
        ForeignKey("wp_term_taxonomy.term_taxonomy_id", ondelete="CASCADE"),
        primary_key=True,
    )
    term_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class WPTermMeta(Base):
    __tablename__ = "wp_termmeta"

    meta_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    term_id: Mapped[int] = mapped_column(ForeignKey("wp_terms.term_id", ondelete="CASCADE"), nullable=False, index=True)
    meta_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    meta_value: Mapped[str | None] = mapped_column(Text, nullable=True)


class WPOption(Base):
    __tablename__ = "wp_options"

    option_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    option_name: Mapped[str] = mapped_column(String(191), unique=True, nullable=False, index=True)
    option_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    autoload: Mapped[str] = mapped_column(String(20), nullable=False, default="yes", index=True)


class WPLink(Base):
    __tablename__ = "wp_links"

    link_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    link_url: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    link_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    link_image: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    link_target: Mapped[str] = mapped_column(String(25), nullable=False, default="")
    link_description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    link_visible: Mapped[str] = mapped_column(String(20), nullable=False, default="Y", index=True)
    link_owner: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    link_rating: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    link_updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    link_rel: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    link_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    link_rss: Mapped[str] = mapped_column(String(255), nullable=False, default="")
