"""Shared typography, chart treatment and display formatting."""

from html import escape
from pathlib import Path

import plotly.express as px
import streamlit as st

COLORS = ["#08785F", "#CE7938", "#566BA3", "#975676", "#348A9C", "#7D7839"]
px.defaults.color_discrete_sequence = COLORS


def apply_style():
    css = Path(__file__).with_name("style.css").read_text(encoding="utf-8")
    st.html(f"<style>{css}</style>")
    st.sidebar.html(
        '<div class="ql-brand"><span class="ql-mark" aria-hidden="true"><i></i><i></i><i></i></span>QuantLake</div>'
    )


def header(title, scope, description):
    st.html(
        f'<div class="ql-header"><div class="ql-meta"><i></i>{escape(scope)}</div>'
        f"<h1>{escape(title)}</h1><p>{escape(description)}</p></div>"
    )


def section(title, note=""):
    st.html(f'<div class="ql-section"><h2>{escape(title)}</h2><small>{escape(note)}</small></div>')


def finding(question, answer, explanation, value, label):
    """Keep the measurement, its meaning and its scope together."""
    st.html(
        f'<article class="ql-finding"><div><div class="ql-overline">{escape(question)}</div>'
        f"<h2>{escape(answer)}</h2><p>{escape(explanation)}</p></div>"
        f'<div class="ql-finding-value"><strong>{escape(value)}</strong>'
        f"<span>{escape(label)}</span></div></article>"
    )


def facts(items):
    st.html(
        '<div class="ql-facts">'
        + "".join(
            f"<div><span>{escape(label)}</span><strong>{escape(value)}</strong><small>{escape(note)}</small></div>"
            for label, value, note in items
        )
        + "</div>"
    )


def chart(fig, *, dark=False, height=350):
    bg = "#10282B" if dark else "#ffffff"
    ink = "#DBEBE7" if dark else "#405757"
    grid = "#294448" if dark else "#E1E8E7"
    fig.update_layout(
        template="plotly_white",
        paper_bgcolor=bg,
        plot_bgcolor=bg,
        colorway=COLORS,
        height=height,
        margin=dict(l=10, r=14, b=20, t=48 if fig.layout.title.text else 14),
        font=dict(family="Inter, Segoe UI, sans-serif", color=ink, size=12),
        title_font=dict(size=17, color=ink),
        legend=dict(orientation="h", y=-0.20, x=0),
        hoverlabel=dict(bgcolor="#183B32", font_color="#F3FAF3"),
        separators=".,",
    )
    fig.update_xaxes(gridcolor=grid, showgrid=False, zeroline=False, automargin=True)
    fig.update_yaxes(gridcolor=grid, zerolinecolor=grid, automargin=True)
    st.plotly_chart(
        fig,
        width="stretch",
        theme=None,
        config={"displaylogo": False, "scrollZoom": False, "displayModeBar": "hover"},
    )


def short_number(value):
    for divisor, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= divisor:
            return f"{value / divisor:,.2f}{suffix}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def price(value):
    return f"{value:,.{2 if value >= 10 else 4}f}"
