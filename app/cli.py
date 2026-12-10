import argparse
import sys
from datetime import datetime, timedelta, timezone

from app.core.db import SessionLocal
from app.core.tokens import (
    TokenIssueError,
    create_api_token,
    ensure_utc,
    list_user_tokens,
    revoke_api_token,
)
from app.crud.users import get_user_by_username
from app.models.api_token import ApiToken


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    tokens = commands.add_parser("tokens")
    token_commands = tokens.add_subparsers(dest="tokens_command", required=True)

    create = token_commands.add_parser("create")
    create.add_argument("--user", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--scope", action="append", required=True)
    create.add_argument("--expires-days", type=int)

    list_tokens = token_commands.add_parser("list")
    list_tokens.add_argument("--user", required=True)

    revoke = token_commands.add_parser("revoke")
    revoke.add_argument("--id", type=int, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "tokens" and args.tokens_command == "create":
        return _create_token(args)
    if args.command == "tokens" and args.tokens_command == "list":
        return _list_tokens(args)
    if args.command == "tokens" and args.tokens_command == "revoke":
        return _revoke_token(args)
    print("Unknown command", file=sys.stderr)
    return 2


def _create_token(args: argparse.Namespace) -> int:
    if args.expires_days is not None and args.expires_days <= 0:
        print("--expires-days must be a positive integer", file=sys.stderr)
        return 1
    expires_at = None
    if args.expires_days is not None:
        expires_at = datetime.now(timezone.utc) + timedelta(days=args.expires_days)

    db = SessionLocal()
    try:
        user = get_user_by_username(db, args.user)
        if user is None:
            print("User not found", file=sys.stderr)
            return 1
        try:
            _row, plaintext = create_api_token(db, user, args.name, list(args.scope), expires_at=expires_at)
        except TokenIssueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(plaintext)
        return 0
    finally:
        db.close()


def _list_tokens(args: argparse.Namespace) -> int:
    db = SessionLocal()
    try:
        user = get_user_by_username(db, args.user)
        if user is None:
            print("User not found", file=sys.stderr)
            return 1
        for token in list_user_tokens(db, user):
            print(_format_token(token))
        return 0
    finally:
        db.close()


def _revoke_token(args: argparse.Namespace) -> int:
    db = SessionLocal()
    try:
        token = db.get(ApiToken, args.id)
        if token is None:
            print("Token not found", file=sys.stderr)
            return 1
        if token.revoked_at is not None:
            print("Token already revoked", file=sys.stderr)
            return 1
        revoke_api_token(db, token)
        print(f"revoked {token.id}")
        return 0
    finally:
        db.close()


def _format_token(token: ApiToken) -> str:
    scopes = ",".join(token.scopes or [])
    return (
        f"id={token.id} name={token.name} prefix={token.token_prefix} "
        f"scopes={scopes} created={_format_time(token.created_at)} "
        f"expires={_format_time(token.expires_at)} last_used={_format_time(token.last_used_at)} "
        f"revoked={_format_time(token.revoked_at)}"
    )


def _format_time(value: datetime | None) -> str:
    normalized = ensure_utc(value)
    if normalized is None:
        return "-"
    return normalized.isoformat()


if __name__ == "__main__":
    raise SystemExit(main())
