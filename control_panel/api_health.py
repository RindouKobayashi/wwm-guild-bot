"""Bounded passive health, independent of the viewing range."""
import time

WINDOW = 300
MAX_SAMPLES = 200

def recent_api_health(db, now=None):
    now = time.time() if now is None else now
    rows = db.execute(
        "SELECT time,outcome,timeouts FROM event_meta WHERE kind='request' "
        "AND time>=? AND time<=? AND source NOT IN ('activity','api_tools_custom') "
        "ORDER BY time DESC,seq DESC LIMIT ?",
        (now-WINDOW,now,MAX_SAMPLES),
    ).fetchall()
    successes = [at for at, outcome, _ in rows if outcome == 'success']
    errors = [at for at, outcome, _ in rows if outcome == 'error']
    timeouts = sum(bool(timeout) for _, outcome, timeout in rows if outcome == 'error')
    streak = 0
    for _, outcome, _ in rows:
        if outcome != 'error':
            break
        streak += 1
    recovered = 0
    for _, outcome, _ in rows:
        if outcome != 'success':
            break
        recovered += 1
    sustained = len(errors) >= 3 and len(errors)*5 >= len(successes)+len(errors)
    if streak >= 3 or (sustained and recovered < 3):
        state, message = 'Degraded', 'Recent WWM API requests are repeatedly failing.'
        if timeouts:
            message += f' {timeouts} of the sampled failures involved a timeout.'
    elif successes and (not errors or recovered):
        state, message = 'Healthy', 'Recent WWM API requests are succeeding.'
    elif errors:
        state, message = 'Unknown', 'Recent WWM API errors; not enough successful requests to confirm recovery.'
    else:
        state, message = 'Unknown', 'No recent verified WWM API activity.'
    return dict(state=state,message=message,recent_errors=len(errors),recent_successes=len(successes),
                recent_timeouts=timeouts,last_error_at=errors[0] if errors else None,
                last_success_at=successes[0] if successes else None,window_seconds=WINDOW,
                as_of=now,sample_limit=MAX_SAMPLES)
