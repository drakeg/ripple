"""Client-facing public post collection contract."""
from datetime import datetime

from twitclone.extensions import db
from twitclone.models import Follows, Tweet, User
from twitclone.api.credentials import issue_api_credential
from twitclone.spaces.models import Space, SpacePost


def test_collection_pagination_and_visibility(client, app):
    with app.app_context():
        user = User(username="collection_user", email="collection@example.com", password="hash")
        db.session.add(user)
        db.session.flush()
        space = Space(slug="collection-space", name="Collection", owner_id=user.id, description="Test")
        db.session.add(space)
        db.session.flush()
        posts = [Tweet(content=f"Public {i}", user_id=user.id) for i in range(3)]
        private = Tweet(content="Space only", user_id=user.id)
        db.session.add_all(posts + [
            private,
            Tweet(content="Removed", user_id=user.id, is_removed=True),
            Tweet(content="Future", user_id=user.id, scheduled_at=datetime(2099, 1, 1)),
        ])
        db.session.flush()
        db.session.add(SpacePost(space_id=space.id, tweet_id=private.id))
        ids = [post.id for post in posts]
        db.session.commit()

    first = client.get("/api/v1/posts?limit=2")
    assert first.status_code == 200
    payload = first.get_json()
    assert [post["id"] for post in payload["data"]] == ids[::-1][:2]
    assert payload["pagination"]["next_before"] == ids[1]
    assert "collection@example.com" not in first.get_data(as_text=True)
    assert first.headers["X-RateLimit-Limit"]
    second = client.get(f"/api/v1/posts?limit=2&before={ids[1]}")
    assert second.status_code == 200
    assert [post["id"] for post in second.get_json()["data"]] == ids[:1]
    assert second.get_json()["pagination"]["next_before"] is None


def test_collection_invalid_pagination_and_empty_result(client):
    for query in ("limit=0", "limit=101", "limit=no", "before=0", "before=no"):
        response = client.get("/api/v1/posts?" + query)
        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == "invalid_pagination"
    response = client.get("/api/v1/posts")
    assert response.status_code == 200
    assert response.get_json() == {"data": [], "pagination": {"next_before": None}}


def test_following_feed_requires_scope_and_is_account_specific(client, app):
    with app.app_context():
        reader, followed, stranger = [
            User(username=name, email=f"{name}@example.com", password="hash")
            for name in ("feed_reader", "feed_followed", "feed_stranger")
        ]
        db.session.add_all([reader, followed, stranger])
        db.session.flush()
        db.session.add(Follows(follower_id=reader.id, followed_id=followed.id))
        _, token = issue_api_credential(user_id=reader.id, label="reader", scopes={"posts:read"})
        _, write_token = issue_api_credential(user_id=reader.id, label="writer", scopes={"posts:write"})
        posts = [Tweet(content="Feed post", user_id=user.id) for user in (reader, followed, stranger)]
        db.session.add_all(posts)
        db.session.add(Tweet(content="Removed", user_id=followed.id, is_removed=True))
        db.session.add(Tweet(content="Future", user_id=followed.id, scheduled_at=datetime(2099, 1, 1)))
        db.session.flush()
        ids = [post.id for post in posts]
        db.session.commit()
    url = "/api/v1/feed/following"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"Authorization": f"Bearer {write_token}"}).status_code == 403
    headers = {"Authorization": f"Bearer {token}"}
    first = client.get(url + "?limit=1", headers=headers)
    assert first.status_code == 200
    assert first.headers["Cache-Control"] == "no-store"
    assert [row["id"] for row in first.get_json()["data"]] == [ids[1]]
    cursor = first.get_json()["pagination"]["next_before"]
    second = client.get(url + f"?limit=1&before={cursor}", headers=headers)
    assert [row["id"] for row in second.get_json()["data"]] == [ids[0]]
    assert second.get_json()["pagination"]["next_before"] is None
    assert client.get(url + "?before=999999999999999999999999", headers=headers).status_code == 400
