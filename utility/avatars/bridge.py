"""Small allowlist behind the bot's existing authenticated loopback listener."""
from aiohttp import web
from . import service
from .pack import recipe


async def handle(body):
    app=service.runtime
    if not app or not isinstance(body,dict):
        raise web.HTTPConflict()
    action=body.get('action')
    if action=='status':
        return web.json_response(app.status())
    if action=='warm':
        app.schedule_warm()
    elif action=='clean':
        await app.flush(unused=True)
    elif action in ('build','regenerate'):
        try:
            key,spec=recipe(app.pack,**body['spec'])
        except (TypeError,ValueError,KeyError):
            raise web.HTTPBadRequest() from None
        if not app.folder:
            raise web.HTTPConflict()
        data=await app.request(key,spec,force=action=='regenerate')
        if not data and key not in app.pending:
            raise web.HTTPConflict()
        return web.json_response(dict(key=key,pending=not data,cached=bool(data)))
    else:
        key=body.get('key')
        row=app.cache.rows.get(key)
        if not row:
            raise web.HTTPNotFound()
        if action in ('pin','unpin'):
            row['pin']=action=='pin'
            app.cache.dirty=True
            await app.flush()
        elif action=='check':
            return web.json_response(dict(pending=key in app.pending,failed=key in app.failed))
        elif action=='image' and key not in app.pending:
            data=await app.get(key)
            if not data:
                raise web.HTTPNotFound()
            return web.Response(body=data,content_type='image/webp')
        else:
            raise web.HTTPBadRequest()
    return web.json_response(dict(ok=True))
