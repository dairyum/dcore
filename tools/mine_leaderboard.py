"""Discord leaderboard cards using the NFT gallery artwork."""
import asyncio
from io import BytesIO
import logging

import discord
from PIL import Image, ImageDraw

from tools.nft_gallery import GALLERY_COLOR, ORANGE, WIDTH, background, brand_mark, label
from tools.pagination import PaginatedEmbedView

log = logging.getLogger(__name__)
MEDALS = {1: '#ffc784', 2: '#d4d7dd', 3: '#eaa57c'}


def draw_leaderboard(rows, caption, page, pages, miner_count, network_height):
    height = 280 + 69 * len(rows)
    image = background(height).copy()
    panel = Image.new('RGBA', image.size)
    d = ImageDraw.Draw(panel)
    d.rounded_rectangle((35, 145, WIDTH - 35, height - 68), 26,
                        fill=(17, 18, 20, 236), outline=(79, 77, 73, 255), width=2)
    image.paste(panel, mask=panel.getchannel('A'))
    brand_mark(image, 46, 35, 66)
    d = ImageDraw.Draw(image)
    label(d, 132, 55, 'Mining leaderboard', 53, 770)
    label(d, 135, 108, caption, 32, 720, '#e0d6ca')
    label(d, 1024, 108, f'{page + 1} / {pages}', 32, 175, ORANGE, anchor='rm')
    for x, name in ((61, 'POS.'), (182, 'MINER'), (641, 'BLOCKS'), (832, 'LEVEL / RANK')):
        label(d, x, 183, name, 29, 175, '#bdbdc0')
    for i, (position, name, blocks, level, rank) in enumerate(rows):
        top = 211 + i * 69
        y = top + 34
        medal = MEDALS.get(position)
        if i % 2 == 0 or medal:
            d.rounded_rectangle((52, top + 3, WIDTH - 52, top + 65), 12,
                                fill='#28221e' if medal else '#202123')
        if medal:
            d.rounded_rectangle((53, top + 13, 58, top + 55), 2, fill=medal)
        label(d, 70, y, f'{position:02}', 38, 94, medal or '#c2c3c7')
        label(d, 182, y, name, 40, 440)
        label(d, 641, y, f'{blocks:,}', 40, 172, medal or '#f6f6f5')
        label(d, 832, y - 11, f'Lv. {level}', 31, 180)
        label(d, 832, y + 17, rank, 27, 180, '#bdbdc0')
    label(d, 52, height - 34, f'{miner_count:,} ranked miners', 29, 420, '#e0d6ca')
    label(d, 1026, height - 34, f'Network height  #{network_height:,}', 29, 505, '#e0d6ca', anchor='rm')
    output = BytesIO()
    image.save(output, format='JPEG', quality=90, optimize=True)
    output.seek(0)
    return output


async def leaderboard_page(rows, caption, page, pages, miner_count, network_height):
    embed = discord.Embed(title='Mining leaderboard', description=caption, color=GALLERY_COLOR)
    embed.set_footer(text=f'Page {page + 1}/{pages} · {miner_count:,} ranked miners · Network height #{network_height:,}')
    lines = [
        f'**{position}.** {discord.utils.escape_markdown(name[:100])} · **{blocks:,} blocks** · Lv. {level} ({rank})'
        for position, name, blocks, level, rank in rows
    ]
    try:
        art = await asyncio.to_thread(draw_leaderboard, rows, caption, page, pages, miner_count, network_height)
    except Exception:
        log.exception('Could not render mining leaderboard')
        art = None
    alt = '\n'.join(f'{p}. {n[:44]} · {b:,} blocks · Lv. {l} ({r})' for p, n, b, l, r in rows)
    return embed, art, alt[:1024], '\n'.join(lines)


async def send_leaderboard(send, payload, view):
    embed, art, alt, standings = payload
    if art is None:
        embed.description += '\n\n' + standings
        return await send(embed=embed, view=view)
    file = discord.File(art, filename='mining-leaderboard.jpg', description=alt)
    embed.set_image(url='attachment://mining-leaderboard.jpg')
    try:
        return await send(embed=embed, view=view, file=file)
    except discord.HTTPException as exc:
        if not isinstance(exc, discord.Forbidden) and exc.status not in (400, 413):
            raise
        embed.set_image(url=None)
        embed.description += '\n\n' + standings
        return await send(embed=embed, view=view)
    finally:
        file.close()
        art.close()


class MiningLeaderboardView(PaginatedEmbedView):
    def __init__(self, author, page_fn, total_pages):
        super().__init__(author, page_fn, total_pages)
        self.page_lock = asyncio.Lock()

    async def _render(self, interaction, page):
        await interaction.response.defer()
        async with self.page_lock:
            payload = await self.page_fn(page)
            previous = self.page
            self.page = page
            self._update_buttons()

            async def edit(*, file=None, **kwargs):
                return await interaction.edit_original_response(attachments=[file] if file else [], **kwargs)

            try:
                await send_leaderboard(edit, payload, self)
            except discord.HTTPException:
                self.page = previous
                self._update_buttons()
                log.warning('Could not update mining leaderboard page', exc_info=True)
