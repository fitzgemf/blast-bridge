"""Quiet, date-first presentation helpers for the Streamlit application."""

import csv
import json
import os
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from html import escape
from io import StringIO
from typing import Literal
from zlib import crc32

import streamlit as st
from streamlit.delta_generator import DeltaGenerator
from streamlit.navigation.page import StreamlitPage

from blastbridge.product.agent import IntakeResult, ProviderError
from blastbridge.product.analyst import AnalystRun
from blastbridge.product.analyst_tools import SymptomProposal, ToolTrace
from blastbridge.product.calendar_view import DEMO_STORY_DATE
from blastbridge.product.evidence import Signal
from blastbridge.product.evidence import evidence_display as evidence_display
from blastbridge.product.evidence import human_label as human_label
from blastbridge.product.external_import import HEADER, ImportFinding
from blastbridge.product.followup import FollowUpState
from blastbridge.product.models import (
    EventStatus,
    ExternalRef,
    TrainingEvent,
    TrainingEventDraft,
    provenance_text,
)
from blastbridge.product.occupational_history import (
    HistoryRecord,
    HistorySummary,
    MonthCoverage,
    record_source_label,
)
from blastbridge.product.patterns import PatternStatus
from blastbridge.product.readiness import ReadinessStatus
from blastbridge.product.unit_overview import Finding, PersonnelRow, UnitMetrics

CSS = """
<style>
:root {--bb-ink:#24272B; --bb-muted:#565C62; --bb-line:#DED9D0; --bb-line-strong:#C9C3B8;
  --bb-page:#F3F1ED; --bb-surface:#FDFCF9; --bb-subtle:#EEEAE3; --bb-shell:#20252B;
  --bb-accent:#663845; --bb-accent-hover:#522D38; --bb-soft:#F1E9EA;
  --bb-review:#52687A; --bb-followup:#94631E; --bb-urgent:#AA3939; --bb-approved:#426852;
  --bb-font:"Source Sans","Source Sans 3",system-ui,-apple-system,"Segoe UI",Helvetica,Arial,
    sans-serif;
  --bb-mono:"Source Code Pro",ui-monospace,SFMono-Regular,Consolas,monospace;}
/* Shell and typography. */
[data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"] {margin-bottom:0!important;}
[data-testid="stMarkdownContainer"] > :last-child,
[data-testid="stCaptionContainer"] > :last-child {margin-bottom:0!important;}
html, body, [data-testid="stApp"] {
  background:var(--bb-page); color:var(--bb-ink); font-variant-numeric:lining-nums;}
html, body, [data-testid="stApp"], button, input, textarea, select {
  font-family:var(--bb-font)!important;}
code, pre, kbd {font-family:var(--bb-mono)!important;}
.block-container {padding:0 24px 56px; min-width:0;}
[data-testid="stMain"] {scroll-padding-top:80px;}
h1, h2, h3, [id] {scroll-margin-top:80px;}
[data-testid="stHeader"] {display:none;}
[data-testid="stToolbar"], [data-testid="stDecoration"], footer {display:none;}
h1 {font-size:30px!important; font-weight:700!important; letter-spacing:-.015em; padding:0;
  line-height:1.2!important;}
h2 {font-size:22px!important; font-weight:650!important; letter-spacing:-.01em;}
h3 {font-size:20px!important; font-weight:650!important; letter-spacing:-.005em;
  padding:4px 0!important; line-height:1.3!important;}
p {font-size:15px; font-weight:400; line-height:1.5;}
[data-testid="stCaptionContainer"] {color:var(--bb-muted); font-size:13px; opacity:1;}
[data-testid="stVerticalBlock"] {gap:8px;}
[data-testid="stCaptionContainer"] p {
  color:var(--bb-muted)!important; font-size:13px; line-height:1.45; margin-bottom:8px;}
.bb-sub {color:var(--bb-muted); margin:0 0 8px;}
.bb-pill {display:inline-block; color:var(--bb-muted); font-size:13px; line-height:1.6;}
.bb-pill.review {color:var(--bb-review);}
.bb-pill.medical {color:var(--bb-followup); font-weight:600;}
.bb-pill.urgent {color:var(--bb-urgent); font-weight:600;}
.bb-pill.approved {color:var(--bb-approved);}
.bb-label {font-size:12px; font-weight:600; letter-spacing:.02em;
  color:var(--bb-muted); margin-bottom:2px;}
.bb-value {font-size:15px; margin-bottom:12px;}
/* Buttons: primary (solid), secondary (outlined), tertiary (text), destructive. */
[data-testid="stButton"] button, [data-testid="stPopover"] button,
[data-testid="stFormSubmitButton"] button {
  border-radius:6px; border:1px solid var(--bb-line-strong); background:var(--bb-surface);
  color:var(--bb-ink); box-shadow:none; min-height:40px; font-weight:500;}
[data-testid="stButton"] button:hover, [data-testid="stPopover"] button:hover {
  border-color:#9AA3AB; color:var(--bb-ink); background:var(--bb-subtle);}
button:focus-visible, a:focus-visible {
  outline:2px solid var(--bb-accent)!important; outline-offset:2px!important;}
[data-testid="stButton"] button[kind="primary"], .st-key-log-action button,
[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"] {
  background:var(--bb-accent); color:white; border-color:var(--bb-accent); font-weight:600;}
[data-testid="stButton"] button[kind="primary"]:hover, .st-key-log-action button:hover,
[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"]:hover {
  background:var(--bb-accent-hover); border-color:var(--bb-accent-hover); color:white;}
[data-testid="stButton"] button[kind="tertiary"] {
  border:0; background:transparent; padding:0 8px; min-height:36px; color:var(--bb-ink);}
[data-testid="stButton"] button[kind="tertiary"]:hover {
  background:transparent; color:var(--bb-accent); text-decoration:underline;}
[class*="st-key-discard-"] button, [class*="st-key-reject-"] button {
  color:var(--bb-urgent)!important; border:1px solid #E2BDBD!important;
  background:var(--bb-surface)!important; min-height:40px; padding:0 14px;}
.st-key-proposed-draft button[kind="tertiary"] {min-height:40px;}
[class*="st-key-discard-"] button:hover, [class*="st-key-reject-"] button:hover {
  background:#F6E7E7!important; border-color:var(--bb-urgent)!important;}
/* Citation chips. */
[class*="st-key-brief-citations-"],
[class*="st-key-brief-citations-"] [data-testid="stHorizontalBlock"] {
  gap:4px 6px!important;}
[class*="st-key-brief-citations-"] [data-testid="stButton"] button {
  min-height:26px; padding:2px 8px; font-size:12px; border:1px solid var(--bb-line)!important;
  border-radius:4px; background:var(--bb-surface); color:var(--bb-muted);}
[class*="st-key-brief-citations-"] [data-testid="stButton"] button p {
  font-size:12px; line-height:1.2; margin:0; white-space:nowrap;}
[class*="st-key-brief-citations-"] button:is(:focus,:active),
[class*="st-key-brief-citations-"] button[kind="secondary"],
[class*="st-key-brief-citations-"] button:hover {
  background:var(--bb-subtle)!important; color:var(--bb-ink)!important;
  outline:none; box-shadow:none!important;}
[class*="st-key-brief-citations-"] button,
[class*="st-key-brief-citations-"] button * {text-decoration:none!important;}
[class*="st-key-brief-citations-"] button::before,
[class*="st-key-brief-citations-"] button::after {display:none!important; content:none!important;}
[class*="st-key-followup-action-"] button {
  color:var(--bb-followup); border-color:#D9C3A3; background:var(--bb-surface);}
[class*="st-key-followup-action-"] button:hover {
  background:#F5EDE1; border-color:var(--bb-followup); color:var(--bb-followup);}
.st-key-log-action, .st-key-symptom-log {margin:0; align-items:flex-end;}
.st-key-log-action [data-testid="stPopover"], .st-key-symptom-log [data-testid="stButton"] {
  display:flex; justify-content:flex-end;}
.st-key-log-action [data-testid="stPopover"] button, .st-key-symptom-log button {
  height:40px; min-width:96px; padding:8px 16px;}
.st-key-log-action [data-testid="stPopover"] button svg {display:none;}
.st-key-log-action [data-testid="stPopover"] button [data-testid="stIconMaterial"] {
  display:none;}
[data-testid="stPopoverBody"] [data-testid="stButton"] button {
  width:100%; border:0; background:transparent; color:var(--bb-ink);
  border-radius:0; justify-content:flex-start; text-align:left;}
[data-testid="stPopoverBody"] [data-testid="stButton"] button:hover {background:var(--bb-subtle);}
/* Application shell */
[data-testid="stLayoutWrapper"]:has(> .st-key-app-nav) {
  position:sticky; top:0; z-index:100;}
.st-key-app-nav {
  position:relative; min-height:52px; gap:4px 16px; background:var(--bb-shell);
  box-shadow:0 0 0 100vmax var(--bb-shell); clip-path:inset(0 -100vmax);}
.st-key-app-nav .bb-app-wordmark {color:white; font-size:17px; font-weight:700; white-space:nowrap;}
.st-key-app-nav .bb-app-disclosure {color:#C9CFD4; font-size:12px; white-space:nowrap;}
.st-key-app-nav > [data-testid="stLayoutWrapper"]:has(> .st-key-app-disclosure),
.st-key-app-nav > .st-key-app-disclosure {margin-left:auto;}
.st-key-app-nav [data-testid="stPageLink"] a {
  height:52px; padding:0 10px; border-radius:0; background:transparent;}
.st-key-app-nav [data-testid="stPageLink"] :is(a,p,span,svg) {color:#C9CFD4!important;}
.st-key-app-nav [data-testid="stPageLink"] p {font-size:13px; font-weight:500; white-space:nowrap;}
.st-key-app-nav [class*="-active"] [data-testid="stPageLink"] a {
  box-shadow:inset 0 -2px 0 var(--bb-accent);}
.st-key-app-nav [class*="-active"] [data-testid="stPageLink"] :is(a,p,span,svg) {
  color:white!important; font-weight:650;}
.st-key-app-nav [data-testid="stPageLink"] a:hover {background:#2D343B;}
@media (max-width:900px) {
  .st-key-app-nav {gap:0 8px;}
  .st-key-app-nav [data-testid="stPageLink"] a {padding:0 6px; height:42px;}
}
@media (max-width:660px) {
  .st-key-app-nav > [data-testid="stLayoutWrapper"]:has(> .st-key-app-disclosure),
  .st-key-app-nav > .st-key-app-disclosure {margin:0; width:100%;}
  .st-key-app-nav .bb-app-disclosure {padding-bottom:6px; white-space:normal;}
}
.st-key-page-header {padding:14px 0 8px; gap:4px;}
.st-key-page-header h1 {font-size:28px!important; font-weight:650!important; margin:0;}
.st-key-page-breadcrumbs {gap:4px; color:var(--bb-muted);}
.st-key-page-breadcrumbs [data-testid="stButton"] button {
  min-height:26px; color:var(--bb-muted); padding:0 2px;}
.st-key-page-breadcrumbs [data-testid="stButton"] button p,
.st-key-page-breadcrumbs .bb-crumb {font-size:12px; line-height:1.25;}
.st-key-page-header .bb-avatar {margin:0;}
.st-key-page-title-line > [data-testid="stLayoutWrapper"]:has(> .st-key-page-actions),
.st-key-page-title-line > .st-key-page-actions {margin-left:auto;}
.st-key-section-title-line > [data-testid="stLayoutWrapper"]:has(> .st-key-section-actions),
.st-key-section-title-line > .st-key-section-actions {margin-left:auto;}
[class*="st-key-layout-split-"] >
  :is([data-testid="stHorizontalBlock"],[data-testid="stLayoutWrapper"]) {
  gap:16px; align-items:flex-start;}
@media (max-width:900px) {
  [class*="st-key-layout-split-"] > [data-testid="stHorizontalBlock"],
  [class*="st-key-layout-split-"] > [data-testid="stLayoutWrapper"] >
    [data-testid="stHorizontalBlock"] {flex-direction:column; align-items:stretch;}
  [class*="st-key-layout-split-"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
  [class*="st-key-layout-split-"] > [data-testid="stLayoutWrapper"] >
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
      width:100%!important; flex:auto!important; min-width:0;}
}
.bb-section-title {font-size:16px!important; line-height:1.35!important; font-weight:650!important;}
.bb-status-tag {
  display:inline-block; padding:2px 6px; border:1px solid transparent; border-radius:4px;
  background:var(--bb-subtle); color:var(--bb-ink); font-size:12px; line-height:1.3;}
.bb-status-tag.approved {background:#E7EFEA; color:var(--bb-approved);}
.bb-status-tag.review {background:#E8EDF1; color:var(--bb-review);}
.bb-status-tag.followup {background:#F5EDE1; color:var(--bb-followup);}
.bb-status-tag.urgent {background:#F6E7E7; color:var(--bb-urgent);}
.bb-status-tag.unknown {
  background:var(--bb-surface); color:var(--bb-followup); border-color:#D9C3A3;}
.bb-status-tag.unresolved {
  background:var(--bb-surface); color:var(--bb-urgent); border-color:#E2BDBD;}
/* Calendars. */
.st-key-cal-org, .st-key-cal-person {padding:0; background:transparent; gap:2px!important;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stCaptionContainer"] {margin-top:8px;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stExpander"] summary {
  padding:8px 0; min-height:36px;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stVerticalBlock"] {gap:2px;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stHorizontalBlock"] {gap:4px;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stColumn"] {
  min-width:0!important; flex:1 1 0!important; text-align:center;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stButton"] {
  display:flex; justify-content:center;}
:is(.st-key-cal-org,.st-key-cal-person) button {
  width:40px!important; height:40px; min-height:40px; padding:0; border:0;
  font-variant-numeric:lining-nums tabular-nums; font-weight:400;
  border-radius:50%; background:transparent; overflow:visible;}
:is(.st-key-cal-org,.st-key-cal-person) button p {
  font-size:14px; line-height:1.1; white-space:pre-line; height:30px; padding-top:3px;}
:is(.st-key-cal-org,.st-key-cal-person) button p span {font-size:9px;}
:is(.st-key-cal-org,.st-key-cal-person) button[kind="primary"] p span {color:white!important;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"] button p::after {
  content:""; display:block; height:6px;}
[class*="st-key-month-nav-"] {width:100%; margin:0 0 8px;}
[class*="st-key-month-nav-"] [data-testid="stHorizontalBlock"] {
  gap:4px; align-items:center;}
[class*="st-key-month-nav-"] [data-testid="stColumn"] {flex:0 0 36px!important;}
[class*="st-key-month-nav-"] [data-testid="stColumn"]:first-child {flex:1 1 0!important;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-month-nav-"] button {
  width:36px!important; height:36px; min-height:36px; color:var(--bb-muted); border-radius:6px;
  display:flex; align-items:center; justify-content:center;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-month-nav-"] button p,
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-month-nav-"] button p span {
  font-size:22px; font-weight:400; line-height:1; height:auto; padding:0;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-month-nav-"] button:disabled {
  color:var(--bb-muted);}
:is(.st-key-cal-org,.st-key-cal-person) button:hover {background:var(--bb-subtle);}
:is(.st-key-cal-org,.st-key-cal-person) button[kind="primary"] {
  background:var(--bb-shell); color:white; box-shadow:none; font-weight:600;}
:is(.st-key-cal-org,.st-key-cal-person) button[kind="primary"]:hover {
  background:var(--bb-shell);}
:is(.st-key-cal-org,.st-key-cal-person) button:disabled {opacity:.35; background:transparent;}
:is(.st-key-cal-org,.st-key-cal-person)
  [class*="st-key-day-"][class*="-today"] button:not([kind="primary"]) {
  outline:1px solid var(--bb-line-strong); outline-offset:1px;}
.bb-month {font-size:18px; font-weight:650; text-align:left; padding:4px 0;
  font-variant-numeric:lining-nums tabular-nums;}
.bb-weekday {font-size:11px; font-weight:600; letter-spacing:.06em; color:var(--bb-muted);
  text-align:center;}
[class*="st-key-row-"] {padding:12px 0; border-bottom:1px solid var(--bb-line);}
[class*="st-key-row-"] [data-testid="stButton"] button {
  border:0; background:transparent; font-size:1.25rem;}
[class*="st-key-insight-"] {padding:0; border-bottom:1px solid var(--bb-line);}
/* Bounded task objects: one white surface, a hairline border, no shadow. */
.st-key-proposed-draft, .st-key-decision-summary, .st-key-approval-summary,
[class*="st-key-surface-"], .st-key-ai-workspace, [class*="st-key-ask-workspace-"] {
  background:var(--bb-surface); border:1px solid var(--bb-line); border-radius:6px;
  box-shadow:none;}
.st-key-proposed-draft, .st-key-decision-summary, .st-key-approval-summary {padding:20px;}
.st-key-training-event-fields, .st-key-review-event-fields, [class*="st-key-crew-fields-"] {
  padding:16px 0; border-bottom:1px solid var(--bb-line);}
[data-testid="stExpander"], [data-testid="stExpander"] details {
  border:0!important; border-radius:0!important;
  border-bottom:1px solid var(--bb-line)!important; background:transparent;}
[data-testid="stExpander"] {border-bottom:0!important;}
[data-testid="stExpander"] summary {
  padding:10px 0; min-height:44px; color:var(--bb-muted);}
[data-testid="stExpander"] summary > span {flex-direction:row-reverse; width:100%; gap:8px;}
[data-testid="stExpander"] summary > span > div {flex:1; min-width:0;}
[data-testid="stExpander"] summary [data-testid="stIconMaterial"] {
  font-size:20px; font-weight:400; color:var(--bb-muted); margin-right:0;}
[data-testid="stExpander"] summary:hover {background:transparent; color:var(--bb-ink);}
[data-testid="stExpander"] summary p {font-size:14px;}
[data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stVerticalBlock"][class*="border"] {box-shadow:none;}
/* Native form surfaces. */
[data-testid="stTextInput"] [data-baseweb="input"],
[data-testid="stTextArea"] [data-baseweb="textarea"] {
  background:var(--bb-surface)!important; border:1px solid var(--bb-line-strong)!important;
  border-radius:6px;}
input, textarea {background:var(--bb-surface)!important;}
[data-testid="stDateInput"] [data-baseweb="input"],
[data-testid="stNumberInput"] [data-baseweb="input"],
[data-testid="stSelectbox"] [data-baseweb="select"] > div,
[data-testid="stMultiSelect"] [data-baseweb="select"] > div {
  background:var(--bb-surface)!important; border:1px solid var(--bb-line-strong)!important;
  border-radius:6px;}
[data-testid="stDateInput"] [data-baseweb="input"] > div,
[data-baseweb="select"] > div > div {background:var(--bb-surface)!important;}
[data-baseweb="select"] svg {color:var(--bb-muted);}
[data-baseweb="popover"] [role="listbox"],
[data-baseweb="popover"] [role="option"] {background:var(--bb-surface)!important;}
[data-baseweb="popover"] [role="option"]:hover,
[data-baseweb="popover"] [role="option"][aria-selected="true"] {
  background:var(--bb-subtle)!important;}
:is([data-baseweb="input"],[data-baseweb="textarea"]):focus-within,
[data-baseweb="select"]:focus-within > div {
  border-color:var(--bb-accent)!important; box-shadow:0 0 0 1px var(--bb-accent)!important;}
[data-testid="stWidgetLabel"] p {font-size:13px; font-weight:600; color:var(--bb-ink);}
[data-testid="stTextArea"] label {margin-bottom:4px;}
.st-key-f_mode [role="radiogroup"] {
  background:var(--bb-subtle); border:0; border-radius:8px; padding:4px; gap:4px;
  flex-direction:row; align-items:center;}
.st-key-f_mode label[data-testid="stRadioOption"] {
  min-height:36px; padding:6px 14px; border-radius:6px; margin:0;
  display:flex; align-items:center;}
.st-key-f_mode label[data-testid="stRadioOption"]:has(input:checked) {
  background:var(--bb-surface); box-shadow:0 0 0 1px var(--bb-line);}
.st-key-f_mode label[data-testid="stRadioOption"]:has(input:checked) p {font-weight:600;}
.st-key-f_mode label[data-testid="stRadioOption"] > div > div:first-child {display:none;}
.st-key-f_mode label[data-testid="stRadioOption"] p {margin:0; font-size:14px;}
/* People and deterministic attention: one row, one divider, a state marker when non-routine. */
[class*="st-key-listrow-"] {border-bottom:1px solid var(--bb-line);}
[class*="st-key-listrow-"] [data-testid="stButton"] button {
  width:100%; border:0; border-radius:0; background:transparent; padding:12px 32px 12px 0;
  text-align:left; justify-content:flex-start; position:relative; height:auto;}
[class*="st-key-listrow-"] [data-testid="stButton"] button:hover {background:var(--bb-subtle);}
[class*="st-key-listrow-"] button > div, [class*="st-key-listrow-"] button > div > span {
  justify-content:flex-start; width:100%;}
[class*="st-key-listrow-"] button p {
  white-space:pre-line; font-size:13px; line-height:1.5; color:var(--bb-muted); margin:0;}
[class*="st-key-listrow-"] button p strong {font-size:15px; font-weight:600; color:var(--bb-ink);}
[class*="st-key-listrow-"] button::after {
  content:"›"; position:absolute; right:8px; top:50%; transform:translateY(-50%);
  font-size:22px; font-weight:400; color:var(--bb-muted);}
.bb-compact {font-size:14px; line-height:1.5; margin:0 0 2px;}
.bb-compact.muted {font-size:13px; color:var(--bb-muted);}
[class*="st-key-listrow-"][class*="-attention-"] {
  border-left:3px solid var(--attention-color); padding-left:12px;}
[class*="-attention-urgent"], .st-key-attention-band-urgent {
  --attention-color:var(--bb-urgent); --attention-text:var(--bb-urgent);
  --attention-tint:#FBF3F3;}
[class*="-attention-followup"], .st-key-attention-band-followup {
  --attention-color:#B07A2E; --attention-text:var(--bb-followup); --attention-tint:#FBF6EE;}
[class*="-attention-review"], .st-key-attention-band-review {
  --attention-color:var(--bb-review); --attention-text:var(--bb-review);
  --attention-tint:#F3F6F8;}
[class*="st-key-listrow-"][class*="-attention-"] button p span {
  color:var(--attention-text)!important;}
[class*="st-key-listrow-"][class*="-attention-"] button p span strong {
  color:var(--attention-text); font-size:13px;}
[class*="st-key-listrow-"][class*="-attention-"] .bb-avatar {left:12px;}
[class*="st-key-attention-band-"] {
  border-left:3px solid var(--attention-color); padding:16px 20px;
  background:var(--attention-tint); border-radius:0 8px 8px 0; margin:8px 0 0; gap:6px;}
[class*="st-key-attention-band-"] strong {color:var(--attention-text);}
[class*="st-key-insight-"] summary p {
  font-size:14px; line-height:1.5; white-space:pre-line; color:var(--bb-muted);}
[class*="st-key-insight-"] summary p strong {
  font-size:15px; font-weight:600; color:var(--bb-ink);}
[class*="st-key-insight-"] summary p span {font-size:10px;}
[class*="st-key-surface-"] {padding:20px; margin:0 0 8px; min-width:0;}
.st-key-surface-symptom-form {max-width:960px; margin-inline:auto;}
.st-key-selected-day, .st-key-person-selected-day {gap:8px;}
[class*="st-key-selected-day-heading-"] [data-testid="stColumn"] {min-width:0;}
[class*="st-key-selected-day-heading-"] .st-key-log-action,
[class*="st-key-selected-day-heading-"] .st-key-symptom-log {margin:0;}
.st-key-attention-heading {justify-content:space-between;}
.st-key-attention-heading [data-testid="stPageLink"] {white-space:nowrap;}
.st-key-attention-heading [data-testid="stPageLink"] p {font-size:14px;}
.st-key-surface-org-day .st-key-log-action [data-testid="stPopover"] {justify-content:flex-end;}
.st-key-ai-workspace {padding:24px;}
.st-key-proposed-draft {margin-top:16px;}
.bb-avatar {width:36px; height:36px; border-radius:50%; display:flex;
  align-items:center; justify-content:center; font-size:13px; font-weight:600;
  pointer-events:none; position:absolute; left:0; top:50%; transform:translateY(-50%);}
[class*="st-key-listrow-"]:has(.bb-avatar) {position:relative;}
[class*="st-key-listrow-"]:has(.bb-avatar) button {padding-left:52px;}
[class*="st-key-listrow-"] > [data-testid="stElementContainer"]:has(.bb-avatar) {
  position:absolute; inset:0; pointer-events:none; z-index:1; margin:0;}
[class*="st-key-listrow-"]:has(.bb-avatar) [data-testid="stMarkdown"],
[class*="st-key-listrow-"]:has(.bb-avatar) [data-testid="stMarkdown"] div:not(.bb-avatar),
[class*="st-key-listrow-"]:has(.bb-avatar) [data-testid="stMarkdownContainer"] {
  position:static;}
.st-key-page-header .bb-avatar {
  position:static; transform:none; width:48px; height:48px; font-size:16px;}

.st-key-person-selected-day [data-testid="stCaptionContainer"] p {margin-bottom:0;}
[class*="st-key-insight-"] summary {position:relative; padding:14px 0 14px 52px;
  min-height:68px;}
[class*="st-key-insight-"] summary p > span:first-child {
  position:absolute; left:0; top:50%; transform:translateY(-50%); width:36px; height:36px;
  display:flex; align-items:center; justify-content:center; border-radius:50%; font-size:12px;
  background:color-mix(in srgb, currentColor 12%, transparent);}
.st-key-back-people button {
  border:0; background:transparent; color:var(--bb-muted); min-height:28px; padding:0;}
.st-key-back-people button:hover {background:transparent; color:var(--bb-ink);}
.st-key-proposed-draft [data-testid="stVerticalBlock"] {gap:4px;}
.st-key-proposed-draft .bb-value {margin-bottom:12px;}
.st-key-draft-crews {gap:2px!important;}
/* Review event: one surface; sections carried by labels, alignment and hairlines. */
.bb-section-label {font-size:11px; font-weight:650; letter-spacing:.08em; text-transform:uppercase;
  color:var(--bb-muted); margin:20px 0 4px; padding-top:16px; border-top:1px solid var(--bb-line);}
.bb-section-label.followup {color:var(--bb-followup);}
.bb-field-grid {display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 24px;}
.bb-field-grid .bb-value {margin:0;}
.bb-crew {margin:4px 0 12px;}
.bb-crew-head {display:flex; justify-content:space-between; gap:16px; font-size:15px;
  font-weight:600; padding:6px 0; border-bottom:1px solid var(--bb-line);}
.bb-crew-count {font-weight:500; color:var(--bb-muted); font-variant-numeric:tabular-nums;}
.bb-crew-row {display:grid; grid-template-columns:minmax(0,180px) minmax(0,1fr); gap:16px;
  padding:5px 0; font-size:14px; line-height:1.5;}
.bb-crew-position {color:var(--bb-muted);}
.bb-crew-written {display:block; font-size:12px; color:var(--bb-muted);}
.st-key-proposed-draft .st-key-draft-issues {margin-top:0;}
.st-key-proposed-draft [data-testid="stExpander"] {margin-top:8px;}
.st-key-proposed-draft [data-testid="stHorizontalBlock"] {margin-top:8px; align-items:center;}
.st-key-proposed-draft [class*="st-key-discard-"] {margin:0; gap:0;}
.st-key-draft-issues {margin-top:16px;}
[data-testid="stTabs"] [role="tablist"] {border-bottom:1px solid var(--bb-line); gap:24px;}
[data-testid="stTabs"] [role="tab"] {padding:12px 2px;}
[data-testid="stTabs"] [role="tab"] p {font-size:14px; font-weight:500;}
[data-testid="stTabs"] [role="tab"][aria-selected="true"] p {font-weight:600;}
[data-testid="stMetric"] {padding:8px 0;}
[data-testid="stMetricValue"] {font-size:26px;}
[data-testid="stAlert"], [data-testid="stAlertContainer"] {border-radius:8px;}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {
  background:var(--bb-subtle); color:var(--bb-ink); border:0;}
.st-key-empty-review {padding:48px 0 24px; margin-left:0; gap:8px;}
.st-key-empty-review [data-testid="stIconMaterial"] {color:var(--bb-muted); font-size:24px;}
.bb-empty-title {font-size:16px; font-weight:600; margin:0 0 8px;}
.bb-empty-body {font-size:14px; color:var(--bb-muted); margin:0;}
/* Analyst composer and source cards. */
[class*="st-key-ask-workspace-"] {padding:24px; margin:16px 0; gap:12px;}
[class*="st-key-ask-workspace-"] h3 {font-size:20px!important;}
[class*="st-key-ask-workspace-"] [data-testid="stForm"] {border:0; padding:0;}
/* Question field and Ask button share one row. */
[class*="st-key-ask-workspace-"] [data-testid="stForm"] [data-testid="stVerticalBlock"] {
  flex-direction:row; align-items:flex-start; gap:8px;}
[class*="st-key-ask-workspace-"] [data-testid="stForm"] [data-testid="stVerticalBlock"]
  > :first-child {flex:1 1 auto; min-width:0;}
[class*="st-key-ask-workspace-"] [data-testid="stForm"] [data-testid="stVerticalBlock"]
  > :not(:first-child) {flex:0 0 auto; width:auto!important;}
[class*="st-key-ask-workspace-"] [data-testid="stFormSubmitButton"] button {
  min-height:40px; padding:0 20px;}
/* Inside the Ask workspace, the brief and comparisons are sections, not nested cards. */
[class*="st-key-review-brief-"], [class*="st-key-evidence-comparison-"] {
  border-top:1px solid var(--bb-line); padding-top:20px; margin-top:8px; gap:8px;}
[class*="st-key-review-brief-"] h3 {font-size:20px!important;}
[class*="st-key-source-evidence-"] {background:var(--bb-page); border-radius:8px;
  padding:16px 20px; margin:8px 0; gap:6px;}
[class*="st-key-source-evidence-"] [data-testid="stCaptionContainer"] p {
  font-size:11px; font-weight:650; letter-spacing:.08em; text-transform:uppercase;}
[class*="st-key-ask-workspace-"] [data-testid="stTextInput"]
  :is([data-testid="stTextInputRootElement"],[data-baseweb="input"]) {
  border:1px solid var(--bb-line-strong)!important; border-radius:6px;
  background:var(--bb-surface)!important;}
[class*="st-key-ask-workspace-"] [data-testid="stTextInput"]
  :is([data-testid="stTextInputRootElement"],[data-baseweb="input"]):focus-within {
  border-color:var(--bb-accent)!important; box-shadow:0 0 0 1px var(--bb-accent);}
[class*="st-key-ask-workspace-"] input::placeholder {color:var(--bb-muted); opacity:1;}
[class*="st-key-ask-suggestions-"] {gap:8px;}
[class*="st-key-ask-suggestions-"] [data-testid="stButton"] button[kind="tertiary"] {
  min-height:30px; border:1px solid var(--bb-line); border-radius:6px; padding:4px 10px;
  background:var(--bb-surface); color:var(--bb-ink); text-decoration:none;}
[class*="st-key-ask-suggestions-"] button p {font-size:13px; line-height:1.25;}
[class*="st-key-ask-suggestions-"] [data-testid="stButton"] button:hover {
  background:var(--bb-subtle); border-color:var(--bb-line-strong); color:var(--bb-ink);
  text-decoration:none;}
.bb-source-fields {display:grid; grid-template-columns:minmax(0,35%) minmax(0,1fr);
  gap:8px 16px; margin:8px 0 16px; font-size:14px; line-height:1.5;}
.bb-source-fields dt {color:var(--bb-muted); font-size:13px; font-weight:500;}
.bb-source-fields dd {margin:0; overflow-wrap:anywhere;}
.bb-ask-activity {font-size:13px; color:var(--bb-muted); line-height:1.5;}
.bb-ask-section {font-size:15px; font-weight:600; margin:16px 0 0;}
.bb-ask-count {font-size:12px; color:var(--bb-muted);}
/* Agent trace: a compact audit trail; raw I/O stays available separately. */
[class*="st-key-agent-trace-"] .bb-trace-row {
  display:grid; grid-template-columns:24px minmax(0,1fr); gap:8px;
  padding:8px 0; border-bottom:1px solid var(--bb-line); font-size:13px;}
[class*="st-key-agent-trace-"] .bb-trace-number,
[class*="st-key-agent-trace-"] .bb-trace-meta {color:var(--bb-muted); font-size:12px;}
[class*="st-key-agent-trace-"] .bb-trace-number {font-variant-numeric:tabular-nums;
  padding-top:1px;}
[class*="st-key-agent-trace-"] .bb-trace-heading {
  display:flex; flex-wrap:wrap; align-items:baseline; gap:4px 10px;}
[class*="st-key-agent-trace-"] .bb-trace-heading code {
  font-family:var(--bb-mono); font-size:12px; font-weight:600;
  background:transparent; color:var(--bb-ink); padding:0;}
[class*="st-key-agent-trace-"] .bb-trace-summary {margin-top:2px; overflow-wrap:anywhere;
  color:var(--bb-ink);}
[class*="st-key-ask-workflow-"] {padding:12px 0; border-bottom:1px solid var(--bb-line);}
[class*="st-key-ask-medical-"] {background:#FBF6EE; border-left:3px solid #B07A2E;
  border-radius:0 8px 8px 0; padding:16px 20px;}
[class*="st-key-ask-draft-"] {background:var(--bb-page); border-radius:8px; padding:16px 20px;}
[data-testid="stMermaidChart"] img {filter:saturate(.45);}
@media (max-width:850px) {
  .block-container {padding:0 24px 48px;}
  h1 {font-size:26px!important;}
  [class*="st-key-surface-"] {padding:16px;}
  .st-key-ai-workspace, .st-key-proposed-draft {padding:16px;}
  [class*="st-key-ask-workspace-"] {padding:16px;}
}
@media (max-width:520px) {
  .bb-field-grid {grid-template-columns:minmax(0,1fr);}
  .bb-crew-row {grid-template-columns:minmax(0,1fr); gap:0;}
  .bb-source-fields {grid-template-columns:minmax(0,1fr); gap:4px;}
  .bb-source-fields dd {margin-bottom:8px;}
}
/* Occupational history */
:is(.st-key-occupational-history,.st-key-unit-intelligence) {min-width:0;}
.st-key-occupational-history .bb-history-tiles,
.st-key-occupational-history .bb-history-months {
  display:grid; gap:8px; margin:8px 0;}
.st-key-occupational-history .bb-history-tiles {
  grid-template-columns:minmax(0,1.65fr) repeat(4,minmax(0,1fr));}
@media (max-width:850px) {
  .st-key-occupational-history .bb-history-tiles {
    grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr));}
}
:is(.st-key-occupational-history,.st-key-unit-intelligence) .bb-history-tile {
  padding:12px; border:1px solid var(--bb-line); border-top:2px solid var(--bb-accent);
  border-radius:5px; min-width:0; overflow-wrap:anywhere;}
:is(.st-key-occupational-history,.st-key-unit-intelligence) .bb-history-value {
  font:600 26px/1.25 var(--bb-font); margin-top:4px; font-variant-numeric:tabular-nums;}
:is(.st-key-occupational-history,.st-key-unit-intelligence) .bb-history-value.is-text {
  font-size:16px;}
:is(.st-key-occupational-history,.st-key-unit-intelligence) .bb-history-tile .bb-label {
  text-transform:uppercase; letter-spacing:.035em; font-size:12px;}
:is(.st-key-occupational-history,.st-key-unit-intelligence) .bb-history-detail {
  font-size:12px; color:var(--bb-muted); margin-top:4px;}
.st-key-occupational-history .bb-history-months {
  grid-template-columns:repeat(auto-fill,minmax(min(100%,106px),1fr));}
.st-key-occupational-history .bb-history-month {
  padding:7px 8px; border:1px solid var(--bb-line); border-radius:5px;
  background:var(--bb-soft); font-size:12px;}
.st-key-occupational-history .bb-history-month.empty {
  background:var(--bb-page);}
.st-key-occupational-history .bb-history-month-heading {display:block; font-size:13px;}
.st-key-occupational-history .bb-history-month-count {color:var(--bb-accent);}
.st-key-occupational-history .bb-history-month-partial {
  border-bottom:2px dashed var(--bb-line-strong);}
.st-key-occupational-history .bb-history-legend {
  display:flex; flex-wrap:wrap; gap:6px 14px; margin-top:6px;
  color:var(--bb-muted); font-size:12px;}
.st-key-occupational-history .bb-history-legend span {
  display:inline-flex; align-items:center; gap:6px;}
.st-key-occupational-history .bb-history-legend i {
  box-sizing:border-box; width:12px; height:12px; padding:0;}
/* Occupational record table */
.st-key-occupational-roster {gap:0!important;}
.st-key-occupational-roster :is(.bb-record-header,[class*="st-key-occupational-record-"]) {
  display:grid; grid-template-columns:minmax(0,1fr) 94px;
  align-items:center; gap:10px; padding:6px 8px;}
.st-key-occupational-roster .bb-record-header {
  background:var(--bb-page); color:var(--bb-muted); font-size:12px; font-weight:650;
  border-radius:5px 5px 0 0;}
.st-key-occupational-roster [class*="st-key-occupational-record-"] {
  min-height:46px; border-top:1px solid var(--bb-line); font-size:13px;}
.st-key-occupational-roster [class*="st-key-occupational-record-"]:hover {
  background:var(--bb-page);}
.st-key-occupational-roster .bb-record-cells {
  display:grid; align-items:center; gap:10px;
  grid-template-columns:96px minmax(0,1fr) minmax(0,1.25fr)
    68px minmax(0,1.6fr) minmax(0,1fr);}
.st-key-occupational-roster .bb-record-cells > * {min-width:0; overflow-wrap:anywhere;}
.st-key-occupational-roster .bb-record-number {text-align:right; font-variant-numeric:tabular-nums;}
.st-key-occupational-roster .bb-record-actions {text-align:right;}
.st-key-occupational-roster .bb-record-mobile-label {display:none;}
@media (max-width:900px) {
  .st-key-occupational-roster .bb-record-header {display:none;}
  .st-key-occupational-roster .bb-record-cells {
    grid-template-columns:repeat(auto-fit,minmax(min(100%,125px),1fr));}
  .st-key-occupational-roster .bb-record-mobile-label {
    display:block; color:var(--bb-muted); font-size:11px; font-weight:650;}
  .st-key-occupational-roster .bb-record-number {text-align:left;}
}
:is(.st-key-occupational-export,.st-key-unit-report-export) {
  padding:12px 16px; background:var(--bb-page);}
:is(.st-key-occupational-export,.st-key-unit-report-export)
  [data-testid="stDownloadButton"] button {
  border-radius:6px; min-height:38px;}
:is(.st-key-occupational-export,.st-key-unit-report-export)
  [data-testid="stDownloadButton"] button[kind="primary"] {
  background:var(--bb-accent); border-color:var(--bb-accent); color:white;}
:is(.st-key-occupational-export,.st-key-unit-report-export)
  [data-testid="stDownloadButton"] button[kind="primary"]:hover {
  background:var(--bb-accent-hover);}
.st-key-occupational-history [class*="st-key-occupational-evidence-"] button {
  min-height:28px; padding:1px 8px; color:var(--bb-muted);}
/* Unit intelligence */
.st-key-unit-intelligence .st-key-unit-metrics {
  display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,128px),1fr));
  align-items:stretch; gap:8px;}
.st-key-unit-intelligence .st-key-unit-metrics > [data-testid="stLayoutWrapper"] {
  min-width:0; width:100%;}
.st-key-unit-intelligence [class*="st-key-unit-metric-"] {
  border:1px solid var(--bb-line); background:var(--bb-surface);
  border-radius:6px; padding:10px 12px 6px; gap:2px; height:100%; min-width:0;}
.st-key-unit-intelligence .bb-history-tile {
  display:grid; grid-template-rows:minmax(16px,auto) auto minmax(18px,auto);
  align-content:start; border:0; padding:0;}
.st-key-unit-intelligence .bb-history-tile .bb-label {line-height:1.25; margin:0;}
.st-key-unit-intelligence .bb-history-tile .bb-history-value {margin:0;}
.st-key-unit-intelligence .bb-history-detail {line-height:1.25;}
.st-key-unit-intelligence [class*="st-key-unit-metric-"] > :last-child {margin-top:auto;}
.st-key-unit-intelligence :is(.bb-unit-view,button[kind="tertiary"]) {
  display:inline-flex; align-items:center; color:var(--bb-accent); font-size:12px;
  font-weight:600; line-height:1.25; padding:0 3px; min-height:26px; text-decoration:none;}
.st-key-unit-intelligence button[kind="tertiary"] p {font-size:inherit; line-height:inherit;}
.st-key-unit-intelligence :is(.bb-unit-view,button[kind="tertiary"]):hover {
  color:var(--bb-accent-hover); text-decoration:underline;}
.st-key-unit-intelligence [class*="st-key-unit-event-"] {
  border-top:1px solid var(--bb-line); padding:8px 0;}
.st-key-unit-intelligence [class*="st-key-unit-documentation-"] {
  border:1px solid var(--bb-line); border-radius:6px; padding:7px 12px; gap:4px;}
.st-key-unit-intelligence [class*="st-key-unit-documentation-"]:has(button):hover {
  border-color:var(--bb-line-strong);}
.st-key-unit-intelligence .bb-unit-finding-title {font-weight:650; color:var(--bb-ink);}
.st-key-unit-intelligence .bb-unit-finding-count {
  display:inline-block; margin-left:7px; padding:1px 7px; border-radius:12px;
  background:var(--bb-subtle); color:var(--bb-ink); font-size:11px; font-weight:650;}
.st-key-unit-intelligence .bb-unit-finding-count.empty {
  background:transparent; color:var(--bb-muted); font-weight:400; padding-left:2px;}
.st-key-unit-intelligence .bb-unit-finding-detail {color:var(--bb-muted); font-size:12px;}
.st-key-unit-roster {--bb-unit-actions:104px; gap:0!important;}
.st-key-unit-roster :is([class*="st-key-unit-person-"],.bb-unit-table-header) {
  display:grid; grid-template-columns:minmax(0,1fr) var(--bb-unit-actions);
  align-items:center; gap:8px; padding:5px 6px;}
.st-key-unit-roster [class*="st-key-unit-person-"] {
  min-height:46px; border-top:1px solid var(--bb-line);}
.st-key-unit-roster [class*="st-key-unit-person-"]:hover {background:var(--bb-page);}
.st-key-unit-roster .bb-unit-table-header {
  background:var(--bb-page); border-radius:5px 5px 0 0; color:var(--bb-muted);
  font-weight:650; font-size:11px; line-height:1.25;}
.st-key-unit-roster .bb-unit-cells {
  display:grid; align-items:center; gap:6px;
  grid-template-columns:minmax(126px,1.15fr) 42px minmax(0,1.25fr) 69px
    73px 53px minmax(132px,1.3fr) 66px;}
.st-key-unit-roster .bb-unit-cells > * {min-width:0; overflow-wrap:break-word; hyphens:auto;}
.st-key-unit-roster :is(.bb-unit-table-header .bb-unit-cells > *, .bb-unit-num, .bb-unit-last) {
  white-space:nowrap;}
.st-key-unit-roster .bb-unit-data {font-size:13px; line-height:1.25;}
.st-key-unit-roster .bb-unit-name strong {display:block; font:650 13px/1.25 var(--bb-font);}
.st-key-unit-roster .bb-unit-name small {display:block; color:var(--bb-muted); font-size:10px;}
.st-key-unit-roster .bb-unit-name .bb-unit-section-narrow {display:none;}
.st-key-unit-roster .bb-unit-num {text-align:right; font-variant-numeric:tabular-nums;}
.st-key-unit-roster .bb-unit-actions-heading {text-align:right;}
.st-key-unit-roster [class*="st-key-unit-row-actions-"] {justify-content:flex-end; gap:2px;}
.st-key-unit-roster [class*="st-key-unit-row-actions-"] button {
  font-size:11px; white-space:nowrap;}
.st-key-unit-roster .bb-unit-pill {
  display:inline-block; border-radius:4px; padding:2px 5px;
  background:var(--bb-subtle); color:var(--bb-muted); font-size:11px; line-height:1.2;
  max-width:100%; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;
  vertical-align:middle;}
.st-key-unit-roster .bb-unit-pill.review {color:var(--bb-review); background:#E8EDF1;}
.st-key-unit-roster .bb-unit-pill.medical {color:var(--bb-followup); background:#F5EDE1;}
.st-key-unit-roster .bb-unit-pill.urgent {color:var(--bb-urgent); background:#F6E7E7;}
.st-key-unit-roster .bb-unit-pill.empty {background:transparent; padding:0;}
@media (max-width:850px) {
  .st-key-unit-roster .bb-unit-cells {
    grid-template-columns:minmax(110px,1.45fr) 42px 69px
      53px minmax(0,1.35fr) 66px;}
  .st-key-unit-roster :is(.bb-unit-role,.bb-unit-last) {display:none;}
}
@media (max-width:580px) {
  .st-key-unit-roster {--bb-unit-actions:90px;}
  .st-key-unit-roster .bb-unit-cells {gap:4px; grid-template-columns:repeat(5,minmax(0,1fr));}
  .st-key-unit-roster .bb-unit-section {display:none;}
  .st-key-unit-roster .bb-unit-name .bb-unit-section-narrow {display:block;}
  .st-key-unit-roster .bb-unit-table-header .bb-unit-cells > * {white-space:normal;}
}
.st-key-unit-intelligence :is(#unit-activity,#unit-personnel,#unit-documentation) {
  scroll-margin-top:80px;}
:is(.st-key-resolve-workspace,.st-key-import-workspace) {
  background:var(--bb-surface); border:1px solid var(--bb-line);
  border-radius:8px; padding:16px 20px;}
:is(.st-key-resolve-workspace,.st-key-import-workspace) .bb-history-tiles {
  display:grid; gap:8px; grid-template-columns:repeat(auto-fit,minmax(min(100%,140px),1fr));}
.st-key-import-workspace .bb-history-tile {
  border:1px solid var(--bb-line); background:var(--bb-surface);
  border-radius:5px; padding:10px;}
.st-key-import-workspace .bb-history-value {font:600 24px Georgia,serif;}
.st-key-resolve-comparison [class*="st-key-resolve-field-"] {
  padding:6px 2px; border-top:1px solid var(--bb-line);}
.st-key-resolve-workspace .bb-pill.evidence-state {
  border-radius:9px; padding:2px 6px; font-size:11px; line-height:1.3;
  background:var(--bb-subtle);}
.st-key-resolve-workspace .bb-pill.documented {color:var(--bb-approved); background:#E9F1EC;}
.st-key-resolve-workspace .bb-pill.unknown {color:var(--bb-followup); background:#F5EDE1;}
.st-key-resolve-workspace .bb-pill.conflict {color:var(--bb-urgent); background:#F6E7E7;}
/* Pass 2: shell polish. Style-only st.html/markdown blocks must not add layout gaps. */
[data-testid="stElementContainer"]:has(> [data-testid="stHtml"] > style:only-child),
[data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] style:only-child) {
  display:none!important;}
.block-container, [data-testid="stMainBlockContainer"] {padding-top:0!important;}
/* Single-line action labels only; list rows and calendar days keep their line breaks. */
:is(.st-key-symptom-log, .st-key-log-action, .st-key-page-actions, .st-key-section-actions,
  .st-key-resolve-create) button p,
[data-testid="stDownloadButton"] button p {white-space:nowrap;}
.st-key-page-header {padding:16px 0 12px;}
.st-key-page-header [data-testid="stVerticalBlock"] {gap:2px;}
.st-key-page-breadcrumbs {min-height:24px;}
.st-key-page-breadcrumbs [data-testid="stPageLink"] a {padding:0 2px; min-height:24px;}
.st-key-page-breadcrumbs [data-testid="stPageLink"] :is(p,span) {
  font-size:12px!important; line-height:1.25; color:var(--bb-muted)!important;}
.st-key-page-breadcrumbs [data-testid="stPageLink"] [data-testid="stIconMaterial"] {display:none;}
.st-key-page-breadcrumbs .bb-crumb {color:var(--bb-muted);}
.st-key-page-breadcrumbs [data-testid="stButton"] button:hover p {
  color:var(--bb-accent); text-decoration:underline;}
/* Case-review progress strip: steps reflect stored state only. */
.bb-steps {display:flex; flex-wrap:wrap; gap:0; margin:0 0 4px; padding:0; list-style:none;
  border:1px solid var(--bb-line); border-radius:6px; background:var(--bb-surface);
  overflow:hidden;}
.bb-steps li {flex:1 1 150px; display:flex; align-items:center; gap:8px; padding:10px 14px;
  font-size:13px; color:var(--bb-muted); border-right:1px solid var(--bb-line); min-width:0;}
.bb-steps li:last-child {border-right:0;}
.bb-steps .bb-step-mark {flex:none; width:22px; height:22px; border-radius:50%;
  display:inline-flex; align-items:center; justify-content:center; font-size:12px; font-weight:650;
  border:1px solid var(--bb-line-strong); background:var(--bb-surface); color:var(--bb-muted);}
.bb-steps .done {color:var(--bb-ink);}
.bb-steps .done .bb-step-mark {background:var(--bb-approved); border-color:var(--bb-approved);
  color:white;}
.bb-steps .current {color:var(--bb-ink); font-weight:650; background:var(--bb-soft);
  box-shadow:inset 0 -2px 0 var(--bb-accent);}
.bb-steps .current .bb-step-mark {border-color:var(--bb-accent); color:var(--bb-accent);}
.bb-steps .bb-step-state {display:block; font-size:11px; font-weight:400; color:var(--bb-muted);}
/* Proposed change: Unknown -> documented value. */
.bb-change {display:inline-flex; align-items:center; gap:6px; flex-wrap:wrap;}
.bb-change .bb-before {color:var(--bb-muted); text-decoration:line-through;
  text-decoration-color:#B9C0C6;}
.bb-change .bb-after {font-weight:650; color:var(--bb-ink);}
.bb-change .bb-arrow {color:var(--bb-muted);}
.bb-summary-line {font-size:13px; color:var(--bb-muted); margin:2px 0 6px;}
.bb-summary-line strong {color:var(--bb-ink); font-weight:650;}
.st-key-resolve-comparison [class*="st-key-resolve-field-"] {
  border-top:1px solid var(--bb-line); padding:8px 0;}
.st-key-resolve-comparison [class*="st-key-resolve-field-"]:has([data-testid="stRadio"]) {
  background:#FBF6F6; box-shadow:inset 3px 0 0 #E2BDBD; padding:8px 8px;}
.bb-table-head {font-size:11px; font-weight:650; letter-spacing:.04em; text-transform:uppercase;
  color:var(--bb-muted);}
/* Import groups and compact record rows. */
.bb-group-title {display:flex; align-items:center; gap:8px; margin:12px 0 4px;
  font-size:14px; font-weight:650;}
[class*="st-key-import-record-"] {border:1px solid var(--bb-line); border-radius:6px;
  background:var(--bb-surface); padding:10px 14px; gap:2px!important;}
[class*="st-key-import-record-needs_attention-"] {box-shadow:inset 3px 0 0 var(--bb-followup);}
.bb-record-meta {font-size:12px; color:var(--bb-muted);}
/* Version timeline for record history. */
.bb-version {position:relative; padding:0 0 4px 22px;}
.bb-version::before {content:""; position:absolute; left:6px; top:6px; bottom:-10px;
  border-left:1px solid var(--bb-line-strong);}
.bb-version::after {content:""; position:absolute; left:2px; top:5px; width:9px; height:9px;
  border-radius:50%; background:var(--bb-surface); border:2px solid var(--bb-review);}
.bb-version.superseded {opacity:.78;}
.bb-version.current::after {background:var(--bb-approved); border-color:var(--bb-approved);}
.bb-version .bb-version-title {font-weight:650; font-size:14px;}
.bb-version .bb-version-meta {font-size:12px; color:var(--bb-muted);}
.bb-success {border:1px solid #BFD3C6; background:#F1F6F3; border-radius:6px; padding:12px 16px;
  color:var(--bb-ink); font-size:14px;}
.bb-success strong {color:var(--bb-approved);}
.bb-change-table {width:100%; border-collapse:collapse; font-size:13px; margin:6px 0 10px;}
.bb-change-table th {text-align:left; font-size:11px; font-weight:650; text-transform:uppercase;
  letter-spacing:.04em; color:var(--bb-muted); border-bottom:1px solid var(--bb-line);
  padding:6px 8px;}
.bb-change-table td {border-bottom:1px solid var(--bb-line); padding:7px 8px;}
.st-key-surface-person-insights [class*="st-key-attention-band-"] {padding:8px 12px!important;}
.st-key-surface-person-insights [class*="st-key-attention-band-"] p {margin:0; font-size:14px;}
.st-key-resolve-workspace, .st-key-import-workspace {
  border:0!important; background:transparent!important; padding:0!important;
  box-shadow:none!important;}
.bb-doc-legend {font-size:12px; color:var(--bb-muted); margin:4px 0;}
/* Final polish */
[data-testid="stHeaderActionElements"], h1 a[href^="#"], h2 a[href^="#"], h3 a[href^="#"] {
  display:none!important;}
[class*="st-key-nav-item-inbox-"] {position:relative;}
[class*="st-key-nav-item-inbox-"] [data-testid="stPageLink"] a {padding-right:34px;}
[class*="st-key-nav-item-inbox-"] [data-testid="stElementContainer"]:has(.bb-nav-count) {
  position:absolute; right:8px; top:50%; transform:translateY(-50%); width:auto!important;
  pointer-events:none;}
.bb-nav-count {display:inline-block; min-width:18px; padding:0 5px; border-radius:9px;
  background:var(--bb-accent); color:white; font-size:11px; font-weight:650; line-height:18px;
  text-align:center; font-variant-numeric:tabular-nums;}
[class*="st-key-ask-workspace-"] {margin:0; padding:20px; gap:10px;}
[class*="st-key-ask-workspace-"] h3 {font-size:17px!important; padding:0!important;}
[class*="st-key-ask-results-"] {background:var(--bb-surface); border:1px solid var(--bb-line);
  border-radius:6px; padding:20px; margin-top:16px;}
.st-key-surface-attention [class*="st-key-listrow-"] [data-testid="stButton"] button {
  padding-top:8px; padding-bottom:8px;}
.st-key-surface-attention [class*="st-key-listrow-"] button p {line-height:1.4;}
.st-key-surface-attention [class*="st-key-listrow-"] button p strong {font-size:14px;}
[class*="st-key-surface-"] {padding:16px 20px;}
@media (max-width:850px) {[class*="st-key-surface-"] {padding:16px;}}
.st-key-unit-intelligence .bb-unit-finding-detail {line-height:1.35;}
.st-key-unit-intelligence [class*="st-key-unit-documentation-"] {padding:6px 12px;}
.st-key-unit-report-export {gap:2px;}
.st-key-unit-intelligence [class*="st-key-unit-metric-"] button p {
  font-size:12px!important; font-weight:600;}
.st-key-unit-intelligence [class*="st-key-unit-metric-"] :is(.bb-unit-view,button) {padding:0;}
.st-key-unit-report-export [data-testid="stCaptionContainer"] p {
  text-align:right; font-size:12px; margin:0;}
.st-key-review-queue {gap:0!important; background:var(--bb-surface);
  border:1px solid var(--bb-line); border-radius:6px; padding:4px 12px;}
.st-key-review-queue :is([class*="st-key-review-queue-row-"],.bb-queue-header) {
  display:grid; grid-template-columns:minmax(0,1fr) 112px; align-items:center; gap:8px;
  padding:8px 4px;}
.st-key-review-queue [class*="st-key-review-queue-row-"] {
  border-top:1px solid var(--bb-line); min-height:52px;}
.st-key-review-queue [class*="st-key-review-queue-row-"]:hover {background:var(--bb-page);}
.st-key-review-queue .bb-queue-header {color:var(--bb-muted); font-size:11px; font-weight:650;
  text-transform:uppercase; letter-spacing:.04em;}
.bb-queue-cells {display:grid; align-items:center; gap:12px;
  grid-template-columns:96px minmax(0,1.5fr) minmax(0,1fr) minmax(0,1.5fr) 190px;}
.bb-queue-cells > * {min-width:0; overflow-wrap:break-word;}
.bb-queue-data {font-size:13px; line-height:1.35;}
.bb-queue-record strong {display:block; font-weight:650;}
.bb-queue-record small, .bb-queue-source {color:var(--bb-muted); font-size:12px;}
.bb-queue-record small {display:block;}
.bb-queue-date {font-variant-numeric:tabular-nums; white-space:nowrap;}
.bb-queue-action {text-align:right;}
.st-key-review-queue [class*="st-key-review-queue-row-"] [data-testid="stButton"] {
  display:flex; justify-content:flex-end;}
.st-key-review-queue button[kind="tertiary"] {color:var(--bb-accent); font-weight:600;}
.st-key-review-queue button[kind="tertiary"] p {
  font-size:13px; white-space:nowrap; color:var(--bb-accent); font-weight:600;}
@media (max-width:900px) {
  .bb-queue-cells {grid-template-columns:88px minmax(0,1fr) minmax(0,1fr);}
  .bb-queue-cells > :nth-child(3), .bb-queue-cells > :nth-child(4) {display:none;}
}
.st-key-evidence-map {border:1px solid var(--bb-line); border-radius:6px;
  background:var(--bb-surface); padding:12px 16px; gap:6px;}
.st-key-evidence-map [data-testid="stMermaidChart"] {background:var(--bb-surface);}
/* Field-record identity: warm paper, ledger calendar, record typography. */
html, body, [data-testid="stApp"] {font-size:15px; -webkit-font-smoothing:antialiased;}
p, li, label, input, textarea, button {font-feature-settings:"tnum" 1, "lnum" 1;}
.bb-id, code.bb-id {font-family:var(--bb-mono)!important; font-size:.86em; letter-spacing:-.01em;
  color:var(--bb-ink); background:transparent; padding:0;}
small.bb-id {color:var(--bb-muted);}
.st-key-page-header h1 {font-size:30px!important; font-weight:700!important;
  letter-spacing:-.02em;}
.st-key-page-header {border-bottom:1px solid var(--bb-line); margin-bottom:12px;
  padding-bottom:14px!important;}
.bb-eyebrow {font-size:11px; font-weight:700; letter-spacing:.12em; text-transform:uppercase;
  color:var(--bb-accent); margin:0 0 2px;}
.bb-section-title {font-size:15px!important; font-weight:700!important; letter-spacing:.005em;}
/* Paper surfaces: square-ish corners, warm hairline, a faint lift instead of a shadow card. */
.st-key-proposed-draft, .st-key-decision-summary, .st-key-approval-summary,
[class*="st-key-surface-"], .st-key-ai-workspace, [class*="st-key-ask-workspace-"],
[class*="st-key-ask-results-"], .st-key-review-queue, .st-key-evidence-map,
.st-key-unit-intelligence [class*="st-key-unit-metric-"] {
  border-radius:4px!important; box-shadow:0 1px 0 rgba(36,39,43,.05);}
[class*="st-key-surface-"] :is(h2.bb-section-title) {padding-bottom:6px!important;}
.st-key-surface-org-day, .st-key-surface-person-day {border-top:3px solid var(--bb-accent);}
/* Metric tiles: label, a confident figure, one line of context. */
.st-key-unit-intelligence .bb-history-value {font-size:28px; font-weight:650;
  letter-spacing:-.02em; line-height:1.15;}
.bb-label {letter-spacing:.06em;}
/* Ledger calendar: a dated grid with hairline rows, numbers set like a paper diary. */
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stHorizontalBlock"] {gap:0!important;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"] {
  border-top:1px solid var(--bb-line); padding:3px;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stColumn"]:not(:last-child)
  [class*="st-key-day-"] {border-right:1px solid var(--bb-subtle);}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"] button {
  width:100%!important; height:46px; min-height:46px; border-radius:3px;
  align-items:flex-start; justify-content:flex-start; padding:4px 7px;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"] button > div {
  justify-content:flex-start; width:100%;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"] button p {
  text-align:left; font-size:14px; font-weight:500; padding-top:0; height:auto;
  line-height:1.25;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"] button p::after {display:none;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"] button p span {
  font-size:11px; letter-spacing:2px;}
:is(.st-key-cal-org,.st-key-cal-person) button[kind="primary"] {
  background:var(--bb-accent)!important;}
:is(.st-key-cal-org,.st-key-cal-person) button[kind="primary"]:hover {
  background:var(--bb-accent-hover)!important;}
:is(.st-key-cal-org,.st-key-cal-person) [class*="st-key-day-"][class*="-today"]
  button:not([kind="primary"]) {outline:0; box-shadow:inset 0 0 0 1px var(--bb-accent);}
:is(.st-key-cal-org,.st-key-cal-person) button:focus-visible {
  outline:2px solid var(--bb-accent)!important; outline-offset:1px;}
.bb-weekday {font-size:11px; font-weight:700; letter-spacing:.1em; text-transform:uppercase;
  text-align:left; padding:0 10px 6px; color:var(--bb-muted);}
.bb-month {font-size:20px; font-weight:700; letter-spacing:-.01em;}
.bb-month .bb-year {font-family:var(--bb-mono); font-size:15px; font-weight:500;
  color:var(--bb-muted); margin-left:6px;}
:is(.st-key-cal-org,.st-key-cal-person) [data-testid="stCaptionContainer"] {
  border-top:1px solid var(--bb-line); padding-top:8px;}
/* Focus is always visible for keyboard users. */
button:focus-visible, a:focus-visible, [role="tab"]:focus-visible {
  outline:2px solid var(--bb-accent)!important; outline-offset:2px;}
/* Review queue and record history read as a register. */
.st-key-review-queue .bb-queue-header, .st-key-unit-roster .bb-unit-table-header {
  background:var(--bb-subtle);}
.bb-version .bb-version-title {font-size:14px;}
[data-testid="stMermaidChart"] img {filter:none;}
</style>
"""


def install() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def page_layout(mode: Literal["wide", "focused"]) -> None:
    """Set the page's readable width while preserving the common shell and gutters."""
    width = {"wide": 1360, "focused": 960}[mode]
    nav = (
        ".st-key-app-nav{width:min(1312px,calc(100vw - 64px))!important;"
        "max-width:none!important;left:50%;transform:translateX(-50%)}"
        if mode == "focused"
        else ""
    )
    st.html(f"<style>.block-container{{max-width:{width}px!important}}{nav}</style>")


@contextmanager
def layout_columns(key: str, weights: Sequence[float]) -> Iterator[list[DeltaGenerator]]:
    with st.container(key=f"layout-split-{key}"):
        yield st.columns(weights, gap="medium")


def page_header(
    title: str,
    subtitle: str | None = None,
    *,
    breadcrumb: Sequence[tuple[str, Callable[[], None] | StreamlitPage | None]] = (),
    actions: Callable[[], None] | None = None,
    avatar: str | None = None,
    eyebrow: str | None = None,
) -> None:
    with st.container(key="page-header"):
        if breadcrumb:
            with st.container(key="page-breadcrumbs", horizontal=True, vertical_alignment="center"):
                for index, (name, target) in enumerate(breadcrumb):
                    if index:
                        st.markdown(
                            '<span class="bb-crumb">/</span>',
                            unsafe_allow_html=True,
                            width="content",
                        )
                    if callable(target):
                        if st.button(
                            markdown_text(name), key=f"page-crumb-{index}", type="tertiary"
                        ):
                            target()
                    elif target is not None:
                        st.page_link(target, label=markdown_text(name))
                    else:
                        st.markdown(
                            f'<span class="bb-crumb">{escape(name)}</span>',
                            unsafe_allow_html=True,
                            width="content",
                        )
        with st.container(key="page-title-line", horizontal=True, vertical_alignment="center"):
            with st.container(horizontal=True, vertical_alignment="center", width="content"):
                if avatar:
                    profile(avatar)
                with st.container(width="content"):
                    if eyebrow:
                        st.markdown(
                            f'<div class="bb-eyebrow">{escape(eyebrow)}</div>',
                            unsafe_allow_html=True,
                        )
                    st.markdown(f"<h1>{escape(title)}</h1>", unsafe_allow_html=True)
                    if subtitle:
                        compact_line(subtitle, muted=True)
            if actions is not None:
                with st.container(
                    key="page-actions",
                    horizontal=True,
                    horizontal_alignment="right",
                    width="content",
                ):
                    actions()


def section_title(
    title: str, *, anchor: str | None = None, action: Callable[[], None] | None = None
) -> None:
    identifier = f' id="{escape(anchor)}"' if anchor else ""
    markup = f'<h2 class="bb-section-title"{identifier}>{escape(title)}</h2>'
    if action is None:
        st.markdown(markup, unsafe_allow_html=True)
    else:
        with st.container(key="section-title-line", horizontal=True, vertical_alignment="center"):
            st.markdown(markup, unsafe_allow_html=True, width="content")
            with st.container(key="section-actions", width="content"):
                action()


def status_tag(text: str, tone: str = "") -> str:
    return f'<span class="bb-status-tag {escape(tone)}">{escape(text)}</span>'


RESOLUTION_STEPS = (
    "Documentation gap",
    "Supplemental evidence",
    "Proposed correction",
    "Human review",
    "Approved",
)


def resolution_progress(
    *,
    gap: bool,
    evidence: bool,
    in_review: bool,
    approved: bool,
) -> tuple[tuple[str, str], ...]:
    """Step states derived from stored facts only; a later step is never shown done early.

    The proposal step completes only when a correction draft exists, and human review completes
    only when that correction is approved.
    """
    reached = (gap, evidence, in_review, approved, approved)
    if approved:
        return tuple((name, "done") for name in RESOLUTION_STEPS)
    done = 0
    while done < len(reached) and reached[done]:
        done += 1
    return tuple(
        (name, "done" if index < done else "current" if index == done else "todo")
        for index, name in enumerate(RESOLUTION_STEPS)
    )


def progress_strip_html(steps: Sequence[tuple[str, str]]) -> str:
    labels = {"done": "Complete", "current": "Current step", "todo": "Not started"}
    items = "".join(
        f'<li class="{escape(state)}"><span class="bb-step-mark" aria-hidden="true">'
        f"{'&#10003;' if state == 'done' else index}</span><span>{escape(name)}"
        f'<span class="bb-step-state">{labels[state]}</span></span></li>'
        for index, (name, state) in enumerate(steps, start=1)
    )
    return f'<ol class="bb-steps" aria-label="Resolution progress">{items}</ol>'


def change_html(before: str, after: str) -> str:
    """A proposed or approved value change, readable without colour."""
    if before == after:
        return f'<span class="bb-change"><span class="bb-after">{escape(after)}</span></span>'
    return (
        f'<span class="bb-change"><span class="bb-before">{escape(before)}</span>'
        f'<span class="bb-arrow" aria-label="changes to">&rarr;</span>'
        f'<span class="bb-after">{escape(after)}</span></span>'
    )


def surface(key: str):
    return st.container(key=f"surface-{key}")


def profile(name: str) -> None:
    # Neutral initials: colour on this page is reserved for state and action.
    palette = (
        ("#E6E9EC", "#3E4750"),
        ("#ECEFF1", "#4A535C"),
        ("#E3E7EA", "#52687A"),
    )
    background, foreground = palette[crc32(name.encode()) % len(palette)]
    words = name.split()
    initials = (words[0][0] + words[-1][0]).upper() if words else ""
    st.markdown(
        f'<div class="bb-avatar" aria-hidden="true" '
        f'style="background:{background};color:{foreground}">{escape(initials)}</div>',
        unsafe_allow_html=True,
        width="content",
    )


def empty_state() -> None:
    with st.container(key="empty-review"):
        st.markdown(":material/inbox:")
        st.markdown(
            '<p class="bb-empty-title">Nothing waiting for review</p>'
            '<p class="bb-empty-body">'
            "Drafts you save for later and reconstructed records awaiting approval "
            "will appear here.</p>",
            unsafe_allow_html=True,
        )


def analysis_date(selected: date | None = None) -> date:
    return selected if selected is not None else DEMO_STORY_DATE


def use_suggested_replay(has_replay: bool, live_available: bool) -> bool:
    return has_replay and (
        os.environ.get("BLASTBRIDGE_DEMO_MODE", "").lower() == "replay" or not live_available
    )


def with_demo_fallback(
    live: Callable[[], AnalystRun],
    replay: Callable[[], AnalystRun],
    *,
    replay_name: str = "suggested",
    replay_index: int = 0,
) -> tuple[AnalystRun, bool]:
    if replay_name == "log_event" or replay_index > 0:
        return live(), False
    try:
        result = live()
    except ProviderError:
        return replay(), True
    return (replay(), True) if result.provider_error else (result, False)


def image_with_demo_fallback(
    live: Callable[[], IntakeResult],
    replay: Callable[[], IntakeResult] | None,
    *,
    live_available: bool,
) -> tuple[IntakeResult, bool]:
    if use_suggested_replay(replay is not None, live_available):
        assert replay is not None
        return replay(), False
    if not live_available:
        raise ValueError("Live AI isn't available for this image. Use manual entry.")
    if replay is None:
        return live(), False
    try:
        result = live()
    except ProviderError:
        return replay(), True
    return (replay(), True) if result.provider_error else (result, False)


def signal_display(signal: Signal, names: Mapping[str, str]) -> str:
    if signal.name == "participant_overlap":
        return "Shared participants: " + ", ".join(
            names.get(person_id, "Shared participant") for person_id in signal.evidence
        )
    if signal.name == "same_context" and len(signal.evidence) == 2:
        return "Same activity and context: " + " · ".join(
            evidence_display(field, value, {})
            for field, value in zip(
                ("event_type", "training_context"), signal.evidence, strict=True
            )
        )
    if signal.name == "same_location":
        return "Same location: " + "; ".join(signal.evidence)
    return "Shared recorded evidence"


def source_label(index: int, on_date: date) -> str:
    return f"Range record {'A' if index == 0 else 'B'} · {on_date:%d %b %Y}"


def symptom_prefill(proposal: SymptomProposal) -> tuple[dict[str, object], tuple[str, ...]]:
    values: dict[str, object] = {}
    labels = []
    for key, label, value in (
        ("sym_w_event", "Linked event", proposal.event_id),
        ("sym_w_relationship", "Temporal relationship", proposal.temporal_relationship),
        ("sym_w_date", "Report date", proposal.report_date),
        ("sym_w_persistence", "Persistence", proposal.persistence),
        ("sym_w_impact", "Functional impact", proposal.functional_impact),
        ("sym_w_source", "Source", proposal.source),
        ("sym_w_note", "Note", proposal.note),
    ):
        if value is not None:
            values[key] = value
            labels.append(label)
    if proposal.symptoms:
        values.update({f"sym_w_s_{item.value}": True for item in proposal.symptoms})
        labels.append("Symptoms")
    return values, tuple(labels)


def intake_result_for_mode(
    result: IntakeResult | None, stored_mode: str | None, entry_mode: str
) -> IntakeResult | None:
    return result if stored_mode == entry_mode else None


def navigation_section(page_key: str) -> str | None:
    return {
        "dashboard": "dashboard",
        "unit": "unit",
        "new": "dashboard",
        "history": "history",
        "person": "history",
        "occupational": "history",
        "followup": "history",
        "inbox": "inbox",
        "review": "inbox",
        "resolve": "inbox",
        "import": "inbox",
    }.get(page_key)


def missing_training_information(draft: TrainingEventDraft) -> tuple[str, ...]:
    """Give missing count and location fields a consistent record label."""
    missing = tuple(
        f"{crew.crew_name} activity count: Unknown"
        for crew in draft.crews
        if crew.physical_event_count is None
    )
    return (*missing, "Location: Unknown") if draft.location_unit is None else missing


def import_reference_text(ref: ExternalRef) -> str:
    """Display the captured import origin without abbreviating its external identity."""
    rows = ", ".join(str(row) for row in ref.rows)
    row_label = "row" if len(ref.rows) == 1 else "rows"
    return f"{ref.source_system} · {ref.external_record_id} · {ref.file_name} · {row_label} {rows}"


def training_provenance(event: TrainingEvent, supplement: TrainingEvent | None = None) -> str:
    """Display approved provenance using the captured correction or import identifiers."""
    if event.amends and event.status in (EventStatus.APPROVED, EventStatus.SUPERSEDED):
        supplement_id = next(
            (key for key in event.reconstructed_from or () if key != event.amends),
            "supplement not recorded",
        )
        source = supplement_id
        if supplement is not None and supplement.external_ref is not None:
            ref = supplement.external_ref
            source = f"{ref.source_system} {ref.external_record_id}"
        text = f"Correction — human approved · from {event.amends} + {source}"
        if event.status is EventStatus.SUPERSEDED and event.superseded_by:
            text += f" · superseded by {event.superseded_by}"
        return text
    if event.status is EventStatus.APPROVED and event.external_ref is not None:
        ref = event.external_ref
        return (
            f"Organizational record — imported ({ref.source_system} {ref.external_record_id}), "
            "human approved"
        )
    if event.amends and event.status is EventStatus.DRAFT:
        return f"Correction of {event.amends} · awaiting human approval"
    return provenance_text(event.intake_source, event.status, event.superseded_by)


def captured_timestamp(value: str) -> str:
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return value
    if timestamp.tzinfo is None:
        return timestamp.strftime("%d %b %Y %H:%M")
    return timestamp.astimezone(UTC).strftime("%d %b %Y %H:%M UTC")


def import_row_values(data: bytes) -> dict[int, dict[str, str]]:
    """Read raw display values for the line numbers reported by import preview."""
    values: dict[int, dict[str, str]] = {}
    try:
        reader = csv.reader(StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(next(reader, ())) != HEADER:
            return values
        while True:
            line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            if len(row) == len(HEADER):
                values[line] = dict(zip(HEADER, (cell.strip() for cell in row), strict=True))
    except (UnicodeDecodeError, csv.Error):
        return values
    return values


def import_finding_text(finding: ImportFinding, values: Mapping[int, Mapping[str, str]]) -> str:
    prefix = f"Row {finding.row} · " if finding.row is not None else ""
    if finding.row is None or finding.field is None:
        return prefix + finding.message
    fields = values.get(finding.row, {})
    if finding.field not in fields:
        return prefix + finding.message
    raw = json.dumps(fields[finding.field], ensure_ascii=False)
    message = (
        "no unique roster match"
        if finding.code in ("unresolved_participant", "ambiguous_participant")
        else finding.message
    )
    return f"{prefix}{finding.field.replace('_', ' ')} {raw} — {message}"


def summary_tile_html(label: str, value: str, detail: str) -> str:
    """Render a tile using escaped labels and values."""
    value_style = "bb-history-value" if value.isdecimal() else "bb-history-value is-text"
    return (
        f'<div class="bb-history-tile"><div class="bb-label">{escape(label)}</div>'
        f'<div class="{value_style}">{escape(one_line(value))}</div>'
        f'<div class="bb-history-detail">{escape(detail)}</div></div>'
    )


_RECORD_COLUMNS = ("Date", "Weapon", "Role / crew", "Count", "Provenance", "Evidence")
OCCUPATIONAL_RECORD_HEADER = (
    '<div class="bb-record-header"><div class="bb-record-cells">'
    + "".join(
        f'<span class="bb-record-number">{title}</span>'
        if title == "Count"
        else f"<span>{title}</span>"
        for title in _RECORD_COLUMNS
    )
    + '</div><span class="bb-record-actions">Actions</span></div>'
)


def occupational_record_cells(record: HistoryRecord, provenance: str) -> str:
    """Display an approved participation record as safe responsive table cells."""
    count = (
        status_tag("Unknown", "unknown")
        if record.physical_event_count is None
        else str(record.physical_event_count)
    )
    values = (
        record.event_date.strftime("%d %b %Y"),
        escape(one_line(record.weapon_name)),
        escape(one_line(f"{human_label(record.participation_role)} · {record.crew_name}")),
        count,
        escape(one_line(provenance)),
        escape(", ".join(record.evidence_refs)),
    )
    cells = []
    for title, value in zip(_RECORD_COLUMNS, values, strict=True):
        css = ' class="bb-record-number"' if title == "Count" else ""
        cells.append(f'<div{css}><span class="bb-record-mobile-label">{title}</span>{value}</div>')
    return f'<div class="bb-record-cells">{"".join(cells)}</div>'


def occupational_summary_html(
    summary: HistorySummary, period_end: date, *, filtered: bool = False
) -> str:
    """Format the approved-record summary as a responsive row of tiles."""
    first, last = summary.all_recorded_first_date, summary.all_recorded_last_date
    span = f"{first:%d %b %Y} – {last:%d %b %Y}" if first and last else "No approved records"
    weapons = " · ".join(summary.weapon_systems) or "None recorded"
    sources = " · ".join(
        f"{record_source_label(source)} ({count})" for source, count in summary.sources.items()
    )
    tiles = (
        (
            "Approved events",
            str(summary.approved_events),
            f"{summary.distinct_event_days} distinct event days",
        ),
        ("Weapon systems", weapons, ""),
        (
            "Activity counts",
            f"{summary.known_count_records} known · {summary.unknown_count_records} Unknown",
            "",
        ),
        ("Evidence sources", sources or "None recorded", ""),
    )
    content = "".join(summary_tile_html(*tile) for tile in tiles)
    span_label = (
        "Matching approved records in period"
        if filtered
        else f"All approved records through {period_end:%d %b %Y}:"
    )
    all_records = summary_tile_html(span_label, span, "not service coverage")
    return f'<div class="bb-history-tiles">{all_records}{content}</div>'


def occupational_months_html(months: Sequence[MonthCoverage]) -> str:
    """Format calendar coverage with labels that convey status without color."""
    legend = (
        '<div class="bb-history-legend">'
        '<span><i class="bb-history-month"></i>Records available</span>'
        '<span><i class="bb-history-month empty"></i>No records available</span>'
        '<span><i class="bb-history-month bb-history-month-partial"></i>Partial month</span>'
        "</div>"
    )
    cells = []
    for month in months:
        available = month.state == "records_available"
        css = "bb-history-month" if available else "bb-history-month empty"
        count = f"{month.records} {'record' if month.records == 1 else 'records'}"
        state = (
            f'<strong class="bb-history-month-count">{count}</strong>'
            if available
            else "No records available"
        )
        partial = ' <span class="bb-history-detail">Partial</span>' if month.partial else ""
        if month.partial:
            css += " bb-history-month-partial"
        cells.append(
            f'<div class="{css}"><strong class="bb-history-month-heading">'
            f"{month.label}{partial}</strong>{state}</div>"
        )
    return f'{legend}<div class="bb-history-months">{"".join(cells)}</div>'


UNIT_PERSONNEL_FILTERS = {
    "all": "All",
    "priority": "Occupational review priority",
    "followup": "Follow-up suggested/urgent",
    "insufficient": "Insufficient history",
    "unknown": "Unknown counts",
}


def unit_metric_tiles(metrics: UnitMetrics) -> tuple[tuple[str, str, str, str], ...]:
    """Format each unit metric with its drill-down destination."""
    days = "day" if metrics.distinct_event_days == 1 else "days"
    drafts = "draft" if metrics.pending_drafts == 1 else "drafts"
    shared = "event" if metrics.possible_shared_events == 1 else "events"
    return (
        ("all", "Personnel in scope", str(metrics.personnel), "Roster members"),
        (
            "activity",
            "Approved events",
            str(metrics.approved_events),
            f"{metrics.distinct_event_days} distinct event {days}",
        ),
        (
            "priority",
            "Occupational review priority",
            str(metrics.elevated_pattern),
            "Occupational pattern only — not medical",
        ),
        (
            "unknown_activity_count",
            "Unknown counts",
            str(metrics.unknown_count_records),
            "Approved events with a crew count missing",
        ),
        (
            "pending_drafts",
            "Pending review",
            str(metrics.pending_drafts),
            f"{metrics.pending_drafts} {drafts} · "
            f"{metrics.possible_shared_events} possible shared {shared}",
        ),
    )


def unit_finding_summary_html(finding: Finding) -> str:
    """Show the finding and its explanation as one summary."""
    count = str(finding.count) if finding.count else "None found"
    css = "bb-unit-finding-count" if finding.count else "bb-unit-finding-count empty"
    return (
        f'<div><span class="bb-unit-finding-title">{escape(one_line(finding.title))}</span>'
        f'<span class="{css}">{count}</span></div>'
        f'<div class="bb-unit-finding-detail">{escape(one_line(finding.detail))}</div>'
    )


UNIT_PERSONNEL_HEADER_HTML = (
    '<div class="bb-unit-table-header"><div class="bb-unit-cells">'
    '<span>Name</span><span class="bb-unit-section">Section</span>'
    '<span class="bb-unit-role">Role</span><span class="bb-unit-num">Events / days</span>'
    '<span class="bb-unit-last">Last record</span><span class="bb-unit-num">Unknown</span>'
    "<span>Occupational pattern</span><span>Follow-up</span>"
    '</div><span class="bb-unit-actions-heading">Actions</span></div>'
)


REVIEW_QUEUE_HEADER_HTML = (
    '<div class="bb-queue-header"><div class="bb-queue-cells">'
    "<span>Date</span><span>Training record</span><span>Crew</span><span>Source</span>"
    '<span>Status</span></div><span class="bb-queue-action">Action</span></div>'
)


def review_queue_cells_html(
    *, event_date: date, record: str, record_id: str, crew: str, source: str, status: str
) -> str:
    """One review-queue row; every value is escaped and comes from the stored draft."""
    return (
        '<div class="bb-queue-cells bb-queue-data">'
        f'<span class="bb-queue-date">{event_date:%d %b %Y}</span>'
        f'<span class="bb-queue-record"><strong>{escape(one_line(record))}</strong>'
        f'<small class="bb-id">{escape(one_line(record_id))}</small></span>'
        f"<span>{escape(one_line(crew))}</span>"
        f'<span class="bb-queue-source">{escape(one_line(source))}</span>'
        f"<span>{status_tag(status, 'review')}</span></div>"
    )


def unit_person_cells_html(row: PersonnelRow) -> str:
    """Format compact display cells while preserving full status labels in tooltips."""
    pattern, followup = row.pattern_status, row.followup_state
    no_pattern = "Not assessed" if row.readiness is None else "—"
    pattern_text, pattern_tone = {
        PatternStatus.ATYPICAL_ELEVATED_ACTIVITY: ("Atypical elevated cadence", "review"),
        PatternStatus.ATYPICAL_REDUCED_ACTIVITY: ("Atypical reduced cadence", "muted"),
        PatternStatus.TYPICAL_RECORDED_PATTERN: ("Typical", "muted"),
        PatternStatus.PATTERN_NOT_AVAILABLE: ("Insufficient history", "muted"),
        None: (no_pattern, "empty"),
    }[pattern]
    followup_text, followup_tone = {
        FollowUpState.FOLLOW_UP_SUGGESTED: ("Suggested", "medical"),
        FollowUpState.URGENT_EVALUATION_RECOMMENDED: ("Urgent", "urgent"),
        FollowUpState.NO_FOLLOWUP_RULE_TRIGGERED: ("—", "empty"),
        None: ("—", "empty"),
    }[followup]
    pattern_title = escape(pattern.label if pattern else no_pattern)
    followup_title = escape(followup.label if followup else "—")
    last = f"{row.last_record_date:%d %b %Y}" if row.last_record_date else "—"
    section = escape(one_line(row.section))
    short_section = section.removesuffix(" Section")
    return (
        '<div class="bb-unit-cells bb-unit-data">'
        f'<div class="bb-unit-name"><strong>{escape(one_line(row.name))}</strong>'
        f"<small>{escape(one_line(row.callsign))}</small>"
        f'<small class="bb-unit-section-narrow">{section}</small></div>'
        f'<span class="bb-unit-section" title="{section}">{short_section}</span>'
        f'<span class="bb-unit-role">{escape(one_line(row.home_position))}</span>'
        f'<span class="bb-unit-num">{row.approved_events} / {row.distinct_event_days}</span>'
        f'<span class="bb-unit-last">{last}</span>'
        f'<span class="bb-unit-num">{row.unknown_count_records}</span>'
        f'<div><span class="bb-unit-pill {pattern_tone}" title="{pattern_title}">'
        f"{pattern_text}</span></div>"
        f'<div><span class="bb-unit-pill {followup_tone}" title="{followup_title}">'
        f"{followup_text}</span></div></div>"
    )


def unit_person_matches(row: PersonnelRow, query: str, selection: str) -> bool:
    """Filter without changing roster order or combining occupational and follow-up states."""
    text = f"{row.name} {row.callsign} {row.section} {row.home_position}".casefold()
    if query.strip().casefold() not in text:
        return False
    return {
        "all": True,
        "priority": row.pattern_status is PatternStatus.ATYPICAL_ELEVATED_ACTIVITY,
        "followup": row.followup_state
        in (
            FollowUpState.FOLLOW_UP_SUGGESTED,
            FollowUpState.URGENT_EVALUATION_RECOMMENDED,
        ),
        "insufficient": row.pattern_status in (None, PatternStatus.PATTERN_NOT_AVAILABLE),
        "unknown": row.unknown_count_records > 0,
    }[selection]


def review_badge(count: int) -> str:
    return f"Review {count}" if count > 0 else "Review"


def attention_tone(status: ReadinessStatus) -> str:
    return {
        ReadinessStatus.URGENT_EVALUATION: "urgent",
        ReadinessStatus.MEDICAL_FOLLOWUP_RECOMMENDED: "followup",
        ReadinessStatus.REVIEW_PRIORITY: "review",
        ReadinessStatus.ROUTINE_MONITORING: "routine",
    }[status]


def navigation(pages: dict, current_page: str, pending_count: int, analysis_date: date) -> None:
    active = navigation_section(current_page)
    with st.container(key="app-nav", horizontal=True, wrap=True, vertical_alignment="center"):
        st.markdown(
            '<span class="bb-app-wordmark">BlastBridge</span>',
            unsafe_allow_html=True,
            width="content",
        )
        for key, title in zip(
            ("dashboard", "unit", "history", "inbox"),
            ("Home", "Unit", "People", "Review"),
            strict=True,
        ):
            with st.container(
                key=f"nav-item-{key}-{'active' if key == active else 'idle'}", width="content"
            ):
                st.page_link(pages[key], label=title)
                if key == "inbox" and pending_count > 0:
                    # The count sits beside the label; the link text stays "Review".
                    st.markdown(
                        f'<span class="bb-nav-count" title="{pending_count} training '
                        f'{"draft" if pending_count == 1 else "drafts"} awaiting approval">'
                        f"{pending_count}</span>",
                        unsafe_allow_html=True,
                    )
        with st.container(key="app-disclosure", width="content"):
            st.markdown(
                '<span class="bb-app-disclosure">Fictional demonstration data · '
                f"Analysis date {analysis_date:%d %b %Y}</span>",
                unsafe_allow_html=True,
            )


def demo_details(note: str) -> None:
    with st.expander("About this demo"):
        st.caption(
            "BlastBridge is a hackathon prototype using synthetic demonstration data. "
            "No real personnel or medical records are used. "
            "BlastBridge records occupational exposure; exposure does not imply injury."
        )
        st.caption("Demo histories are intentionally arranged to demonstrate prototype states.")
        st.caption(note)


def field(name: str, value: str) -> None:
    st.markdown(
        f'<div class="bb-label">{escape(name)}</div><div class="bb-value">{escape(value)}</div>',
        unsafe_allow_html=True,
    )


def section_label(text: str, *, tone: str = "") -> None:
    style = f"bb-section-label {tone}".strip()
    st.markdown(f'<div class="{style}">{escape(text)}</div>', unsafe_allow_html=True)


def field_grid(fields: Sequence[tuple[str, str]]) -> None:
    """Label/value pairs in two aligned columns."""
    cells = "".join(
        f'<div><div class="bb-label">{escape(one_line(name))}</div>'
        f'<div class="bb-value">{escape(one_line(value))}</div></div>'
        for name, value in fields
    )
    st.markdown(f'<div class="bb-field-grid">{cells}</div>', unsafe_allow_html=True)


def crew_block(name: str, count: str, members: Sequence[tuple[str, str, str]]) -> None:
    """One crew: name and count on the heading line, then position → person rows."""
    rows = "".join(
        f'<div class="bb-crew-row"><span class="bb-crew-position">{escape(one_line(position))}'
        f"</span><span>{escape(one_line(person))}"
        + (
            f'<span class="bb-crew-written">As written: {escape(one_line(written))}</span>'
            if written
            else ""
        )
        + "</span></div>"
        for position, person, written in members
    )
    st.markdown(
        f'<div class="bb-crew"><div class="bb-crew-head"><span>{escape(one_line(name))}</span>'
        f'<span class="bb-crew-count">{escape(one_line(count))}</span></div>{rows}</div>',
        unsafe_allow_html=True,
    )


def trace_row(step: ToolTrace, number: int, display_names: Mapping[str, str]) -> str:
    """Format captured tool activity without rendering model text as Markdown."""
    inputs = []
    for key, value in step.input.items():
        if key == "person_id":
            inputs.append(display_names.get(str(value), "Person"))
        elif key in ("event_ids", "source_ids") and isinstance(value, (list, tuple)):
            inputs.append(f"{len(value)} records")
        elif key in ("event_id", "event_ref"):
            inputs.append("1 record")
        else:
            inputs.append(f"{key.replace('_', ' ')}: {value}")
    summary = step.summary
    if step.scope == "validation":
        code, separator, path = summary.partition(":")
        wording = {
            "MEDICAL_CONTENT": "medical wording withheld",
            "UNKNOWN_REF": "unknown evidence reference",
        }.get(code, code)
        summary = f"{wording}: {path}" if separator else wording
    badge = "nested intake" if step.scope == "nested" else step.scope
    scope = f'<span class="bb-trace-meta">{escape(badge)}</span>' if badge != "outer" else ""
    status = "✓ ok" if step.ok else "! issue"
    return (
        f'<div class="bb-trace-row"><span class="bb-trace-number">{number}</span><div>'
        f'<div class="bb-trace-heading"><code>{escape(step.tool)}</code>{scope}'
        f'<span>{status}</span><span class="bb-trace-meta">'
        f"{len(step.evidence_refs)} evidence</span></div>"
        f'<div class="bb-trace-meta">{escape(one_line(" · ".join(inputs)) or "—")}</div>'
        f'<div class="bb-trace-summary">{escape(one_line(summary))}</div></div></div>'
    )


def trace_verdict(run: AnalystRun) -> str:
    if run.fallback:
        return "Grounded ✓ — model wording withheld; deterministic text shown"
    if run.grounded:
        return "Grounded ✓ — every section cites evidence returned by a tool"
    return f"Not grounded — {run.error}" if run.error else "Not grounded"


def definition_list(fields: Sequence[tuple[str, str]]) -> None:
    entries = "".join(
        f"<dt>{escape(one_line(name))}</dt><dd>{escape(one_line(value))}</dd>"
        for name, value in fields
    )
    st.markdown(f'<dl class="bb-source-fields">{entries}</dl>', unsafe_allow_html=True)


def row(
    title: str,
    subtitle: str,
    *,
    key: str,
    state: str = "",
    tone: str = "gray",
    avatar: bool = False,
) -> bool:
    """A single real button is the complete list-row hit target."""
    display_name = title
    title = markdown_text(title)
    subtitle = markdown_text(subtitle)
    text = f"**{title}**\n{subtitle}"
    attention = tone in ("urgent", "followup", "review")
    if state:
        if attention:
            markdown_tone = {"urgent": "red", "followup": "orange", "review": "violet"}[tone]
            text += f"\n:{markdown_tone}[● **{markdown_text(state)}**]"
        else:
            text += f"\n:{tone}[{markdown_text(state)}]"
    row_key = f"listrow-{key}-attention-{tone}" if attention else f"listrow-{key}"
    with st.container(key=row_key):
        if avatar:
            profile(display_name)
        return st.button(text, key=key, width="stretch")


def one_line(value: object) -> str:
    """Collapse whitespace so a blank line cannot end an inline HTML block."""
    return " ".join(str(value).split())


def markdown_text(value: str) -> str:
    # ":" and "www." are escaped too, so bare URLs, emails and :color[] directives stay text.
    for character in ("\\", "*", "_", "[", "]", "`", "<", ">", ":", "@"):
        value = value.replace(character, "\\" + character)
    return re.sub(r"(?i)\bwww\.", lambda match: match.group()[:3] + "\\.", value)


_RECORD_ID = re.compile(r"\b(?:EVT|RANGE|SYM)-[A-Z0-9][A-Z0-9-]*\b")


def mono_ids(text: str) -> str:
    """Escape text, then set record identifiers in the monospaced record face."""
    return _RECORD_ID.sub(lambda match: f'<span class="bb-id">{match.group()}</span>', escape(text))


def compact_line(text: str, *, muted: bool = False) -> None:
    style = "bb-compact muted" if muted else "bb-compact"
    st.markdown(f'<div class="{style}">{mono_ids(one_line(text))}</div>', unsafe_allow_html=True)


def analyst_activity(lines: list[str]) -> None:
    for line in lines:
        st.markdown(f'<div class="bb-ask-activity">✓ {escape(line)}</div>', unsafe_allow_html=True)


def analyst_section(title: str, text: str, records: int, checks: int) -> None:
    count = (
        f"{records} {'record' if records == 1 else 'records'} used"
        if records
        else f"{checks} evidence {'check' if checks == 1 else 'checks'}"
    )
    st.markdown(
        f'<div class="bb-ask-section">{escape(title)}</div>'
        f'<div class="bb-ask-count">{escape(count)}</div>',
        unsafe_allow_html=True,
    )
    # Model-written text: escaped Markdown, so links/images/HTML in it never render.
    st.markdown(markdown_text(text))


def analyst_recommendation(
    title: str, rationale: str, *, medical: bool, key: str, action_label: str | None = None
) -> bool:
    style = "medical" if medical else "workflow"
    with st.container(key=f"ask-{style}-{key}"):
        st.caption(
            "Medical guidance — from the deterministic follow-up rules"
            if medical
            else "Workflow recommendation"
        )
        st.write(f"**{markdown_text(title)}**")
        st.markdown(markdown_text(rationale))
        if action_label is not None:
            return st.button(action_label, key=f"ask-action-{key}")
    return False


def action(label: str, container_key: str, *, primary: bool = False) -> bool:
    with st.container(key=container_key):
        return st.button(label, type="primary" if primary else "tertiary")


def insight(title: str, summary: str, tone: str):
    text = f":{tone}[●] **{markdown_text(title)}**\n{markdown_text(summary)}"
    return st.expander(text)


def actions():
    return st.container(horizontal=True, horizontal_alignment="left", gap="small")
