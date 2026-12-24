"""Brokerage & statutory charges calculator for India (Groww/NSE) and US (SEC/FINRA)."""

from dataclasses import dataclass
from typing import Dict, Any


@dataclass
class ChargeConfig:
    """Editable charge parameters aligned with NSE/Groww equity tariffs."""
    intraday_brokerage_pct: float = 0.001       # 0.10% or ₹20 max per executed order
    intraday_brokerage_cap: float = 20.0
    intraday_stt_sell_pct: float = 0.00025      # 0.025% on sell side
    intraday_stamp_buy_pct: float = 0.00003     # 0.003% on buy side

    delivery_brokerage_pct: float = 0.001       # 0.10% or ₹20 max per executed order
    delivery_brokerage_cap: float = 20.0
    delivery_stt_both_pct: float = 0.001        # 0.1% on buy and sell
    delivery_stamp_buy_pct: float = 0.00015     # 0.015% on buy side
    delivery_dp_sell_flat: float = 18.80        # ₹15.93 + 18% GST approx per scrip sell

    exchange_txn_pct: float = 0.0000297         # NSE 0.00297% each side
    sebi_pct: float = 0.000001                  # ₹10 per crore each side
    gst_pct: float = 0.18                       # 18% on (brokerage + exchange + SEBI)


@dataclass
class USChargeConfig:
    """Typical US retail stock trading fees ($0 commission + regulatory + conservative slippage)."""
    commission_per_order: float = 0.0
    sec_fee_sell_pct: float = 0.0000278         # ~$27.80 per $1M sold
    finra_taf_per_share: float = 0.000166       # $0.000166/share sold (capped at $8.30)
    finra_taf_cap: float = 8.30
    est_slippage_bps_side: float = 1.5          # 1.5 bps/side realistic spread estimate on liquid US equities


def calculate_charges(
    entry_price: float,
    exit_price: float,
    qty: int,
    direction: str = "LONG",
    product: str = "INTRADAY",
    market: str = "IN",
    cfg: ChargeConfig = ChargeConfig(),
    us_cfg: USChargeConfig = USChargeConfig(),
) -> Dict[str, Any]:
    """Compute exact round-trip fees and net P&L for IN or US."""
    qty = max(1, int(qty))
    direction = direction.upper()
    product = product.upper()
    mkt = (market or "IN").upper()

    buy_price = entry_price if direction == "LONG" else exit_price
    sell_price = exit_price if direction == "LONG" else entry_price
    buy_val = buy_price * qty
    sell_val = sell_price * qty
    turnover = buy_val + sell_val
    gross_pnl = (exit_price - entry_price) * qty if direction == "LONG" else (entry_price - exit_price) * qty

    if mkt == "US":
        comm = us_cfg.commission_per_order * 2.0
        sec_fee = sell_val * us_cfg.sec_fee_sell_pct
        taf = min(us_cfg.finra_taf_cap, qty * us_cfg.finra_taf_per_share)
        slippage = turnover * (us_cfg.est_slippage_bps_side / 10000.0)
        total = comm + sec_fee + taf + slippage
        net_pnl = gross_pnl - total
        breakeven_move = total / qty
        return {
            "gross_pnl": round(gross_pnl, 2),
            "total_charges": round(total, 2),
            "net_pnl": round(net_pnl, 2),
            "breakeven_move_per_share": round(breakeven_move, 3),
            "breakeven_pct": round((breakeven_move / max(entry_price, 0.01)) * 100.0, 3),
            "breakdown": {
                "commission": round(comm, 2),
                "sec_fee": round(sec_fee, 4),
                "finra_taf": round(taf, 4),
                "est_slippage": round(slippage, 2),
            },
            "product": product,
            "market": "US",
        }

    # India (NSE / Groww)
    if product == "DELIVERY":
        brk_buy = min(cfg.delivery_brokerage_cap, buy_val * cfg.delivery_brokerage_pct)
        brk_sell = min(cfg.delivery_brokerage_cap, sell_val * cfg.delivery_brokerage_pct)
        stt = turnover * cfg.delivery_stt_both_pct
        stamp = buy_val * cfg.delivery_stamp_buy_pct
        dp = cfg.delivery_dp_sell_flat
    else:
        brk_buy = min(cfg.intraday_brokerage_cap, buy_val * cfg.intraday_brokerage_pct)
        brk_sell = min(cfg.intraday_brokerage_cap, sell_val * cfg.intraday_brokerage_pct)
        stt = sell_val * cfg.intraday_stt_sell_pct
        stamp = buy_val * cfg.intraday_stamp_buy_pct
        dp = 0.0

    brokerage = brk_buy + brk_sell
    exchange = turnover * cfg.exchange_txn_pct
    sebi = turnover * cfg.sebi_pct
    gst = (brokerage + exchange + sebi) * cfg.gst_pct
    total = brokerage + stt + exchange + sebi + stamp + gst + dp

    net_pnl = gross_pnl - total
    breakeven_move = total / qty

    return {
        "gross_pnl": round(gross_pnl, 2),
        "total_charges": round(total, 2),
        "net_pnl": round(net_pnl, 2),
        "breakeven_move_per_share": round(breakeven_move, 2),
        "breakeven_pct": round((breakeven_move / max(entry_price, 0.01)) * 100.0, 3),
        "breakdown": {
            "brokerage": round(brokerage, 2),
            "stt": round(stt, 2),
            "exchange": round(exchange, 2),
            "sebi": round(sebi, 2),
            "stamp_duty": round(stamp, 2),
            "gst": round(gst, 2),
            "dp_charge": round(dp, 2),
        },
        "product": product,
        "market": "IN",
    }


def estimate_net_rr(
    entry: float,
    stop: float,
    target: float,
    qty: int,
    direction: str = "LONG",
    product: str = "INTRADAY",
    market: str = "IN",
) -> Dict[str, Any]:
    """Return risk, reward, and net risk:reward ratio after market fees."""
    win_calc = calculate_charges(entry, target, qty, direction, product, market=market)
    loss_calc = calculate_charges(entry, stop, qty, direction, product, market=market)
    net_reward = max(0.0, win_calc["net_pnl"])
    net_risk = abs(min(-0.5, loss_calc["net_pnl"]))
    return {
        "net_reward": round(net_reward, 2),
        "net_risk": round(net_risk, 2),
        "gross_rr": round(abs(target - entry) / max(abs(entry - stop), 0.01), 2),
        "net_rr": round(net_reward / max(net_risk, 0.5), 2),
        "est_charges_win": win_calc["total_charges"],
        "breakeven_pct": win_calc["breakeven_pct"],
    }
