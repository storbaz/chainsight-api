# ChainSight MCP server

Crypto market, DeFi and on-chain data for AI assistants, through 11 read-only tools. It runs as a remote server: there is nothing to install and no API key to set up.

**Server URL:** `https://chainsight-mcp.onrender.com/mcp` (Streamable HTTP)

## Connect

Claude Code:

```bash
claude mcp add --transport http chainsight https://chainsight-mcp.onrender.com/mcp
```

VS Code, in `.vscode/mcp.json`:

```json
{
  "servers": {
    "chainsight": {
      "type": "http",
      "url": "https://chainsight-mcp.onrender.com/mcp"
    }
  }
}
```

Any other client that supports remote MCP servers over Streamable HTTP can use the same URL.

## Tools

| Tool | What it returns |
|---|---|
| `get_top_coins` | Top coins by market cap, with price and changes |
| `get_coin_detail` | Price, supply and all-time high of one coin |
| `search_coins` | Coins that match a name or symbol |
| `get_global_market` | Total market cap, volume and dominance |
| `get_fear_greed_index` | Current Fear & Greed Index, from 0 to 100 |
| `get_fear_greed_history` | Daily index values, up to 365 days |
| `get_defi_protocols` | DeFi protocols ranked by total value locked |
| `get_defi_yields` | Largest yield pools, with APY and TVL |
| `get_stablecoins` | Stablecoins by circulating supply and chain |
| `get_whale_transactions` | Recent large transfers of major exchange wallets on Ethereum, Bitcoin, Polygon, Arbitrum and Avalanche |
| `get_gas_estimate` | Low, average and fast gas prices on 8 chains |

## Try asking

- "How has the Fear & Greed Index changed in the last 30 days?"
- "Which are the five largest DeFi pools on Arbitrum, and what do they pay?"
- "Were there any transfers over 1,000 ETH from exchange wallets recently?"

## Good to know

- The first call can take up to a minute if the server has been idle.
- Every tool only reads data. None of them can trade, sign or move funds.
- Data comes from third parties and can be delayed or wrong. It is not financial advice.

## Run it yourself

```bash
pip install -r requirements.txt
python server_http.py
```

It listens on port 8001. Set `CHAINSIGHT_BASE_URL` to use your own copy of the API.

## Need the REST API?

The same data, plus price alerts and token security checks, is available as a [REST API on RapidAPI](https://rapidapi.com/storbaz/api/chainsight).
