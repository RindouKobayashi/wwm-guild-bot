"""Operator-initiated routing update followed by normal saved-login refresh."""
import os

from .context import context_path, load
from .locking import ProviderBusy, provider_lock
from .routing import fetch_public_lists, install_locked
from .service import TokenFetchError, cache_seconds, get_token_locked


class RefreshError(RuntimeError):
    """Safe to show in Discord and the control panel."""


def refresh_routing_and_token():
    if os.getenv('WWM_AUTH_MODE', 'legacy').strip().lower() != 'saved_login':
        raise RefreshError('Enable saved-login authentication on this host first.')
    try:
        path = context_path()
        ttl = cache_seconds()
        load(path)
    except (OSError, ValueError, TypeError, KeyError):
        raise RefreshError('Check this host’s saved-login configuration before refreshing.') from None
    try:
        with provider_lock(path):
            try:
                routing = install_locked(fetch_public_lists(), path)
            except Exception as exc:
                if str(exc) == 'Production routing slots disagree; no context changed':
                    reason = 'The published production route lists disagree.'
                elif str(exc) == 'Configured server absent from published production routes':
                    reason = 'The configured server is absent from the published production routes.'
                else:
                    reason = 'Could not read, validate, or save production routing.'
                raise RefreshError(f'{reason} Token refresh was skipped.') from None
            summary = 'Routing updated.' if routing['context_changed'] else 'Routing already current.'
            try:
                get_token_locked(path, ttl, force=True)
            except TokenFetchError as exc:
                raise RefreshError(f'{summary} {exc}') from None
            except Exception:
                raise RefreshError(f'{summary} Token refresh failed. Check this host’s saved-login setup and storage.') from None
    except ProviderBusy:
        raise RefreshError('Saved-login is busy on this host. Try again after the current refresh finishes.') from None
    except OSError:
        raise RefreshError('Could not access the saved-login files on this host.') from None
    return f'{summary} Token refreshed and the configured character lookup passed.'
