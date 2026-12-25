"""Persistent OAuth state. OAuth secrets are hashed; upstream tokens are encrypted."""
import hashlib
import hmac
import time

from authlib.integrations.sqla_oauth2 import (
    OAuth2AuthorizationCodeMixin,
    OAuth2ClientMixin,
    OAuth2TokenMixin,
)
from flask_sqlalchemy import SQLAlchemy


db = SQLAlchemy()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class User(db.Model):
    id = db.Column(db.String(255), primary_key=True)

    def get_user_id(self):
        return self.id


class Client(db.Model, OAuth2ClientMixin):
    id = db.Column(db.Integer, primary_key=True)

    def check_client_secret(self, value):
        return bool(self.client_secret) and hmac.compare_digest(self.client_secret, digest(value))

    def get_allowed_scope(self, scope):
        return super().get_allowed_scope(scope or self.scope)


class Connection(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    client_id = db.Column(db.String(48), nullable=False)
    username = db.Column(db.String(255), nullable=False)
    encrypted_token = db.Column(db.Text, nullable=False)
    token_uuid = db.Column(db.String(128), nullable=False)
    expires_at = db.Column(db.Integer, nullable=False)
    revoked = db.Column(db.Boolean, default=False, nullable=False)
    upstream_revoked = db.Column(db.Boolean, default=False, nullable=False)

    def is_active(self):
        return not self.revoked and self.expires_at > time.time()


class Code(db.Model, OAuth2AuthorizationCodeMixin):
    id = db.Column(db.Integer, primary_key=True)
    connection_id = db.Column(db.String(64), nullable=False)
    consumed = db.Column(db.Boolean, default=False, nullable=False)

    def is_expired(self):
        return self.auth_time + 120 < time.time()


class Token(db.Model, OAuth2TokenMixin):
    id = db.Column(db.Integer, primary_key=True)
    connection_id = db.Column(db.String(64), nullable=False)


class GrantRouting(db.Model):
    connection_id = db.Column(db.String(64), primary_key=True)
    tag = db.Column(db.String(32), nullable=False)
    local_names = db.Column(db.JSON(none_as_null=True))
    expires_at = db.Column(db.Integer, nullable=False)


# Legacy tables are retained only for expiry and rollback compatibility.
class McpSession(db.Model):
    id = db.Column(db.String(255), primary_key=True)
    connection_id = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.Integer, nullable=False)


class ToolSession(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    expires_at = db.Column(db.Integer, nullable=False)
    allows_url = db.Column(db.Boolean, nullable=False, default=False)
    owned_tools = db.Column(db.JSON, nullable=False, default=list)


class ConfigTransfer(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    connection_id = db.Column(db.String(64), nullable=False, index=True)
    job = db.Column(db.String(1024), nullable=False)
    kind = db.Column(db.String(12), nullable=False)
    expires_at = db.Column(db.Integer, nullable=False, index=True)
    size = db.Column(db.Integer, nullable=False)
    checksum = db.Column(db.String(64), nullable=False)
    base_revision = db.Column(db.String(64), nullable=False)
    payload = db.Column(db.LargeBinary, nullable=False)
    offset = db.Column(db.Integer, nullable=False, default=0)
    sealed = db.Column(db.Boolean, nullable=False, default=False)


class JobAction(db.Model):
    id = db.Column(db.String(64), primary_key=True)
    connection_id = db.Column(db.String(64), nullable=False, index=True)
    tool = db.Column(db.String(40), nullable=False)
    job = db.Column(db.String(1024), nullable=False, index=True)
    destination = db.Column(db.String(1024), nullable=True)
    transfer_id = db.Column(db.String(64), nullable=True)
    expires_at = db.Column(db.Integer, nullable=False, index=True)
    status = db.Column(db.String(24), nullable=False, default="pending")
    result = db.Column(db.JSON, nullable=True)
    review = db.Column(db.JSON, nullable=True)
