"""Cosmetic milestones for the DCORE mining room."""
from dataclasses import dataclass

BLUEPRINT_DAYS_FIELD = 'mine_blueprint_days'
RARE_COUNT_FIELD = 'mine_rare_blocks'
LAST_RARE_FIELD = 'mine_last_rare_at'
TROPHY = 'rare-trophy'


@dataclass(frozen=True)
class Decoration:
    name: str
    category: str
    metric: str
    target: int
    artwork: str
    size: tuple[int, int]
    positions: tuple[tuple[int, int], ...]

    @property
    def unit(self):
        if self.is_blueprint:
            return 'different mining days'
        return 'consecutive days' if self.metric == 'streak' else 'blocks'

    @property
    def is_blueprint(self):
        return self.metric == 'days'


DECORATIONS = {
    'starlight': Decoration('Starlight', 'Poster', 'streak', 7, 'starlight-poster.png',
                            (44, 44), ((781, 55),)),
    'aurora': Decoration('Aurora', 'Lights', 'blocks', 25, 'aurora-lamp.png',
                         (111, 33), ((251, 33), (945, 33))),
    'foundry': Decoration('Foundry', 'Workbench', 'blocks', 100, 'foundry-desk.png',
                          (455, 134), ((600, 153),)),
    'circuit': Decoration('Circuit', 'Rug', 'days', 3, 'circuit-rug.png',
                          (300, 42), ((600, 529),)),
    'ion': Decoration('Ion', 'Lamp', 'days', 5, 'ion-lamp.png',
                      (67, 71), ((459, 111),)),
    'byte': Decoration('Byte', 'Figure', 'days', 7, 'byte-figure.png',
                       (44, 48), ((734, 124),)),
}
ROOM_OBJECTS = {
    **{key: (item.artwork, item.size, item.positions) for key, item in DECORATIONS.items()},
    TROPHY: ('rare-trophy.png', (86, 90), ((949, 222),)),
}
MAX_BLUEPRINT_DAYS = max(item.target for item in DECORATIONS.values() if item.is_blueprint)


def decoration_progress(record, wallet=None):
    wallet = wallet or {}
    return {
        'streak': max(record.get('best_streak', 0), record.get('streak', 0)),
        'blocks': max(record.get('total_blocks', 0), wallet.get('mining_points', 0)),
        'days': len(set(wallet.get(BLUEPRINT_DAYS_FIELD, []))),
        'rare_blocks': wallet.get(RARE_COUNT_FIELD, 0),
        'last_rare_at': wallet.get(LAST_RARE_FIELD),
    }


def workshop_credit_fields(wallet_snapshot, credited_at, lucky):
    """Store milestones with the same update that credits the mining reward."""
    update = {}
    if len(wallet_snapshot.get(BLUEPRINT_DAYS_FIELD, [])) < MAX_BLUEPRINT_DAYS:
        update['$addToSet'] = {BLUEPRINT_DAYS_FIELD: credited_at.date().isoformat()}
    if lucky:
        update['$inc'] = {RARE_COUNT_FIELD: 1}
        update['$max'] = {LAST_RARE_FIELD: int(credited_at.timestamp())}
    return update


def unlocked_decorations(progress):
    return {key for key, item in DECORATIONS.items() if progress[item.metric] >= item.target}


def owned_decorations(record, unlocked):
    crafted = record.get('room_crafted') or {}
    return {key for key in unlocked if not DECORATIONS[key].is_blueprint or crafted.get(key)}


def equipped_decorations(record, progress):
    flags = record.get('room_decor') or {}
    owned = owned_decorations(record, unlocked_decorations(progress))
    return tuple(key for key in DECORATIONS if flags.get(key) and key in owned)


def room_decorations(record, progress):
    decor = equipped_decorations(record, progress)
    return (*decor, TROPHY) if progress['rare_blocks'] else decor
