# cogs/deposit_handlers/__init__.py
from .base import BaseDeposit
from .wax import WaxDeposit
from .bnb import BnbDeposit
from .polygon import PolygonDeposit
from .banano import BananoDeposit
from .nano import NanoDeposit
from .xrp import XrpDeposit
from .stellar import StellarDeposit
from .solana import SolanaDeposit
from .arbitrum import ArbitrumDeposit
from .optimism import OptimismDeposit
from .avalanche import AvalancheDeposit
from .sonic import SonicDeposit
from .lightning import LightningDeposit
from .tron import TronDeposit
from .ton import TonDeposit
from .doge import DogeDeposit

__all__ = [
    'BaseDeposit', 'WaxDeposit', 'BnbDeposit', 'PolygonDeposit', 'BananoDeposit', 'NanoDeposit',
    'XrpDeposit', 'StellarDeposit', 'SolanaDeposit',
    'ArbitrumDeposit', 'OptimismDeposit', 'AvalancheDeposit', 'SonicDeposit',
    'LightningDeposit', 'TronDeposit', 'TonDeposit', 'DogeDeposit',
]
