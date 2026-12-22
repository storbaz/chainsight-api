CHAINS = {
    "bitcoin": {
        "name": "Bitcoin",
        "symbol": "BTC",
        "chain_id": "bitcoin",
        "explorer_api": "https://blockstream.info/api",
        "explorer_url": "https://blockstream.info",
        "rpc": "https://blockstream.info/api",
        "native_price_id": "bitcoin",
        "gas_api": "blockstream",
    },
    "ethereum": {
        "name": "Ethereum",
        "symbol": "ETH",
        "chain_id": 1,
        "explorer_api": "https://api.etherscan.io/v2/api",
        "explorer_url": "https://etherscan.io",
        "rpc": "https://eth.llamarpc.com",
        "native_price_id": "ethereum",
        "gas_api": "etherscan",
    },
    "solana": {
        "name": "Solana",
        "symbol": "SOL",
        "chain_id": "solana",
        "explorer_api": "https://public-api.solscan.io",
        "explorer_url": "https://solscan.io",
        "rpc": "https://api.mainnet-beta.solana.com",
        "native_price_id": "solana",
        "gas_api": "solana",
    },
    "bsc": {
        "name": "BNB Chain",
        "symbol": "BNB",
        "chain_id": 56,
        "goldrush_chain_id": "bsc-mainnet",
        "explorer_api": "https://api.etherscan.io/v2/api",
        "explorer_url": "https://bscscan.com",
        "rpc": "https://bsc-dataseed1.binance.org",
        "native_price_id": "binancecoin",
        "gas_api": "etherscan",
    },
    "polygon": {
        "name": "Polygon",
        "symbol": "MATIC",
        "chain_id": 137,
        "explorer_api": "https://api.etherscan.io/v2/api",
        "explorer_url": "https://polygonscan.com",
        "rpc": "https://polygon-bor-rpc.publicnode.com",
        "native_price_id": "matic-network",
        "gas_api": "etherscan",
    },
    "arbitrum": {
        "name": "Arbitrum",
        "symbol": "ETH",
        "chain_id": 42161,
        "explorer_api": "https://api.etherscan.io/v2/api",
        "blockscout_api": "https://arbitrum.blockscout.com/api",
        "explorer_url": "https://arbiscan.io",
        "rpc": "https://arb1.arbitrum.io/rpc",
        "native_price_id": "ethereum",
        "gas_api": "etherscan",
    },
    "base": {
        "name": "Base",
        "symbol": "ETH",
        "chain_id": 8453,
        "explorer_api": "https://api.etherscan.io/v2/api",
        "blockscout_api": "https://base.blockscout.com/api",
        "explorer_url": "https://basescan.org",
        "rpc": "https://mainnet.base.org",
        "native_price_id": "ethereum",
        "gas_api": "etherscan",
    },
    "optimism": {
        "name": "Optimism",
        "symbol": "ETH",
        "chain_id": 10,
        "explorer_api": "https://api.etherscan.io/v2/api",
        "explorer_url": "https://optimistic.etherscan.io",
        "rpc": "https://mainnet.optimism.io",
        "native_price_id": "ethereum",
        "gas_api": "etherscan",
    },
    "avalanche": {
        "name": "Avalanche",
        "symbol": "AVAX",
        "chain_id": 43114,
        "explorer_api": "https://api.etherscan.io/v2/api",
        "explorer_url": "https://snowtrace.io",
        "txlist_api": "https://api.routescan.io/v2/network/mainnet/evm/43114/etherscan/api",
        "rpc": "https://api.avax.network/ext/bc/C/rpc",
        "native_price_id": "avalanche-2",
        "gas_api": "etherscan",
    },
}


# Exchange wallets come from their published reserves, as collected by DefiLlama:
# https://github.com/DefiLlama/DefiLlama-Adapters (projects/<exchange>, helper/bitcoin-book)
# Exchanges rotate them, so a chain that goes quiet probably needs newer ones.
WHALE_ADDRESSES = {
    # The first BITCOIN_QUIET_WALLETS move rarely and are requested apart from the busy ones.
    "bitcoin": [
        {"address": "1Pzaqw98PeRfyHypfqyEgg5yycJRsENrE7", "label": "Binance"},
        {"address": "bc1q88zfnu6wjqqpxyaksmc3mcgakwaqt7z68tkw0jx87gdn25fhfkuqy23psm", "label": "OKX"},
        {"address": "bc1qa3phj5uhnuauk6r62cku6r6fl9rawqx4n6d690", "label": "Deribit"},
        {"address": "bc1qhp7n555hk5mxlp3pz0347nzah8gazwe7wp5fjj", "label": "Binance"},
        {"address": "bc1quhruqrghgcca950rvhtrg7cpd7u8k6svpzgzmrjy8xyukacl5lkq0r8l2d", "label": "OKX"},
        {"address": "1Kr6QSydW9bFQG1mXiPNNu6WpJGmUa9i1g", "label": "Bitfinex"},
        {"address": "1GrwDkr33gT6LuumniYjKEGjTLhsL5kmqC", "label": "Bybit"},
        {"address": "1G47mSr3oANXMafVrR8UC4pzV7FEAzo3r9", "label": "Gate.io"},
        {"address": "1FWQiwK27EnGXb6BiBMRLJvunJQZZPMcGd", "label": "Bitget"},
        {"address": "bc1qr4dl5wa7kl8yu792dceg9z5knl2gkn220lk7a9", "label": "Crypto.com"},
    ],
    "ethereum": [
        {"address": "0x00000000219ab540356cBB839Cbe05303d7705Fa", "label": "ETH 2.0 Deposit Contract"},
        {"address": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2", "label": "Wrapped ETH (WETH)"},
        {"address": "0x5a52e96bacdabb82fd05763e25335261b270efcb", "label": "Binance"},
        {"address": "0x98adef6f2ac8572ec48965509d69a8dd5e8bba9d", "label": "Binance"},
        {"address": "0x690c3eebf6ee237f00fc96f9766282f096c191cc", "label": "Binance"},
        {"address": "0x835678a611b28684005a5e2233695fb6cbbb0007", "label": "Binance"},
        {"address": "0xd3a22590f8243f8e83ac230d1842c9af0404c4a1", "label": "Binance"},
        {"address": "0xb0a27099582833c0cb8c7a0565759ff145113d64", "label": "OKX"},
        {"address": "0x92ea7496eba5f001d620005f88f3e8e686e3d4ea", "label": "OKX"},
    ],
    "bsc": [
        {"address": "0xF977814e90dA44bFA03b6295A0616a897441aceC", "label": "Binance Hot Wallet"},
        {"address": "0xBE0eB53F46cd790Cd13851d5EFf43D12404d33E8", "label": "Binance Cold Wallet"},
        {"address": "0x8894E0a0c962CB723c1ef8a1B6764b68f7a0e5d1", "label": "Binance Hot Wallet 2"},
        {"address": "0x1CB6b80bB8dA4c6B5253E64751E18E0a3895c43a", "label": "PancakeSwap Router"},
        {"address": "0x5Db4796189cA745d7ff0EdF3A96bD8980c79d4E9", "label": "Venus Protocol"},
        {"address": "0x0000000000000000000000000000000000001004", "label": "BSC Native Staking"},
    ],
    "polygon": [
        {"address": "0x5a52e96bacdabb82fd05763e25335261b270efcb", "label": "Binance"},
        {"address": "0x835678a611b28684005a5e2233695fb6cbbb0007", "label": "Binance"},
        {"address": "0x16fbc44a54fa40247aa5938140593c78888d5290", "label": "Binance"},
        {"address": "0x85b722aad2468e4794485df3bbbe1148aba070be", "label": "Binance"},
        {"address": "0x5a1e5b56aa33c056ed7bb93b88b1774a456f6694", "label": "Binance"},
        {"address": "0x9ac5637d295fea4f51e086c329d791cc157b1c84", "label": "KuCoin"},
        {"address": "0x343d752bb710c5575e417edb3f9fa06241a4749a", "label": "OKX"},
        {"address": "0x77134cbc06cb00b66f4c7e623d5fdbf6777635ec", "label": "Bitfinex"},
    ],
    "arbitrum": [
        {"address": "0xf17719d0a31afce4d88d57c83c4b2265f6a6b4cd", "label": "Binance"},
        {"address": "0x5a52e96bacdabb82fd05763e25335261b270efcb", "label": "Binance"},
        {"address": "0xf977814e90da44bfa03b6295a0616a897441acec", "label": "Binance"},
        {"address": "0xf28143f7b282e59bd5f979012982e7cb9d9b95b0", "label": "OKX"},
        {"address": "0xafee421482faea92292ed3ffe29371742542ad72", "label": "OKX"},
        {"address": "0x77134cbc06cb00b66f4c7e623d5fdbf6777635ec", "label": "Bitfinex"},
    ],
    "base": [
        {"address": "0x2626664c2603336E57B271c5C0b26F421741e481", "label": "Uniswap Router"},
        {"address": "0x3154Cf16ccdb4C6d922629664174b904d80F2C35", "label": "Base Portal Bridge"},
        {"address": "0xA9D1e08C7793af67e9d92fe308d5697FB81d3E43", "label": "Coinbase Prime"},
    ],
    "optimism": [
        {"address": "0x2502B2bB8F287082b6E323E73C30D1D3F58de575", "label": "Synthetix Staking"},
        {"address": "0xE592427A0AEce92De3Edee1F18E0157C05861564", "label": "Uniswap Router"},
    ],
    "avalanche": [
        {"address": "0x84e62e7a331f223798db92b14b4c1bb94987fd86", "label": "Binance"},
        {"address": "0x98adef6f2ac8572ec48965509d69a8dd5e8bba9d", "label": "Binance"},
        {"address": "0x611f7bf868a6212f871e89f7e44684045ddfb09d", "label": "OKX"},
        {"address": "0x846a268268e4b561763e042b0e8e237bccf734f3", "label": "OKX"},
        {"address": "0xb0a27099582833c0cb8c7a0565759ff145113d64", "label": "OKX"},
        {"address": "0xd170b23974c0ac399fe8cd6df5f491856f807245", "label": "OKX"},
    ],
    "solana": [
        {"address": "5tzFkiKscjHKsN2FzXoyFBfiDjQJt3GFZx8p3bHkxQBY", "label": "Binance Solana"},
        {"address": "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM", "label": "Coinbase Solana"},
    ],
}


BITCOIN_QUIET_WALLETS = 3

# Etherscan's free plan has no BNB Chain, Base or Optimism, and Solana comes without amounts.
ALERT_CHAINS = ["bitcoin", "ethereum", "polygon", "arbitrum", "avalanche"]


CHAIN_TOKEN_MAP = {
    "ethereum": {"usdt": "tether", "usdc": "usd-coin", "dai": "dai", "link": "chainlink", "uniswap": "uniswap", "aave": "aave", "lido": "lido-dao"},
    "bsc": {"usdt": "tether", "usdc": "usd-coin", "cake": "pancakeswap-token", "xvs": "venus", "btcb": "bitcoin-bep2"},
    "polygon": {"usdt": "tether", "usdc": "usd-coin", "quick": "quickswap", "aave": "aave"},
    "arbitrum": {"usdt": "tether", "usdc": "usd-coin", "gmx": "gmx", "pendle": "pendle"},
    "base": {"usdt": "tether", "usdc": "usd-coin", "aerodrome": "aerodrome-finance", "brett": "brett"},
    "optimism": {"usdt": "tether", "usdc": "usd-coin", "op": "optimism", "velo": "velodrome-finance"},
    "avalanche": {"usdt": "tether", "usdc": "usd-coin", "joe": "joe", "png": "pangolin"},
    "solana": {"usdt": "tether", "usdc": "usd-coin", "raydium": "raydium", "jup": "jupiter-exchange-solana", "bonk": "bonk"},
}
