"""Market overview, from period summaries to individual trades."""

from datetime import timedelta
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from dashboard.presentation import chart, facts, header, price, section, short_number


def compare_returns(q, symbol, peer, assets, grain, dates):
    """Rebase both coins at the same observed minute, even when coverage differs."""
    points = q(
        f"""WITH aligned AS (
        SELECT a.bar_ts,a.open AS a_open,a.close AS a_close,b.open AS b_open,b.close AS b_close
        FROM v_bar a JOIN v_bar b ON b.bar_ts=a.bar_ts
        WHERE a.symbol=? AND b.symbol=? AND a.bar_ts>=? AND a.bar_ts<?
              AND NOT a.is_empty AND NOT b.is_empty
    ) SELECT date_trunc('{grain}',bar_ts) AS bucket,min(bar_ts) AS first_minute,
             max(bar_ts)+INTERVAL '1 minute' AS end_time,count(*) AS observed,
             arg_min(a_open,bar_ts) AS a_open,arg_min(b_open,bar_ts) AS b_open,
             arg_max(a_close,bar_ts) AS a_close,arg_max(b_close,bar_ts) AS b_close
      FROM aligned GROUP BY 1 ORDER BY 1""",
        (symbol, peer, *dates),
    )
    if points.empty:
        st.info("There are no minutes with observed trades for both pairs in this period.")
        return
    times = [points.first_minute.iloc[0], *points.end_time]
    fig = go.Figure()
    for pair, col, color in [(symbol, "a", "#A3EEC6"), (peer, "b", "#FFBB83")]:
        growth = 100 * points[f"{col}_close"] / points[f"{col}_open"].iloc[0]
        fig.add_trace(
            go.Scatter(
                x=times,
                y=[100, *growth],
                name=assets[pair][0],
                mode="lines",
                line=dict(color=color, width=2.6),
                hovertemplate="%{y:.2f} index points<extra>%{fullData.name}</extra>",
            )
        )
    fig.add_hline(y=100, line_dash="dot", line_color="#76918F")
    fig.update_layout(hovermode="x unified")
    fig.update_yaxes(title_text="Starting value = 100")
    chart(fig, dark=True, height=290)
    first, last = points.iloc[0], points.iloc[-1]
    difference = 100 * (last.a_close / first.a_open - last.b_close / first.b_open)
    st.markdown(
        f"**{assets[symbol][0]} vs {assets[peer][0]}:** {difference:+.2f} percentage points in return "
        f"across {points.observed.sum():,} shared trading minutes."
    )


def show_overview(q, symbol, assets):
    base, quote = assets[symbol]
    months = q(
        """SELECT DISTINCT date_trunc('month', date)::DATE AS month
                  FROM v_bar WHERE symbol=? ORDER BY month""",
        (symbol,),
    ).month.dt.date.tolist()
    title, controls = st.columns([5, 1], vertical_alignment="center")
    with controls.popover("Date filters", width="stretch"):
        month = st.selectbox(
            "Month",
            [None, *months],
            format_func=lambda v: v.strftime("%b %Y") if v else "All months",
        )
        days = q(
            """SELECT DISTINCT date FROM v_bar WHERE symbol=? AND
                    (? IS NULL OR date_trunc('month', date)=?) ORDER BY date""",
            (symbol, month, month),
        ).date.dt.date.tolist()
        day = st.selectbox(
            "Day", [None, *days], format_func=lambda v: v.strftime("%d %b %Y") if v else "All days"
        )
        hour = (
            st.selectbox(
                "Hour (UTC)",
                [None, *range(24)],
                format_func=lambda v: f"{v:02d}:00" if v is not None else "All hours",
                disabled=day is None,
            )
            if day
            else None
        )
    if not days:
        st.info("No minute bars are available for this pair and period.")
        return
    start = pd.Timestamp(day or days[0])
    end = pd.Timestamp(day or days[-1]) + timedelta(days=1)
    grain = "hour" if day else "day"
    span = f"{start:%d %b %Y}" if day else f"{start:%d %b} – {days[-1]:%d %b %Y}"
    if hour is not None:
        start += timedelta(hours=hour)
        end = start + timedelta(hours=1)
        grain, span = "minute", f"{start:%d %b %Y · %H}:00–{end:%H}:00 UTC"
    dates = (start.to_pydatetime(), end.to_pydatetime())
    with title:
        header("Market Overview", f"{base} / {quote}  ·  Historical spot market", span)
    markets = q(
        """SELECT symbol, arg_min(open,bar_ts) AS first_price, arg_max(close,bar_ts) AS last_price,
                   max(high) AS high, min(low) AS low, sum(quote_volume) AS traded, sum(volume) AS quantity,
                   sum(trade_count) AS trades
                   FROM v_bar WHERE bar_ts>=? AND bar_ts<? GROUP BY symbol ORDER BY symbol""",
        dates,
    )
    row = markets[markets.symbol == symbol]
    if row.empty:
        st.info("No bars are available for this hour.")
        return
    row = row.iloc[0]
    change = row.last_price / row.first_price - 1
    comparable = markets[markets.symbol.map(lambda s: assets[s][1] == quote)].copy()
    comparable["return_pct"] = comparable.last_price / comparable.first_price - 1
    comparable = comparable.sort_values(["return_pct", "symbol"], ascending=[False, True])
    peers = [s for s in comparable.symbol if s != symbol]
    view = (
        st.segmented_control(
            "Chart view",
            ["Price & volume", "Compare returns"],
            default="Price & volume",
            label_visibility="collapsed",
        )
        if peers
        else "Price & volume"
    )
    peer = None
    if view == "Compare returns":
        default = "BTCUSDT" if "BTCUSDT" in peers else "ETHUSDT" if "ETHUSDT" in peers else peers[0]
        peer = st.selectbox("Compare with", peers, index=peers.index(default))

    data = q(
        f"""SELECT date_trunc('{grain}',bar_ts) AS ts, arg_min(open,bar_ts) AS open,
                 max(high) AS high, min(low) AS low, arg_max(close,bar_ts) AS close, sum(volume) AS volume
                 FROM v_bar WHERE symbol=? AND bar_ts>=? AND bar_ts<? GROUP BY 1 ORDER BY 1""",
        (symbol, *dates),
    )
    main, side = st.columns([2.15, 1], gap="medium")
    with main.container(key="price-panel"):
        resolution = {"day": "Daily", "hour": "Hourly", "minute": "1 minute"}[grain]
        st.html(
            f'<div class="ql-price-head"><h2>{escape(base)} closing price</h2><span>{resolution} · UTC</span></div>'
            f'<div class="ql-quote"><strong>{price(row.last_price)}</strong><small>{escape(quote)}</small>'
            f'<span class="{"gain" if change >= 0 else "loss"}">{change:+.2%} from {price(row.first_price)} at open</span></div>'
        )
        if peer:
            compare_returns(q, symbol, peer, assets, grain, dates)
        else:
            fig = make_subplots(
                rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.07, row_heights=[0.77, 0.23]
            )
            if grain == "minute":
                fig.add_trace(
                    go.Candlestick(
                        x=data.ts,
                        open=data.open,
                        high=data.high,
                        low=data.low,
                        close=data.close,
                        name="Price",
                        increasing_line_color="#9EE7BA",
                        decreasing_line_color="#FFAA87",
                    ),
                    row=1,
                    col=1,
                )
            else:
                fig.add_trace(
                    go.Scatter(
                        x=data.ts,
                        y=data.close,
                        mode="lines" if len(data) > 1 else "markers",
                        name=f"Close ({quote})",
                        line=dict(color="#ADFED2", width=2.7),
                        hovertemplate="%{y:,.4f}<extra>Close</extra>",
                    ),
                    row=1,
                    col=1,
                )
            fig.add_trace(
                go.Bar(x=data.ts, y=data.volume, marker_color="#769A99", name=f"Volume ({base})"),
                row=2,
                col=1,
            )
            fig.update_layout(
                showlegend=False, hovermode="x unified", xaxis_rangeslider_visible=False
            )
            fig.update_yaxes(title_text=quote, row=1, col=1)
            fig.update_yaxes(title_text=base, nticks=2, row=2, col=1)
            chart(fig, dark=True, height=275)
    with side.container(border=True):
        section("Return ranking", f"Pairs quoted in {quote}")
        rows = []
        for item in comparable.itertuples(index=False):
            ret = item.last_price / item.first_price - 1
            tone = "ql-up" if ret >= 0 else "ql-down"
            rows.append(
                f'<tr aria-current="{str(item.symbol == symbol).lower()}">'
                f"<td>{escape(assets[item.symbol][0])}</td><td>{price(item.last_price)}</td>"
                f'<td class="{tone}">{ret:+.2%}</td></tr>'
            )
        st.html(
            '<table class="ql-watch"><thead><tr><th>Asset</th><th>Close</th><th>Return</th></tr>'
            "</thead><tbody>" + "".join(rows) + "</tbody></table>"
        )
        total = comparable.traded.sum()
        if total > 0:
            st.caption(
                f"{base} accounted for {row.traded / total:.1%} of traded value across these "
                f"{len(comparable)} pairs in the selected period."
            )
    draw = q(
        """WITH levels AS (
        SELECT bar_ts,close,count(*) OVER () AS observations,max(close) OVER history AS peak,
               arg_max(bar_ts,close) OVER history AS peak_at
        FROM v_bar WHERE symbol=? AND bar_ts>=? AND bar_ts<? AND NOT is_empty
        WINDOW history AS (ORDER BY bar_ts ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
    ) SELECT bar_ts,peak_at,observations,close/peak-1 AS decline FROM levels
      ORDER BY decline,bar_ts LIMIT 1""",
        (symbol, *dates),
    )
    decline_text, decline_note = "—", "Requires at least two observed minute closes."
    if not draw.empty and draw.observations.iloc[0] >= 2:
        d = draw.iloc[0]
        decline_text = f"{d.decline:.2%}"
        decline_note = (
            f"From {d.peak_at:%d %b %H:%M} to {d.bar_ts:%d %b %H:%M} UTC, between minute closes."
            if d.decline < 0
            else "Minute closes never fell below a previous close."
        )
    facts(
        [
            (
                f"Traded value · {quote}",
                short_number(row.traded),
                f"{int(row.trades):,} aggregate-trade records.",
            ),
            (
                f"Volume-weighted price · {quote}",
                price(row.traded / row.quantity) if row.quantity else "—",
                f"Observed price range {price(row.low)} – {price(row.high)} {quote}.",
            ),
            ("Largest peak-to-trough decline", decline_text, decline_note),
        ]
    )
    if grain == "minute":
        with st.container(border=True):
            section("Individual trades", "UTC")
            minute = st.selectbox(
                "Minute", data.ts.tolist(), format_func=lambda v: v.strftime("%H:%M")
            )
            trades = q(
                """SELECT f.event_ts, f.trade_id, f.price, f.qty, f.signed_qty FROM fact_trade f
                          JOIN dim_symbol s USING(symbol_key) WHERE s.symbol=? AND f.event_ts>=?
                          AND f.event_ts<? ORDER BY f.trade_id""",
                (symbol, minute.to_pydatetime(), (minute + timedelta(minutes=1)).to_pydatetime()),
            )
            st.dataframe(trades, hide_index=True, width="stretch")
    else:
        with st.expander(f"Explore {resolution.lower()} prices and volume"):
            st.dataframe(data, hide_index=True, width="stretch")
