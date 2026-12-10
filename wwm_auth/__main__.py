"""Offline check by default; --fetch makes one bounded test-account login attempt."""
import argparse
import importlib.metadata
import json
import os
from .context import context_path, load, ROOT


def main():
    # Match the bot's normal .env loading without importing settings/Discord.
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--fetch', action='store_true')
    actions.add_argument('--renew-login', action='store_true', help='Renew the configured TEST SDK login through headless Steam and validate it')
    actions.add_argument('--refresh-routing', action='store_true', help='Read both public server lists and back up/update production connection addresses; no account login')
    actions.add_argument('--refresh', action='store_true', help='Refresh routing, then retrieve and validate a fresh token')
    args = parser.parse_args()
    if args.refresh:
        from .refresh import RefreshError, refresh_routing_and_token
        try:
            print(refresh_routing_and_token())
            return 0
        except RefreshError as exc:
            print(exc)
            return 1
    try:
        mode = os.environ.get('WWM_AUTH_MODE', 'legacy').strip().lower()
        if mode not in ('legacy', 'saved_login'):
            raise ValueError('Unsupported authentication mode')
        print('Bot authentication mode: ' + mode)
        if mode != 'saved_login':
            print('The bot provider is NOT enabled. Set WWM_AUTH_MODE=saved_login in the root .env; --fetch alone does not enable it.')
        context = load()
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
        key = load_pem_public_key(context['public_key_pem'].encode('ascii'))
        if not isinstance(key, RSAPublicKey) or key.key_size != 2048:
            raise ValueError('Unsupported public key')
        print('Private test-account context and dependencies OK. No desktop Steam or MITM needed.')
        directory = context_path().parent
        if (directory / 'steam-headless.json').is_file() and (directory / 'sdk-renewal.json').is_file():
            from .renewal import configuration, HELPER
            configuration(context)
            print('Automatic headless renewal configured.' if HELPER.is_file() else
                  'Headless renewal configured, but helper needs building on this device.')
        if args.refresh_routing:
            from .routing import fetch_public_lists, install
            result = install(fetch_public_lists())
            print('Production routing refreshed; previous context backed up.' if result['context_changed'] else
                  'Production routing is already current.')
            print('Account/server identity preserved. No Steam, SDK, game login or player API requests sent.')
            print('Run --fetch separately to test authenticated retrieval.')
        elif args.fetch or args.renew_login:
            from .service import get_token
            get_token(force=True, renew_login=args.renew_login)
            print('Token retrieved and protected own-character lookup passed. Token text not printed.')
        else:
            print('Offline check only; no login or API requests sent.')
        return 0
    except Exception as exc:
        if isinstance(exc, RuntimeError):
            print('Not ready: ' + str(exc))
            from .diagnostics import safe_details
            detail = safe_details(getattr(exc, 'auth_diagnostic', None))
            if detail:
                print('Progress (no credentials): ' + json.dumps(detail, sort_keys=True))
            return 1
        print('Not ready: ' + type(exc).__name__ + '. Check private context, permissions and dependencies; see wwm_auth/README.md.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
