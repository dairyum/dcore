"""DCORE learning embeds and a rendered completion card."""
from io import BytesIO

import discord
from PIL import Image, ImageDraw

from tools.academy_content import MODULES, SCENARIOS
from tools.faucet_card_gen import ROOT, _font, _fit_font

COLOR = 0x53DFFF


def rank_name(points):
    return 'Academy Graduate' if points >= 840 else 'Threat Spotter' if points >= 600 else 'Chain Explorer' if points >= 300 else 'Crypto Rookie'


def progress_embed(progress, laboratory=False):
    completed = progress['scenarios'] if laboratory else progress['modules']
    bank = SCENARIOS if laboratory else MODULES
    embed = discord.Embed(title='🛡️ DCORE · Scam training' if laboratory else '🎓 DCORE · Crypto Academy', color=0xA78BFA if laboratory else COLOR,
        description='Practice spotting the warning signs. Every scenario is fictional and clearly marked as training.' if laboratory else 'Build your knowledge. Make safer decisions. Earn your graduation collectible.')
    cells = ''.join('▰' if entry['id'] in completed else '▱' for entry in bank)
    embed.add_field(name='Your learning route', value=f'{cells} **{len(completed)}/{len(bank)} completed**', inline=False)
    for index, entry in enumerate(bank):
        done = entry['id'] in completed
        locked = not laboratory and not {module['id'] for module in MODULES[:index]} <= set(progress['modules'])
        marker = '✅' if done else '🔒' if locked else '🔹'
        embed.add_field(name=f'{marker} {index + 1}. {entry["title"]}', value=entry['difficulty'] if laboratory else ('Completed · 100 Academy XP' if done else 'Read the lesson → pass its quiz'), inline=False)
    embed.add_field(name='Academy XP', value=f'**{progress["points"]}/840** · {rank_name(progress["points"])}', inline=False)
    embed.set_footer(text='DCORE · Learning XP has no token value · Certificate: 6 modules + 6 scenarios')
    return embed


def lesson_embed(module, number):
    embed = discord.Embed(title=f'{module["icon"]} Module {number} · {module["title"]}',
        description='\n\n'.join(f'**{i}.** {line}' for i, line in enumerate(module['lesson'], 1)), color=COLOR)
    embed.add_field(name='Put it into practice', value='Pass all 3 quiz questions to unlock the next module and earn **100 Academy XP**. Retakes are welcome; XP is awarded once.', inline=False)
    embed.set_footer(text='DCORE Crypto Academy · Education, not investment advice')
    return embed


def attempt_embed(store, attempt, feedback=None, new_points=0):
    content = store.content(attempt)
    questions = content['questions'] if attempt['kind'] == 'module' else content['steps']
    done = attempt['status'] != 'active'
    prefix = '🎓 Quiz' if attempt['kind'] == 'module' else '🛡️ TRAINING'
    embed = discord.Embed(title=f'{prefix} · {content["title"]}', color=COLOR if attempt['kind'] == 'module' else 0xA78BFA)
    if feedback:
        correct, explanation = feedback
        embed.add_field(name='✓ Good decision' if correct else '↺ Learning moment', value=explanation, inline=False)
    if done:
        passed = attempt['status'] == 'passed'
        embed.description = f'**{"Completed" if passed else "Try this again"} · {attempt["correct"]}/{len(questions)} correct**'
        embed.add_field(name='Your progress', value=f'**+{new_points} Academy XP**' if new_points else 'Already completed: no duplicate XP.' if passed else 'Review the explanations and retry. Pass every question to complete this activity.', inline=False)
        for index, selected in enumerate(attempt['answers']):
            if selected != questions[index]['answer'] and index != len(questions) - 1:
                embed.add_field(name=f'Review question {index + 1}', value=questions[index]['explanation'], inline=False)
    else:
        question = questions[attempt['index']]
        embed.description = question['prompt']
        embed.add_field(name=f'Question {attempt["index"] + 1}/{len(questions)}',
            value='\n'.join(f'**{chr(65 + i)}.** {option}' for i, option in enumerate(question['options'])), inline=False)
    embed.set_footer(text='DCORE · Fictional training · No secrets, transfers or wallet signatures requested' if attempt['kind'] == 'scenario' else 'DCORE · Personal quiz · Session expires after 15 minutes')
    return embed


def certificate_card(username, certificate):
    image = Image.new('RGBA', (1200, 650), '#080f25')
    draw = ImageDraw.Draw(image)
    for offset in range(0, 350, 28):
        draw.line((850 + offset, 0, 1200, 350 - offset), fill='#1d2951', width=2)
        draw.line((0, 430 + offset, 220 - offset // 3, 650), fill='#183c57', width=2)
    draw.rounded_rectangle((22, 22, 1178, 628), radius=22, outline='#8068ce', width=2)
    draw.line((55, 55, 170, 55), fill='#56e1ff', width=5)
    draw.text((56, 82), 'DCORE / CRYPTO ACADEMY', font=_font(24), fill='#9edaff')
    draw.text((56, 146), 'Certificate of completion', font=_font(53, True), fill='#f1f7ff')
    draw.text((59, 234), 'Awarded to', font=_font(23), fill='#a9b8d9')
    draw.text((56, 272), str(username)[:80], font=_fit_font(draw, str(username)[:80], 51, 850, True), fill='#6aeaff')
    draw.text((59, 353), '6 learning modules  /  6 phishing scenarios', font=_font(27), fill='#d3ddf3')
    draw.text((59, 404), '840 ACADEMY XP   •   ACADEMY GRADUATE', font=_font(23, True), fill='#e4c483')
    with Image.open(ROOT / 'assets/help/emojis/dcore_mascot.png') as mascot:
        mascot = mascot.convert('RGBA').resize((160, 160), Image.Resampling.LANCZOS)
        image.alpha_composite(mascot, (970, 260))
    draw.line((59, 475, 1138, 475), fill='#344165', width=2)
    draw.text((59, 506), certificate['certificate_id'], font=_font(22), fill='#c6bbf2')
    draw.text((59, 550), f'Course v{certificate["version"]}  |  Earned {certificate["earned_at"]:%Y-%m-%d} UTC', font=_font(20), fill='#a9b8d9')
    draw.text((59, 590), 'DCORE learning achievement • Not professional accreditation', font=_font(17), fill='#8294b8')
    output = BytesIO()
    image.convert('RGB').save(output, 'PNG', optimize=True)
    output.seek(0)
    return output
