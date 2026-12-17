"""Discord delivery for DCORE's mining workshop, with text fallbacks."""
import asyncio
from io import BytesIO
import logging

import discord

from tools.mine_card_gen import MINT, mining_animation

log = logging.getLogger(__name__)


async def send_workshop_art(ctx, embed, artwork, filename, *, description, **kwargs):
    if artwork is None:
        return await ctx.send(embed=embed, **kwargs)
    stream = BytesIO(artwork) if isinstance(artwork, bytes) else artwork
    attachment = discord.File(stream, filename=filename, description=description)
    embed.set_image(url=f'attachment://{filename}')
    try:
        return await ctx.send(embed=embed, file=attachment, **kwargs)
    except discord.HTTPException as exc:
        # Missing Attach Files or an upload rejection should still leave a usable panel.
        if not isinstance(exc, discord.Forbidden) and exc.status not in (400, 413):
            raise
        embed.set_image(url=None)
        return await ctx.send(embed=embed, **kwargs)
    finally:
        attachment.close()
        stream.close()


async def show_mining_rig(ctx, loadout, upgrades=None, decorations=()):
    embed = discord.Embed(title='DCORE · Rig online', color=int(MINT[1:], 16),
                          description='Your PC is mining a block.')
    embed.add_field(name='Installed hardware', value=loadout, inline=False)
    message = None
    try:
        artwork = await asyncio.to_thread(mining_animation, upgrades, decorations)
    except (OSError, ValueError):
        log.exception('Mining artwork unavailable')
        artwork = None
    try:
        message = await send_workshop_art(ctx, embed, artwork, 'dcore-rig-live.gif',
                                          description='Top-down DCORE mining room with the player’s installed hardware')
        if artwork is not None and embed.image.url:
            # Give Discord enough time to display one loop before replacing it.
            await asyncio.sleep(2.4)
    except discord.HTTPException:
        log.warning('Mining scene unavailable; continuing session', exc_info=True)
    return message


async def publish_mining_result(ctx, message, embeds, files, view):
    try:
        try:
            if message is not None:
                return await message.edit(embeds=embeds, attachments=files, view=view)
            return await ctx.send(embeds=embeds, files=files, view=view)
        except discord.HTTPException as exc:
            if not isinstance(exc, (discord.Forbidden, discord.NotFound)) and exc.status not in (400, 413):
                raise
            for embed in embeds:
                embed.set_image(url=None)
            if message is not None and not isinstance(exc, discord.NotFound):
                try:
                    return await message.edit(embeds=embeds, attachments=[], view=view)
                except (discord.Forbidden, discord.NotFound):
                    pass
            return await ctx.send(embeds=embeds, view=view)
    except discord.HTTPException:
        log.exception('Mining credited, but could not publish its receipt')
