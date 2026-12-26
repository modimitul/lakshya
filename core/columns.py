"""Per-user column layouts for every table.

Streamlit lets people drag columns around in a table, but it never tells the app, so a drag cannot be
remembered. Instead each table gets a small **⚙ Columns** button: pick the columns to show first (in
the order picked) and any to hide. The choice is saved for the signed-in login (not the portfolio
being viewed), under the table's id, and applied every time that table is drawn.

Stored as one JSON document per login: ``{table_id: {"first": [...], "hidden": [...]}}``.
"""

from __future__ import annotations

import streamlit as st

from . import state, store

LAYOUT_JSON = "column_layouts"
_CACHE = "_column_layouts"


def _who() -> str:
    return st.session_state.get("signed_in_as") or state.current_user()


def _all() -> dict:
    who = _who()
    cache = st.session_state.get(_CACHE)
    if not isinstance(cache, dict) or cache.get("who") != who:
        data = store.load_json(who, LAYOUT_JSON, {}) or {}
        cache = {"who": who, "data": data if isinstance(data, dict) else {}}
        st.session_state[_CACHE] = cache
    return cache["data"]


def saved(table_id: str) -> dict:
    v = _all().get(table_id) or {}
    return {"first": [str(c) for c in v.get("first", [])], "hidden": [str(c) for c in v.get("hidden", [])]}


def save(table_id: str, first: list[str] | None, hidden: list[str] | None) -> None:
    data = dict(_all())
    if first or hidden:
        data[table_id] = {"first": list(first or []), "hidden": list(hidden or [])}
    else:
        data.pop(table_id, None)
    store.save_json(_who(), LAYOUT_JSON, data)
    st.session_state[_CACHE] = {"who": _who(), "data": data}


def _label(col: str, column_config: dict | None) -> str:
    cfg = (column_config or {}).get(col)
    if isinstance(cfg, str) and cfg:
        return cfg
    if isinstance(cfg, dict) and cfg.get("label"):
        return str(cfg["label"])
    return col


def order(columns, first: list[str], hidden: list[str]) -> list[str]:
    """Picked columns first (in the order picked), then the rest in their usual order; hidden ones dropped."""
    cols = [str(c) for c in columns]
    head = [c for c in first if c in cols and c not in hidden]
    return head + [c for c in cols if c not in head and c not in hidden]


def arrange(table_id: str | None, columns, column_config: dict | None = None) -> list[str] | None:
    """Draw the ⚙ Columns button for this table and return the column order to show, or None when the
    usual order applies. Columns the table itself hides (column_config None) are not offered."""
    if not table_id:
        return None
    cols = [str(c) for c in columns]
    cols = [c for c in cols if not (column_config and c in column_config and column_config[c] is None)]
    if not cols:
        return None
    s = saved(table_id)
    first = [c for c in s["first"] if c in cols]
    hidden = [c for c in s["hidden"] if c in cols and c not in first]
    labels = {c: _label(c, column_config) for c in cols}
    try:
        from streamlit.errors import StreamlitAPIException, StreamlitDuplicateElementKey
    except ImportError:          # pragma: no cover - older Streamlit
        StreamlitAPIException = StreamlitDuplicateElementKey = Exception      # noqa: N806
    try:
        with st.container(horizontal=True, horizontal_alignment="right"):
            pop = st.popover("⚙ Columns", key=f"colpop_{table_id}", type="tertiary",
                             help="Choose the columns you want first and any to hide — saved for your login.")
        with pop:
            new_first = st.multiselect(
                "Show these first, in this order", cols, default=first, key=f"colfirst_{table_id}",
                format_func=lambda c: labels.get(c, c), placeholder="Pick columns in the order you want them")
            hide_opts = [c for c in cols if c not in new_first]
            new_hidden = st.multiselect(
                "Hide", hide_opts, default=[c for c in hidden if c in hide_opts], key=f"colhide_{table_id}",
                format_func=lambda c: labels.get(c, c), placeholder="Columns to leave out")
            st.caption("The rest follow in their usual order. Saved for your login and used every time this "
                       "table is shown.")
            if st.button("Reset to the usual order", key=f"colreset_{table_id}"):
                save(table_id, None, None)
                for k in (f"colfirst_{table_id}", f"colhide_{table_id}"):
                    st.session_state.pop(k, None)
                st.rerun()
    except (StreamlitDuplicateElementKey, StreamlitAPIException):
        # the same table drawn twice on one page (or inside another pop-up): follow the saved layout, no button
        return order(cols, first, hidden) if (first or hidden) else None
    if new_first != first or new_hidden != hidden:
        save(table_id, new_first, new_hidden)
        first, hidden = new_first, new_hidden
    if not first and not hidden:
        return None
    return order(cols, first, hidden)


__all__ = ["arrange", "order", "saved", "save", "data_editor", "LAYOUT_JSON"]


def data_editor(table_id: str, data, **kwargs):
    """st.data_editor with the ⚙ Columns button. The returned frame keeps every column (hidden ones too),
    so saving code is unaffected."""
    layout = arrange(table_id, list(getattr(data, "columns", [])), kwargs.get("column_config"))
    if layout and kwargs.get("column_order") is None:
        kwargs["column_order"] = layout
    return st.data_editor(data, **kwargs)
