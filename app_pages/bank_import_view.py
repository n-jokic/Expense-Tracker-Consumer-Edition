"""Bank import page. Keep the page name distinct from the bank_import module."""

import streamlit as st

from bank_import import render_bank_import_page

render_bank_import_page(st.session_state.user_id, st.session_state.rates)
