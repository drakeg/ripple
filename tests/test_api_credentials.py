"""Sprint 16 Story 16.2 scoped API credential coverage."""

from datetime import UTC, datetime, timedelta

import pytest

from twitclone.api.credentials import (
    ApiCredential,
    DEFAULT_CREDENTIAL_LIFETIME_DAYS,
    issue_api_credential,
    revoke_api_credential,
)
from twitclone.extensions import db
from twitclone.models import Notification, Tweet, User
from twitclone.spaces.models import Space, SpaceMembership, SpacePost


def _utcnow():
    return datetime.now(UTC).replace(tzinfo=None)


def _user(app):
    with app.app_context():
        user = User(username="api_user", email="api-user@example.com", password="hash")
        db.session.add(user)
        db.session.commit()
        return user.id


def _issue(app, user_id, **kwargs):
    with app.app_context():
        credential, raw_token = issue_api_credential(
            user_id=user_id,
            label=kwargs.pop("label", "local integration"),
            scopes=kwargs.pop("scopes", {"posts:read"}),
            **kwargs,
        )
        credential_id = credential.id
        db.session.commit()
        return credential_id, raw_token


def test_issued_token_is_hashed_and_defaults_to_ninety_day_expiry(app):
    user_id = _user(app)
    before = _utcnow()
    credential_id, raw_token = _issue(app, user_id)

    with app.app_context():
        credential = db.session.get(ApiCredential, credential_id)
        assert credential.token_digest != raw_token
        assert raw_token not in credential.token_digest
        assert credential.token_prefix == raw_token[:12]
        assert credential.scope_set == {"posts:read"}
        assert before + timedelta(days=DEFAULT_CREDENTIAL_LIFETIME_DAYS - 1) < credential.expires_at
        assert credential.expires_at <= _utcnow() + timedelta(days=DEFAULT_CREDENTIAL_LIFETIME_DAYS, seconds=5)


def test_credential_lifetime_cannot_exceed_one_year(app):
    user_id = _user(app)
    with app.app_context(), pytest.raises(ValueError, match="cannot exceed 365 days"):
        issue_api_credential(
            user_id=user_id,
            label="too long",
            scopes={"posts:read"},
            expires_at=_utcnow() + timedelta(days=366),
        )


def test_posts_write_scope_is_supported(app):
    user_id = _user(app)
    with app.app_context():
        credential, _ = issue_api_credential(
            user_id=user_id,
            label="writer",
            scopes={"posts:read", "posts:write"},
        )
        assert credential.scope_set == {"posts:read", "posts:write"}


def test_unsupported_scope_is_rejected(app):
    user_id = _user(app)
    with app.app_context(), pytest.raises(ValueError, match="supported scope"):
        issue_api_credential(user_id=user_id, label="admin", scopes={"admin:write"})


def test_api_account_requires_bearer_token_even_with_browser_session(client, app):
    user_id = _user(app)
    with client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True

    response = client.get("/api/v1/account")
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


def test_valid_bearer_token_authenticates_and_records_last_use(client, app):
    user_id = _user(app)
    credential_id, raw_token = _issue(app, user_id)

    response = client.get("/api/v1/account", headers={"Authorization": f"Bearer {raw_token}"})
    assert response.status_code == 200
    payload = response.get_json()["data"]
    assert payload["user"]["username"] == "api_user"
    assert payload["credential"]["id"] == credential_id
    assert payload["credential"]["scopes"] == ["posts:read"]

    with app.app_context():
        assert db.session.get(ApiCredential, credential_id).last_used_at is not None


def test_revoked_token_fails_closed(client, app):
    user_id = _user(app)
    credential_id, raw_token = _issue(app, user_id)
    with app.app_context():
        revoke_api_credential(db.session.get(ApiCredential, credential_id))

    response = client.get("/api/v1/account", headers={"Authorization": f"Bearer {raw_token}"})
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


def test_expired_token_fails_closed(client, app):
    user_id = _user(app)
    credential_id, raw_token = _issue(app, user_id)
    with app.app_context():
        credential = db.session.get(ApiCredential, credential_id)
        credential.expires_at = _utcnow() - timedelta(seconds=1)
        db.session.commit()

    response = client.get("/api/v1/account", headers={"Authorization": f"Bearer {raw_token}"})
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "invalid_token"


@pytest.mark.parametrize("scope", ["posts:read", "posts:write"])
def test_client_logout_revokes_only_current_token(client, app, scope):
    user_id = _user(app)
    credential_id, token = _issue(app, user_id, scopes={scope})
    other_id, other_token = _issue(app, user_id)
    headers = {"Authorization": f"Bearer {token}"}
    response = client.delete("/api/v1/account/credential", headers=headers)
    assert response.status_code == 204
    assert response.headers["Cache-Control"] == "no-store"
    assert response.data == b""
    assert client.delete("/api/v1/account/credential", headers=headers).status_code == 401
    assert client.get("/api/v1/account", headers={"Authorization": f"Bearer {other_token}"}).status_code == 200
    with app.app_context():
        assert db.session.get(ApiCredential, credential_id).revoked_at is not None
        assert db.session.get(ApiCredential, other_id).revoked_at is None


def test_client_logout_requires_bearer_even_with_browser_session(client, app):
    user_id = _user(app)
    credential_id, _ = _issue(app, user_id)
    with client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True
    assert client.delete("/api/v1/account/credential").status_code == 401
    with app.app_context():
        assert db.session.get(ApiCredential, credential_id).revoked_at is None


def test_client_profile_is_bounded_and_requires_read_scope(client, app):
    user_id = _user(app)
    with app.app_context():
        user = db.session.get(User, user_id)
        user.bio = "Public profile biography"
        user.is_admin = True
        db.session.commit()
    credential_id, token = _issue(app, user_id)
    _, writer = _issue(app, user_id, scopes={"posts:write"})
    url = "/api/v1/account/profile"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"Authorization": f"Bearer {writer}"}).status_code == 403
    headers = {"Authorization": f"Bearer {token}"}
    response = client.get(url, headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.get_json() == {"data": {
        "id": user_id, "username": "api_user", "bio": "Public profile biography",
    }}
    with app.app_context():
        revoke_api_credential(db.session.get(ApiCredential, credential_id))
    assert client.get(url, headers=headers).status_code == 401


def test_client_notifications_are_private_paginated_and_read_only(client, app):
    user_id = _user(app)
    _, token = _issue(app, user_id)
    _, writer = _issue(app, user_id, scopes={"posts:write"})
    with app.app_context():
        other = User(username="other_inbox", email="other-inbox@example.com", password="hash")
        db.session.add(other)
        db.session.flush()
        removed = Tweet(content="Removed content", user_id=other.id, is_removed=True)
        db.session.add(removed)
        db.session.flush()
        first = Notification(user_id=user_id, message="First", read=False)
        second = Notification(user_id=user_id, message="Hidden post details", tweet_id=removed.id)
        db.session.add_all([first, second, Notification(user_id=other.id, message="Other private inbox")])
        db.session.flush()
        first_id, second_id = first.id, second.id
        db.session.commit()
    url = "/api/v1/account/notifications"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"Authorization": f"Bearer {writer}"}).status_code == 403
    headers = {"Authorization": f"Bearer {token}"}
    response = client.get(url + "?limit=1", headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    payload = response.get_json()
    assert payload["data"][0]["id"] == second_id
    assert payload["data"][0]["message"] == "Post notification"
    assert payload["data"][0]["post_id"] is None
    assert payload["pagination"]["next_before"] == second_id
    response = client.get(url + f"?limit=1&before={second_id}", headers=headers)
    assert response.get_json()["data"][0]["id"] == first_id
    assert response.get_json()["pagination"]["next_before"] is None
    assert client.get(url + "?limit=0", headers=headers).status_code == 400
    with app.app_context():
        assert db.session.get(Notification, first_id).read is False


def test_client_notification_mutations_require_explicit_scope_and_ownership(client, app):
    user_id = _user(app)
    _, reader = _issue(app, user_id)
    _, writer = _issue(app, user_id, scopes={"posts:write"})
    _, manager = _issue(app, user_id, scopes={"notifications:write"})
    with app.app_context():
        other = User(username="other", email="other@example.com", password="hash")
        db.session.add(other)
        db.session.flush()
        own = Notification(user_id=user_id, message="Own")
        foreign = Notification(user_id=other.id, message="Foreign")
        db.session.add_all([own, foreign])
        db.session.flush()
        own_id, foreign_id = own.id, foreign.id
        db.session.commit()
    base = "/api/v1/account/notifications"
    read_headers = {"Authorization": f"Bearer {reader}"}
    headers = {"Authorization": f"Bearer {manager}"}
    assert client.get(base + "/unread-count", headers=read_headers).json["data"]["unread_count"] == 1
    for token in (reader, writer):
        assert client.patch(f"{base}/{own_id}", json={"read": True}, headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.patch(f"{base}/{foreign_id}", json={"read": True}, headers=headers).status_code == 404
    assert client.delete(f"{base}/{foreign_id}", headers=headers).status_code == 404
    assert client.patch(f"{base}/{own_id}", json={"read": 1}, headers=headers).status_code == 400
    assert client.patch(f"{base}/{own_id}", json={"read": True}, headers=headers).status_code == 200
    assert client.get(base + "/unread-count", headers=read_headers).json["data"]["unread_count"] == 0
    assert client.patch(f"{base}/{own_id}", json={"read": False}, headers=headers).status_code == 200
    assert client.delete(f"{base}/{own_id}", headers=headers).status_code == 204
    assert client.delete(f"{base}/{own_id}", headers=headers).status_code == 404


def test_client_spaces_membership_and_hidden_posts(client, app):
    user_id = _user(app)
    _, token = _issue(app, user_id)
    headers = {"Authorization": f"Bearer {token}"}
    with app.app_context():
        owner = User(username="owner", email="owner@example.com", password="hash")
        db.session.add(owner)
        db.session.flush()
        space = Space(slug="private", name="Private", description="Members only", owner_id=owner.id, visibility="private")
        db.session.add(space)
        db.session.flush()
        membership = SpaceMembership(space_id=space.id, user_id=user_id)
        visible = Tweet(content="Visible", user_id=owner.id)
        hidden = Tweet(content="Hidden", user_id=owner.id)
        db.session.add_all([membership, visible, hidden])
        db.session.flush()
        db.session.add_all([SpacePost(space_id=space.id, tweet_id=visible.id), SpacePost(space_id=space.id, tweet_id=hidden.id, is_hidden=True)])
        space_id, membership_id = space.id, membership.id
        db.session.commit()
    base = "/api/v1/account/spaces"
    assert client.get(base).status_code == 401
    assert client.get(base, headers=headers).json["data"][0]["id"] == space_id
    assert client.get(f"{base}/{space_id}", headers=headers).json["data"]["role"] == "member"
    response = client.get(f"{base}/{space_id}/posts", headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert [row["content"] for row in response.json["data"]] == ["Visible"]
    with app.app_context():
        db.session.delete(db.session.get(SpaceMembership, membership_id))
        db.session.commit()
    assert client.get(f"{base}/{space_id}", headers=headers).status_code == 404
    assert client.get(f"{base}/{space_id}/posts", headers=headers).status_code == 404
    assert client.get(base, headers=headers).json["data"] == []
