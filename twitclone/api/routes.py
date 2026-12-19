"""Version 1 public API routes."""

from datetime import UTC, datetime
import hashlib

from flask import current_app, jsonify, request

from twitclone.api import api_blueprint
from twitclone.api.credentials import SUPPORTED_API_SCOPES, authenticate_bearer_token, revoke_api_credential
from twitclone.api.rate_limits import (
    DEFAULT_CREDENTIAL_LIMIT,
    DEFAULT_INVALID_TOKEN_LIMIT,
    DEFAULT_PUBLIC_READ_LIMIT,
    DEFAULT_WINDOW_SECONDS,
    consume_rate_limit,
)
from twitclone.conversation_intent import normalize_conversation_intent
from twitclone.conversation_models import TweetConversationIntent
from twitclone.extensions import db
from twitclone.mentions import add_mention_notifications, mentioned_usernames
from twitclone.models import Follows, Notification, Tweet
from twitclone.spaces.models import SpaceMembership, SpacePost
from twitclone.timeline.validation import validate_post_content
from twitclone.topic_models import associate_topics, public_topic_associations, replace_explicit_topics


def _utcnow_naive():
    return datetime.now(UTC).replace(tzinfo=None)


def _api_error(status_code, code, message):
    response = jsonify({"error": {"code": code, "message": message}})
    response.status_code = status_code
    return response


def _limit_value(config_key, default):
    return int(current_app.config.get(config_key, default))


def _consume_limit(bucket_type, subject, config_key, default_limit):
    return consume_rate_limit(
        bucket_type=bucket_type,
        subject=subject,
        secret_key=current_app.config.get("SECRET_KEY", ""),
        limit=_limit_value(config_key, default_limit),
        window_seconds=_limit_value("API_RATE_LIMIT_WINDOW_SECONDS", DEFAULT_WINDOW_SECONDS),
    )


def _with_rate_limit_headers(response, result):
    response.headers["X-RateLimit-Limit"] = str(result.limit)
    response.headers["X-RateLimit-Remaining"] = str(result.remaining)
    response.headers["X-RateLimit-Reset"] = str(
        int(result.reset_at.replace(tzinfo=UTC).timestamp())
    )
    return response


def _rate_limited_response(result):
    response = _api_error(
        429,
        "rate_limited",
        "Request limit exceeded. Retry after the indicated interval.",
    )
    response.headers["Retry-After"] = str(result.retry_after)
    return _with_rate_limit_headers(response, result)


def _client_subject():
    return request.remote_addr or "unknown-client"


def _public_read_limit():
    result = _consume_limit(
        "public_read",
        _client_subject(),
        "API_PUBLIC_READ_LIMIT",
        DEFAULT_PUBLIC_READ_LIMIT,
    )
    if not result.allowed:
        return result, _rate_limited_response(result)
    return result, None


def _invalid_token_response(message):
    result = _consume_limit(
        "invalid_token",
        _client_subject(),
        "API_INVALID_TOKEN_LIMIT",
        DEFAULT_INVALID_TOKEN_LIMIT,
    )
    if not result.allowed:
        return _rate_limited_response(result)
    return _with_rate_limit_headers(_api_error(401, "invalid_token", message), result)


def _post_etag(tweet):
    topic_state = ",".join(
        sorted(
            f"{association.topic.slug}:{association.source}"
            for association in public_topic_associations(tweet)
        )
    )
    material = "|".join(
        [
            str(tweet.id),
            tweet.content,
            (tweet.scheduled_at or tweet.timestamp).isoformat(),
            tweet.edited_at.isoformat() if tweet.edited_at else "",
            "1" if tweet.is_removed else "0",
            topic_state,
        ]
    )
    return '"' + hashlib.sha256(material.encode("utf-8")).hexdigest() + '"'


def _with_post_etag(response, tweet):
    response.headers["ETag"] = _post_etag(tweet)
    return response


def _require_current_etag(tweet):
    supplied = request.headers.get("If-Match")
    current = _post_etag(tweet)
    if supplied is None:
        response = _api_error(
            428,
            "precondition_required",
            "Supply If-Match with the current post ETag before mutating this resource.",
        )
        response.headers["ETag"] = current
        return response
    if supplied != current:
        response = _api_error(
            412,
            "precondition_failed",
            "The post changed since the supplied ETag was issued.",
        )
        response.headers["ETag"] = current
        return response
    return None


def _public_post(tweet):
    topics = [
        {"name": association.topic.name, "slug": association.topic.slug, "source": association.source}
        for association in public_topic_associations(tweet)
    ]
    return {
        "id": tweet.id,
        "type": "post",
        "content": tweet.content,
        "author": {"id": tweet.user.id, "username": tweet.user.username},
        "published_at": (tweet.scheduled_at or tweet.timestamp).isoformat() + "Z",
        "edited_at": tweet.edited_at.isoformat() + "Z" if tweet.edited_at else None,
        "topics": topics,
        "url": f"/post/{tweet.id}",
    }


def _is_public_post(tweet, now):
    if tweet is None or tweet.is_removed:
        return False
    if tweet.scheduled_at is not None and tweet.scheduled_at > now:
        return False
    return SpacePost.query.filter_by(tweet_id=tweet.id).first() is None


def _bearer_credential(required_scope):
    authorization = request.headers.get("Authorization", "")
    scheme, separator, raw_token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not raw_token.strip():
        return None, _invalid_token_response("A valid bearer token is required."), None

    credential = authenticate_bearer_token(raw_token.strip())
    if credential is None:
        return None, _invalid_token_response(
            "The bearer token is invalid, expired, or revoked."
        ), None

    result = _consume_limit(
        "credential",
        str(credential.id),
        "API_CREDENTIAL_LIMIT",
        DEFAULT_CREDENTIAL_LIMIT,
    )
    if not result.allowed:
        return None, _rate_limited_response(result), result
    if required_scope and required_scope not in credential.scope_set:
        response = _api_error(
            403,
            "insufficient_scope",
            f"This operation requires the {required_scope} scope.",
        )
        return None, _with_rate_limit_headers(response, result), result
    return credential, None, result


def _owned_mutable_post(tweet_id, credential):
    tweet = db.session.get(Tweet, tweet_id)
    if tweet is None:
        return None, _api_error(404, "post_not_found", "The requested post was not found.")
    if not _is_public_post(tweet, _utcnow_naive()):
        return None, _api_error(404, "post_not_found", "The requested mutable post was not found.")
    if tweet.user_id != credential.user_id:
        return None, _api_error(403, "post_not_owned", "The credential owner cannot modify this post.")
    return tweet, None


def _edit_payload_error(payload):
    if not isinstance(payload, dict):
        return "Request body must be a JSON object."
    if set(payload) != {"content"}:
        return "Edit requests accept only the content field."
    return validate_post_content(payload.get("content"), post_type="Post")


def _post_payload_error(payload):
    if not isinstance(payload, dict):
        return "Request body must be a JSON object."
    content = payload.get("content")
    validation_error = validate_post_content(content, post_type="Post")
    if validation_error:
        return validation_error
    topics = payload.get("topics", [])
    if topics is None:
        topics = []
    if not isinstance(topics, list) or len(topics) > 5 or not all(isinstance(item, str) for item in topics):
        return "topics must be an array of at most five strings."
    conversation_intent = payload.get("conversation_intent")
    if conversation_intent is not None and not isinstance(conversation_intent, str):
        return "conversation_intent must be a string when provided."
    return None


@api_blueprint.get("")
@api_blueprint.get("/")
def api_index():
    limit_result, error = _public_read_limit()
    if error is not None:
        return error
    response = jsonify(
        {
            "name": "Ripple Public API",
            "version": "v1",
            "status": "limited-write-preview",
            "documentation": "/api/v1/",
            "authentication": {
                "scheme": "Bearer",
                "supported_scopes": sorted(SUPPORTED_API_SCOPES),
            },
        }
    )
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.get("/posts")
def list_posts():
    """Bounded ID-ordered public post collection for external clients."""
    limit_result, error = _public_read_limit()
    if error is not None:
        return error
    return _post_collection(limit_result)


@api_blueprint.get("/feed/following")
def following_feed():
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    response = _post_collection(limit_result, user_id=credential.user_id)
    response.headers["Cache-Control"] = "no-store"
    return response


def _post_collection(limit_result, *, user_id=None):
    limit = request.args.get("limit", default=25, type=int)
    before = request.args.get("before", type=int)
    if not 1 <= limit <= 100 or (
        "before" in request.args and (before is None or not 1 <= before <= 9223372036854775807)
    ) or ("limit" in request.args and request.args.get("limit", type=int) is None):
        return _with_rate_limit_headers(
            _api_error(400, "invalid_pagination", "Use limit 1–100 and a positive before ID."),
            limit_result,
        )
    now = _utcnow_naive()
    query = Tweet.query.filter(
        Tweet.is_removed.is_(False),
        db.or_(Tweet.scheduled_at.is_(None), Tweet.scheduled_at <= now),
        ~db.session.query(SpacePost.id).filter(SpacePost.tweet_id == Tweet.id).exists(),
    )
    if user_id is not None:
        followed = db.session.query(Follows.followed_id).filter(Follows.follower_id == user_id)
        query = query.filter(db.or_(Tweet.user_id == user_id, Tweet.user_id.in_(followed)))
    if before is not None:
        query = query.filter(Tweet.id < before)
    rows = query.order_by(Tweet.id.desc()).limit(limit + 1).all()
    page = rows[:limit]
    response = jsonify({
        "data": [_public_post(tweet) for tweet in page],
        "pagination": {"next_before": page[-1].id if len(rows) > limit else None},
    })
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.get("/posts/<int:tweet_id>")
def get_post(tweet_id):
    limit_result, error = _public_read_limit()
    if error is not None:
        return error
    tweet = db.session.get(Tweet, tweet_id)
    if not _is_public_post(tweet, _utcnow_naive()):
        return _with_rate_limit_headers(
            _api_error(404, "post_not_found", "The requested public post was not found."),
            limit_result,
        )
    response = jsonify({"data": _public_post(tweet)})
    _with_post_etag(response, tweet)
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.post("/posts")
def create_post():
    credential, error, limit_result = _bearer_credential("posts:write")
    if error is not None:
        return error

    payload = request.get_json(silent=True)
    payload_error = _post_payload_error(payload)
    if payload_error:
        return _with_rate_limit_headers(
            _api_error(400, "invalid_post", payload_error),
            limit_result,
        )

    content = payload["content"].strip()
    intent = normalize_conversation_intent(payload.get("conversation_intent"))
    topics = payload.get("topics") or []
    tweet = Tweet(content=content, user_id=credential.user_id)
    db.session.add(tweet)
    db.session.flush()
    db.session.add(TweetConversationIntent(tweet_id=tweet.id, intent=intent))
    associate_topics(tweet, explicit_raw=",".join(topics), content=content)
    add_mention_notifications(content=content, author=credential.user, tweet_id=tweet.id)
    db.session.commit()

    response = jsonify({"data": _public_post(tweet)})
    response.status_code = 201
    response.headers["Location"] = f"/api/v1/posts/{tweet.id}"
    _with_post_etag(response, tweet)
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.patch("/posts/<int:tweet_id>")
def edit_post(tweet_id):
    credential, error, limit_result = _bearer_credential("posts:write")
    if error is not None:
        return error

    tweet, ownership_error = _owned_mutable_post(tweet_id, credential)
    if ownership_error is not None:
        return _with_rate_limit_headers(ownership_error, limit_result)

    precondition_error = _require_current_etag(tweet)
    if precondition_error is not None:
        return _with_rate_limit_headers(precondition_error, limit_result)

    payload = request.get_json(silent=True)
    payload_error = _edit_payload_error(payload)
    if payload_error:
        return _with_rate_limit_headers(
            _api_error(400, "invalid_post", payload_error),
            limit_result,
        )

    content = payload["content"].strip()
    if content != tweet.content:
        previous_mentions = mentioned_usernames(tweet.content)
        current_mentions = mentioned_usernames(content)
        explicit_topics = ", ".join(
            row.topic.name
            for row in tweet.topic_associations
            if row.source == "explicit"
        )
        tweet.content = content
        replace_explicit_topics(tweet, explicit_topics)
        tweet.edited_at = _utcnow_naive()
        add_mention_notifications(
            content=content,
            author=credential.user,
            tweet_id=tweet.id,
            usernames=current_mentions - previous_mentions,
        )
        db.session.commit()

    response = jsonify({"data": _public_post(tweet)})
    _with_post_etag(response, tweet)
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.delete("/posts/<int:tweet_id>")
def remove_post(tweet_id):
    credential, error, limit_result = _bearer_credential("posts:write")
    if error is not None:
        return error

    tweet, ownership_error = _owned_mutable_post(tweet_id, credential)
    if ownership_error is not None:
        return _with_rate_limit_headers(ownership_error, limit_result)

    precondition_error = _require_current_etag(tweet)
    if precondition_error is not None:
        return _with_rate_limit_headers(precondition_error, limit_result)

    tweet.is_removed = True
    tweet.removed_at = _utcnow_naive()
    tweet.removed_by_id = credential.user_id
    tweet.removal_reason = "Removed by author."
    db.session.commit()

    response = current_app.response_class(status=204)
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.get("/account")
def api_account():
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    response = jsonify(
        {
            "data": {
                "user": {"id": credential.user.id, "username": credential.user.username},
                "credential": {
                    "id": credential.id,
                    "label": credential.label,
                    "token_prefix": credential.token_prefix,
                    "scopes": sorted(credential.scope_set),
                    "expires_at": credential.expires_at.isoformat() + "Z" if credential.expires_at else None,
                },
            }
        }
    )
    return _private_response(response, limit_result)


@api_blueprint.get("/account/profile")
def account_profile():
    """Return the authenticated user's bounded public profile."""
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    user = credential.user
    response = jsonify({"data": {"id": user.id, "username": user.username, "bio": user.bio}})
    response.headers["Cache-Control"] = "no-store"
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.get("/account/notifications")
def account_notifications():
    """Read a bounded, account-owned notification inbox without marking it read."""
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    limit = request.args.get("limit", default=25, type=int)
    before = request.args.get("before", type=int)
    if not 1 <= limit <= 100 or (
        "before" in request.args and (before is None or not 1 <= before <= 9223372036854775807)
    ) or ("limit" in request.args and request.args.get("limit", type=int) is None):
        response = _api_error(400, "invalid_pagination", "Use limit 1–100 and a positive before ID.")
    else:
        query = Notification.query.filter_by(user_id=credential.user_id)
        if before is not None:
            query = query.filter(Notification.id < before)
        rows = query.order_by(Notification.id.desc()).limit(limit + 1).all()
        page = rows[:limit]
        now = _utcnow_naive()
        response = jsonify({
            "data": [
                {
                    "id": row.id,
                    "message": row.message if row.tweet_id is None or _is_public_post(row.tweet, now) else "Post notification",
                    "read": row.read,
                    "created_at": row.timestamp.isoformat() + "Z" if row.timestamp else None,
                    "post_id": row.tweet_id if row.tweet_id is not None and _is_public_post(row.tweet, now) else None,
                }
                for row in page
            ],
            "pagination": {"next_before": page[-1].id if len(rows) > limit else None},
        })
    response.headers["Cache-Control"] = "no-store"
    return _with_rate_limit_headers(response, limit_result)


def _private_response(response, limit_result):
    response.headers["Cache-Control"] = "no-store"
    return _with_rate_limit_headers(response, limit_result)


def _bounded_collection(query, model, serialize, limit_result):
    limit = request.args.get("limit", default=25, type=int)
    before = request.args.get("before", type=int)
    if not 1 <= limit <= 100 or (
        "before" in request.args and (before is None or not 1 <= before <= 9223372036854775807)
    ) or ("limit" in request.args and request.args.get("limit", type=int) is None):
        return _private_response(_api_error(400, "invalid_pagination", "Use limit 1–100 and a positive before ID."), limit_result)
    if before is not None:
        query = query.filter(model.id < before)
    rows = query.order_by(model.id.desc()).limit(limit + 1).all()
    page = rows[:limit]
    return _private_response(jsonify({
        "data": [serialize(row) for row in page],
        "pagination": {"next_before": page[-1].id if len(rows) > limit else None},
    }), limit_result)


@api_blueprint.get("/account/notifications/unread-count")
def notification_unread_count():
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    count = Notification.query.filter_by(user_id=credential.user_id, read=False).count()
    return _private_response(jsonify({"data": {"unread_count": count}}), limit_result)


@api_blueprint.patch("/account/notifications/<int:notification_id>")
def update_notification(notification_id):
    credential, error, limit_result = _bearer_credential("notifications:write")
    if error is not None:
        return error
    row = Notification.query.filter_by(id=notification_id, user_id=credential.user_id).first()
    if row is None:
        return _private_response(_api_error(404, "notification_not_found", "Notification not found."), limit_result)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) != {"read"} or type(payload["read"]) is not bool:
        return _private_response(_api_error(400, "invalid_notification", "Provide a boolean read field."), limit_result)
    row.read = payload["read"]
    db.session.commit()
    return _private_response(jsonify({"data": {"id": row.id, "read": row.read}}), limit_result)


@api_blueprint.delete("/account/notifications/<int:notification_id>")
def remove_notification(notification_id):
    credential, error, limit_result = _bearer_credential("notifications:write")
    if error is not None:
        return error
    row = Notification.query.filter_by(id=notification_id, user_id=credential.user_id).first()
    if row is None:
        return _private_response(_api_error(404, "notification_not_found", "Notification not found."), limit_result)
    db.session.delete(row)
    db.session.commit()
    return _private_response(current_app.response_class(status=204), limit_result)


def _space_summary(space, membership):
    return {"id": space.id, "slug": space.slug, "name": space.name,
            "description": space.description, "visibility": space.visibility,
            "archived": space.archived_at is not None, "role": membership.role}


@api_blueprint.get("/account/spaces")
def account_spaces():
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    query = SpaceMembership.query.join(SpaceMembership.space).filter(
        SpaceMembership.user_id == credential.user_id)
    return _bounded_collection(query, SpaceMembership,
        lambda row: dict(_space_summary(row.space, row), membership_id=row.id), limit_result)


@api_blueprint.get("/account/spaces/<int:space_id>")
def account_space(space_id):
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    membership = SpaceMembership.query.filter_by(space_id=space_id, user_id=credential.user_id).first()
    if membership is None or membership.space is None:
        return _private_response(_api_error(404, "space_not_found", "Space not found."), limit_result)
    return _private_response(jsonify({"data": _space_summary(membership.space, membership)}), limit_result)


@api_blueprint.get("/account/spaces/<int:space_id>/posts")
def account_space_posts(space_id):
    credential, error, limit_result = _bearer_credential("posts:read")
    if error is not None:
        return error
    membership = SpaceMembership.query.filter_by(space_id=space_id, user_id=credential.user_id).first()
    if membership is None or membership.space is None:
        return _private_response(_api_error(404, "space_not_found", "Space not found."), limit_result)
    query = SpacePost.query.join(SpacePost.tweet).filter(
        SpacePost.space_id == space_id, SpacePost.is_hidden.is_(False),
        Tweet.is_removed.is_(False),
        db.or_(Tweet.scheduled_at.is_(None), Tweet.scheduled_at <= _utcnow_naive()))
    return _bounded_collection(query, SpacePost, lambda row: {
        "id": row.id, "post_id": row.tweet.id, "content": row.tweet.content,
        "author": {"id": row.tweet.user.id, "username": row.tweet.user.username},
    }, limit_result)


@api_blueprint.delete("/account/credential")
def revoke_current_credential():
    """Allow a client to revoke only its own bearer credential on logout."""
    credential, error, limit_result = _bearer_credential(None)
    if error is not None:
        return error
    revoke_api_credential(credential)
    response = current_app.response_class(status=204)
    response.headers["Cache-Control"] = "no-store"
    return _with_rate_limit_headers(response, limit_result)


@api_blueprint.errorhandler(404)
def api_not_found(_error):
    return _api_error(404, "not_found", "The requested API resource was not found.")


@api_blueprint.errorhandler(405)
def api_method_not_allowed(_error):
    return _api_error(405, "method_not_allowed", "This API endpoint does not support that method.")
