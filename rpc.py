import os
# rpc.py — RPCs económicos y rápidos (18 MAR 2026)
RPCS = {
    "wax": {
        "deposit": [
            "https://wax.greymass.com",
            "https://api.waxsweden.org",
            "https://wax.eosrio.io"
        ],
        "withdraw": [
            "https://wax.greymass.com",
            "https://api.waxsweden.org",
            "https://wax.eosrio.io"
        ],
        # NFT specific endpoints
        "nft": [
            "https://wax.pink.gg/atomicassets/v1",
            "https://api.waxsweden.org/atomicassets/v1"
        ]
    },
    "polygon": {
        "web3": "https://polygon-rpc.com",
        "explorer": "https://polygonscan.com/tx/0x"
    },
    "base": {
        "web3": os.getenv("BASE_RPC_URL", "https://base-mainnet.g.alchemy.com/v2/") + os.getenv("ALCHEMY_BASE_KEY", ""),
        "explorer": "https://basescan.org/tx/"
    },
    "bnb": {
        "web3": "https://bsc-dataseed.binance.org/",
        "explorer": "https://bscscan.com/tx/"
    },
    "litecoin": {
        "rpc": "https://ltc.getblock.io/mainnet/",
        "api_key": "TU_GETBLOCK_KEY",
        "explorer": "https://blockchair.com/litecoin/transaction/"
    }
}
