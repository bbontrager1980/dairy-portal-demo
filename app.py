import demo_mock
import secrets
import re
import urllib.request
import urllib.request
from collections import Counter
from io import BytesIO
import json
import os
from pathlib import Path
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from flask import session, Flask, request, abort, jsonify, render_template_string, send_file

app = Flask(__name__)

@app.template_filter("money")
def format_money(value):
    amount = float(value)
    if amount < 0:
        return f"-${abs(amount):,.2f}"
    return f"${amount:,.2f}"


app.config.update(
    SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_NAME="dairy_demo_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("FLY_APP_NAME")),
)


@app.after_request
def prevent_order_response_caching(response):
    if request.path.startswith("/order/"):
        response.headers["Cache-Control"] = "no-store, private"
    return response


def get_visitor_id():
    if "visitor_id" not in session:
        session["visitor_id"] = secrets.token_hex(32)
    return session["visitor_id"]


def visitor_order_key(token):
    return (token, get_visitor_id())


def visitor_cache_prefix(token):
    return f"{token}:{get_visitor_id()}:"


CONFIG_PATH = os.environ.get(
    "CONFIG_PATH",
    "/data/config.json" if os.path.exists("/data/config.json") else "config.json",
)
LOG_PATH = os.environ.get(
    "LOG_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "orders_log.jsonl"),
)

APP_TIMEZONE = os.environ.get("APP_TIMEZONE", "America/Indiana/Indianapolis")
LOCAL_TZ = ZoneInfo(APP_TIMEZONE)

CUTOFF_TIMEZONE = os.environ.get("CUTOFF_TIMEZONE", "America/New_York")
CUTOFF_TZ = ZoneInfo(CUTOFF_TIMEZONE)
CUTOFF_HOUR = int(os.environ.get("CUTOFF_HOUR", "17"))
CUTOFF_MINUTE = int(os.environ.get("CUTOFF_MINUTE", "0"))
CUTOFF_WEEKDAYS_PRIOR = int(os.environ.get("CUTOFF_WEEKDAYS_PRIOR", "2"))
CUTOFF_LABEL = datetime(2000, 1, 1, CUTOFF_HOUR, CUTOFF_MINUTE).strftime("%-I:%M %p")
CONTACT_NAME = "Operations Desk"
CONTACT_PHONE = "(555) 010-0100"



WEEKDAY_NAME_TO_INT = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "weds": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}

ENV_MANAGER_API_KEY = os.environ.get("MANAGER_API_KEY", "").strip()
ENV_MANAGER_LIST_URL = os.environ.get("MANAGER_LIST_URL", "").strip()
ENV_MANAGER_CREATE_URL = os.environ.get("MANAGER_CREATE_URL", "").strip()

with open(CONFIG_PATH) as f:
    CONFIG = json.load(f)

MOBILE_UA_RE = re.compile(
    r"Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini|Mobile",
    re.IGNORECASE,
)

# Track active submissions so rapid taps cannot send duplicate requests at once
IN_FLIGHT_TOKENS = set()
LOCK = threading.Lock()


# Cache inferred usual delivery weekdays from Manager.io: {cache_key: (timestamp, [weekday_ints])}
CUSTOMER_USUAL_DAYS_CACHE = {}
USUAL_DAYS_CACHE_TTL = 60 * 5

# Cache sales invoice form options fetched from Manager.io: {cache_key: (timestamp, [item_dicts])}
INVOICE_FORM_ITEMS_CACHE = {}
INVOICE_FORM_CACHE_TTL = 60 * 5

SUBMIT_GUARD_SCRIPT = """
<script>
  document.addEventListener("DOMContentLoaded", function () {
    const form = document.getElementById("orderForm") || document.querySelector("form");
    if (!form) return;

    const confirmModal = document.getElementById("confirmDateModal");
    const confirmDateText = document.getElementById("confirmDeliveryDateText");
    const confirmBtn = document.getElementById("confirmSubmitOrderBtn");
    const cancelBtn = document.getElementById("cancelSubmitOrderBtn");
    const dateInput = document.getElementById("deliveryDateInput");
    let dateConfirmed = false;

    const errorModal = document.getElementById("submissionErrorModal");
    const errorTitle = document.getElementById("submissionErrorTitle");
    const errorMessage = document.getElementById("submissionErrorMessage");
    const dismissErrorBtn = document.getElementById("dismissSubmissionErrorBtn");
    const correctModeBtn = document.getElementById("correctSubmissionModeBtn");
    const amendBox = document.getElementById("isAmendCheckbox");

    let submitting = false;
    let suggestedMode = null;

    const quantitySelector =
      'input[type="number"][name^="qty_"], input[type="number"][name^="ret_"]';

    function getSectionQuantityFields(input) {
      const section = input.closest("#mainOrderSection, #returnsPanel");

      if (!section) return [];

      return Array.from(section.querySelectorAll(quantitySelector))
        .filter(function (field) {
          return !field.disabled && !field.readOnly;
        });
    }

    // Tell mobile keyboards whether to display Next or Done.
    form.querySelectorAll(quantitySelector).forEach(function (input) {
      const fields = getSectionQuantityFields(input);
      const isLast = fields.indexOf(input) === fields.length - 1;

      input.setAttribute("enterkeyhint", isLast ? "done" : "next");
    });

    // Enter advances through quantities, never submits an order.
    form.addEventListener("keydown", function (e) {
      const input = e.target;

      if (!input.matches(quantitySelector)) return;
      if (e.isComposing || e.key !== "Enter") return;

      e.preventDefault();

      const fields = getSectionQuantityFields(input);
      const index = fields.indexOf(input);
      const next = fields[index + 1];

      if (next) {
        next.focus();
        next.select();
      } else {
        input.blur();
      }
    });


    function unlockSubmitButtons() {
      form.querySelectorAll('[data-order-submit]').forEach(function (btn) {
        delete btn.dataset.submitted;
        btn.disabled = false;
        if (btn.tagName === "BUTTON") {
          btn.textContent = "Submit Order";
        } else {
          btn.value = "Submit Order";
        }
      });
    }

    function showSubmissionError(title, message, mode = null) {
      suggestedMode = mode;
      errorTitle.textContent = title;
      errorMessage.textContent = message;

      correctModeBtn.style.display =
        mode === null ? "none" : "inline-block";

      correctModeBtn.textContent =
        mode === true
          ? "Update Existing Order"
          : "Switch to New Order";

      errorModal.classList.add("open");
      dismissErrorBtn.focus();
    }

    dismissErrorBtn.addEventListener("click", function () {
      errorModal.classList.remove("open");
    });

    document.getElementById("closeSubmissionErrorBtn")
      .addEventListener("click", function () {
        dismissErrorBtn.click();
      });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && errorModal.classList.contains("open")) {
        dismissErrorBtn.click();
      }
    });

    correctModeBtn.addEventListener("click", function () {
      if (amendBox && suggestedMode !== null) {
        // Do not dispatch a change event:
        // that would reload and overwrite edited quantities.
        amendBox.checked = suggestedMode;
      }
      errorModal.classList.remove("open");
    });

    async function submitOrderAsync() {
      if (submitting) return;
      if (!form.reportValidity()) {
        dateConfirmed = false;
        return;
      }

      submitting = true;
      const formData = new FormData(form);
      lockSubmitButtons();

      try {
        const response = await fetch(form.action || window.location.href, {
          method: "POST",
          body: formData,
          credentials: "same-origin"
        });

        const html = await response.text();

        if (response.ok) {
          document.open();
          document.write(html);
          document.close();
          return;
        }

        const parsed = new DOMParser().parseFromString(html, "text/html");
        const heading = parsed.querySelector("h3");
        const paragraph = parsed.querySelector("p");

        const title = heading
          ? heading.textContent
          : "Order Could Not Be Submitted";

        const message = paragraph
          ? paragraph.textContent
          : heading
            ? heading.textContent
            : "The server could not complete your request.";

        if (response.status === 409 && title === "Order Already on File") {
          showSubmissionError(
            title,
            "An order already exists for this delivery date. Switch to update mode to amend it using your current quantities.",
            true
          );
        } else if (title === "No Existing Order Found to Edit") {
          showSubmissionError(
            title,
            "There is no existing order for this delivery date. Switch to new order mode to continue.",
            false
          );
        } else {
          showSubmissionError(title, message);
        }
      } catch (err) {
        showSubmissionError(
          "Connection Interrupted",
          "The submission result could not be confirmed. Check View Existing Order before trying again."
        );
      } finally {
        submitting = false;
        dateConfirmed = false;
        unlockSubmitButtons();
      }
    }


    function formatOrderDateDisplay(isoStr) {
      if (!isoStr || !/^\\d{4}-\\d{2}-\\d{2}$/.test(isoStr)) {
        return isoStr || "No date selected";
      }
      const parts = isoStr.split("-").map(Number);
      const dt = new Date(parts[0], parts[1] - 1, parts[2]);
      const longLabel = dt.toLocaleDateString("en-US", {
        weekday: "long",
        month: "long",
        day: "numeric",
        year: "numeric"
      });
      const shortLabel = String(parts[1]).padStart(2, "0") + "/" + String(parts[2]).padStart(2, "0") + "/" + parts[0];
      return longLabel + " (" + shortLabel + ")";
    }

    function lockSubmitButtons() {
      form.querySelectorAll('[data-order-submit]').forEach(function (btn) {
        btn.dataset.submitted = "true";
        btn.disabled = true;
        if (btn.tagName === "BUTTON") {
          btn.textContent = "Submitting Order...";
        } else {
          btn.value = "Submitting Order...";
        }
      });
    }

    form.addEventListener("submit", function (e) {
      e.preventDefault();
    });

    form.querySelectorAll("[data-order-submit]").forEach(function (btn) {
      btn.addEventListener("click", handleExplicitSubmission);
    });

    function handleExplicitSubmission(e) {
      const firstSubmitBtn = form.querySelector("[data-order-submit]");
      if (firstSubmitBtn && firstSubmitBtn.dataset.submitted === "true") {
        e.preventDefault();
        return;
      }

      if (confirmModal && !dateConfirmed) {
        e.preventDefault();
        const chosenDate = dateInput ? dateInput.value : "";
        if (confirmDateText) {
          confirmDateText.textContent = formatOrderDateDisplay(chosenDate);
        }
        confirmModal.classList.add("open");
        if (confirmBtn) {
          confirmBtn.focus();
        }
        return;
      }

      e.preventDefault();
      submitOrderAsync();
    }

    if (confirmBtn) {
      confirmBtn.addEventListener("click", function () {
        dateConfirmed = true;
        if (confirmModal) {
          confirmModal.classList.remove("open");
        }
        submitOrderAsync();
      });
    }

    if (cancelBtn) {
      cancelBtn.addEventListener("click", function () {
        dateConfirmed = false;
        if (confirmModal) {
          confirmModal.classList.remove("open");
        }
        const visibleDateTrigger = document.getElementById("customDateTrigger");
        if (visibleDateTrigger && !visibleDateTrigger.hidden) {
          visibleDateTrigger.focus();
        } else if (dateInput) {
          dateInput.focus();
        }
      });
    }
  });
</script>
"""
HTML_FORM = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Order Form - {{ customer.name }}</title>
  <script>
    (function () {
      const saved = localStorage.getItem("orderThemePreference");
      const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
      document.documentElement.setAttribute("data-theme", saved || (prefersDark ? "dark" : "light"));
    })();
  </script>
  <style>
    :root {
      --bg: #eef1f5;
      --fg: #18181b;
      --muted: #52525b;
      --card-bg: #fafbfc;
      --border: #d1d5db;
      --input-bg: #ffffff;
      --btn-grad-top: #4b7cf5;
      --btn-grad-mid: #2554d6;
      --btn-grad-bot: #183ca8;
      --btn-border: #13318c;
      --btn-shadow-lip: #102975;
      --btn-fg: #ffffff;
      --sec-grad-top: #5d8af7;
      --sec-grad-mid: #3462de;
      --sec-grad-bot: #2148b5;
      --sec-border: #1b3d99;
      --sec-shadow-lip: #15317d;
      --accent: #2554d6;
    }
    html[data-theme="dark"] {
      --bg: #121214;
      --fg: #f4f4f5;
      --muted: #a1a1aa;
      --card-bg: #1e1e22;
      --border: #3f3f46;
      --input-bg: #27272a;
      --btn-grad-top: #5584ff;
      --btn-grad-mid: #2a5be0;
      --btn-grad-bot: #193fae;
      --btn-border: #14358f;
      --btn-shadow-lip: #0f2769;
      --btn-fg: #ffffff;
      --sec-grad-top: #6792ff;
      --sec-grad-mid: #3a69e8;
      --sec-grad-bot: #244dbc;
      --sec-border: #1c3f99;
      --sec-shadow-lip: #142f75;
      --accent: #60a5fa;
    }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--fg);
      max-width: {{ '100%' if is_mobile else '700px' }};
      margin: {{ '10px auto' if is_mobile else '24px auto' }};
      padding: 0 {{ '12px' if is_mobile else '16px' }};
      transition: background 0.15s ease, color 0.15s ease;
    }
    .top-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 10px;
    }
    .top-bar h2 {
      margin: 0;
      font-size: {{ '1.25rem' if is_mobile else '1.5rem' }};
    }
    .theme-btn, .secondary-btn {
      appearance: none;
      background: linear-gradient(180deg, var(--sec-grad-top) 0%, var(--sec-grad-mid) 52%, var(--sec-grad-bot) 100%);
      color: #ffffff;
      border: 1px solid var(--sec-border);
      padding: {{ '10px 14px' if is_mobile else '8px 14px' }};
      border-radius: 7px;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      box-shadow:
        inset 0 1px 0 rgba(255, 255, 255, 0.36),
        0 3px 0 var(--sec-shadow-lip),
        0 5px 10px rgba(16, 41, 117, 0.28);
      text-shadow: 0 1px 1px rgba(0, 0, 0, 0.28);
      transition: transform 0.08s ease, box-shadow 0.08s ease, filter 0.15s ease;
    }
    .theme-btn:hover:not(:disabled), .secondary-btn:hover:not(:disabled) {
      filter: brightness(1.06);
    }
    .theme-btn:active:not(:disabled), .secondary-btn:active:not(:disabled) {
      transform: translateY(2px);
      box-shadow:
        inset 0 1px 2px rgba(0, 0, 0, 0.28),
        0 1px 0 var(--sec-shadow-lip),
        0 2px 4px rgba(16, 41, 117, 0.25);
    }
    .meta-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      margin-bottom: 14px;
      font-size: 13px;
      color: var(--muted);
    }
    .badge {
      background: var(--card-bg);
      border: 1px solid var(--border);
      padding: 3px 8px;
      border-radius: 999px;
    }
    .link-btn {
      background: none;
      border: none;
      color: var(--accent);
      text-decoration: underline;
      cursor: pointer;
      padding: 0;
      font-size: 13px;
    }
    .field-group { margin-bottom: 14px; }
    label.field-label { display: block; font-weight: 600; margin-bottom: 4px; }
    .date-click-instruction {
      font-size: 13px;
      color: var(--muted);
      margin-bottom: 6px;
    }
    .date-selector-box {
      position: relative;
      display: flex;
      align-items: center;
      width: 100%;
      background: var(--input-bg);
      border: 1px solid var(--border);
      border-radius: 6px;
      cursor: pointer;
      box-sizing: border-box;
    }
    .date-selector-box:hover,
    .date-selector-box:focus-within {
      border-color: var(--accent);
      box-shadow: 0 0 0 2px rgba(37, 84, 214, 0.16);
    }
    input[type=date] {
      width: 100%;
      padding: {{ '12px 36px 12px 12px' if is_mobile else '9px 36px 9px 12px' }};
      font-size: {{ '16px' if is_mobile else '15px' }};
      background: transparent;
      color: var(--fg);
      border: none;
      border-radius: 6px;
      box-sizing: border-box;
      cursor: pointer;
      outline: none;
    }
    input[type=date]::-webkit-calendar-picker-indicator {
      opacity: 0;
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      cursor: pointer;
    }
    .date-box-chevron {
      position: absolute;
      right: 12px;
      pointer-events: none;
      font-size: 14px;
      color: var(--muted);
    }

    .custom-date-trigger {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      width: 100%;
      padding: 12px;
      background: transparent;
      color: var(--fg);
      border: none;
      border-radius: 6px;
      font-size: 15px;
      cursor: pointer;
      text-align: left;
    }

    .custom-date-trigger[hidden],
    .delivery-calendar[hidden],
    #deliveryDateInput[hidden] {
      display: none !important;
    }

    .delivery-calendar {
      width: 100%;
      max-width: 440px;
      box-sizing: border-box;
      margin-top: 8px;
      padding: 14px;
      background: var(--card-bg);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 12px;
      box-shadow: 0 6px 18px rgba(0,0,0,0.08);
      --cal-valid-bg: #dcfce7;
      --cal-valid-fg: #166534;
      --cal-expired-bg: #fee2e2;
      --cal-expired-fg: #991b1b;
    }

    [data-theme="dark"] .delivery-calendar {
      --cal-valid-bg: #183b2c;
      --cal-valid-fg: #86efac;
      --cal-expired-bg: #45272b;
      --cal-expired-fg: #fca5a5;
    }

    .calendar-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 14px;
    }

    .calendar-month {
      font-size: 16px;
      font-weight: 700;
    }

    .calendar-nav {
      width: 36px;
      height: 36px;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--input-bg);
      color: var(--fg);
      font-size: 20px;
      cursor: pointer;
    }

    .calendar-nav:disabled {
      opacity: 0.35;
      cursor: default;
    }

    .calendar-grid {
      display: grid;
      grid-template-columns: repeat(7, minmax(0, 1fr));
      gap: 4px;
    }

    .calendar-weekday {
      text-align: center;
      font-size: 12px;
      color: var(--muted);
      padding: 6px 0;
    }

    .calendar-day {
      min-width: 0;
      min-height: 40px;
      padding: 4px;
      border: 1px solid transparent;
      border-radius: 7px;
      font-size: 14px;
      font-weight: 500;
      background: transparent;
      color: var(--muted);
    }


    .calendar-day {
      position: relative;
    }

    .calendar-day.has-order::after {
      content: "";
      position: absolute;
      bottom: 4px;
      left: 50%;
      transform: translateX(-50%);
      width: 5px;
      height: 5px;
      border-radius: 50%;
      background: #2554d6;
    }

    [data-theme="dark"] .calendar-day.has-order::after {
      background: #93c5fd;
    }

    .calendar-day.has-order.selected::after {
      background: #ffffff;
    }

    .calendar-order-swatch {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: #2554d6;
    }

    [data-theme="dark"] .calendar-order-swatch {
      background: #93c5fd;
    }

    .calendar-day.eligible {
      background: var(--cal-valid-bg);
      color: var(--cal-valid-fg);
      cursor: pointer;
    }

    .calendar-day.expired {
      background: var(--cal-expired-bg);
      color: var(--cal-expired-fg);
    }

    .calendar-day.past {
      opacity: 0.45;
    }

    .calendar-day.today {
      background: #64748b;
      color: #ffffff;
    }

    .calendar-day.selected {
      background: #2554d6;
      color: #ffffff;
      font-weight: 700;
    }

    .calendar-day.eligible:hover {
      border-color: var(--accent);
      box-shadow: inset 0 0 0 1px var(--accent);
    }

    .calendar-day:disabled {
      cursor: not-allowed;
    }

    .calendar-legend {
      display: flex;
      flex-wrap: wrap;
      gap: 8px 14px;
      border-top: 1px solid var(--border);
      margin-top: 14px;
      padding-top: 12px;
      font-size: 11px;
      color: var(--muted);
    }

    .calendar-legend-item {
      display: flex;
      align-items: center;
      gap: 5px;
    }

    .calendar-swatch {
      width: 11px;
      height: 11px;
      border-radius: 3px;
    }

    .calendar-earliest {
      margin-top: 12px;
      padding-top: 10px;
      border-top: 1px solid var(--border);
      font-size: 12px;
      color: var(--muted);
    }

    .calendar-earliest strong {
      display: block;
      color: var(--fg);
      font-size: 14px;
      margin-top: 4px;
    }

    .calendar-nav:focus-visible,
    .calendar-day:focus-visible,
    .custom-date-trigger:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }

    @media (max-width: 480px) {
      .delivery-calendar {
        max-width: none;
        padding: 10px;
      }

      .calendar-day {
        min-height: 42px;
      }
    }

    .cutoff-hint {
      font-size: 13px;
      color: var(--muted);
      margin-top: 6px;
      line-height: 1.45;
    }
    .usual-days-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      margin-top: 8px;
      font-size: 13px;
      color: var(--muted);
    }
    .day-pill {
      appearance: none;
      background: var(--card-bg);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 4px 10px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
    }
    .day-pill:hover {
      border-color: var(--accent);
    }
    .action-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 14px;
    }
    .returns-panel {
      display: none;
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 14px;
      margin-bottom: 16px;
    }
    .returns-panel.open {
      display: block;
    }
    .returns-header {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 8px;
    }
    .returns-panel h3 {
      margin: 0;
      font-size: 1.05rem;
    }
    .returns-sub {
      font-size: 13px;
      color: var(--muted);
      margin: 0 0 10px 0;
    }
    .main-order-section.hidden {
      display: none;
    }
    .amend-row {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 14px;
      font-size: 14px;
      background: var(--card-bg);
      padding: 10px 12px;
      border-radius: 6px;
      border: 1px solid var(--border);
    }
    .notice {
      padding: 12px 14px;
      border-radius: 6px;
      background: var(--card-bg);
      border-left: 4px solid var(--accent);
      margin-bottom: 14px;
      font-size: 14px;
    }
    table { width: 100%; border-collapse: collapse; margin: 16px 0; }
    .returns-panel table { margin: 8px 0 14px 0; }
    th, td {
      border-bottom: 1px solid var(--border);
      padding: {{ '12px 6px' if is_mobile else '9px 8px' }};
      text-align: left;
      font-size: {{ '15px' if is_mobile else '14px' }};
    }
    input[type=number] {
      width: {{ '78px' if is_mobile else '72px' }};
      padding: {{ '10px 6px' if is_mobile else '6px' }};
      font-size: {{ '18px' if is_mobile else '15px' }};
      background: var(--input-bg);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 6px;
      text-align: center;
    }
    .submit-btn {
      appearance: none;
      width: {{ '100%' if is_mobile else 'auto' }};
      background: linear-gradient(180deg, var(--btn-grad-top) 0%, var(--btn-grad-mid) 52%, var(--btn-grad-bot) 100%);
      color: var(--btn-fg);
      border: 1px solid var(--btn-border);
      padding: {{ '15px 24px' if is_mobile else '12px 24px' }};
      font-size: 16px;
      font-weight: 600;
      letter-spacing: 0.2px;
      border-radius: 8px;
      cursor: pointer;
      box-shadow:
        inset 0 1px 0 rgba(255, 255, 255, 0.38),
        0 3px 0 var(--btn-shadow-lip),
        0 6px 12px rgba(16, 41, 117, 0.32);
      text-shadow: 0 1px 1px rgba(0, 0, 0, 0.3);
      transition: transform 0.08s ease, box-shadow 0.08s ease, filter 0.15s ease;
    }
    .submit-btn:hover:not(:disabled) {
      filter: brightness(1.06);
    }
    .submit-btn:active:not(:disabled) {
      transform: translateY(2px);
      box-shadow:
        inset 0 1px 2px rgba(0, 0, 0, 0.3),
        0 1px 0 var(--btn-shadow-lip),
        0 2px 5px rgba(16, 41, 117, 0.25);
    }
    .submit-btn:disabled {
      background: linear-gradient(180deg, #7c97dc 0%, #5b78c7 100%);
      border-color: #4b65ad;
      box-shadow: none;
      opacity: 0.85;
      cursor: not-allowed;
    }
    .modal-backdrop {
      display: none;
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.65);
      align-items: center;
      justify-content: center;
      padding: 16px;
      z-index: 1000;
    }
    .modal-backdrop.open { display: flex; }
    .modal-box {
      background: var(--bg);
      color: var(--fg);
      border: 1px solid var(--border);
      max-width: 480px;
      width: 100%;
      padding: 20px;
      border-radius: 8px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
      max-height: 85vh;
      overflow-y: auto;
    }
    .modal-box h3 { margin-top: 0; }

    #existingOrderModal .modal-box {
      display: flex;
      flex-direction: column;
      box-sizing: border-box;
      max-height: 85vh;
      max-height: 85dvh;
      overflow: hidden;
    }

    .existing-order-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-shrink: 0;
      padding-bottom: 10px;
      border-bottom: 1px solid var(--border);
    }

    .existing-order-header h3 {
      margin: 0;
    }

    #existingOrderBody {
      flex: 1 1 auto;
      min-height: 0;
      overflow-y: auto;
      overflow-x: auto;
      overscroll-behavior: contain;
      padding: 12px 0;
    }

    #existingOrderModal .modal-actions {
      flex-shrink: 0;
      border-top: 1px solid var(--border);
      padding-top: 12px;
      margin-top: 0;
      flex-wrap: wrap;
    }


    .modal-close-btn {
      background: transparent;
      color: inherit;
      border: none;
      border-radius: 6px;
      font-size: 26px;
      line-height: 1;
      width: 36px;
      height: 36px;
      flex-shrink: 0;
      cursor: pointer;
      opacity: 0.7;
    }
    .modal-close-btn:hover {
      background: var(--card-bg);
      opacity: 1;
    }
    .modal-close-btn:focus-visible {
      outline: 2px solid currentColor;
      outline-offset: 2px;
    }

    .modal-check {
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 14px 0;
      font-size: 14px;
    }
    .order-preview-table { margin: 12px 0; }
    .order-preview-table th, .order-preview-table td { padding: 6px 4px; font-size: 13px; }
    .modal-actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 14px; }
  </style>
</head>
<body>
  <div id="cutoffModal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
    <div class="modal-box">
      <h3 id="modalTitle">Order Submission &amp; Change Cutoff</h3>
      {% if has_monday_order %}<p><strong>Your order must be in by Friday at 5:00 PM.</strong> If you have missed the cutoff, please contact {{ contact_name }} directly at <strong>{{ contact_phone }}</strong>.</p>{% else %}<p>All orders must be submitted by <strong>{{ cutoff_label }} EST two weekdays prior to your selected delivery date</strong>. Changes can be made prior to that date and time. At {{ cutoff_label }} EST two weekdays prior to delivery, all orders are final. If you have missed the cutoff, please contact {{ contact_name }} directly at <strong>{{ contact_phone }}</strong>.</p>{% endif %}
      <label class="modal-check">
        <input type="checkbox" id="dontShowAgain">
        <span>Do not show this warning again</span>
      </label>
      <button type="button" class="submit-btn" id="closeModalBtn">I Understand</button>
    </div>
  </div>

  <div id="existingOrderModal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="existingOrderTitle">
    <div class="modal-box">
      <div class="existing-order-header">
        <h3 id="existingOrderTitle">Existing Order</h3>
        <button type="button"
                id="closeExistingOrderX"
                class="modal-close-btn"
                aria-label="Close existing order"
                title="Close">&times;</button>
      </div>
      <div id="existingOrderBody">Looking up existing order...</div>
      <div class="modal-actions">
        <button type="button" class="secondary-btn" id="loadIntoFormBtn" style="display:none;">Load Quantities Into Form</button>
        <button type="button" class="submit-btn" id="closeExistingOrderBtn">Close</button>
      </div>
    </div>
  </div>

  <div id="returnsModal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="returnsTitle">
    <div class="modal-box">
      <h3 id="returnsTitle">If You Have Returns</h3>
      <p>Use the <strong>Returns</strong> screen on the order form to enter return quantities for {{ customer.name }}.</p>
      <p>If you need return or credit assistance for a specific delivery, please contact {{ contact_name }} directly at <strong>{{ contact_phone }}</strong>.</p>
      <div class="modal-actions">
        <button type="button" class="submit-btn" id="closeReturnsBtn">Got It</button>
      </div>
    </div>
  </div>

    <div id="confirmDateModal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="confirmDateTitle">
      <div class="modal-box">
        <h3 id="confirmDateTitle">Confirm Order Delivery Date</h3>
        <p>Please make sure you have selected the correct delivery date for this order:</p>
        <p style="font-size: 18px; margin: 12px 0;"><strong id="confirmDeliveryDateText"></strong></p>
        <div class="modal-actions">
          <button type="button" class="submit-btn" id="confirmSubmitOrderBtn">Confirm</button>
          <button type="button" class="secondary-btn" id="cancelSubmitOrderBtn">Change Date</button>
        </div>
      </div>
    </div>


  <div id="submissionErrorModal"
       class="modal-backdrop"
       role="dialog"
       aria-modal="true"
       aria-labelledby="submissionErrorTitle">
    <div class="modal-box">
      <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:12px;">
        <h3 id="submissionErrorTitle">Order Submission</h3>
        <button type="button"
                id="closeSubmissionErrorBtn"
                class="modal-close-btn"
                aria-label="Close popup"
                title="Close">
          &times;
        </button>
      </div>
      <p id="submissionErrorMessage"></p>
      <p>Your entered quantities have been preserved.</p>
      <div class="modal-actions">
        <button type="button"
                class="secondary-btn"
                id="dismissSubmissionErrorBtn">
          Keep Editing
        </button>
        <button type="button"
                class="submit-btn"
                id="correctSubmissionModeBtn"
                style="display:none;">
          Update Existing Order
        </button>
      </div>
    </div>
  </div>

  <div class="top-bar">
    <h2>Wholesale Dairy Order Portal (Demo)</h2>
    <button type="button" class="theme-btn" id="themeToggleBtn">Dark Mode</button>
  </div>

  <div style="background:#e8f1fb;color:#143d6b;border:1px solid #b6d4f5;border-radius:8px;padding:8px 12px;margin:8px 0 12px;font-size:13px;font-weight:600;">Demonstration Environment: Representative Interface with Sample Data</div>
  <div class="meta-row">
    <span class="badge">{{ 'Mobile Layout' if is_mobile else 'Desktop Layout' }}</span>
    <button type="button" class="link-btn" id="openModalBtn">View Order Cutoff Rules</button>
  </div>

  <p><strong>Account:</strong> {{ customer.name }}</p>

  {% if already_done %}
    <div class="notice">An order has already been submitted for this account recently. Check the update box below if you need to amend it before the {{ cutoff_label }} EST cutoff (two weekdays prior).</div>
  {% endif %}

  <form method="post" id="orderForm">
    <div class="field-group">
      <label class="field-label" id="deliveryDateFieldLabel" for="deliveryDateInput">Delivery Date</label>
      <div class="date-click-instruction">Click the date box below if you need to change dates.</div>

      <div class="date-selector-box" id="dateSelectorBox">
        <input type="date"
               id="deliveryDateInput"
               name="delivery_date"
               value="{{ default_date }}"
               min="{{ min_date }}"
               required>

        <button type="button"
                id="customDateTrigger"
                class="custom-date-trigger"
                aria-expanded="false"
                aria-controls="deliveryCalendar"
                hidden>
          <span id="customDateLabel"></span>
          <span id="calendarChevron" aria-hidden="true">&#9662;</span>
        </button>
      </div>

      <div id="deliveryCalendar"
           class="delivery-calendar"
           aria-label="Delivery date calendar"
           hidden>

        <div class="calendar-header">
          <button type="button"
                  id="calendarPrev"
                  class="calendar-nav"
                  aria-label="Previous month">&#8249;</button>

          <span id="calendarMonth"
                class="calendar-month"
                aria-live="polite"></span>

          <button type="button"
                  id="calendarNext"
                  class="calendar-nav"
                  aria-label="Next month">&#8250;</button>
        </div>

        <div class="calendar-grid" id="calendarGrid"></div>

        <div class="calendar-legend">
          <span class="calendar-legend-item">
            <span class="calendar-swatch" style="background:#64748b"></span>
            Today
          </span>
          <span class="calendar-legend-item">
            <span class="calendar-swatch" style="background:var(--cal-expired-bg)"></span>
            Cutoff passed
          </span>
          <span class="calendar-legend-item">
            <span class="calendar-swatch" style="background:var(--cal-valid-bg)"></span>
            Eligible
          </span>
          <span class="calendar-legend-item">
            <span class="calendar-swatch" style="background:#2554d6"></span>
            Selected
          </span>
          <span class="calendar-legend-item">
            <span class="calendar-order-swatch"></span>
            Existing order
          </span>
        </div>

        <div class="calendar-earliest">
          Earliest eligible delivery date
          <strong id="calendarEarliest"></strong>
        </div>
      </div>

      {% if usual_delivery_options %}
      <div class="usual-days-row">
        <span>Next 2 usual delivery dates:</span>
        {% for opt in usual_delivery_options %}
          <button type="button" class="day-pill" data-date="{{ opt.date }}">{{ opt.day_name }} ({{ opt.date|us_date }})</button>
        {% endfor %}
      </div>
      {% endif %}
      <div class="cutoff-hint" id="cutoffPreview"></div>
    </div>

    <div class="action-strip" id="mainActionStrip">
      <button type="button" class="secondary-btn" id="viewExistingBtn">View Existing Order</button>
    </div>

    {% if return_items %}
    <div id="returnsPanel" class="returns-panel">
      <div class="returns-header">
        <h3>Returns</h3>
      </div>
      <p class="returns-sub">
        Enter return quantities by product from current invoice form options.
        {% if use_credit_notes %}
          Returns will be submitted as a separate credit note.
        {% else %}
          Returns will be recorded as negative quantities on your invoice.
        {% endif %}
      </p>
      <table>
        <tr><th>Product</th><th>Return Price</th><th>Return Qty</th></tr>
        {% for ret in return_items %}
        <tr>
          <td>{{ ret.label }}</td>
          <td>{{ (ret.price)|money }}</td>
          <td><input type="number" id="ret_{{ loop.index0 }}" data-uuid="{{ ret.uuid }}" data-label="{{ ret.label|e }}" name="ret_{{ loop.index0 }}" min="0" step="1" inputmode="numeric" pattern="[0-9]*" placeholder="0"></td>
        </tr>
        {% endfor %}
      </table>
      <div class="action-strip">
        <button type="button" class="secondary-btn" id="returnToOrderBottomBtn">Return to Order</button>
        <button type="button" class="submit-btn" data-order-submit>Submit Order</button>
      </div>
    </div>
    {% endif %}

    <div id="mainOrderSection" class="main-order-section">
      <label class="amend-row">
        <input type="checkbox" id="isAmendCheckbox" name="is_amend" value="1">
        <span>Update / replace my existing order for this delivery date (allowed until {{ cutoff_label }} EST two weekdays prior; checking this box will auto-add your previous order quantities into the fields below)</span>
      </label>

      <table>
        <tr><th>Product</th><th>Price</th><th>Qty</th></tr>
        {% for item in items %}
        <tr>
          <td>{{ item.label }}</td>
          <td>{{ (item.price)|money }}</td>
          <td><input type="number" id="qty_{{ loop.index0 }}" data-uuid="{{ item.uuid }}" name="qty_{{ loop.index0 }}" min="0" step="1" inputmode="numeric" pattern="[0-9]*" placeholder="0"></td>
        </tr>
        {% endfor %}
      </table>

      <div class="action-strip">
        {% if return_items %}
          <button type="button" class="secondary-btn" id="toggleReturnsBtn">If You Have Returns</button>
        {% else %}
          <button type="button" class="secondary-btn" id="ifYouHaveReturnsBtn">If You Have Returns</button>
        {% endif %}
      </div>
      <button type="button" class="submit-btn" data-order-submit>Submit Order</button>
    </div>
  </form>

  <script>
    (function () {
      const token = "{{ token }}";
      const defaultDeliveryDate = "{{ default_date }}";
      const minDeliveryDate = "{{ min_date }}";
      const cutoffLabel = "{{ cutoff_label }} EST";
      const cutoffHour = {{ cutoff_hour }};
      const cutoffMinute = {{ cutoff_minute }};
      const weekdaysPrior = {{ weekdays_prior }};
      const hasMondayOrder = {{ "true" if has_monday_order else "false" }};
      const contactName = "{{ contact_name }}";
      const contactPhone = "{{ contact_phone }}";
      const storageKey = "hideCutoffNotice_" + token;
      const modal = document.getElementById("cutoffModal");
      const checkbox = document.getElementById("dontShowAgain");
      const closeBtn = document.getElementById("closeModalBtn");
      const openBtn = document.getElementById("openModalBtn");
      const themeBtn = document.getElementById("themeToggleBtn");
      const dateBox = document.getElementById("dateSelectorBox");
      const dateInput = document.getElementById("deliveryDateInput");
      const cutoffPreview = document.getElementById("cutoffPreview");

      const toggleReturnsBtn = document.getElementById("toggleReturnsBtn");
      const returnsPanel = document.getElementById("returnsPanel");
      const mainOrderSection = document.getElementById("mainOrderSection");
      const mainActionStrip = document.getElementById("mainActionStrip");
      const returnToOrderBtn = document.getElementById("returnToOrderBtn");
      const returnToOrderBottomBtn = document.getElementById("returnToOrderBottomBtn");
      const returnsModal = document.getElementById("returnsModal");
      const fallbackReturnsBtn = document.getElementById("ifYouHaveReturnsBtn");
      const closeReturnsBtn = document.getElementById("closeReturnsBtn");

      const existingModal = document.getElementById("existingOrderModal");
      const viewExistingBtn = document.getElementById("viewExistingBtn");
      const closeExistingBtn = document.getElementById("closeExistingOrderBtn");
      const loadIntoFormBtn = document.getElementById("loadIntoFormBtn");
      const existingOrderBody = document.getElementById("existingOrderBody");
      const amendCheckbox = document.getElementById("isAmendCheckbox");
      let latestFetchedOrder = null;

      function syncThemeButton() {
        const current = document.documentElement.getAttribute("data-theme");
        themeBtn.textContent = current === "dark" ? "Light Mode" : "Dark Mode";
      }

      function ensureDefaultDatePopulated() {
        if (defaultDeliveryDate) {
          dateInput.value = defaultDeliveryDate;
        } else if (!dateInput.value && minDeliveryDate) {
          dateInput.value = minDeliveryDate;
        }
      }

      function getPriorWeekdaysCutoff(dateStr) {
        const parts = dateStr.split("-").map(Number);
        const dt = new Date(parts[0], parts[1] - 1, parts[2], cutoffHour, cutoffMinute, 0);
        let remaining = weekdaysPrior;
        while (remaining > 0) {
          dt.setDate(dt.getDate() - 1);
          if (dt.getDay() !== 0 && dt.getDay() !== 6) {
            remaining -= 1;
          }
        }
        return dt;
      }

      function updateCutoffHint() {
        if (!dateInput.value) {
          cutoffPreview.innerHTML = "";
          return;
        }
        const dt = getPriorWeekdaysCutoff(dateInput.value);
        const formattedDate = dt.toLocaleDateString(undefined, {
          weekday: "short", month: "short", day: "numeric", year: "numeric"
        });
        cutoffPreview.innerHTML =
          (hasMondayOrder && dt.getDay() === 1 ? "Your order must be in by Friday at 5:00 PM. Missed the cutoff?<br>" : "Final order &amp; change deadline: " + formattedDate + " at " + cutoffLabel + ". Missed the cutoff?<br>") +
          "Contact <strong>" + contactName + "</strong> directly at <strong>" + contactPhone + "</strong>.";
      }

        function focusTopEntryField(container) {
          if (!container) return;
          const topInput = container.querySelector('input[type="number"], input[type="text"]');
          if (!topInput) return;
          requestAnimationFrame(function () {
            topInput.focus({ preventScroll: true });
            if (typeof topInput.select === "function") {
              topInput.select();
            }
          });
        }

        function showReturnsView() {
          if (!returnsPanel) return;
          returnsPanel.classList.add("open");
          if (mainOrderSection) mainOrderSection.classList.add("hidden");
          if (mainActionStrip) mainActionStrip.style.display = "none";
          window.scrollTo({ top: 0, behavior: "smooth" });
          focusTopEntryField(returnsPanel);
        }

        function showOrderView() {
          if (returnsPanel) returnsPanel.classList.remove("open");
          if (mainOrderSection) mainOrderSection.classList.remove("hidden");
          if (mainActionStrip) mainActionStrip.style.display = "flex";
          const submitBtn = document.querySelector('#mainOrderSection .submit-btn');
          requestAnimationFrame(function () {
            if (submitBtn) {
              submitBtn.scrollIntoView({ behavior: "auto", block: "end" });
            } else {
              window.scrollTo(0, document.body.scrollHeight);
            }
          });
        }
      function normalizeReturnLabel(desc) {
        return String(desc || "").replace(/^return:\\s*/i, "").trim().toLowerCase();
      }

      function applyOrderQuantities(ord) {
        if (!ord || !Array.isArray(ord.lines)) return;
        const qtyByUuid = {};
        const returnQtyByUuid = {};
        const returnQtyByLabel = {};

        for (const line of ord.lines) {
          const rawQty = Number(line.Qty);
          const itemId = String(line.Item || "").trim().toLowerCase();
          const desc = String(line.LineDescription || "").trim();
          const normLabel = normalizeReturnLabel(desc);
          const isReturnLine = rawQty < 0 || /^return:/i.test(desc);

          if (isReturnLine) {
            const absQty = Math.round(Math.abs(rawQty));
            if (absQty > 0) {
              if (itemId) {
                returnQtyByUuid[itemId] = (returnQtyByUuid[itemId] || 0) + absQty;
              }
              if (normLabel) {
                returnQtyByLabel[normLabel] = (returnQtyByLabel[normLabel] || 0) + absQty;
              }
            }
          } else if (rawQty > 0 && itemId) {
            qtyByUuid[itemId] = (qtyByUuid[itemId] || 0) + Math.round(rawQty);
          }
        }

        document.querySelectorAll('input[type="number"][name^="qty_"][data-uuid]').forEach(function (inp) {
          const u = String(inp.getAttribute("data-uuid") || "").trim().toLowerCase();
          inp.value = qtyByUuid[u] ? String(qtyByUuid[u]) : "";
        });

        document.querySelectorAll('input[type="number"][name^="ret_"]').forEach(function (inp) {
          const u = String(inp.getAttribute("data-uuid") || "").trim().toLowerCase();
          const lbl = normalizeReturnLabel(inp.getAttribute("data-label") || "");
          const matchedQty =
            returnQtyByUuid[u] ||
            returnQtyByLabel[lbl] ||
            0;
          inp.value = matchedQty > 0 ? String(matchedQty) : "";
        });

        if (ord.delivery_date) {
          dateInput.value = ord.delivery_date;
          dateInput.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }

      ensureDefaultDatePopulated();
      syncThemeButton();
      updateCutoffHint();
      dateInput.addEventListener("change", updateCutoffHint);


      const calendar = document.getElementById("deliveryCalendar");
      const existingOrderDates = new Set(
        {{ existing_order_dates | tojson }}
      );

      const calendarTrigger = document.getElementById("customDateTrigger");
      const calendarLabel = document.getElementById("customDateLabel");
      const calendarGrid = document.getElementById("calendarGrid");
      const calendarMonth = document.getElementById("calendarMonth");
      const calendarPrev = document.getElementById("calendarPrev");
      const calendarNext = document.getElementById("calendarNext");
      const calendarEarliest = document.getElementById("calendarEarliest");
      const calendarChevron = document.getElementById("calendarChevron");

      function calendarIso(dt) {
        return dt.getFullYear() + "-" +
          String(dt.getMonth() + 1).padStart(2, "0") + "-" +
          String(dt.getDate()).padStart(2, "0");
      }

      function calendarDate(iso) {
        const parts = iso.split("-").map(Number);
        return new Date(parts[0], parts[1] - 1, parts[2], 12);
      }

      function calendarEasternNow() {
        const parts = new Intl.DateTimeFormat("en-US", {
          timeZone: "America/New_York",
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
          hourCycle: "h23"
        }).formatToParts(new Date());

        const values = {};
        parts.forEach(function (part) {
          values[part.type] = part.value;
        });

        return {
          date: values.year + "-" + values.month + "-" + values.day,
          minutes: Number(values.hour) * 60 + Number(values.minute)
        };
      }

      function calendarIsEligible(iso, now) {
        if (iso <= now.date || iso < dateInput.min) return false;

        const cutoff = getPriorWeekdaysCutoff(iso);
        const cutoffDate = calendarIso(cutoff);

        return now.date < cutoffDate ||
          (now.date === cutoffDate &&
           now.minutes < cutoffHour * 60 + cutoffMinute);
      }

      let visibleMonth = calendarDate(
        dateInput.value || dateInput.min
      );
      visibleMonth.setDate(1);

      function syncCalendarLabel() {
        calendarLabel.textContent = dateInput.value
          ? calendarDate(dateInput.value).toLocaleDateString("en-US", {
              month: "2-digit",
              day: "2-digit",
              year: "numeric"
            })
          : "Select delivery date";
      }

      function renderDeliveryCalendar() {
        const now = calendarEasternNow();
        const y = visibleMonth.getFullYear();
        const m = visibleMonth.getMonth();

        calendarMonth.textContent = visibleMonth.toLocaleDateString("en-US", {
          month: "long",
          year: "numeric"
        });

        calendarGrid.replaceChildren();

        ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"].forEach(function (day) {
          const label = document.createElement("span");
          label.className = "calendar-weekday";
          label.textContent = day;
          calendarGrid.appendChild(label);
        });

        const first = new Date(y, m, 1).getDay();
        const total = new Date(y, m + 1, 0).getDate();

        for (let i = 0; i < first; i++) {
          calendarGrid.appendChild(document.createElement("span"));
        }

        for (let day = 1; day <= total; day++) {
          const dt = new Date(y, m, day, 12);
          const iso = calendarIso(dt);
          const eligible = calendarIsEligible(iso, now);

          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "calendar-day";
          btn.textContent = day;
          btn.disabled = !eligible;

          const hasExistingOrder = existingOrderDates.has(iso);

          if (hasExistingOrder) {
            btn.classList.add("has-order");
          }


          if (iso === now.date) {
            btn.classList.add("today");
          } else if (iso < now.date) {
            btn.classList.add("past");
          } else if (eligible) {
            btn.classList.add("eligible");
          } else {
            btn.classList.add("expired");
          }

          if (iso === dateInput.value && eligible) {
            btn.classList.add("selected");
          }

          btn.setAttribute(
            "aria-pressed",
            String(iso === dateInput.value)
          );

          const readable = dt.toLocaleDateString("en-US", {
            weekday: "long",
            month: "long",
            day: "numeric",
            year: "numeric"
          });

          btn.setAttribute(
            "aria-label",
            readable +
            (eligible ? ", eligible" : ", unavailable") +
            (hasExistingOrder ? ", existing order on file" : "")
          );

          btn.title = readable +
            (eligible ? "" : " - Ordering unavailable") +
            (hasExistingOrder ? " - Existing order on file" : "");

          btn.addEventListener("click", function () {
            if (!calendarIsEligible(iso, calendarEasternNow())) {
              renderDeliveryCalendar();
              return;
            }

            dateInput.value = iso;
            dateInput.dispatchEvent(
              new Event("change", { bubbles: true })
            );

            closeDeliveryCalendar(true);
          });

          calendarGrid.appendChild(btn);
        }

        calendarPrev.disabled =
          calendarIso(visibleMonth).slice(0, 7) <= now.date.slice(0, 7);

        let earliest = calendarDate(dateInput.min);

        for (let i = 0; i < 60; i++) {
          if (calendarIsEligible(calendarIso(earliest), now)) break;
          earliest.setDate(earliest.getDate() + 1);
        }

        calendarEarliest.textContent = earliest.toLocaleDateString("en-US", {
          weekday: "long",
          month: "long",
          day: "numeric",
          year: "numeric"
        });
      }

      function closeDeliveryCalendar(restoreFocus) {
        calendar.hidden = true;
        calendarTrigger.setAttribute("aria-expanded", "false");
        calendarChevron.textContent = "\u25BE";

        if (restoreFocus) calendarTrigger.focus();
      }

      function openDeliveryCalendar() {
        visibleMonth = calendarDate(dateInput.value || dateInput.min);
        visibleMonth.setDate(1);

        renderDeliveryCalendar();
        calendar.hidden = false;
        calendarTrigger.setAttribute("aria-expanded", "true");
        calendarChevron.textContent = "\u25B4";
      }

      calendarTrigger.addEventListener("click", function () {
        if (calendar.hidden) {
          openDeliveryCalendar();
        } else {
          closeDeliveryCalendar(false);
        }
      });

      calendarPrev.addEventListener("click", function () {
        visibleMonth.setMonth(visibleMonth.getMonth() - 1);
        renderDeliveryCalendar();
      });

      calendarNext.addEventListener("click", function () {
        visibleMonth.setMonth(visibleMonth.getMonth() + 1);
        renderDeliveryCalendar();
      });

      dateInput.addEventListener("change", function () {
        syncCalendarLabel();
        if (!calendar.hidden) renderDeliveryCalendar();
      });

      document.addEventListener("click", function (e) {
        if (!calendar.hidden &&
            !calendar.contains(e.target) &&
            !dateBox.contains(e.target)) {
          closeDeliveryCalendar(false);
        }
      });

      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && !calendar.hidden) {
          closeDeliveryCalendar(true);
        }
      });

      // Keep the original input for form submission.
      // Only hide it after the custom calendar initializes.
      syncCalendarLabel();
      renderDeliveryCalendar();

      dateInput.hidden = true;
      calendarTrigger.hidden = false;

      document.getElementById("deliveryDateFieldLabel")
        .setAttribute("for", "customDateTrigger");


      if (toggleReturnsBtn && returnsPanel) {
        toggleReturnsBtn.addEventListener("click", showReturnsView);
      }

      if (returnToOrderBtn) {
        returnToOrderBtn.addEventListener("click", showOrderView);
      }

      if (returnToOrderBottomBtn) {
        returnToOrderBottomBtn.addEventListener("click", showOrderView);
      }

      if (fallbackReturnsBtn && returnsModal) {
        fallbackReturnsBtn.addEventListener("click", function () {
          returnsModal.classList.add("open");
        });
      }

      if (closeReturnsBtn && returnsModal) {
        closeReturnsBtn.addEventListener("click", function () {
          returnsModal.classList.remove("open");
        });
      }

      document.querySelectorAll(".day-pill[data-date]").forEach(function (pill) {
        pill.addEventListener("click", function () {
          const chosen = pill.getAttribute("data-date");
          if (chosen) {
            dateInput.value = chosen;
            dateInput.dispatchEvent(new Event("change", { bubbles: true }));
            updateCutoffHint();
          }
        });
      });

      themeBtn.addEventListener("click", function () {
        const current = document.documentElement.getAttribute("data-theme");
        const next = current === "dark" ? "light" : "dark";
        document.documentElement.setAttribute("data-theme", next);
        localStorage.setItem("orderThemePreference", next);
        syncThemeButton();
      });

      if (localStorage.getItem(storageKey) !== "1") {
        modal.classList.add("open");
      }

      openBtn.addEventListener("click", function () {
        modal.classList.add("open");
      });

      closeBtn.addEventListener("click", function () {
        if (checkbox.checked) {
          localStorage.setItem(storageKey, "1");
        }
        modal.classList.remove("open");
      });

      amendCheckbox.addEventListener("change", async function () {
        if (!amendCheckbox.checked) return;
        const params = new URLSearchParams();
        if (dateInput.value) {
          params.set("delivery_date", dateInput.value);
        }
        try {
          const resp = await fetch("/order/" + encodeURIComponent(token) + "/existing?" + params.toString());
          const data = await resp.json();
          if (data.found && data.order) {
            latestFetchedOrder = data.order;
            applyOrderQuantities(data.order);
          }
        } catch (err) {
          // Leave form editable if lookup fails
        }
      });

      viewExistingBtn.addEventListener("click", async function () {
        latestFetchedOrder = null;
        loadIntoFormBtn.style.display = "none";
        existingOrderBody.innerHTML = "<p>Looking up existing order...</p>";
        existingModal.classList.add("open");
        existingOrderBody.scrollTop = 0;
        existingOrderBody.scrollLeft = 0;

        const params = new URLSearchParams();
        if (dateInput.value) {
          params.set("delivery_date", dateInput.value);
        }

        try {
          const resp = await fetch("/order/" + encodeURIComponent(token) + "/existing?" + params.toString());
          const data = await resp.json();
          if (!data.found || !data.order) {
            const selectedDate = dateInput.value;
            const formattedDate = selectedDate
              ? new Date(selectedDate + "T12:00:00").toLocaleDateString("en-US", {
                  weekday: "long",
                  month: "long",
                  day: "numeric",
                  year: "numeric"
                })
              : "the selected delivery date";

            existingOrderBody.textContent =
              "No existing order was found for " + formattedDate +
              ". You can close this window and submit a new order.";
            return;
          }
          const ord = data.order;
          function formatPreviewDate(value) {
            if (!value) return "Unavailable";
            const dt = new Date(value + "T12:00:00");
            if (Number.isNaN(dt.getTime())) return value;

            const label = dt.toLocaleDateString("en-US", {
              weekday: "short",
              month: "short",
              day: "numeric",
              year: "numeric"
            });

            const numeric = dt.toLocaleDateString("en-US", {
              month: "2-digit",
              day: "2-digit",
              year: "numeric"
            });

            return label + " (" + numeric + ")";
          }

          function formatPreviewTimestamp(value) {
            if (!value) return "Unavailable";
            const dt = new Date(value);
            if (Number.isNaN(dt.getTime())) return value;

            const date = dt.toLocaleDateString("en-US", {
              timeZone: "America/New_York",
              month: "short",
              day: "numeric",
              year: "numeric"
            });

            const time = dt.toLocaleTimeString("en-US", {
              timeZone: "America/New_York",
              hour: "numeric",
              minute: "2-digit",
              hour12: true,
              timeZoneName: "short"
            });

            return date + " at " + time;
          }

          latestFetchedOrder = ord;
          const money = new Intl.NumberFormat("en-US", {
            style: "currency",
            currency: "USD"
          });

          function escapeHtml(value) {
            const el = document.createElement("span");
            el.textContent = String(value ?? "");
            return el.innerHTML;
          }

          let rowsHtml = "";
          let orderedUnits = 0;
          let returnedUnits = 0;
          let grossCents = 0;
          let returnCents = 0;

          for (const line of ord.lines) {
            const qty = Number(line.Qty);
            const price = Number(line.SalesUnitPrice);
            const lineCents = Math.round(qty * price * 100);

            if (qty < 0) {
              returnedUnits += Math.abs(qty);
              returnCents += Math.abs(lineCents);
            } else {
              orderedUnits += qty;
              grossCents += lineCents;
            }

            rowsHtml +=
              "<tr>" +
              "<td>" + escapeHtml(line.LineDescription) + "</td>" +
              "<td>" + qty + "</td>" +
              "<td>" + money.format(price) + "</td>" +
              "<td>" + money.format(lineCents / 100) + "</td>" +
              "</tr>";
          }

          const netUnits = orderedUnits - returnedUnits;
          const netSubtotal = (grossCents - returnCents) / 100;

          existingOrderBody.innerHTML =
            "<p><strong>Invoice #:</strong> " + escapeHtml(ord.reference) + "</p>" +
            "<p><strong>Delivery Date:</strong> " + escapeHtml(formatPreviewDate(ord.delivery_date)) + "</p>" +
            "<p><strong>Submitted At:</strong> " + escapeHtml(formatPreviewTimestamp(ord.timestamp)) + "</p>" +

            "<p><strong>Ordered Units:</strong> " + orderedUnits +
            " &nbsp; | &nbsp; <strong>Returned Units:</strong> " + returnedUnits +
            " &nbsp; | &nbsp; <strong>Net Units:</strong> " + netUnits + "</p>" +

            "<div style='overflow-x:auto;'>" +
            "<table class='order-preview-table'>" +
            "<thead><tr><th>Item</th><th>Qty</th><th>Unit Price</th><th>Line Total</th></tr></thead>" +
            "<tbody>" + rowsHtml + "</tbody>" +
            "<tfoot>" +
            "<tr><td colspan='3'><strong>Gross Order</strong></td><td>" +
            money.format(grossCents / 100) + "</td></tr>" +
            "<tr><td colspan='3'><strong>Return Credit</strong></td><td>" +
            money.format(-returnCents / 100) + "</td></tr>" +
            "<tr><td colspan='3'><strong>Estimated Net Subtotal</strong></td><td><strong>" +
            money.format(netSubtotal) + "</strong></td></tr>" +
            "</tfoot></table></div>";
          loadIntoFormBtn.style.display = "inline-block";
        } catch (err) {
          existingOrderBody.innerHTML = "<p>Could not load existing order.</p>";
        }
      });

      loadIntoFormBtn.addEventListener("click", function () {
        if (!latestFetchedOrder) return;
        applyOrderQuantities(latestFetchedOrder);
        amendCheckbox.checked = true;
        existingModal.classList.remove("open");
      });

      closeExistingBtn.addEventListener("click", function () {
        existingModal.classList.remove("open");
        viewExistingBtn.focus();
      });

      document.getElementById("closeExistingOrderX")
        .addEventListener("click", function () {
          closeExistingBtn.click();
        });

      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" &&
            existingModal.classList.contains("open")) {
          closeExistingBtn.click();
        }
      });
    })();
  </script>
  """ + SUBMIT_GUARD_SCRIPT + """
</body>
</html>
"""

# ===========================================================================
# UI Template: Order Confirmation & Portfolio Summary
# Displays simulated order totals, quick-jump summary card, and print view.
# ===========================================================================
HTML_CONFIRMATION = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Thank You for Trying My Demo - {{ customer_name }}</title>
  <script>
    (function () {
      const saved = localStorage.getItem("orderThemePreference");
      const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
      document.documentElement.setAttribute("data-theme", saved || (prefersDark ? "dark" : "light"));
    })();
  </script>
  <style>
    :root {
      --bg: #eef1f5;
      --fg: #18181b;
      --muted: #52525b;
      --card-bg: #fafbfc;
      --border: #d1d5db;
      --accent: #2554d6;
      --btn-grad-top: #4b7cf5;
      --btn-grad-mid: #2554d6;
      --btn-grad-bot: #183ca8;
      --btn-border: #13318c;
      --btn-shadow-lip: #102975;
      --btn-fg: #ffffff;
      --sec-grad-top: #5d8af7;
      --sec-grad-mid: #3462de;
      --sec-grad-bot: #2148b5;
      --sec-border: #1b3d99;
      --sec-shadow-lip: #15317d;
    }
    html[data-theme="dark"] {
      --bg: #121214;
      --fg: #f4f4f5;
      --muted: #a1a1aa;
      --card-bg: #1e1e22;
      --border: #3f3f46;
      --accent: #60a5fa;
      --btn-grad-top: #5584ff;
      --btn-grad-mid: #2a5be0;
      --btn-grad-bot: #193fae;
      --btn-border: #14358f;
      --btn-shadow-lip: #0f2769;
      --btn-fg: #ffffff;
      --sec-grad-top: #6792ff;
      --sec-grad-mid: #3a69e8;
      --sec-grad-bot: #244dbc;
      --sec-border: #1c3f99;
      --sec-shadow-lip: #142f75;
    }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--fg);
      max-width: 720px;
      margin: 24px auto;
      padding: 0 16px;
      line-height: 1.5;
    }
    .page-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
    }
    h1 { margin: 0 0 10px 0; font-size: 1.7rem; }
    h2 { margin: 4px 0 12px 0; font-size: 1.25rem; }
    .theme-toggle {
      appearance: none;
      background: var(--card-bg);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 6px 12px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
      margin-top: 4px;
      transition: border-color 0.15s ease, background 0.15s ease;
    }
    .theme-toggle:hover {
      border-color: var(--accent);
    }
    .eyebrow {
      margin: 28px 0 0 0;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
    }
    .quick-summary {
      display: block;
      width: 100%;
      text-align: left;
      font-family: inherit;
      color: inherit;
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-left: 4px solid var(--accent);
      border-radius: 10px;
      padding: 14px 16px;
      margin: 18px 0 8px 0;
      cursor: pointer;
      transition: border-color 0.15s ease, transform 0.08s ease;
    }
    .quick-summary:hover {
      border-color: var(--accent);
      transform: translateY(-1px);
    }
    .quick-summary-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
      font-weight: 700;
      font-size: 15px;
    }
    .demo-pill {
      font-size: 12px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 999px;
      background: rgba(37, 84, 214, 0.12);
      color: var(--accent);
      border: 1px solid rgba(37, 84, 214, 0.3);
    }
    .quick-stats {
      display: flex;
      flex-wrap: wrap;
      gap: 24px;
      margin-bottom: 10px;
    }
    .quick-stat-label {
      font-size: 12px;
      color: var(--muted);
    }
    .quick-stat-value {
      font-size: 1.25rem;
      font-weight: 700;
    }
    .quick-jump {
      font-size: 13px;
      font-weight: 600;
      color: var(--accent);
    }
    .submitted-order-panel {
      display: none;
    }
    .submitted-order-panel.open {
      display: block;
    }
    .summary-box {
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 16px;
      margin: 14px 0;
    }
    .summary-box p { margin: 6px 0; }
    .demo-points {
      display: grid;
      gap: 12px;
      margin: 12px 0 20px 0;
    }
    .demo-point {
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
    }
    .demo-point strong { display: block; margin-bottom: 4px; }
    .note {
      font-size: 13px;
      color: var(--muted);
      font-style: italic;
      margin-top: 10px;
    }
    .goal-box {
      margin-top: 22px;
      padding-top: 14px;
      border-top: 1px solid var(--border);
      font-size: 14px;
    }
    table { width: 100%; border-collapse: collapse; margin: 16px 0; }
    th, td { border-bottom: 1px solid var(--border); padding: 9px 8px; text-align: left; font-size: 14px; }
    th.num, td.num { text-align: right; }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-top: 18px;
    }
    .btn {
      appearance: none;
      background: linear-gradient(180deg, var(--btn-grad-top) 0%, var(--btn-grad-mid) 52%, var(--btn-grad-bot) 100%);
      color: var(--btn-fg);
      border: 1px solid var(--btn-border);
      padding: 12px 20px;
      font-size: 15px;
      font-weight: 600;
      letter-spacing: 0.2px;
      border-radius: 8px;
      cursor: pointer;
      text-decoration: none;
      display: inline-block;
      box-shadow:
        inset 0 1px 0 rgba(255, 255, 255, 0.38),
        0 3px 0 var(--btn-shadow-lip),
        0 6px 12px rgba(16, 41, 117, 0.32);
      text-shadow: 0 1px 1px rgba(0, 0, 0, 0.3);
      transition: transform 0.08s ease, box-shadow 0.08s ease, filter 0.15s ease;
    }
    .btn:hover { filter: brightness(1.06); }
    .btn:active {
      transform: translateY(2px);
      box-shadow:
        inset 0 1px 2px rgba(0, 0, 0, 0.3),
        0 1px 0 var(--btn-shadow-lip),
        0 2px 5px rgba(16, 41, 117, 0.25);
    }
    .btn-secondary {
      background: linear-gradient(180deg, var(--sec-grad-top) 0%, var(--sec-grad-mid) 52%, var(--sec-grad-bot) 100%);
      color: #ffffff;
      border: 1px solid var(--sec-border);
      box-shadow:
        inset 0 1px 0 rgba(255, 255, 255, 0.36),
        0 3px 0 var(--sec-shadow-lip),
        0 5px 10px rgba(16, 41, 117, 0.28);
    }
    @media print {
      body { background: #ffffff !important; color: #000000 !important; margin: 0; padding: 0; }
      .summary-box, .demo-point, .quick-summary { background: #ffffff !important; border: 1px solid #000000 !important; }
      .submitted-order-panel { display: block !important; }
      .no-print { display: none !important; }
    }
  </style>
</head>
<body>
  <div class="page-header">
    <h1>Thank You for Trying My Demo!</h1>
    <button type="button" class="theme-toggle no-print" id="themeToggleBtn" aria-label="Toggle light and dark mode">Dark mode</button>
  </div>
  <p>You've just completed a simulated wholesale order. No real order was placed, and no production systems were accessed.</p>

  <button type="button" class="quick-summary" id="quickSummaryCard" aria-expanded="false" aria-controls="submittedOrderDetails">
    <div class="quick-summary-top">
      <span>Order submitted</span>
      <span class="demo-pill">Demo</span>
    </div>
    <div class="quick-stats">
      <div>
        <div class="quick-stat-label">Line Items</div>
        <div class="quick-stat-value">{{ lines|length }}</div>
      </div>
      <div>
        <div class="quick-stat-label">Estimated subtotal</div>
        <div class="quick-stat-value">{{ (subtotal)|money }}</div>
      </div>
    </div>
    <div class="quick-jump" id="quickJumpText">View Your Submitted Order &#8595;</div>
  </button>

  <p class="eyebrow">Project Overview</p>
  <h2>What This Project Demonstrates</h2>
  <div class="demo-points">
    <div class="demo-point">
      <strong>Built around real operational needs</strong>
      Created to reduce the errors, delays, and manual coordination associated with taking commercial customer orders over phone calls and text messages.
    </div>
    <div class="demo-point">
      <strong>Order management and workflow safeguards</strong>
      Designed with server-side ordering deadline validation, duplicate-submission protection, order amendments, and product return tracking to support more reliable order handling.
    </div>
    <div class="demo-point">
      <strong>End-to-end implementation</strong>
      Led the planning, AI-assisted development, troubleshooting, and deployment of a full-stack application using Python, Flask, REST API integration, and a responsive interface with Light and Dark themes. Packaged with Docker and deployed to Fly.io.
    </div>
    <div class="demo-point">
      <strong>Designed with data separation in mind</strong>
      This demonstration uses isolated mock accounts and product data. It contains no live credentials, production customer records, or access to the company's ordering systems.
    </div>
  </div>

  <div class="submitted-order-panel" id="submittedOrderDetails">
    <p class="eyebrow" id="submitted-order">Submitted Order</p>
    <h2>Example Submission</h2>
    <div class="summary-box">
      <p><strong>Account:</strong> {{ customer_name }}</p>
      <p><strong>Order Status:</strong> {{ status_label }}</p>
      <p><strong>Delivery Date:</strong> {{ delivery_date|us_date }}</p>
      <p><strong>Reference:</strong> {{ reference }}</p>
      {% if credit_note_ref %}
        <p><strong>Credit Note #:</strong> {{ credit_note_ref }} ({{ credit_note_units }} return units)</p>
      {% endif %}
      <p><strong>Change Deadline:</strong> {{ cutoff_str }}</p>
      {% set counts = namespace(ordered=0, returned=0) %}
      {% for line in lines %}
        {% if line.Qty < 0 %}
          {% set counts.returned = counts.returned - line.Qty %}
        {% else %}
          {% set counts.ordered = counts.ordered + line.Qty %}
        {% endif %}
      {% endfor %}
      <p><strong>Order Size:</strong> {{ counts.ordered|int }} ordered / {{ counts.returned|int }} returned / {{ (counts.ordered - counts.returned)|int }} net units</p>
      <p><strong>Estimated Net Subtotal:</strong> {{ (subtotal)|money }}</p>
    </div>

    <table>
      <tr>
        <th>Product</th>
        <th class="num">Qty</th>
        <th class="num">Unit Price</th>
        <th class="num">Line Total</th>
      </tr>
      {% for line in lines %}
      <tr>
        <td>{{ line.LineDescription }}</td>
        <td class="num">{{ line.Qty|int }}</td>
        <td class="num">{{ (line.SalesUnitPrice)|money }}</td>
        <td class="num">{{ (line.Qty * line.SalesUnitPrice)|money }}</td>
      </tr>
      {% endfor %}
      <tr>
        <th colspan="3">Estimated Net Subtotal</th>
        <th class="num">{{ (subtotal)|money }}</th>
      </tr>
    </table>

    <p class="note">All account information, products, prices, and order details shown here are illustrative demo data.</p>
  </div>

  <div class="actions no-print">
    <button type="button" class="btn" onclick="window.print()">Print Confirmation</button>
    <a class="btn btn-secondary" href="/order/{{ token }}">Return to Order Form</a>
  </div>

  <div class="goal-box">
    <strong>The goal:</strong> Turn a recurring operational problem into a practical tool that makes ordering more organized, dependable, and accessible for both customers and the people fulfilling their orders.
  </div>

  <script>
    (function () {
      const themeBtn = document.getElementById("themeToggleBtn");
      function syncThemeLabel() {
        if (!themeBtn) return;
        const current = document.documentElement.getAttribute("data-theme") || "light";
        themeBtn.textContent = current === "dark" ? "Light mode" : "Dark mode";
      }
      if (themeBtn) {
        syncThemeLabel();
        themeBtn.addEventListener("click", function () {
          const current = document.documentElement.getAttribute("data-theme") || "light";
          const next = current === "dark" ? "light" : "dark";
          document.documentElement.setAttribute("data-theme", next);
          localStorage.setItem("orderThemePreference", next);
          syncThemeLabel();
        });
      }

      const card = document.getElementById("quickSummaryCard");
      const details = document.getElementById("submittedOrderDetails");
      const jumpText = document.getElementById("quickJumpText");
      if (card && details) {
        card.addEventListener("click", function () {
          const isOpen = details.classList.toggle("open");
          card.setAttribute("aria-expanded", String(isOpen));
          if (jumpText) {
            jumpText.innerHTML = isOpen ? "Hide Submitted Order &#8593;" : "View Your Submitted Order &#8595;";
          }
          if (isOpen) {
            details.scrollIntoView({ behavior: "smooth", block: "start" });
          }
        });
      }
    })();
  </script>
</body>
</html>
"""


def detect_mobile_ua():
    ua = request.headers.get("User-Agent", "")
    return bool(MOBILE_UA_RE.search(ua))


def uses_credit_notes(customer):
    return customer.get("return_method", "invoice") == "credit_note"


def _extract_rows_from_payload(data):
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for key in (
            "salesInvoices",
            "SalesInvoices",
            "salesOrders",
            "SalesOrders",
            "creditNotes",
            "CreditNotes",
            "orders",
            "records",
            "items",
            "Items",
            "inventoryItems",
            "InventoryItems",
        ):
            val = data.get(key)
            if isinstance(val, list):
                return [r for r in val if isinstance(r, dict)]
    return []


def _parse_catalog_item(raw_item):
    if not isinstance(raw_item, dict):
        return None
    label = str(
        raw_item.get("label")
        or raw_item.get("name")
        or raw_item.get("Name")
        or raw_item.get("itemName")
        or raw_item.get("description")
        or raw_item.get("Description")
        or ""
    ).strip()
    uuid_val = str(
        raw_item.get("uuid")
        or raw_item.get("key")
        or raw_item.get("Key")
        or raw_item.get("id")
        or raw_item.get("Id")
        or ""
    ).strip()
    raw_price = (
        raw_item.get("price")
        if raw_item.get("price") is not None
        else raw_item.get("salesUnitPrice")
        if raw_item.get("salesUnitPrice") is not None
        else raw_item.get("SalesUnitPrice")
        if raw_item.get("SalesUnitPrice") is not None
        else raw_item.get("unitPrice")
        if raw_item.get("unitPrice") is not None
        else 0.0
    )
    try:
        price = float(raw_price)
    except (TypeError, ValueError):
        price = 0.0
    if not label and not uuid_val:
        return None
    return {
        "label": label or uuid_val,
        "uuid": uuid_val,
        "price": price,
    }


def _is_manager_return_item(label, uuid_val):
    return (label or "").strip().lower().startswith("return:")

def _fetch_sales_invoice_form_items(base_endpoint, list_endpoint, api_key):
    if not api_key:
        return []
    cache_key = f"{base_endpoint}|{list_endpoint}"
    cached = INVOICE_FORM_ITEMS_CACHE.get(cache_key)
    if cached and (time.time() - cached[0]) < INVOICE_FORM_CACHE_TTL:
        return cached[1]

    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    candidate_urls = []
    for u in (
        base_endpoint,
        base_endpoint.replace("/sales-invoices", "/sales-invoice-form") if base_endpoint else "",
        list_endpoint.rsplit("/", 1)[0] + "/sales-invoice-form" if list_endpoint else "",
    ):
        cleaned = (u or "").strip().rstrip("/")
        if cleaned and cleaned not in candidate_urls:
            candidate_urls.append(cleaned)

    parsed_items = []
    seen_keys = set()

    for url in candidate_urls:
        try:
            resp = requests.get(url, headers=headers, timeout=10)
            if resp.status_code != 200:
                continue
            data = resp.json()
        except Exception:
            continue

        raw_options = []
        if isinstance(data, dict):
            for field in (
                "items",
                "Items",
                "lineItems",
                "LineItems",
                "availableItems",
                "AvailableItems",
                "inventoryItems",
                "InventoryItems",
                "products",
                "Products",
            ):
                val = data.get(field)
                if isinstance(val, list):
                    raw_options.extend(val)

            if not raw_options:
                for row in _extract_rows_from_payload(data):
                    for line_key in ("lines", "Lines"):
                        row_lines = row.get(line_key)
                        if isinstance(row_lines, list):
                            for ln in row_lines:
                                if isinstance(ln, dict):
                                    raw_options.append({
                                        "label": ln.get("LineDescription") or ln.get("lineDescription") or ln.get("name") or "",
                                        "uuid": ln.get("Item") or ln.get("item") or ln.get("uuid") or "",
                                        "price": ln.get("SalesUnitPrice") if ln.get("SalesUnitPrice") is not None else ln.get("salesUnitPrice"),
                                    })

        for opt in raw_options:
            item = _parse_catalog_item(opt)
            if not item:
                continue
            if _is_manager_return_item(item["label"], item["uuid"]):
                continue
            dedupe_id = f"{item['uuid'].lower()}|{item['label'].lower()}"
            if dedupe_id not in seen_keys:
                seen_keys.add(dedupe_id)
                parsed_items.append(item)

        if parsed_items:
            break

    if parsed_items:
        INVOICE_FORM_ITEMS_CACHE[cache_key] = (time.time(), parsed_items)
    return parsed_items





def _build_order_catalog(config_catalog, base_endpoint="", list_endpoint="", api_key="", credit_notes_endpoint=""):
    live_form_items = []
    live_by_uuid = {it["uuid"].lower(): it for it in live_form_items if it["uuid"]}
    live_by_label = {it["label"].lower(): it for it in live_form_items if it["label"]}

    merged = []
    seen = set()

    if isinstance(config_catalog, list) and config_catalog:
        for entry in config_catalog:
            parsed = _parse_catalog_item(entry)
            if not parsed:
                continue
            if _is_manager_return_item(parsed["label"], parsed["uuid"]):
                continue
            live = live_by_uuid.get(parsed["uuid"].lower()) or live_by_label.get(parsed["label"].lower())
            final_item = {
                "label": live["label"] if live else parsed["label"],
                "uuid": live["uuid"] if live else parsed["uuid"],
                "price": live["price"] if (live and live["price"] > 0) else parsed["price"],
            }
            dedupe = f"{final_item['uuid'].lower()}|{final_item['label'].lower()}"
            if dedupe not in seen:
                seen.add(dedupe)
                merged.append(final_item)

    for live in live_form_items:
        dedupe = f"{live['uuid'].lower()}|{live['label'].lower()}"
        if dedupe not in seen:
            seen.add(dedupe)
            merged.append(live)

    return merged




def build_return_items_for_customer(
    customer, business, catalog, base_endpoint="",
    list_endpoint="", api_key="", credit_notes_endpoint=""
):
    return [
        {
            "key": item["uuid"],
            "label": item["label"],
            "uuid": item["uuid"],
            "price": item["price"],
        }
        for item in (catalog or [])
    ]

def get_cutoff_datetime(delivery_date_obj):
    current = delivery_date_obj
    remaining = max(0, CUTOFF_WEEKDAYS_PRIOR)
    while remaining > 0:
        current -= timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return datetime(
        current.year,
        current.month,
        current.day,
        CUTOFF_HOUR,
        CUTOFF_MINUTE,
        tzinfo=CUTOFF_TZ,
    )


def _parse_weekday_int(val):
    if isinstance(val, int) and 0 <= val <= 6:
        return val
    if isinstance(val, str):
        return WEEKDAY_NAME_TO_INT.get(val.strip().lower())
    return None


import re

MANAGER_CUSTOMERS_CACHE = {}
MANAGER_CUSTOMERS_CACHE_TTL = 60 * 15


def _normalize_cust_label(val):
    s = str(val or "").strip().lower()
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = re.sub(r"^(charge|check|cod|cash|ach|eft|wire|debit)\s*[-:]\s*", "", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\bcown\b", "crown", s)
    s = re.sub(r"\bstreet\b", "st", s)
    s = re.sub(r"\bavenue\b", "ave", s)
    s = re.sub(r"\broad\b", "rd", s)
    s = re.sub(r"\beast\b", "e", s)
    s = re.sub(r"\bwest\b", "w", s)
    s = re.sub(r"\bnorth\b", "n", s)
    s = re.sub(r"\bsouth\b", "s", s)
    return " ".join(s.split())


def _extract_invoice_customer_tokens(row):
    tokens = set()
    if not isinstance(row, dict):
        return tokens
    for key in ("customer", "Customer", "customerKey", "CustomerKey", "customerId", "CustomerId"):
        val = row.get(key)
        if isinstance(val, dict):
            for subk in ("key", "Key", "id", "Id", "name", "Name"):
                if val.get(subk):
                    tokens.add(_normalize_cust_label(val.get(subk)))
        elif val:
            tokens.add(_normalize_cust_label(val))
    return tokens


def _get_manager_uuid_to_name_map(base_api_url, api_key):
    cache_key = f"{base_api_url}:{api_key[:12]}"
    cached = MANAGER_CUSTOMERS_CACHE.get(cache_key)
    if cached and (time.time() - cached[0]) < MANAGER_CUSTOMERS_CACHE_TTL:
        return cached[1]

    uuid_map = {}
    customers_url = f"{base_api_url}/customers"
    try:
        resp = requests.get(
            customers_url,
            headers={"X-API-KEY": api_key, "Accept": "application/json"},
            params={"pageSize": 1000},
            timeout=12,
        )
        if resp.status_code == 200:
            data = resp.json()
            rows = data.get("customers") or data.get("Customers") or data.get("items") or []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ckey = _normalize_cust_label(row.get("key") or row.get("Key") or row.get("id"))
                cname = _normalize_cust_label(row.get("name") or row.get("Name"))
                if ckey and cname:
                    uuid_map[ckey] = cname
    except Exception:
        pass

    if uuid_map:
        MANAGER_CUSTOMERS_CACHE[cache_key] = (time.time(), uuid_map)
    return uuid_map


def _filter_dominant_weekdays(weekday_list):
    """Keep dominant recurring delivery weekdays and discard isolated holiday shifts."""
    if not weekday_list:
        return []
    total = len(weekday_list)
    counts = Counter(weekday_list)
    ranked = counts.most_common()
    top_wd, top_count = ranked[0]

    if total < 4:
        return [top_wd]

    min_share_count = max(2, int(total * 0.25 + 0.999))
    min_relative_count = max(2, int(top_count * 0.50 + 0.999))
    threshold = max(min_share_count, min_relative_count)

    dominant = [wd for wd, cnt in ranked if cnt >= threshold]
    return dominant if dominant else [top_wd]


def _fetch_invoice_page(base_list_url, api_key, page_size, skip):
    clean_url = base_list_url.split("?")[0]
    resp = requests.get(
        clean_url,
        headers={"X-API-KEY": api_key, "Accept": "application/json"},
        params={"pageSize": page_size, "skip": skip},
        timeout=12,
    )
    if resp.status_code != 200:
        return [], 0
    data = resp.json()
    rows = []
    total_records = 0
    if isinstance(data, dict):
        total_records = int(data.get("totalRecords") or 0)
        for k in ("salesInvoices", "SalesInvoices", "items", "records", "data"):
            if isinstance(data.get(k), list):
                rows = data[k]
                break
    elif isinstance(data, list):
        rows = data
    return rows, total_records
def _infer_weekdays_from_manager(token, customer, list_url, api_key):
    if not list_url or not api_key or not isinstance(customer, dict):
        return []

    base_list_url = list_url.split("?")[0].rstrip("/")
    if base_list_url.endswith("/sales-invoice-form"):
        base_api_url = base_list_url[: -len("/sales-invoice-form")]
        base_list_url = base_api_url + "/sales-invoices"
    elif base_list_url.endswith("/sales-invoices"):
        base_api_url = base_list_url[: -len("/sales-invoices")]
    else:
        base_api_url = base_list_url.rsplit("/", 1)[0]

    target_tokens = set()
    clean_uuid = _normalize_cust_label(customer.get("uuid"))
    clean_name = _normalize_cust_label(customer.get("name"))
    if clean_uuid:
        target_tokens.add(clean_uuid)
        uuid_to_name = _get_manager_uuid_to_name_map(base_api_url, api_key)
        live_mgr_name = uuid_to_name.get(clean_uuid)
        if live_mgr_name:
            target_tokens.add(live_mgr_name)
    if clean_name:
        target_tokens.add(clean_name)

    if not target_tokens:
        return []

    matched_dates = []
    seen_keys = set()
    page_size = 500

    try:
        first_rows, total_records = _fetch_invoice_page(base_list_url, api_key, page_size, 0)
    except Exception:
        return []

    pages_to_scan = [first_rows]
    if total_records > len(first_rows) and len(first_rows) > 0:
        actual_step = len(first_rows)
        tail_skip = max(actual_step, total_records - (actual_step * 3))
        for skip in range(tail_skip, total_records, actual_step):
            try:
                extra_rows, _ = _fetch_invoice_page(base_list_url, api_key, actual_step, skip)
                if extra_rows:
                    pages_to_scan.append(extra_rows)
            except Exception:
                break

    for rows in pages_to_scan:
        for row in rows:
            if not isinstance(row, dict):
                continue
            row_key = row.get("key") or row.get("Key") or row.get("reference") or id(row)
            if row_key in seen_keys:
                continue
            seen_keys.add(row_key)

            row_tokens = _extract_invoice_customer_tokens(row)
            if not (row_tokens & target_tokens):
                continue

            raw_date = (
                row.get("deliveryDate")
                or row.get("DeliveryDate")
                or row.get("issueDate")
                or row.get("IssueDate")
                or row.get("date")
                or row.get("Date")
            )
            d_str = _normalize_date_str(raw_date)
            if d_str:
                matched_dates.append(d_str)

    matched_dates.sort(reverse=True)
    recent_weekdays = []
    for d_str in matched_dates[:30]:
        try:
            recent_weekdays.append(datetime.strptime(d_str, "%Y-%m-%d").weekday())
        except Exception:
            continue

    return _filter_dominant_weekdays(recent_weekdays)


def _normalize_hardcoded_store_name(raw_name):
    s = str(raw_name or "").strip().lower()
    s = s.replace("\u2019", "").replace("\u2018", "").replace("'", "")
    s = re.sub(r"^(charge|check|cod|cash|ach|eft|wire|debit)\s*[-:]\s*", "", s)
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\bcown\b", "crown", s)
    s = re.sub(r"\b2\b", "ii", s)
    s = re.sub(r"\bstreet\b", "st", s)
    s = re.sub(r"\bavenue\b", "ave", s)
    s = re.sub(r"\beast\b", "e", s)
    return " ".join(s.split())


# ===========================================================================
# Schedule Configuration: Customer Delivery Day Overrides
# Populated in production; left empty in the isolated public demo.
# ===========================================================================
DEMO_HARDCODED_TOKEN_DAYS = {}

DEMO_HARDCODED_NAME_DAYS = {}

def get_customer_usual_weekdays(token, customer, list_url="", api_key=""):
    if token in DEMO_HARDCODED_TOKEN_DAYS:
        return list(DEMO_HARDCODED_TOKEN_DAYS[token])
    if isinstance(customer, dict):
        norm_name = _normalize_hardcoded_store_name(customer.get("name"))
        if norm_name in DEMO_HARDCODED_NAME_DAYS:
            return list(DEMO_HARDCODED_NAME_DAYS[norm_name])
        return [0]
    if not isinstance(customer, dict):
        return []

    cache_key = visitor_cache_prefix(token) + f"{customer.get('uuid', '')}:{customer.get('name', '')}"
    cached = CUSTOMER_USUAL_DAYS_CACHE.get(cache_key)
    if cached and (time.time() - cached[0]) < USUAL_DAYS_CACHE_TTL and cached[1]:
        return cached[1]

    remote_days = _infer_weekdays_from_manager(token, customer, list_url, api_key)
    if remote_days:
        CUSTOMER_USUAL_DAYS_CACHE[cache_key] = (time.time(), remote_days)
        return remote_days

    local_weekdays = []
    for entry in reversed(read_log_entries()):
        if entry.get("token") != token:
            continue
        if entry.get("visitor_id") != get_visitor_id():
            continue
        d_str = _normalize_date_str(entry.get("delivery_date"))
        if d_str:
            try:
                local_weekdays.append(datetime.strptime(d_str, "%Y-%m-%d").weekday())
            except Exception:
                continue
        if len(local_weekdays) >= 15:
            break

    inferred_local = _filter_dominant_weekdays(local_weekdays)
    if inferred_local:
        CUSTOMER_USUAL_DAYS_CACHE[cache_key] = (time.time(), inferred_local)
    return inferred_local
def get_usual_delivery_options(token, customer, now_cutoff_tz, list_url="", api_key="", count=2):
    now_cutoff_tz = now_cutoff_tz.astimezone(CUTOFF_TZ)

    weekdays = get_customer_usual_weekdays(
        token, customer, list_url=list_url, api_key=api_key
    )

    if not weekdays:
        return []

    options = []

    for offset in range(1, 61):
        candidate = now_cutoff_tz.date() + timedelta(days=offset)

        if candidate.weekday() not in weekdays:
            continue

        if now_cutoff_tz >= get_cutoff_datetime(candidate):
            continue

        options.append({
            "date": candidate.strftime("%Y-%m-%d"),
            "day_name": candidate.strftime("%A"),
        })

        if len(options) >= count:
            break

    return options


def get_earliest_valid_delivery_date(now_local):
    now_cutoff_tz = now_local.astimezone(CUTOFF_TZ)
    candidate = now_cutoff_tz.date() + timedelta(days=1)

    while now_cutoff_tz >= get_cutoff_datetime(candidate):
        candidate += timedelta(days=1)

    return candidate.strftime("%Y-%m-%d")


def get_next_valid_delivery_date(now_local, token=None, customer=None, list_url="", api_key="", usual_options=None):
    if usual_options:
        return usual_options[0]["date"]
    now_cutoff_tz = now_local.astimezone(CUTOFF_TZ)
    if token and customer:
        usual_opts = get_usual_delivery_options(
            token,
            customer,
            now_cutoff_tz,
            list_url=list_url,
            api_key=api_key,
            count=1,
        )
        if usual_opts and usual_opts[0].get("date"):
            return usual_opts[0]["date"]
    return get_earliest_valid_delivery_date(now_local)
def _normalize_date_str(raw_date):
    value = (raw_date or "").strip()
    if not value:
        return ""
    date_part = value.split("T")[0].split(" ")[0]
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(date_part, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return date_part


def _resolve_list_url(base_endpoint):
    if ENV_MANAGER_LIST_URL:
        return ENV_MANAGER_LIST_URL.rstrip("/")
    if base_endpoint.endswith("/sales-invoice-form"):
        return base_endpoint[: -len("/sales-invoice-form")] + "/sales-invoices"
    return base_endpoint.rstrip("/")


def _resolve_create_url():
    if ENV_MANAGER_CREATE_URL:
        return ENV_MANAGER_CREATE_URL.rstrip("/")
    raw = (CONFIG.get("manager_url") or "").strip().rstrip("/")
    if raw.endswith("/api2"):
        return f"{raw}/sales-invoices"
    return raw


def _resolve_credit_notes_url(base_endpoint):
    if not base_endpoint:
        return "http://127.0.0.1:7255/mock-api/credit-note-form"
    cleaned = base_endpoint.strip().rstrip("/")
    if cleaned.endswith("/sales-invoice-form"):
        return cleaned[: -len("/sales-invoice-form")] + "/credit-note-form"
    if cleaned.endswith("/sales-invoices"):
        return cleaned[: -len("/sales-invoices")] + "/credit-note-form"
    if cleaned.endswith("/credit-notes"):
        return cleaned[: -len("/credit-notes")] + "/credit-note-form"
    if cleaned.endswith("/credit-note-form"):
        return cleaned
    if cleaned.endswith("/api2"):
        return f"{cleaned}/credit-note-form"
    return cleaned.rsplit("/", 1)[0] + "/credit-note-form"


def read_log_entries():
    if not os.path.exists(LOG_PATH):
        return []
    entries = []
    with open(LOG_PATH) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return entries


def get_existing_order_dates(token):
    visitor_id = get_visitor_id()

    return sorted({
        entry["delivery_date"]
        for entry in read_log_entries()
        if entry.get("token") == token
        and entry.get("visitor_id") == visitor_id
        and entry.get("delivery_date")
    })


def find_existing_order(token, delivery_date=None):
    entries = read_log_entries()
    exact_match = None
    latest_for_token = None
    for entry in entries:
        if entry.get("token") != token:
            continue
        if entry.get("visitor_id") != get_visitor_id():
            continue
        payload = entry.get("payload") or entry.get("credit_note_payload") or {}
        combined_lines = list(payload.get("Lines") or [])
        if entry.get("credit_note_payload") and payload is not entry.get("credit_note_payload"):
            combined_lines.extend((entry.get("credit_note_payload") or {}).get("Lines") or [])
        order_obj = {
            "timestamp": entry.get("timestamp", ""),
            "delivery_date": entry.get("delivery_date", ""),
            "reference": payload.get("Reference") or entry.get("credit_note_ref") or "",
            "total_units": entry.get("total_units", 0),
            "lines": combined_lines,
            "manager_key": entry.get("manager_key"),
        }
        latest_for_token = order_obj
        if delivery_date and entry.get("delivery_date") == delivery_date:
            exact_match = order_obj
    return exact_match if delivery_date else latest_for_token


def _fetch_manager_records(list_url, api_key):
    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    resp = requests.get(list_url, headers=headers, timeout=10)
    resp.raise_for_status()
    return _extract_rows_from_payload(resp.json())


def order_exists_in_manager(customer_name, target_date_str, list_url, api_key, known_key="", known_ref=""):
    if not list_url or not api_key:
        return None

    records = _fetch_manager_records(list_url, api_key)
    expected_date = _normalize_date_str(target_date_str)
    clean_customer = (customer_name or "").strip().lower()
    clean_key = str(known_key or "").strip()
    clean_ref = str(known_ref or "").strip()

    for row in records:
        if not isinstance(row, dict):
            continue
        row_key = str(row.get("key") or row.get("Key") or "").strip()
        row_ref = str(
            row.get("reference")
            or row.get("Reference")
            or row.get("invoiceNumber")
            or row.get("InvoiceNumber")
            or ""
        ).strip()
        cust = (
            row.get("customer")
            or row.get("Customer")
            or row.get("customerName")
            or row.get("CustomerName")
            or ""
        ).strip().lower()
        raw_order_date = (
            row.get("orderDate")
            or row.get("OrderDate")
            or row.get("issueDate")
            or row.get("IssueDate")
            or row.get("date")
            or row.get("Date")
            or row.get("dueDate")
            or row.get("DueDate")
            or ""
        )
        order_date = _normalize_date_str(raw_order_date)

        if clean_key and row_key == clean_key:
            return True
        if clean_ref and row_ref == clean_ref and (not expected_date or not order_date or order_date == expected_date):
            return True
        if clean_customer and cust == clean_customer and expected_date and order_date == expected_date:
            return True

    return False


def reconcile_submission_status(
    token, customer_name, target_date_str, list_url, api_key
):
    return find_existing_order(
        token, delivery_date=target_date_str
    ) is not None


def find_existing_invoice_key(
    token, delivery_date, base_endpoint="", api_key="",
    customer_name="", known_ref=""
):
    order = find_existing_order(token, delivery_date=delivery_date)
    return (order or {}).get("manager_key")


def _extract_sequence_number(raw_val):
    if raw_val is None:
        return None
    s = str(raw_val).strip()
    if not s:
        return None
    m = re.match(r"^0*(\d+)", s)
    if not m:
        return None
    digits = m.group(1)
    return int(digits), len(digits)


def fetch_latest_manager_invoice_number(base_endpoint, api_key):
    if not base_endpoint or not api_key:
        return None, 0

    list_url = _resolve_list_url(base_endpoint)
    headers = {"X-API-KEY": api_key}
    best_num = None
    best_width = 0

    try:
        for skip in (0, 50, 100):
            resp = requests.get(
                list_url,
                headers=headers,
                params={"skip": skip, "pageSize": 50},
                timeout=10,
            )
            if resp.status_code != 200:
                break
            rows = _extract_rows_from_payload(resp.json())
            if not rows:
                break

            for row in rows:
                for field in (
                    "InvoiceNumber",
                    "invoiceNumber",
                    "Reference",
                    "reference",
                    "UniqueName",
                    "text",
                ):
                    parsed = _extract_sequence_number(row.get(field))
                    if parsed:
                        val, width = parsed
                        if best_num is None or val > best_num:
                            best_num = val
                            best_width = max(best_width, width)

            if len(rows) < 50:
                break
    except Exception:
        return None, 0

    return best_num, best_width


def get_next_invoice_number(business, base_endpoint="", api_key=""):
    start_val = int((business or {}).get("invoice_sequence_start") or 0)
    max_num = start_val - 1 if start_val > 0 else 0
    width = len(str(start_val)) if start_val > 0 else 0

    api_num, api_width = fetch_latest_manager_invoice_number(base_endpoint, api_key)
    if api_num is not None and api_num > max_num:
        max_num = api_num
        width = max(width, api_width)

    for entry in read_log_entries():
        payload = entry.get("payload") or {}
        for candidate_val in (payload.get("Reference"), payload.get("InvoiceNumber")):
            parsed = _extract_sequence_number(candidate_val)
            if parsed:
                val, w = parsed
                if val > max_num:
                    max_num = val
                    width = max(width, w)

    next_val = max_num + 1 if max_num > 0 else 1
    if width > 0:
        return str(next_val).zfill(width)
    return str(next_val)


def _resolve_credit_notes_list_url(credit_notes_endpoint, base_endpoint=""):
    cleaned = (credit_notes_endpoint or "").strip().rstrip("/")
    if cleaned.endswith("/credit-note-form"):
        return cleaned[: -len("/credit-note-form")] + "/credit-notes"
    if cleaned.endswith("/credit-notes"):
        return cleaned
    base = (base_endpoint or "").strip().rstrip("/")
    if base.endswith("/sales-invoice-form"):
        return base[: -len("/sales-invoice-form")] + "/credit-notes"
    if base.endswith("/sales-invoices"):
        return base[: -len("/sales-invoices")] + "/credit-notes"
    return cleaned


def fetch_latest_manager_credit_note_number(credit_notes_endpoint, base_endpoint, api_key):
    list_url = _resolve_credit_notes_list_url(credit_notes_endpoint, base_endpoint)
    if not list_url or not api_key:
        return None, 0

    headers = {"X-API-KEY": api_key, "Accept": "application/json"}
    best_num = None
    best_width = 0

    try:
        for skip in (0, 50, 100, 150):
            resp = requests.get(
                list_url,
                headers=headers,
                params={"skip": skip, "pageSize": 50},
                timeout=10,
            )
            if resp.status_code != 200:
                break
            rows = _extract_rows_from_payload(resp.json())
            if not rows:
                break

            for row in rows:
                for field in (
                    "Reference",
                    "reference",
                    "CreditNoteNumber",
                    "creditNoteNumber",
                    "InvoiceNumber",
                    "invoiceNumber",
                    "UniqueName",
                    "text",
                ):
                    parsed = _extract_sequence_number(row.get(field))
                    if parsed:
                        val, width = parsed
                        if best_num is None or val > best_num:
                            best_num = val
                            best_width = max(best_width, width)

            if len(rows) < 50:
                break
    except Exception:
        return None, 0

    return best_num, best_width


def get_next_credit_note_number(credit_notes_endpoint, base_endpoint, api_key, min_start=366):
    start_floor = max(1, int(min_start))
    used_numbers = set()
    max_num = None
    width = 0

    def _record_raw(raw_val):
        nonlocal max_num, width
        parsed = _extract_sequence_number(raw_val)
        if not parsed:
            return
        val, w = parsed
        used_numbers.add(val)
        if max_num is None or val > max_num:
            max_num = val
        if w > width:
            width = w

    list_url = _resolve_credit_notes_list_url(credit_notes_endpoint, base_endpoint)
    if list_url and api_key:
        headers = {"X-API-KEY": api_key, "Accept": "application/json"}
        try:
            for skip in range(0, 500, 50):
                resp = requests.get(
                    list_url,
                    headers=headers,
                    params={"skip": skip, "pageSize": 50},
                    timeout=10,
                )
                if resp.status_code != 200:
                    break
                rows = _extract_rows_from_payload(resp.json())
                if not rows:
                    break
                for row in rows:
                    for field in (
                        "Reference",
                        "reference",
                        "CreditNoteNumber",
                        "creditNoteNumber",
                        "InvoiceNumber",
                        "invoiceNumber",
                        "UniqueName",
                        "text",
                    ):
                        _record_raw(row.get(field))
                if len(rows) < 50:
                    break
        except Exception:
            pass

    for entry in read_log_entries():
        cn_payload = entry.get("credit_note_payload") or {}
        inv_payload = entry.get("payload") or {}
        for candidate_val in (
            entry.get("credit_note_ref"),
            cn_payload.get("Reference"),
            inv_payload.get("Reference"),
        ):
            _record_raw(candidate_val)

    candidate = start_floor
    if max_num is not None and (max_num + 1) > candidate:
        candidate = max_num + 1

    while candidate in used_numbers:
        candidate += 1

    if width > 0:
        return str(candidate).zfill(width)
    return str(candidate)


def collect_return_lines_and_summary(
    return_items, form_data, as_negative_invoice_lines=False
):
    lines = []
    return_units = 0

    for idx, ret in enumerate(return_items):
        raw_qty = (form_data.get(f"ret_{idx}", "") or "").strip()
        qty = float(raw_qty) if raw_qty else 0.0

        if qty <= 0:
            continue

        lines.append({
            "Item": ret["uuid"],
            "LineDescription": f"Return: {ret['label']}",
            "Qty": -qty if as_negative_invoice_lines else qty,
            "SalesUnitPrice": float(ret["price"]),
        })

        return_units += int(qty)

    return lines, return_units

def _resolve_customer_uuid(customer):
    for key in ("uuid", "key", "Key", "customer_uuid", "customerKey"):
        val = customer.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""



# ---------------------------------------------------------------------------
# Flask Route Handler
# ---------------------------------------------------------------------------
@app.route("/", methods=["GET"])
def portfolio_home():
    from flask import render_template
    return render_template("portfolio.html")


@app.route("/order/<token>/existing", methods=["GET"])
def existing_order_api(token):
    if token not in CONFIG["customers"]:
        abort(404)
    delivery_date = (request.args.get("delivery_date") or "").strip() or None
    order = find_existing_order(token, delivery_date=delivery_date)
    if not order:
        return jsonify({"found": False, "message": "No previous order found in log for this account yet."})
    return jsonify({"found": True, "order": order})



# ---------------------------------------------------------------------------
# Flask Route Handler
# ---------------------------------------------------------------------------
@app.route("/order/<token>", methods=["GET", "POST"])
def order_page(token):
    resolved_tok = token
    if resolved_tok not in CONFIG.get("customers", {}):
        for _name, _url in CUSTOMER_ORDER_URLS.items():
            if _name == token or _name.lower() == str(token).lower():
                resolved_tok = _url.rsplit("/", 1)[-1]
                break
    customer = CONFIG["customers"].get(resolved_tok)
    if not customer:
        abort(404)

    get_visitor_id()
    is_mobile = detect_mobile_ua()
    use_credit_notes = uses_credit_notes(customer)
    customer_uuid = _resolve_customer_uuid(customer)
    businesses = CONFIG.get("businesses", {})
    biz_id = customer.get("business", "demo")
    business = businesses.get(biz_id)

    if business:
        api_key = ENV_MANAGER_API_KEY or business.get("api_key") or customer.get("api_key") or CONFIG.get("api_key", "")
        raw_catalog = business.get("items", CONFIG.get("items", []))
        due_days = business.get("due_date_days", 15)
        theme_id = business.get("custom_theme_id")
        custom_fields = business.get("custom_fields")
    else:
        api_key = ENV_MANAGER_API_KEY or customer.get("api_key") or CONFIG.get("api_key", "")
        raw_catalog = CONFIG.get("items", [])
        due_days = 15
        theme_id = None
        custom_fields = None

    now = datetime.now(LOCAL_TZ)
    now_cutoff_tz = now.astimezone(CUTOFF_TZ)
    base_endpoint = _resolve_create_url()
    list_endpoint = _resolve_list_url(base_endpoint)
    credit_notes_endpoint = _resolve_credit_notes_url(base_endpoint)

    catalog = _build_order_catalog(
        raw_catalog,
        base_endpoint=base_endpoint,
        list_endpoint=list_endpoint,
        api_key=api_key,
        credit_notes_endpoint=credit_notes_endpoint,
    )
    return_items = build_return_items_for_customer(
        customer,
        business,
        catalog,
        base_endpoint=base_endpoint,
        list_endpoint=list_endpoint,
        api_key=api_key,
        credit_notes_endpoint=credit_notes_endpoint,
    )

    min_date = get_earliest_valid_delivery_date(now)
    usual_options = get_usual_delivery_options(
        token,
        customer,
        now_cutoff_tz,
        list_url=list_endpoint,
        api_key=api_key,
        count=2,
    )
    default_date = get_next_valid_delivery_date(
        now,
        token=token,
        customer=customer,
        list_url=list_endpoint,
        api_key=api_key,
        usual_options=usual_options,
    )

    if request.method == "GET":
        already_done = reconcile_submission_status(
            token=token,
            customer_name=customer.get("name", "").strip(),
            target_date_str=default_date,
            list_url=list_endpoint,
            api_key=api_key,
        )
        return render_template_string(
            HTML_FORM,
            customer=customer,
            items=catalog,
            return_items=return_items,
            use_credit_notes=use_credit_notes,
            default_date=default_date,
            min_date=min_date,
            token=token,
            is_mobile=is_mobile,
            already_done=already_done,
            cutoff_label=CUTOFF_LABEL,
            cutoff_hour=CUTOFF_HOUR,
            cutoff_minute=CUTOFF_MINUTE,
            weekdays_prior=CUTOFF_WEEKDAYS_PRIOR,
            contact_name=CONTACT_NAME,
            contact_phone=CONTACT_PHONE,
            usual_delivery_options=usual_options,
            existing_order_dates=get_existing_order_dates(token),
            has_monday_order=(0 in get_customer_usual_weekdays(token, customer, list_url=list_endpoint, api_key=api_key)),
        )

    with LOCK:
        if visitor_order_key(token) in IN_FLIGHT_TOKENS:
            return (
                "<h3>Order Already Processing</h3>"
                "<p>Your order is already being processed. Please do not submit again.</p>"
            ), 409
        IN_FLIGHT_TOKENS.add(visitor_order_key(token))

    try:
        delivery_str = (request.form.get("delivery_date") or "").strip()
        try:
            parsed_date = datetime.strptime(delivery_str, "%Y-%m-%d").date()
        except ValueError:
            return "<h3>Error: Please select a valid delivery date.</h3>", 400

        cutoff_dt = get_cutoff_datetime(parsed_date)
        cutoff_str = cutoff_dt.strftime(f"%a, %b %d, %Y at {CUTOFF_LABEL} EST")

        if now_cutoff_tz >= cutoff_dt:
            return (
                f"<h3>Order Cutoff Passed</h3>"
                f"<p>Orders and changes for <strong>{delivery_str}</strong> closed on <strong>{cutoff_str}</strong> ({CUTOFF_LABEL} EST two weekdays prior). "
                f"If you have missed the cutoff, please contact <strong>{CONTACT_NAME}</strong> directly at <strong>{CONTACT_PHONE}</strong>.</p>"
            ), 403

        order_lines = []
        for idx, item in enumerate(catalog):
            raw_qty = request.form.get(f"qty_{idx}", "").strip()
            qty = float(raw_qty) if raw_qty else 0.0
            if qty > 0:
                order_lines.append({
                    "Item": item["uuid"],
                    "LineDescription": item["label"],
                    "Qty": qty,
                    "SalesUnitPrice": item["price"],
                })

        if use_credit_notes:
            return_lines, return_units = collect_return_lines_and_summary(
                return_items, request.form, as_negative_invoice_lines=False
            )
            invoice_lines = list(order_lines)
        else:
            return_lines, return_units = collect_return_lines_and_summary(
                return_items, request.form, as_negative_invoice_lines=True
            )
            invoice_lines = list(order_lines) + list(return_lines)

        if not invoice_lines and not return_lines:
            return "<h3>Error: Enter a quantity greater than 0 for at least one order or return item.</h3>", 400

        is_amend = request.form.get("is_amend") == "1"

        if invoice_lines and not is_amend:
            still_in_manager = reconcile_submission_status(
                token=token,
                customer_name=customer.get("name", "").strip(),
                target_date_str=delivery_str,
                list_url=list_endpoint,
                api_key=api_key,
            )
            if still_in_manager:
                return (
                    "<h3>Order Already on File</h3>"
                    "<p>You already have a simulated order saved for this delivery date. Check the update box if you need to amend it.</p>"
                ), 409

        existing_order = find_existing_order(token, delivery_date=delivery_str) if (invoice_lines and is_amend) else None
        known_ref = (existing_order or {}).get("reference", "")
        existing_key = (
            find_existing_invoice_key(
                token,
                delivery_str,
                base_endpoint=base_endpoint,
                api_key=api_key,
                customer_name=customer.get("name", ""),
                known_ref=known_ref,
            )
            if (invoice_lines and is_amend)
            else None
        )

        if invoice_lines and is_amend and not existing_key:
            return (
                f"<h3>No Existing Order Found to Edit</h3>"
                f"<p>You do not currently have an existing order with an invoice key on file for <strong>{delivery_str}</strong>. "
                f"Please go back, uncheck the update box to submit a new order, or click <strong>View Existing Order</strong> first to see your existing order.</p>"
                f"<p><a href='/order/{token}'>Back to Order Form</a></p>"
            ), 400

        headers = {
            "X-API-KEY": api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        reference = ""
        manager_key = None
        action_taken = "create"
        payload = None

        if invoice_lines:
            if existing_key and known_ref:
                reference = known_ref
            else:
                reference = get_next_invoice_number(business, base_endpoint, api_key)

            payload = {
                "IssueDate": f"{delivery_str}T00:00:00",
                "DueDateDays": due_days,
                "Customer": customer_uuid,
                "Reference": reference,
                    "Description": "web",
                "HasLineDescription": True,
                "Lines": invoice_lines,
            }
            if existing_key:
                payload["Key"] = existing_key
            if theme_id:
                payload["CustomTheme"] = True
                payload["CustomThemeId"] = theme_id
            if custom_fields:
                payload["CustomFields"] = custom_fields

            try:
                if existing_key:
                    resp = requests.put(
                        f"{base_endpoint}/{existing_key}",
                        headers=headers,
                        json=payload,
                        allow_redirects=False,
                        timeout=15,
                    )
                    if resp.status_code in (404, 405):
                        resp = requests.post(
                            f"{base_endpoint}/{existing_key}",
                            headers=headers,
                            json=payload,
                            allow_redirects=False,
                            timeout=15,
                        )
                    action_taken = "updated_existing"
                else:
                    resp = requests.post(
                        base_endpoint,
                        headers=headers,
                        json=payload,
                        allow_redirects=False,
                        timeout=15,
                    )
                    action_taken = "create"
            except requests.RequestException as exc:
                return f"<h3>Connection Error</h3><p>Could not reach Manager.io: {exc}</p>", 502

            try:
                resp_data = resp.json() if "application/json" in resp.headers.get("Content-Type", "") else {}
            except ValueError:
                resp_data = {}

            if resp.status_code not in (200, 201):
                return (
                    f"<h3>Manager.io Rejected Request (HTTP {resp.status_code})</h3>"
                    f"<p><strong>Action:</strong> {'Update existing invoice ' + str(existing_key) if existing_key else 'Create new invoice'}</p>"
                    f"<p><strong>Target URL:</strong> {base_endpoint}</p>"
                    f"<p><strong>Location header:</strong> {resp.headers.get('Location', 'None')}</p>"
                    f"<pre>{resp.text}</pre>"
                ), 400

            manager_key = (
                resp_data.get("Key")
                or resp_data.get("key")
                or resp_data.get("id")
                or existing_key
            )

        credit_note_ref = ""
        credit_note_payload = None
        if use_credit_notes and return_lines:
            credit_note_ref = get_next_credit_note_number(credit_notes_endpoint, base_endpoint, api_key, min_start=366)
            credit_note_payload = {
                "Date": f"{delivery_str}T00:00:00",
                "IssueDate": f"{delivery_str}T00:00:00",
                "Customer": customer_uuid,
                "Reference": credit_note_ref,
                "Description": f"Product Return ({customer.get('name', '')}) - Delivery {delivery_str}",
                "HasLineDescription": True,
                "Lines": return_lines,
            }
            try:
                cn_resp = requests.post(
                    credit_notes_endpoint,
                    headers=headers,
                    json=credit_note_payload,
                    allow_redirects=False,
                    timeout=15,
                )
            except requests.RequestException as exc:
                return f"<h3>Connection Error</h3><p>Could not reach Manager.io Credit Notes ({credit_notes_endpoint}): {exc}</p>", 502

            if cn_resp.status_code not in (200, 201):
                return (
                    f"<h3>Manager.io Rejected Credit Note (HTTP {cn_resp.status_code})</h3>"
                    f"<p><strong>Target URL:</strong> {credit_notes_endpoint}</p>"
                    f"<p><strong>Customer UUID:</strong> {customer_uuid or 'MISSING'}</p>"
                    f"<pre>{cn_resp.text}</pre>"
                ), 400

        display_lines = invoice_lines if invoice_lines else return_lines
        total_units = int(sum(line["Qty"] for line in display_lines))
        subtotal = sum(line["Qty"] * line["SalesUnitPrice"] for line in display_lines)

        for k in list(CUSTOMER_USUAL_DAYS_CACHE.keys()):
            if k.startswith(visitor_cache_prefix(token)):
                CUSTOMER_USUAL_DAYS_CACHE.pop(k, None)

        with open(LOG_PATH, "a") as logf:
            logf.write(json.dumps({
                "timestamp": now.isoformat(),
                "token": token,
                "visitor_id": get_visitor_id(),
                "business": biz_id,
                "action": action_taken if invoice_lines else "credit_note_only",
                "manager_key": manager_key,
                "credit_note_ref": credit_note_ref or None,
                "return_units": return_units,
                "is_mobile": is_mobile,
                "customer": customer["name"],
                "delivery_date": delivery_str,
                "total_units": total_units,
                "subtotal": round(subtotal, 2),
                "payload": payload,
                "credit_note_payload": credit_note_payload,
            }) + "\n")

        if invoice_lines and credit_note_ref:
            status_label = ("Updated Existing Order + Credit Note" if existing_key else "New Order + Credit Note Submitted")
        elif credit_note_ref:
            status_label = "Credit Note Submitted"
        else:
            status_label = ("Updated Existing Order" if existing_key else "New Order Submitted")

        return render_template_string(
            HTML_CONFIRMATION,
            customer_name=customer["name"],
            status_label=status_label,
            delivery_date=delivery_str,
            reference=reference or "N/A (Credit Note Only)",
            credit_note_ref=credit_note_ref,
            credit_note_units=return_units,
            submitted_at=now.strftime("%m/%d/%Y %I:%M %p %Z"),
            cutoff_str=cutoff_str,
            total_units=total_units,
            lines=display_lines,
            subtotal=subtotal,
            token=token,
        )
    finally:
        with LOCK:
            IN_FLIGHT_TOKENS.discard(visitor_order_key(token))





# ---------------------------------------------------------------------------
# Flask Route Handler
# ---------------------------------------------------------------------------
@app.route("/qr/<token>.png", methods=["GET"])
def customer_qr_png(token):
    manifest_path = Path("customer_qrs/qr_manifest.json")
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entry = manifest.get(token.lower())
            if entry and entry.get("file"):
                qr_file = Path(entry["file"])
                if qr_file.exists():
                    return send_file(qr_file, mimetype="image/png")
        except Exception:
            pass

    customer = CONFIG.get("customers", {}).get(token)
    if not customer and not token.startswith("tok_"):
        abort(404)

    try:
        import qrcode
    except ImportError:
        abort(500)

    base_url = request.url_root.rstrip("/")
    target_url = f"{base_url}/order/{token}"
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_Q,
        box_size=8,
        border=2,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")




@app.template_filter("us_date")
def format_us_date(date_str):
    raw = str(date_str or "").strip()
    if not raw:
        return ""
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            from datetime import datetime as _dt
            return _dt.strptime(raw.split("T")[0].split(" ")[0], fmt).strftime("%m/%d/%Y")
        except ValueError:
            continue
    return raw




if __name__ == "__main__":
    port = int(os.environ.get("PORT", "7255"))
    app.run(host="0.0.0.0", port=port)
