from datetime import datetime, timedelta, timezone
import sys
import os
import asyncio
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

import aiohttp
import msgpack
import json
import random
import time
from typing import Dict, Any, Optional, List, Tuple
from settings import (
    WWM_SALT, WWM_TOKEN_SPECIAL_KEY, WWM_TOPICS_LIKES_URL, WWM_UID, WWM_TOKEN, WWM_AUTH_MODE, WWM_API_URL, WWM_CLUB_HOSTNUMS_URL,
    WWM_FULL_GUILD_URL, WWM_FASHION_PLAN_URL, WWM_CLUB_BY_NAME_URL,
    WWM_CLUB_BRIEF_INFO_BATCH_URL, WWM_CLUB_CHAT_URL,
    WWM_FIND_PEOPLE_BY_NICKNAME_URL, WWM_HOST, logger,
    WWM_FASHION_SCORE_URL, WWM_FILM_PLAN_URL, WWM_TEAMS_INFO_URL,
    WWM_GET_CLUB_BY_NUMBER_ID_URL, RANK_GET_RANKLIST_URL,
    WWM_HOMELAND_INFO_URL, WWM_GET_LIKE_HISTORY_URL,
    WWM_GET_PLAYER_COMBAT_PLAN_URL
)

# -----------------------------------------------------------------------------
# Shared Constants
# -----------------------------------------------------------------------------
async def get_default_headers(token_override=None, uid_override=None):
    request_uid = uid_override or WWM_UID
    if WWM_AUTH_MODE == 'saved_login' and not token_override and not uid_override:
        from wwm_auth.service import request_identity
        request_uid = await asyncio.to_thread(request_identity)
    return {
        "Host": WWM_HOST,
        "Connection": "close",
        "h72-ms-uid": request_uid,
        "h72-ms-token": token_override if token_override else await generate_token(),
        "Accept-Encoding": "gzip, deflate",
    "Content-Type": "application/octet-stream",
}

# Default requested fields (only useful fields - fast / minimal size)
DEFAULT_FIELDS = [
    "base", "team", "head", "name_card", "club",
    "kongfu", "ride", "mentor", "jieyuan_info", "jieyi",
    "jieyi_misc", "gameplay_trail", "pvp_battle", "attr",
    "lunjian", "birthday", "school", "lunjian3v3_prop", "fight_shoulder", "coop_score",
    "homeworld_data", "achievement", "fashion", "gameplay_resources"
]

# Complete list of ALL known fields (kept for reference / debugging)
ALL_KNOWN_FIELDS = [
    "_account_",
    "achievement",
    "activity",
    "activity_tm",
    "aid",
    "app_channel",
    "attr",
    "attr_xiuwei",
    "baiye_season_simple_statics",
    "base",
    "battle_pass",
    "big_event",
    "big_event_ex",
    "big_world",
    "birthday",
    "blind_box",
    "buchang_data",
    "cbg_data",
    "cc_redis",
    "charge_data",
    "chat",
    "chat_room_sync",
    "chiji",
    "club",
    "combat_plan",
    "common_score_data",
    "coop_score",
    "craft_skills_data",
    "disease",
    "dungeon",
    "fashion",
    "fenbao_info",
    "fight_shoulder",
    "film",
    "floatopia",
    "friend",
    "game_priority",
    "gameplay_resources",
    "gameplay_trail",
    "gang",
    "guise",
    "h5_status",
    "head",
    "hoard_profiteer",
    "homeland",
    "homeland_oneday_master",
    "homeworld_data",
    "hostnum",
    "huajian",
    "huiwu",
    "id",
    "identity",
    "jieyi",
    "jieyi_misc",
    "jieyuan_data",
    "jieyuan_info",
    "kongfu",
    "longmen",
    "lunjian",
    "lunjian2v2_prop",
    "lunjian3v3_prop",
    "mentor",
    "merit_stele",
    "money_data",
    "monthly_pass",
    "msd_see_insight",
    "name_card",
    "newspaper",
    "pet",
    "pet_wanfa",
    "player_recommend",
    "prison_prop",
    "publish_songs",
    "pvp_battle",
    "pvp_world",
    "ququs",
    "realname_status",
    "recall_activity",
    "refresh_data",
    "region",
    "region_collect_prop",
    "region_collect_stat",
    "ride",
    "road_sign",
    "school",
    "settings",
    "shop_score_data",
    "skill_sets",
    "skill_slot",
    "social_frozen",
    "space_data",
    "space_room",
    "story_prop",
    "team",
    "title_prop",
    "tower_sys",
    "track",
    "track_build",
    "urs",
    "weapon_list",
    "weapons",
    "xs",
]

# Default Guild FIELDS
DEFAULT_GUILD_FIELDS = {
    "warehouse": [],
    "applys": [],
    "building": [],
    "members": [],
    "activity": [],
    "custom_activity": [],
    "targets": [],
    "play": [],
    "base": [],
    "bonus": []
}

# -----------------------------------------------------------------------------
# aiohttp session management
# -----------------------------------------------------------------------------
_aiohttp_session: Optional[aiohttp.ClientSession] = None


async def get_session() -> aiohttp.ClientSession:
    """Return the shared aiohttp session, creating it lazily if needed."""
    global _aiohttp_session
    if _aiohttp_session is None or _aiohttp_session.closed:
        timeout = aiohttp.ClientTimeout(total=30)
        _aiohttp_session = aiohttp.ClientSession(timeout=timeout)
    return _aiohttp_session


async def close_session():
    """Close the shared aiohttp session. Call this on bot shutdown."""
    global _aiohttp_session
    if _aiohttp_session and not _aiohttp_session.closed:
        await _aiohttp_session.close()
        _aiohttp_session = None


# -----------------------------------------------------------------------------
# Helper: recursively convert bytes keys/values to str for json compatibility
# -----------------------------------------------------------------------------
def _convert_bytes_to_str(obj):
    if isinstance(obj, dict):
        return {
            _convert_bytes_to_str(k): _convert_bytes_to_str(v)
            for k, v in obj.items()
        }

    if isinstance(obj, list):
        return [_convert_bytes_to_str(x) for x in obj]

    if isinstance(obj, bytes):
        # Try decoding as UTF-8 first
        try:
            return obj.decode("utf-8")
        except UnicodeDecodeError:
            pass

        # Then try unpacking as MessagePack
        try:
            nested = msgpack.unpackb(
                obj,
                raw=True,
                strict_map_key=False,
            )
            return _convert_bytes_to_str(nested)
        except Exception:
            pass

        # Otherwise leave it as bytes
        return obj

    return obj


# -----------------------------------------------------------------------------
# Base API Request Handler (all common logic in one place)
# -----------------------------------------------------------------------------
from control_panel.telemetry import observe_wwm

async def _wwm_api_post(
    url: str,
    payload: Dict[str, Any],
    uid: Optional[str] = None,
    token: Optional[str] = None,
    timeout: int = 10,
    raw_payload: Optional[bytes] = None,
    max_retries: int = 2,
    base_delay: float = 2.0
) -> Optional[Dict[str, Any]]:
    """
    Internal base handler for all WWM MessagePack API requests.
    Handles packing, headers, request sending, unpacking and logging automatically.
    Retries up to max_retries times on timeout/connection errors with exponential backoff.

    This is a non-blocking async function that uses aiohttp instead of requests,
    so it does not block the asyncio event loop.
    """
    from control_panel.telemetry import attempt as record_attempt
    import time as request_clock
    headers = await get_default_headers(token_override=token, uid_override=uid)
    if (WWM_AUTH_MODE == 'saved_login' and not token and not uid and raw_payload is None
            and payload.get('uid') == WWM_UID):
        # The default payload UID is a callback/correlation field. Keep it in
        # step with the managed header without modifying the caller's mapping.
        payload = dict(payload, uid=headers['h72-ms-uid'][17:])

    # Override credentials if provided
    if uid:
        headers["h72-ms-uid"] = uid
    if token:
        headers["h72-ms-token"] = token

    # Keep the upstream credential for cache/rejection handling. The v3 wire
    # header is a different signature for each exact path/body combination.
    managed_credential = headers['h72-ms-token'] if WWM_AUTH_MODE == 'saved_login' and not token else None

    session = await get_session()
    req_timeout = aiohttp.ClientTimeout(total=timeout)

    last_error = None
    auth_refreshed = False
    for attempt in range(max_retries + 1):
        attempt_started = request_clock.monotonic()
        attempt_record = {'number': attempt + 1, 'status': None, 'request_bytes': 0, 'response_bytes': 0}
        try:
            # Pack payload unless raw bytes are explicitly provided
            request_data = raw_payload if raw_payload is not None else msgpack.packb(payload)
            attempt_record['request_bytes'] = len(request_data)
            if managed_credential is not None:
                from yarl import URL
                from wwm_auth.signing import sign_request
                headers['h72-ms-token'] = sign_request(managed_credential, URL(url).raw_path_qs, request_data)
                headers['h72-ts'] = str(int(request_clock.time()))

            async with session.post(
                url,
                headers=headers,
                data=request_data,
                timeout=req_timeout,
                allow_redirects=False,
            ) as response:
                attempt_record['status'] = response.status
                logger.debug(f"API Request {url} status: {response.status}")

                if response.status == 200:
                    body = await response.read()
                    attempt_record['response_bytes'] = len(body)
                    try:
                        return msgpack.unpackb(
                            body,
                            raw=False,
                            strict_map_key=False
                        )
                    except UnicodeDecodeError:
                        logger.debug("Response contains non-UTF8 binary data, falling back to raw mode")
                        raw_result = msgpack.unpackb(
                            body,
                            raw=True,
                            strict_map_key=False
                        )
                        return _convert_bytes_to_str(raw_result)

                if response.status in (401, 403):
                    if WWM_AUTH_MODE == 'saved_login' and not token and not auth_refreshed and attempt < max_retries:
                        from wwm_auth.service import get_token_async
                        managed_credential = await get_token_async(force=True, rejected_token=managed_credential)
                        auth_refreshed = True
                        continue
                    logger.warning(
                        "WWM API authorization rejected at %s: HTTP %s. "
                        "Check token source and expiry; the updated client uses "
                        "request signatures derived from ms_request_token2. "
                        "This response alone does not distinguish expiry from other authorization failures.",
                        url, response.status,
                    )
                else:
                    logger.warning(f"API Request failed {url}: HTTP {response.status}")
                return None

        except (
            asyncio.TimeoutError,
            aiohttp.ClientOSError,
            aiohttp.ClientConnectorError,
            ConnectionError,
            OSError,
        ) as e:
            attempt_record['error'] = type(e).__name__
            last_error = e
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                logger.warning(f"API Request {url} timed out (attempt {attempt + 1}/{max_retries + 1}), retrying in {delay}s...")
                await asyncio.sleep(delay)
            else:
                logger.error(f"API Request failed {url} after {max_retries + 1} attempts: {str(e)}")
        except Exception as e:
            attempt_record['error'] = type(e).__name__
            logger.error(f"API Request failed {url}: {str(e)}", exc_info=True)
            return None
        finally:
            attempt_record['duration_ms'] = round((request_clock.monotonic() - attempt_started) * 1000, 2)
            record_attempt(**attempt_record)

    return None

# Keep the core helper independently compilable for existing auth contract tests.
_wwm_api_post = observe_wwm(_wwm_api_post)

async def generate_token(a: Optional[int] = None, b: str = WWM_TOKEN_SPECIAL_KEY, c: str = WWM_SALT):
    """Use the configured saved-login provider, or the opt-in legacy signer.

    The legacy formula was rejected by the observed updated endpoint. Current
    tokens are delivered by the server; changing a timestamp is not renewal.
    Explicit request tokens bypass provider retrieval in get_default_headers.
    """
    if WWM_AUTH_MODE == 'saved_login':
        from wwm_auth.service import get_token_async
        return await get_token_async()
    if WWM_AUTH_MODE != 'legacy':
        raise ValueError('WWM_AUTH_MODE must be legacy or saved_login')
    import hashlib
    # Generate fresh timestamp if not provided
    if a is None:
        a = int(datetime.now(timezone(timedelta(hours=8))).timestamp()) + 300
    t = f"{a}|{b}|{c}"
    token = str(int(a)) + ":" + hashlib.md5(t.encode("utf-8")).hexdigest()
    logger.debug("Generated fresh WWM request token")
    return token


# -----------------------------------------------------------------------------
# Public API Functions
# -----------------------------------------------------------------------------
async def get_player_info(number_id: str, uid: Optional[str] = None, token: Optional[str] = None, api_url: Optional[str] = None, fields: Optional[List[str]] = None, force_search: bool = False) -> Optional[Dict[str, Any]]:
    """
    Get full player info by Number ID (two step lookup)
    1. Resolve Number ID to PID
    2. Fetch full player data from Redis endpoint
    """
    logger.debug(f"Resolving Number ID {number_id} to PID (force_search={force_search})")

    # Step 1: Resolve Number ID to PID
    pid_result = await _wwm_api_post(
        api_url if api_url else WWM_API_URL,
        {
            "uid": uid if uid else WWM_UID,
            "number_id": number_id,
            "force_search": force_search
        },
        uid=uid,
        token=token
    )

    if not pid_result or pid_result.get('code') != 0 or not isinstance(pid_result.get('result'), dict) or not pid_result['result'].get('id'):
        logger.warning("Could not resolve Number ID to PID")
        return pid_result

    player_pid = pid_result['result']['id']
    resolved_hostnum = pid_result['result'].get('hostnum', 10595)
    try:
        resolved_hostnum = int(resolved_hostnum)
        if resolved_hostnum <= 0:
            raise ValueError('Invalid host number')
    except (ValueError, TypeError):
        logger.warning('Player lookup returned an invalid host number')
        return None
    logger.debug(f"✅ Resolved PID: {player_pid}")

    # Step 2: Get full player data
    logger.debug(f"Getting full player data for PID {player_pid}")

    redis_data = await _wwm_api_post(
        WWM_CLUB_HOSTNUMS_URL,
        {
            "fields": fields if fields else DEFAULT_FIELDS,
            "hostnum2pids": {
                resolved_hostnum: [player_pid]
            },
            "uid": uid if uid else WWM_UID
        },
        uid=uid,
        token=token
    )

    if redis_data and redis_data.get('code') == 0 and isinstance(redis_data.get('result'), dict) and isinstance(redis_data['result'].get(player_pid), dict):
        full_player_data = redis_data['result'][player_pid]
        logger.debug("✅ Got full player data with signatures")

        # The exact requested PID is the Redis result key. Preserve resolution
        # metadata for consumers that immediately open a full player profile.
        full_player_data = dict(full_player_data)
        full_player_data['id'] = player_pid
        full_player_data['hostnum'] = resolved_hostnum

        return {
            'code': 0,
            'result': full_player_data
        }

    # Fallback to original data if redis request fails
    logger.debug("Falling back to original player data")
    return pid_result


async def get_full_guild_info(club_id: int, hostnum: int = 10103, fields: Optional[Dict[str, list]] = None) -> Optional[Dict[str, Any]]:
    """Get complete guild information including all fields"""
    logger.debug(f"Getting full guild info for club_id: {club_id}")

    return await _wwm_api_post(
        WWM_FULL_GUILD_URL,
        {
            "club_id": club_id,
            "uid": WWM_UID,
            "field_info": fields if fields else DEFAULT_GUILD_FIELDS,
            "hostnum": hostnum
        },
        timeout=20,
    )

async def get_custom_guild_info(club_id: int, hostnum: int = 10103, fields: Optional[Dict[str, list]] = None) -> Optional[Dict[str, Any]]:
    """Get custom guild information with specified fields"""
    logger.debug(f"Getting custom guild info for club_id: {club_id} with fields: {fields}")

    return await _wwm_api_post(
        WWM_FULL_GUILD_URL,
        {
            "club_id": club_id,
            "uid": WWM_UID,
            "field_info": fields,
            "hostnum": hostnum
        }
    )

async def get_topics_likes(target_uuid: str, target_hostnum: int) -> Optional[Dict[str, Any]]:
    """Get likes/unlikes count for a player's topics"""
    logger.debug(f"Getting topics likes for UUID: {target_uuid} | Hostnum: {target_hostnum}")

    return await _wwm_api_post(
        WWM_TOPICS_LIKES_URL,
        {
            "group_number": 10001, # Assuming a default group number
            "uid": "",
            "token": "",
            "uuid": target_uuid,
            "hostnum": target_hostnum,
            "fromid": '',
            "topic_ids": [
                101, 102, 103, 152, 104, 105,
                106, 107, 111, 112, 113, 114,
                10008, 120, 121, 122, 124, 132,
                133, 139, 140, 142, 129,
            ]
        },
        timeout=20,
        uid="",
        token=""
    )

async def get_like_history(target_uuid: str, target_hostnum: int) -> Optional[Dict[str, Any]]:
    """Get like history for a player"""
    logger.debug(f"Getting like history for UUID: {target_uuid} | Hostnum: {target_hostnum}")

    return await _wwm_api_post(
        WWM_GET_LIKE_HISTORY_URL,
        {
            "group_number": 10001, # Assuming a default group number
            "uuid": target_uuid,
            "hostnum": target_hostnum,
            "uid": "1",
        },
        timeout=20,
        uid="",
        token=""
    )

async def get_homeland_info(hostnum2pids: Dict[int, List[str]]) -> Optional[Dict[str, Any]]:
    """Get homeland info for multiple players in one API call"""
    logger.debug(f"Getting homeland info for hostnum2pids: {hostnum2pids}")

    return await _wwm_api_post(
        WWM_HOMELAND_INFO_URL,
        {
            "fields": [
                "homeland_base",
                "homeland_mate",
                "taoyuan_description",
            ],
            "hostnum2pids": hostnum2pids,
            "uid": "",
        },
        timeout=20,
    )

async def get_player_combat_plan(target_uuid: str, target_hostnum: int) -> Optional[Dict[str, Any]]:
    """Get player combat plan"""
    logger.debug(f"Getting combat plan for UUID: {target_uuid} | Hostnum: {target_hostnum}")

    return await _wwm_api_post(
        WWM_GET_PLAYER_COMBAT_PLAN_URL,
        {
            "uid": "",
            "pid": target_uuid,
            "hostnum": target_hostnum
        }
    )


async def get_club_hostnums(player_pid: str) -> Optional[Dict[str, Any]]:
    """Get club hostnum associations for a player"""
    logger.debug(f"Getting club hostnums for PID: {player_pid}")

    return await _wwm_api_post(
        WWM_CLUB_HOSTNUMS_URL,
        {
            "fields": ["club"],
            "hostnum2pids": {
                10595: [player_pid]
            },
            "uid": WWM_UID
        }
    )


async def get_bulk_players_info(pid_list: List[str], fields: Optional[List[str]] = None, hostnum: int = 10595) -> Optional[Dict[str, Any]]:
    """Bulk fetch multiple players info in one API call (single hostnum)."""
    if fields is None:
        fields = ["base"]

    logger.debug(f"Bulk fetching {len(pid_list)} players (single hostnum={hostnum})")

    return await _wwm_api_post(
        WWM_CLUB_HOSTNUMS_URL,
        {
            "fields": fields,
            "hostnum2pids": {
                hostnum: pid_list
            },
            "uid": WWM_UID
        }
    )


async def get_bulk_players_info_multi_hostnum(
    hostnum2pids: Dict[int, List[str]],
    fields: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Bulk fetch multiple players across different hostnums in one API call.

    Groups PIDs by their hostnum so the API can resolve all of them at once.
    Example: {10403: ["pid1", "pid2"], 10595: ["pid3"]}

    Args:
        hostnum2pids: Dict mapping hostnum -> list of PIDs on that hostnum.
        fields: List of field groups to fetch (default ["base"]).

    Returns:
        API response dict with 'result' keyed by PID, or None on failure.
    """
    if fields is None:
        fields = ["base"]

    total_pids = sum(len(pids) for pids in hostnum2pids.values())
    logger.debug(f"Bulk fetching {total_pids} players across {len(hostnum2pids)} hostnums")

    return await _wwm_api_post(
        WWM_CLUB_HOSTNUMS_URL,
        {
            "fields": fields,
            "hostnum2pids": hostnum2pids,
            "uid": WWM_UID
        }
    )


async def get_bulk_hoard_data(pid_list: List[str], hostnum: int = 10595) -> Optional[Dict[str, Any]]:
    """Bulk fetch hoard_profiteer data for multiple players in one API call.

    Uses WWM_REDIS_PLAYER_URL which returns full player data including the
    hoard_profiteer field (price change history, main_good, stuff_profit, etc.).

    Splits large PID lists into batches to avoid request timeouts on the
    remote endpoint, then merges results into a single dict keyed by PID.

    Returns raw API response dict keyed by PID, or None on failure.
    """
    if not pid_list:
        return None

    from settings import WWM_REDIS_PLAYER_URL

    CHUNK_SIZE = 50
    TIMEOUT = 30  # longer timeout for this slow endpoint

    # Split into batches
    batches = [pid_list[i:i+CHUNK_SIZE] for i in range(0, len(pid_list), CHUNK_SIZE)]
    logger.debug(f"Bulk fetching hoard data for {len(pid_list)} players in {len(batches)} batches (chunk size={CHUNK_SIZE}, timeout={TIMEOUT}s)")

    async def _fetch_batch(batch_pids: List[str]) -> Optional[Dict[str, Any]]:
        return await _wwm_api_post(
            WWM_REDIS_PLAYER_URL,
            {
                "fields": ["base", "hoard_profiteer", "club", "space_data"],
                "hostnum2pids": {
                    hostnum: batch_pids
                },
                "uid": ""
            },
            timeout=TIMEOUT,
            uid="",
            token=""
        )

    results = await run_concurrent(
        [_fetch_batch(batch) for batch in batches],
        max_concurrency=5,
        return_exceptions=True,
    )

    # Merge results from all batches
    merged: Dict[str, Any] = {}
    for result in results:
        if isinstance(result, Exception):
            logger.error(f"Bulk hoard batch failed: {result}")
            continue
        if result and isinstance(result, dict) and 'result' in result:
            merged.update(result['result'])

    if not merged:
        logger.warning("Bulk hoard fetch returned no data from any batch")
        return None

    logger.debug(f"Bulk hoard fetch merged {len(merged)} player entries across {len(batches)} batches")
    return {'code': 0, 'result': merged}

async def get_fashion_plan(player_pid: str, hostnum: int = 10403, uid: Optional[str] = None, token: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Get player fashion plan including cover image"""
    logger.debug(f"Getting fashion plan for PID: {player_pid} | hostnum: {hostnum}")

    final_uid = uid if uid else WWM_UID

    # Proper msgpack payload construction
    payload = {
        "uid": final_uid,
        "pid": player_pid,
        "hostnum": hostnum
    }

    packed = msgpack.packb(payload, use_bin_type=True)
    # Append required trailing 0xa3 byte that game client sends
    packed += b'\xa3'

    logger.debug(f"Fashion plan payload size: {len(packed)} bytes | hex: {packed.hex()}")

    return await _wwm_api_post(
        WWM_FASHION_PLAN_URL,
        {},
        uid=final_uid,
        token=token,
        raw_payload=packed
    )


async def get_fashion_score(player_pid: str, hostnum: int = 10403) -> Optional[Dict[str, Any]]:
    """Get player fashion score (elegance rating)"""
    logger.debug(f"Getting fashion score for PID: {player_pid} | hostnum: {hostnum}")

    return await _wwm_api_post(
        WWM_FASHION_SCORE_URL,
        {
            "uid": WWM_UID,
            "pid": player_pid,
            "hostnum": hostnum
        }
    )


async def get_film_plan(plan_id: str) -> Optional[Dict[str, Any]]:
    """Get exhibition/dance video plan details by plan_id"""
    logger.debug(f"Getting film plan for plan_id: {plan_id}")

    return await _wwm_api_post(
        WWM_FILM_PLAN_URL,
        {
            "plan_id": plan_id,
            "uid": WWM_UID,
        }
    )

async def get_teams_info(team_hostnum: int, team_id: str) -> Optional[Dict[str, Any]]:
    """Get team info including members pid, hostnum and oversea_tag"""
    logger.debug(f"Getting team info for team_id: {team_id} | hostnum: {team_hostnum}")

    return await _wwm_api_post(
        WWM_TEAMS_INFO_URL,
        {
            "hostnum2tids": {
                team_hostnum: [team_id]
            },
            "uid": WWM_UID,
            "fields": [
                "members",
                "base",
            ]
        }
    )


async def get_club_brief_info_batch(club_ids: List[str], hostnums: List[int]) -> Optional[List[Dict]]:
    """
    Fetch brief info for multiple clubs in batch (name, member count, apprentice count).
    Args:
        club_ids: List of club IDs
        hostnums: List of hostnums (same order as club_ids)
    Returns:
        List of dicts with base['name'], members['member_num'], members['apprentice_num'], club_id, etc.
    """
    logger.debug(f"Fetching brief info for {len(club_ids)} clubs in batch")

    payload = {
        "club_list": [{"club_id": cid, "hostnum": hnum} for cid, hnum in zip(club_ids, hostnums)],
        "uid": WWM_UID
    }

    response = await _wwm_api_post(WWM_CLUB_BRIEF_INFO_BATCH_URL, payload)

    if response and 'result' in response and 'data' in response['result']:
        data = response['result']['data']
        logger.debug(f"Received brief info for {len(data)} clubs")
        return data

    logger.warning("Failed to fetch club brief info batch")
    return None


async def get_club_by_number_id(club_number_id: int) -> Optional[Dict[str, Any]]:
    """
    Look up a club/guild directly by its numeric club number_id.
    Args:
        club_number_id: The numeric club/guild number_id
    Returns:
        Dict with 'base', 'members', 'club_id', 'hostnum' keys, or None if not found.
    """
    logger.debug(f"Looking up club by number_id: '{club_number_id}'")

    payload = {
        "number_id": club_number_id,
        "uid": WWM_UID,
        "group_number": 10001,
    }

    response = await _wwm_api_post(WWM_GET_CLUB_BY_NUMBER_ID_URL, payload)

    if response and 'result' in response and 'data' in response['result']:
        data = response['result']['data']
        logger.debug(f"Found club by number_id '{club_number_id}': {data.get('base', {}).get('name', 'Unknown')}")
        return data

    logger.warning(f"No club found for number_id: '{club_number_id}'")
    return None


async def get_club_by_name(club_name: str, limit: int = 5, start: int = 0) -> Optional[List[Dict]]:
    """
    Search for clubs/guilds by name.
    Args:
        club_name: Name of the club to search for
        limit: Number of results to return
        start: Pagination start index
    Returns:
        List of dicts with club_id and hostnum, or None if no results
    """
    logger.debug(f"Searching for clubs with name: '{club_name}' (limit: {limit}, start: {start})")

    payload = {
        "club_name": club_name,
        "limit": limit,
        "start": start,
        "uid": WWM_UID,
        "group_number": 10001
    }

    response = await _wwm_api_post(WWM_CLUB_BY_NAME_URL, payload)

    if response and 'result' in response and 'results' in response['result']:
        clubs = response['result']['results']
        logger.debug(f"Found {len(clubs)} clubs matching '{club_name}'")
        return clubs

    logger.debug(f"No clubs found matching '{club_name}'")
    return None


async def find_people_by_nickname(nickname: str, force_search: bool = False) -> Optional[Dict[str, Any]]:
    """
    Search for a player by their in-game nickname.
    Returns player info including 'id' (PID) and 'hostnum'.
    """
    logger.debug(f"Searching for player by nickname: '{nickname}'")

    if not WWM_FIND_PEOPLE_BY_NICKNAME_URL:
        logger.error("WWM_FIND_PEOPLE_BY_NICKNAME_URL is not configured")
        return None

    payload = {
        "nickname": nickname,
        "uid": WWM_UID,
        "force_search": force_search
    }

    response = await _wwm_api_post(WWM_FIND_PEOPLE_BY_NICKNAME_URL, payload)

    if response and 'result' in response:
        people_info = response['result']
        logger.debug(f"Found player by nickname: {people_info.get('id', 'unknown')}")
        return {
            'code': 0,
            'result': people_info
        }

    logger.warning(f"No player found for nickname: '{nickname}'")
    return response


async def fetch_player_data_by_pid(player_pid: str, uid: Optional[str] = None, token: Optional[str] = None, hostnum: int = 10595, fields: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """
    Fetch full player data directly by PID (player ID) from the Redis endpoint.
    This is used after resolving a player's PID via nickname lookup.
    """
    logger.debug(f"Fetching full player data for PID: {player_pid}")

    redis_data = await _wwm_api_post(
        WWM_CLUB_HOSTNUMS_URL,
        {
            "fields": fields if fields else DEFAULT_FIELDS,
            "hostnum2pids": {
                hostnum: [player_pid]
            },
            "uid": uid if uid else WWM_UID
        },
        uid=uid,
        token=token
    )

    if redis_data and redis_data.get('code') == 0 and isinstance(redis_data.get('result'), dict) and isinstance(redis_data['result'].get(player_pid), dict):
        full_player_data = redis_data['result'][player_pid]
        logger.debug("✅ Got full player data by PID")
        return {
            'code': 0,
            'result': full_player_data
        }

    logger.warning("Failed to fetch player data by PID")
    return None


async def get_club_chat(club_id: str, hostnum: int = 10103) -> Optional[Dict[str, Any]]:
    """Fetch latest club chat messages"""
    logger.debug(f"Fetching club chat for club_id: {club_id} (hostnum: {hostnum})")

    payload = {
        "club_id": club_id,
        "hostnum": hostnum,
        "field_info": {
            "chat": []
        },
        "uid": WWM_UID
    }

    return await _wwm_api_post(WWM_CLUB_CHAT_URL, payload)


async def get_full_player_and_club(number_id: str) -> Dict[str, Any]:
    """Complete player + guild lookup workflow"""
    print(f"\n🔍 Looking up player with number_id: {number_id}")

    # Step 1: Get player info
    # call with all available fields to get hostnum and club info in one go
    player_data = await get_player_info(number_id, fields=ALL_KNOWN_FIELDS)
    player = player_data.get('result', {}) if player_data else {}
    player_pid = player.get('id')

    print(f"\n✅ Found player: {player.get('name')}")
    print(f"✅ Player PID: {player_pid}")
    print("\n" + "="*60)

    club_data = None
    full_guild_data = None

    if player_pid:
        # Step 2: Get club info for player
        print(f"\n🏰 Getting club info for this player...")
        club_data = await get_club_hostnums(player_pid)

        print("\n" + "="*60)

        # Step 3: Get full guild data
        if club_data:
            result_data = club_data.get('result', {})
            club_player_data = result_data.get(player_pid, {})
            club_id = club_player_data.get('club', {}).get('club_id')

            if club_id:
                print(f"\n🏯 Getting full guild data for club_id: {club_id}")
                full_guild_data = await get_full_guild_info(club_id)

    # Combine all data
    combined_data = {
        "number_id": number_id,
        "player_data": player_data,
        "club_hostnum_data": club_data,
        "full_guild_data": full_guild_data
    }

    # Save to JSON file
    filename = f"data/{number_id}.json"
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(combined_data, f, indent=4, default=str, ensure_ascii=False)

    print(f"\n✅ All data combined and saved to: {filename}")

    return combined_data


# -----------------------------------------------------------------------------
# Concurrent API executor
# -----------------------------------------------------------------------------
async def run_concurrent(
    coros: list,
    max_concurrency: int = 10,
    return_exceptions: bool = True,
) -> list:
    """
    Run multiple async coroutines concurrently with a configurable concurrency
    cap (semaphore) to avoid overwhelming the remote API.

    All coroutines share the same ``aiohttp.ClientSession`` managed by
    ``get_session()``, so this is both safe and efficient.

    Args:
        coros:          List of coroutine objects (e.g. [foo(a), bar(b), …]).
        max_concurrency: Maximum number of in-flight requests (default 10).
        return_exceptions: If True, exceptions are returned as result items
                           instead of being raised. (default True)

    Returns:
        List of results in the same order as *coros*.  When
        ``return_exceptions=True``, failed positions hold an ``Exception``
        instance instead of a normal result.
    """
    if not coros:
        return []

    semaphore = asyncio.Semaphore(max_concurrency)

    async def _limited(coro):
        async with semaphore:
            return await coro

    tasks = [_limited(coro) for coro in coros]
    return await asyncio.gather(*tasks, return_exceptions=return_exceptions)


async def get_bulk_topics_likes(
    targets: List[Tuple[str, int]],
    max_concurrency: int = 10,
) -> Dict[str, int]:
    """
    Concurrently fetch topic likes (topic 129 – market likes) for multiple
    players in one batch.

    Each ``get_topics_likes`` call goes to a separate player hostnum, so the
    normal bulk endpoint cannot replace it – this function fires them all
    concurrently instead of one-by-one.

    Args:
        targets: List of (uuid / pid, hostnum) tuples.
        max_concurrency: Concurrency cap for the parallel requests.

    Returns:
        Dict mapping uuid (str) → ``n_likes`` (int).  Players whose requests
        fail or have no topic-129 data get 0.
    """
    if not targets:
        return {}

    logger.debug(f"Bulk topics likes: fetching for {len(targets)} targets")
    async def fetch_count(uuid, hostnum):
        try:
            result = await get_topics_likes(uuid, hostnum)
        except Exception as exc:
            # Keep only the error type, not the exception traceback or payload.
            logger.debug("Bulk topics likes: request failed (%s)", type(exc).__name__)
            return 0, 'failed'
        if result is None:
            return 0, 'timeout'
        if not isinstance(result, dict):
            return 0, 'failed'

        data = result.get('result')
        if data is None or data == {}:
            return 0, 'empty'
        topic = data.get(129, data.get('129')) if isinstance(data, dict) else None
        count = topic.get('n_likes', 0) if isinstance(topic, dict) else 0
        # Reject malformed counts instead of retaining arbitrary response data.
        return (count if isinstance(count, int) else 0), 'data'

    # Extract the count inside each request task so gather keeps only small
    # results while slower requests finish. The queue and cap stay the same.
    coros = [fetch_count(uuid, hostnum) for uuid, hostnum in targets]
    results = await run_concurrent(coros, max_concurrency=max_concurrency)
    logger.debug(f"Bulk topics likes: all {len(targets)} requests completed")
    likes: Dict[str, int] = {}
    _none_count = _empty_count = _data_count = 0
    for (uuid, _), result in zip(targets, results):
        # An individually cancelled request can still be returned by gather.
        n, kind = result if isinstance(result, tuple) else (0, 'failed')
        _none_count += kind == 'timeout'
        _empty_count += kind == 'empty'
        _data_count += kind == 'data'
        likes[uuid] = n
    logger.debug(f"Bulk topics likes: summary — {_data_count} with data, {_empty_count} empty, {_none_count} timeouts")
    return likes


async def get_bulk_guild_names(
    targets: List[Tuple[int, int]],
    max_concurrency: int = 10,
) -> Dict[Tuple[int, int], str]:
    """
    Concurrently resolve guild names for multiple (club_id, hostnum) pairs.

    Each pair fires ``get_full_guild_info`` with only the ``base`` field,
    minimising response size.  The results are returned as a dict keyed by
    the ``(club_id, hostnum)`` tuple.

    Args:
        targets: List of (club_id, hostnum) tuples.
        max_concurrency: Concurrency cap (default 10).

    Returns:
        Dict ``{(club_id, hostnum): "Guild Name"}``.  Failed lookups get
        the name ``"Unknown"``.
    """
    if not targets:
        return {}

    coros = [
        get_full_guild_info(cid, hostnum=hnum, fields={"base": []})
        for cid, hnum in targets
    ]
    results = await run_concurrent(coros, max_concurrency=max_concurrency)

    names: Dict[Tuple[int, int], str] = {}
    for (cid, hnum), result in zip(targets, results):
        name = "Unknown"
        if isinstance(result, dict) and 'result' in result:
            name = result['result'].get('base', {}).get('name', 'Unknown')
        names[(cid, hnum)] = name
    return names


async def get_school_chief_history(school_id: int, skip: int = 0, limit: int = 50) -> Optional[Dict[str, Any]]:
    """Fetch historical election results for a given sect/school.

    The API returns past election sessions. skip=0 is the most recent,
    skip=1 is one before that, etc.

    Args:
        school_id: The numeric school ID (e.g. 1, 2, 3, 4, 6, 11, 12).
        skip: How many sessions to skip (0 = most recent).
        limit: Max number of election sessions to return.

    Returns:
        API response dict with 'code' and 'result', or None on failure.
        result is a list of dicts, each with 'ts' (float timestamp) and 'chief' (dict).
    """
    from settings import WWM_SCHOOL_CHIEF_HISTORY_GET_URL
    url = WWM_SCHOOL_CHIEF_HISTORY_GET_URL
    payload = {
        "group_number": 10001,
        "uid": "",
        "limit": limit,
        "school": school_id,
        "skip": skip
    }
    logger.debug(f"Fetching school chief history: school_id={school_id}, skip={skip}, limit={limit}")
    return await _wwm_api_post(url, payload, uid="", token="")


async def get_sect_election_ranking(school_id: int, limit: int = 5) -> Optional[Dict[str, Any]]:
    """Fetch the top election candidates for a given sect/school.

    Args:
        school_id: The numeric school ID (e.g. 1, 2, 3, 4, 6, 11, 12).
        limit: How many top candidates to fetch (default 5).

    Returns:
        API response dict with 'code' and 'result', or None on failure.
    """
    rank_name = f"rank_chief_campaign_{school_id}"
    payload = {
        "fields": [],
        "pid": None,
        "hostnum": 10001,
        "start": 0,
        "uid": WWM_UID,
        "rank_name": rank_name,
        "end": limit  # exclusive end index
    }

    logger.debug(f"Fetching sect election ranking for school_id={school_id}, rank_name='{rank_name}'")

    # The rank endpoint appends rank_name to the base URL
    url = RANK_GET_RANKLIST_URL + rank_name
    return await _wwm_api_post(url, payload)


async def get_rank_list(rank_name: str, page: int = 1, pid: str = None,
                        *, native_wire_page: bool = False) -> Optional[Dict[str, Any]]:
    """Fetch a page of a leaderboard from the rank_get_ranklist endpoint.

    Args:
        rank_name: Full rank name, e.g. "rank_team10_dungeon_22",
            "rank_team_dungeon_22_st", or "rank_petbattle_3v3".
        page: 1-indexed page number (20 results per page).
        pid: Optional player PID to include in the response so the API
            can return that player's own entry in ``my_data``/``my_rank``.
        native_wire_page: Send the client's 0-indexed wire page, keeping
            the same bounds. Opt-in to preserve existing browsing behavior.

    Returns:
        API response dict with 'code' and 'result', or None on failure.
        The result contains: rank_list, my_data, my_rank, rank_total_len,
        start, end, page.
    """
    if page < 1:
        page = 1
    start = (page - 1) * 20
    end = start + 20
    payload = {
        "fields": ["base", "head"],
        "pid": pid or "",
        "hostnum": 10001,
        "fuzzy_info": {},
        "rank_name": rank_name,
        "page": page - 1 if native_wire_page else page,
        "params": {},
        "start": start,
        "end": end,
    }
    logger.debug(f"Fetching rank list: rank_name='{rank_name}', page={page} (start={start}, end={end})")
    url = RANK_GET_RANKLIST_URL + rank_name
    return await _wwm_api_post(url, payload)

async def resolve_player_identifier(identifier: str) -> tuple:
    """
    Resolve a player identifier (number ID or nickname) to PID and hostnum.
    Smart routing: if exactly 10 digits → number ID API, else → nickname API.
    Returns (pid, hostnum, player_data_dict) or (None, None, None).
    """
    identifier = (identifier or "").strip()
    if not identifier:
        return None, None, None
    numeric = identifier.isdigit() and len(identifier) == 10
    response = (await get_player_info(identifier, fields=["base"], force_search=True)
                if numeric else await find_people_by_nickname(identifier, force_search=True))
    if not isinstance(response, dict) or response.get("code") != 0:
        return None, None, None
    result = response.get("result")
    if not isinstance(result, dict) or not result.get("id"):
        return None, None, None
    try:
        hostnum = int(result.get("hostnum", 10595))
        if hostnum <= 0:
            return None, None, None
    except (ValueError, TypeError):
        return None, None, None
    return result["id"], hostnum, result


if __name__ == "__main__":
    # CONFIG: Just change this number_id to lookup any player
    TARGET_NUMBER_ID = "1028077590" # 4036668451 | 4033283420 | 1069034222 | 0013538244

    async def _main():
        try:
            combined_data = await get_full_player_and_club(TARGET_NUMBER_ID)
            print("\n✅ Done.")
        finally:
            await close_session()

    asyncio.run(_main())
