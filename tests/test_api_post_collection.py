"""Client-facing public post collection contract."""
from datetime import datetime

from twitclone.extensions import db
from twitclone.models import Tweet, User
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
