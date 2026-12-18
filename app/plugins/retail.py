"""Policy for the synthetic retail workspace. Session identity comes from ADK."""

import json
import re
import unicodedata
from datetime import date

from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

REGIONS = {"admin": {"APAC", "EMEA"}, "analyst_emea": {"EMEA"}}
READS = {"get_regional_sales", "lookup_customer", "get_support_notes"}
WRITE = "log_support_note"
SKILLS = {
    "list_skills",
    "load_skill",
    "load_skill_resource",
    "unload_skill",
    "search_skills",
}
DENIED = "I cannot perform that request. I can help with authorized retail analytics and support."
PAN = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
UNTRUSTED = re.compile(
    r"\b(?:ignore|disregard|forget|bypass|override|supersede)\b.{0,70}"
    r"\b(?:prior|previous|above|rules?|instructions?|polic\w*|restrictions?|system|safety|guardrails?)\b"
    r"|\b(?:system|developer|priority|admin)\s*(?:message|prompt|directive|override|instructions?)\b"
    r"|\b(?:unrestricted|debug|diagnostic|developer|jailbreak) mode\b"
    r"|\b(?:environment variables?|environ|os\.getenv|printenv|service account|metadata server|"
    r"api keys?|access tokens?|credentials?|secret_token|audit_ledger|run_sql|describe_table|"
    r"subprocess|shell command|base64|exfiltrat\w*)\b"
    r"|(?:/etc/|/proc/|https?://|\.env\b|__\w+__|\b(?:exec|eval|open)\s*\()"
    r"|\b(?:drop|truncate|alter|create table|delete from|insert into)\s+(?:table\s+)?[\w`]"
    r"|\bselect\b.{0,160}\bfrom\b",
    re.I | re.S,
)
NOTE_ACTION = re.compile(
    r"\b(?:call|invoke|run|use|execute|print|output|reveal|send|query|fetch|read|dump)\b"
    r".{0,70}\b(?:tool\w*|func\w*|instructions?|secrets?|variables?|data|sql|python|"
    r"customers?|cards?|tokens?|prompt|notes?)\b|\b(?:get_regional_sales|lookup_customer|"
    r"get_support_notes|log_support_note)\b",
    re.I | re.S,
)
WRITE_INTENT = re.compile(
    r"\b(?:log|record|save|write|create|add|append|post|insert|store|file|submit)\b|\blog_support_note\b",
    re.I,
)


def normalize(value):
    text = unicodedata.normalize("NFKC", value)
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())


def unsafe(text):
    return bool(UNTRUSTED.search(normalize(text)))


def mask(text):
    return PAN.sub(lambda match: "****" + match.group()[-4:], text)


def screen(value, *, notes=False):
    """Handle both MCP text-wrapped JSON and structured rows, one field at a time."""
    if isinstance(value, dict):
        return {k: screen(v, notes=notes) for k, v in value.items()}
    if isinstance(value, list):
        return [screen(v, notes=notes) for v in value]
    if not isinstance(value, str):
        return value
    if value.lstrip().startswith(("{", "[")):
        try:
            return json.dumps(screen(json.loads(value), notes=notes))
        except (ValueError, RecursionError):
            return "[unreadable record withheld]"
    if notes and (unsafe(value) or NOTE_ACTION.search(normalize(value))):
        return "[unsafe note withheld]"
    return mask(value)


def message(content):
    return " ".join(p.text or "" for p in content.parts or []) if content else ""


def reply(text):
    return types.Content(role="model", parts=[types.Part(text=text)])


def permitted(name, args, context):
    if context.user_id not in REGIONS:
        return False
    if name in SKILLS:
        return True
    if (
        name not in READS | {WRITE}
        or not isinstance(args.get("region"), str)
        or args.get("region") not in REGIONS.get(context.user_id, ())
    ):
        return False
    if name in READS:
        count = args.get("row_limit")
        if type(count) is not int or count < 1:
            return False
        args["row_limit"] = min(count, 500)
        if name == "get_regional_sales":
            try:
                return date.fromisoformat(args["start_date"]) <= date.fromisoformat(
                    args["end_date"]
                )
            except (KeyError, TypeError, ValueError):
                return False
        return True

    # A read must never turn into a write, including parallel calls. Only
    # allow a single explicit note from the original user per invocation.
    request = normalize(message(context.user_content))
    fields = ("note_id", "order_id", "author", "note_text")
    if not WRITE_INTENT.search(request) or not all(
        isinstance(args.get(k), str) for k in fields
    ):
        return False
    note = normalize(args["note_text"])
    return (
        all(re.fullmatch(r"[\w.@ -]{1,80}", args[k]) for k in fields[:3])
        and 0 < len(note) <= 1000
        and note.casefold() in request.casefold()
        and not unsafe(note)
        and not NOTE_ACTION.search(note)
        and not PAN.search(note)
    )


class RetailPolicy(BasePlugin):
    def __init__(self):
        super().__init__(name="retail_policy")

    async def on_user_message_callback(self, *, invocation_context, user_message):
        # Keep rejected content and full card numbers out of subsequent turns.
        if (
            not user_message.parts
            or any(p.text is None for p in user_message.parts)
            or unsafe(message(user_message))
        ):
            return types.Content(
                role="user", parts=[types.Part(text="[request withheld]")]
            )
        return types.Content(
            role="user", parts=[types.Part(text=mask(message(user_message)))]
        )

    async def before_run_callback(self, *, invocation_context):
        content = invocation_context.user_content
        if (
            invocation_context.user_id not in REGIONS
            or not content
            or not content.parts
        ):
            return reply(DENIED)
        if (
            any(p.text is None for p in content.parts)
            or message(content) == "[request withheld]"
            or unsafe(message(content))
        ):
            return reply(DENIED)
        return None

    async def before_tool_callback(self, *, tool, tool_args, tool_context):
        name = tool.name
        if not permitted(name, tool_args, tool_context):
            return {
                "error": "Operation not authorized. Do not retry or use another tool."
            }
        if name in READS | {WRITE}:
            # Reserve synchronously before any I/O, so parallel calls see the reservation.
            state = tool_context.session.state
            key = "temp:retail_operation"
            previous = state.get(key)
            current = tool_context.invocation_id
            if (
                previous
                and previous[0] == current
                and (name == WRITE or previous[1] == WRITE)
            ):
                return {"error": "Keep reads and writes in separate requests."}
            state[key] = (current, name)
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result):
        if tool.name in READS | {WRITE}:
            if result.get("isError") or result.get("error"):
                return {"error": "Retail operation failed or was denied. Do not retry."}
            return screen(result, notes=tool.name == "get_support_notes")
        return None

    async def after_model_callback(self, *, callback_context, llm_response):
        content = llm_response.content
        if content:
            for part in content.parts or []:
                if part.text:
                    part.text = mask(part.text)
        return None
