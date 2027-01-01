"""Per-user column layouts for every table.

Streamlit lets people drag columns around in a table, but it never tells the app, so a drag cannot be
remembered. Instead each table gets a small **⚙ Columns** button: a list of the columns where a new
Position moves a column and Show hides it, applied with one Apply (one rerun, one save). The choice is saved for the signed-in login (not the portfolio
being viewed), under the table's id, and applied every time that table is drawn.

Stored as one JSON document per login: ``{table_id: {"first": [...], "hidden": [...]}}``.
"""

from __future__ import annotations

import pandas as pd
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


def _is_full(cols: list[str], first: list[str], hidden: list[str]) -> bool:
    """A saved layout that orders (nearly) every column — as the Position list saves — rather than an old
    'these first' pick of a few."""
    known = set(first) | set(hidden)
    return len(known & set(cols)) >= 0.75 * len(cols)


def full_order(columns, first: list[str], hidden: list[str] | None = None) -> list[str]:
    """Every column (hidden ones included) in the saved order. Columns added to the table since the layout
    was saved go next to the column they follow in the usual order (so a new column appears where it
    belongs, not at the far end); with an old partial layout they follow at the end."""
    cols = [str(c) for c in columns]
    out = [c for c in first if c in cols]
    missing = [c for c in cols if c not in out]
    if not missing:
        return out
    if not _is_full(cols, first, hidden or []):
        return out + missing
    for i, c in enumerate(cols):
        if c in out:
            continue
        j = i - 1
        while j >= 0 and cols[j] not in out:
            j -= 1
        out.insert(out.index(cols[j]) + 1 if j >= 0 else 0, c)
    return out


def order(columns, first: list[str], hidden: list[str]) -> list[str]:
    """Saved order with hidden columns dropped (see full_order for columns added since)."""
    return [c for c in full_order(columns, first, hidden) if c not in hidden]


def apply_moves(current: list[str], moves: dict[str, int]) -> list[str]:
    """Move each column to the position typed for it (1 = first). Lower target positions are placed first,
    so typing 10 for a column puts it 10th and shifts the old 10th one along."""
    out = [c for c in current if c not in moves]
    for col, pos in sorted(moves.items(), key=lambda kv: (kv[1], current.index(kv[0]))):
        i = min(max(int(pos), 1), len(out) + 1) - 1
        out.insert(i, col)
    return out


def arrange(table_id: str | None, columns, column_config: dict | None = None,
            legacy_id: str | None = None) -> list[str] | None:
    """Draw the ⚙ Columns button for this table and return the column order to show, or None when the
    usual order applies. Columns the table itself hides (column_config None) are not offered.
    `legacy_id`: an earlier id of this table whose hidden columns carry over until a new layout is saved."""
    if not table_id:
        return None
    cols = [str(c) for c in columns]
    cols = [c for c in cols if not (column_config and c in column_config and column_config[c] is None)]
    if not cols:
        return None
    s = saved(table_id)
    if legacy_id and not s["first"] and not s["hidden"]:
        s = {"first": [], "hidden": saved(legacy_id)["hidden"]}
    first = [c for c in s["first"] if c in cols]
    hidden = [c for c in s["hidden"] if c in cols]
    labels = {c: _label(c, column_config) for c in cols}
    try:
        from streamlit.errors import StreamlitAPIException, StreamlitDuplicateElementKey
    except ImportError:          # pragma: no cover - older Streamlit
        StreamlitAPIException = StreamlitDuplicateElementKey = Exception      # noqa: N806
    try:
        with st.container(horizontal=True, horizontal_alignment="right"):
            pop = st.popover("⚙ Columns", key=f"colpop_{table_id}", type="tertiary",
                             help="Choose the order of the columns and which to hide — saved for your login.")
        with pop:
            full = full_order(cols, first, hidden)
            ver = st.session_state.get(f"_colver_{table_id}", 0)
            grid = pd.DataFrame({"Position": range(1, len(full) + 1),
                                 "Column": [labels.get(c, c) for c in full],
                                 "Show": [c not in hidden for c in full]}, index=full)
            st.caption("Type a new **Position** to move a column there (1 = first), untick **Show** to hide it, "
                       "then press **Apply**. Saved for your login.")
            with st.form(key=f"colform_{table_id}", border=False):
                edited = st.data_editor(
                    grid, key=f"colgrid_{table_id}_{ver}", hide_index=True, width=360,
                    height=(min(len(full), 12) + 1) * 35 + 3, disabled=["Column"],
                    column_config={
                        "Position": st.column_config.NumberColumn("Position", min_value=1, max_value=len(full),
                                                                  step=1, format="%d", width=82),
                        "Column": st.column_config.TextColumn("Column", width=200),
                        "Show": st.column_config.CheckboxColumn("Show", width=60)})
                applied = st.form_submit_button("Apply", type="primary", key=f"colapply_{table_id}")
            if st.button("Reset to the usual order", key=f"colreset_{table_id}"):
                save(table_id, None, None)
                if legacy_id:
                    save(legacy_id, None, None)
                st.session_state[f"_colver_{table_id}"] = ver + 1
                st.rerun()
            st.caption("Saved layout in use ✓" if (first or hidden) else "Showing the usual order.")
    except (StreamlitDuplicateElementKey, StreamlitAPIException):
        # the same table drawn twice on one page (or inside another pop-up): follow the saved layout, no button
        return order(cols, first, hidden) if (first or hidden) else None
    if applied:
        pos = pd.to_numeric(edited["Position"], errors="coerce")
        moves = {c: int(p) for c, p, old in zip(edited.index, pos, grid["Position"]) if pd.notna(p) and int(p) != old}
        new_full = apply_moves(full, moves)
        new_hidden = [c for c in new_full if not bool(edited.at[c, "Show"])]
        if len(new_hidden) == len(new_full):
            new_hidden = new_hidden[1:]           # always keep at least one column
        usual = new_full == cols and not new_hidden
        save(table_id, None if usual else new_full, None if usual else new_hidden)
        st.session_state[f"_colver_{table_id}"] = ver + 1
        st.rerun()
    if not first and not hidden:
        return None
    return order(cols, first, hidden)


def data_editor(table_id: str, data, legacy_id: str | None = None, **kwargs):
    """st.data_editor with the ⚙ Columns button. The returned frame keeps every column (hidden ones too),
    so saving code is unaffected."""
    layout = arrange(table_id, list(getattr(data, "columns", [])), kwargs.get("column_config"), legacy_id=legacy_id)
    if layout and kwargs.get("column_order") is None:
        kwargs["column_order"] = layout
    return st.data_editor(data, **kwargs)


__all__ = ["arrange", "order", "full_order", "apply_moves", "saved", "save", "data_editor", "LAYOUT_JSON"]

