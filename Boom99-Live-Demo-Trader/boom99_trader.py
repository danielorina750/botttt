"""EXECUTING Deriv DEMO-only Fall/P-U-T bot. Not a paper trader.

Requires a PAT and demo Options account. NEVER connects to real-money WS.
"""
import argparse
import asyncio
import csv
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from deriv_client import DerivError, authenticated_ws_url, list_demo_accounts, open_client
from strategy import Strategy, next_stake

load_dotenv()
LOG = logging.getLogger('trader')
LOG.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s | %(levelname)s | %(message)s')
for handler in (logging.StreamHandler(), logging.FileHandler('trader.log', encoding='utf-8')):
    handler.setFormatter(formatter)
    LOG.addHandler(handler)

TRADE_LOG = Path('executed_demo_trades.csv')


def record(row):
    fields = ['timestamp_utc', 'account_id', 'symbol', 'contract_id', 'stake_usd',
              'buy_price', 'profit_usd', 'status', 'next_stake_usd']
    new = not TRADE_LOG.exists() or TRADE_LOG.stat().st_size == 0
    with TRADE_LOG.open('a', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow(row)


def iso():
    return datetime.now(timezone.utc).isoformat()


def list_market_symbols(response):
    symbols = response.get('active_symbols', [])
    for s in symbols:
        label = str(s.get('underlying_symbol_name') or s.get('display_name') or '')
        code = str(s.get('underlying_symbol') or s.get('symbol') or '')
        if 'boom' in label.lower():
            print(f'{code:20s} {label}')
    return symbols


def extract_open_positions(portfolio):
    value = portfolio.get('portfolio', {})
    if isinstance(value, dict):
        return value.get('contracts') or []
    return value if isinstance(value, list) else []


async def trade(args):
    token = os.getenv('DERIV_TOKEN', '').strip()
    app_id = os.getenv('DERIV_APP_ID', '').strip()
    account = os.getenv('DERIV_ACCOUNT_ID', '').strip()
    if not token or not app_id:
        raise RuntimeError('Set DERIV_TOKEN and DERIV_APP_ID locally (see README).')
    if args.accounts:
        accounts = await list_demo_accounts(token, app_id)
        print(json.dumps(accounts, indent=2))
        return
    if not account:
        raise RuntimeError('Set DERIV_ACCOUNT_ID to your OPTIONS DEMO account ID.')

    url = await authenticated_ws_url(token, app_id, account)
    client = await open_client(url)
    stake = 4.0
    active_id = None
    active_stake = None
    trades = wins = losses = 0
    strategy = Strategy(cooldown_seconds=args.cooldown, pump_ticks=args.pump_ticks,
                        reversal_ticks=args.reversal_ticks)
    try:
        market = await client.request({'active_symbols': 'brief'})
        symbols = market.get('active_symbols', [])
        codes = {str(x.get('underlying_symbol') or x.get('symbol')) for x in symbols}
        if args.list_symbols:
            list_market_symbols(market)
            return
        if args.symbol not in codes:
            raise DerivError(f'{args.symbol} is not an active Deriv symbol. Use --list-symbols.')
        if args.currency != 'USD':
            raise DerivError('Only USD demo accounts are supported by this configuration.')

        # Safety: never start a new session if ANY contract is already open in the account.
        portfolio = await client.request({'portfolio': 1})
        if extract_open_positions(portfolio):
            raise DerivError('Your account has existing open contracts; close/settle them before starting.')
        await client.request({'ticks': args.symbol, 'subscribe': 1})
        LOG.info('EXECUTING DEMO trades enabled | %s | %s | 5 ticks PUT | 4/6 stakes', account, args.symbol)
        LOG.info('Press Ctrl+C to stop. No real-money account can be used by this program.')
        while True:
            msg = await client.events.get()
            typ = msg.get('msg_type')
            if typ in ('_disconnected', '_stream_error'):
                raise DerivError('Stream lost; bot stopped to avoid duplicate orders or missed settlements.')
            if typ == 'tick':
                tick = msg.get('tick', {})
                symbol = tick.get('symbol') or tick.get('underlying_symbol')
                if symbol != args.symbol:
                    continue
                price = float(tick['quote'])
                # No signals while a contract is open. EMA restarts after settlement.
                if active_id is not None:
                    continue
                outcome = strategy.tick(price)
                if outcome == 'pump':
                    LOG.info('Pump detected: wait %.0f seconds, then 3 downward ticks + EMA bearish', args.cooldown)
                elif outcome == 'signal':
                    LOG.info('SELL confirmed: quote requested for DEMO $%.2f', stake)
                    proposal = await client.request({
                        'proposal': 1,
                        'amount': stake,
                        'basis': 'stake',
                        'contract_type': 'PUT',
                        'currency': args.currency,
                        'duration': args.duration,
                        'duration_unit': 't',
                        'underlying_symbol': args.symbol,
                    })
                    prop = proposal.get('proposal') or {}
                    proposal_id = prop.get('id')
                    ask = float(prop.get('ask_price', 0))
                    if not proposal_id or ask <= 0:
                        raise DerivError(f'Proposal missing valid ID/ask: {str(prop)[:250]}')
                    if ask > stake + 0.02:
                        raise DerivError(f'Quote ${ask:.2f} exceeds stake ${stake:.2f}; halting')
                    # Buy is a genuine account operation; never retry if response is unknown.
                    try:
                        purchase = await client.request({'buy': str(proposal_id), 'price': round(stake + 0.02, 2)})
                    except Exception as exc:
                        raise DerivError('BUY status uncertain. Check Deriv transactions before restarting. '
                                         'No automatic retry was attempted.') from exc
                    bought = purchase.get('buy') or {}
                    active_id = bought.get('contract_id')
                    if active_id is None:
                        raise DerivError(f'Buy reply has no contract_id: {str(bought)[:300]}')
                    active_stake = stake
                    LOG.info('DEMO BUY EXECUTED: contract=%s stake=$%.2f buy_price=%s',
                             active_id, stake, bought.get('buy_price'))
                    # The server will stream until this contract expires.
                    status = await client.request({'proposal_open_contract': 1, 'contract_id': int(active_id), 'subscribe': 1})
                    await client.events.put(status)
            elif typ == 'proposal_open_contract':
                poc = msg.get('proposal_open_contract') or {}
                if active_id is None or str(poc.get('contract_id')) != str(active_id):
                    continue
                settled = bool(poc.get('is_sold')) or poc.get('status') in ('won', 'lost', 'sold')
                if not settled:
                    continue
                profit = float(poc.get('profit') or 0)
                status = str(poc.get('status') or ('won' if profit > 0 else 'lost')).upper()
                stake = next_stake(profit)
                trades += 1
                wins += int(profit > 0)
                losses += int(profit <= 0)
                record({'timestamp_utc': iso(), 'account_id': account, 'symbol': args.symbol,
                        'contract_id': active_id, 'stake_usd': active_stake,
                        'buy_price': poc.get('buy_price'), 'profit_usd': profit,
                        'status': status, 'next_stake_usd': stake})
                LOG.info('SETTLED %s | profit=%+.2f | next=$%.2f | trades=%d (W:%d L:%d)',
                         status, profit, stake, trades, wins, losses)
                subscription = msg.get('subscription', {}).get('id')
                if subscription:
                    try:
                        await client.request({'forget': subscription})
                    except DerivError as exc:
                        LOG.warning('Forget failed: %s', exc)
                active_id = None
                active_stake = None
                strategy.reset()  # discard ticks seen during contract
    finally:
        if active_id is not None:
            LOG.warning('Contract %s may still be open. Verify its status manually in Deriv.', active_id)
        await client.close()


def main():
    p = argparse.ArgumentParser(description='DERIV DEMO automatic trader (executes actual demo contracts)')
    p.add_argument('--symbol', default=os.getenv('DERIV_SYMBOL', ''), help='Exact active Boom symbol code')
    p.add_argument('--currency', default='USD')
    p.add_argument('--duration', type=int, default=5, help='Contract ticks (default: 5)')
    p.add_argument('--cooldown', type=float, default=30)
    p.add_argument('--pump-ticks', type=int, default=3)
    p.add_argument('--reversal-ticks', type=int, default=3)
    p.add_argument('--list-symbols', action='store_true')
    p.add_argument('--accounts', action='store_true', help='Discover your Options accounts (may include real; never trades them)')
    args = p.parse_args()
    if args.duration < 1 or args.pump_ticks < 2 or args.reversal_ticks < 1 or args.cooldown < 0:
        p.error('Invalid duration, pump-ticks, reversal-ticks, or cooldown')
    if not args.symbol and not args.accounts and not args.list_symbols:
        p.error('Specify --symbol SYMBOL or DERIV_SYMBOL. Find it via --list-symbols.')
    try:
        asyncio.run(trade(args))
    except KeyboardInterrupt:
        LOG.warning('Interrupted. Check Deriv for any still-open contracts.')
    except Exception as exc:
        LOG.error('Stopped safely: %s', exc)
        sys.exit(1)


if __name__ == '__main__':
    main()
