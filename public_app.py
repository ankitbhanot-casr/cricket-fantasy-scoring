import io
import re
from difflib import SequenceMatcher
import pandas as pd
import streamlit as st
from scoring_engine import match_id, download, load_match, extract, score, finalize, leaderboard, workbook

st.set_page_config(page_title="Cricket Fantasy Scoring", layout="wide")
st.title("Cricket Fantasy Scoring Engine")
st.caption("Public scorecard calculator. Scoring rules and player classifications are read-only.")

@st.cache_data(ttl=86400)
def get_dataset():
    return download()

def normalize(name):
    return re.sub(r"[^a-z0-9]", "", str(name).casefold())

def load_approved_roles():
    try:
        roster_csv = st.secrets["player_roles"]["csv"]
    except (KeyError, FileNotFoundError):
        st.error("Administrator setup incomplete: approved player roles are not configured.")
        st.stop()
    try:
        df = pd.read_csv(io.StringIO(roster_csv), dtype=str).fillna("")
        if not {"Player", "Role"}.issubset(df.columns) or df.empty:
            raise ValueError("Expected populated Player and Role columns")
        if not df["Player"].str.strip().all() or not df["Role"].str.strip().all():
            raise ValueError("Blank player names or roles")
        if df["Player"].duplicated().any():
            raise ValueError("Duplicate player names")
        return dict(zip(df["Player"], df["Role"]))
    except Exception:
        st.error("Administrator's player-role configuration is invalid.")
        st.stop()

def match_roles(players, saved):
    resolved, notes = {}, []
    for player in sorted(set(players)):
        if player in saved:
            resolved[player] = saved[player]
            continue
        candidates = [(name, role) for name, role in saved.items() if normalize(name) == normalize(player)]
        if len(candidates) == 1:
            resolved[player] = candidates[0][1]
            notes.append(f"Normalized match: {player} -> {candidates[0][0]}")
            continue
        scores = sorted(
            [(SequenceMatcher(None, normalize(player), normalize(name)).ratio(), name, role)
             for name, role in saved.items()], reverse=True
        )
        if scores and scores[0][0] >= 0.92 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= 0.08):
            _, name, role = scores[0]
            resolved[player] = role
            notes.append(f"Suggested name match applied: {player} -> {name}. Review this mapping.")
        else:
            notes.append(f"Unresolved role: {player}. Verify player identity before treating scores as final.")
    return resolved, notes

saved = load_approved_roles()
url = st.text_input(
    "ESPNcricinfo scorecard URL",
    value="https://www.cricinfo.com/series/ipl-2026-1510719/sunrisers-hyderabad-vs-punjab-kings-49th-match-1529292/full-scorecard",
)
if st.button("Calculate Fantasy Points", type="primary"):
    try:
        mid = match_id(url)
        with st.spinner("Loading Cricsheet match and calculating points..."):
            match = load_match(get_dataset(), mid)
            raw, summaries, audit = extract(match, mid)
            roles, name_notes = match_roles(raw.loc[raw.Category == "Batting", "Player"], saved)
            audit += name_notes
            scored, issues = score(raw, roles)
            audit += issues
            scored, issues = finalize(scored, raw, summaries, roles)
            audit += issues
            board = leaderboard(scored)
            excel = workbook(scored, board, summaries, audit)
        st.success("Scoring calculated. Review audit notes for unresolved names or special cases.")
        st.subheader("Innings Summary")
        st.dataframe(summaries, hide_index=True)
        st.subheader("Leaderboard")
        st.dataframe(board, hide_index=True)
        st.subheader("Detailed Scoring")
        st.dataframe(scored, hide_index=True)
        with st.expander("Name matching and audit notes", expanded=bool(audit)):
            if audit:
                for note in sorted(set(audit)):
                    st.warning(note)
            else:
                st.info("No audit notes recorded.")
        st.download_button("Download Excel report", excel, f"fantasy_{mid}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except Exception as exc:
        st.error(f"{type(exc).__name__}: {exc}")
